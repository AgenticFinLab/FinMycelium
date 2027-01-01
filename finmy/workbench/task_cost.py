"""Read-only accounting from one task's local execution evidence."""
import json
from collections import Counter
from datetime import timedelta
from decimal import Decimal
from functools import lru_cache
from pathlib import Path

from finmy.search import raw_log
from . import pricing


class Charges:
    def __init__(self, stage):
        self.stage = stage
        self.groups = {}

    def add(self, service, basis, currency='', low=0, high=0, source='', note='', count=1, tokens=None):
        key = (service, basis, currency, source, note)
        line = self.groups.setdefault(key, dict(stage=self.stage, service=service, basis=basis,
            currency=currency, source=source, note=note, count=0, low=Decimal(0), high=Decimal(0)))
        line['count'] += count
        line['low'] += low
        line['high'] += high
        if tokens is not None:
            for key, value in zip(('input_tokens', 'cached_tokens', 'output_tokens'), tokens):
                previous = line.get(key, 0)
                line[key] = previous + value if previous is not None and pricing.token_count(value) else None

    def unknown(self, service, reason, count=1):
        self.add(service, 'unknown', note=reason, count=count)

    def model(self, name, usage, start=None, end=None, count=1):
        usage = usage if isinstance(usage, dict) else {}
        quote = pricing.model_quote(name, usage, start, end)
        if quote:
            self.add(name, 'estimated', *quote, count=count, tokens=pricing.token_usage(usage))
        else:
            self.add(name or '模型', 'unknown', note='用量不完整' if not usage else '无匹配价格或用量不完整',
                     count=count, tokens=pricing.token_usage(usage))

    def lines(self):
        return [dict(line, low=str(line['low']) if line['basis'] != 'unknown' else None,
                          high=str(line['high']) if line['basis'] != 'unknown' else None)
                for line in self.groups.values()]


def summarize(lines):
    totals = {'reported': {}, 'estimated': {}, 'combined': {}}
    missing = 0
    for line in lines:
        if line['basis'] == 'unknown':
            missing += line['count']
            continue
        for basis in (line['basis'], 'combined'):
            sums = totals[basis].setdefault(line['currency'], [Decimal(0), Decimal(0)])
            sums[0] += Decimal(line['low'])
            sums[1] += Decimal(line['high'])
    known = any(totals.values())
    return dict(price_date=pricing.PRICE_DATE, status=(
        'partial' if missing and known else 'unknown' if missing else 'complete' if known else 'no_calls'),
        unpriced=missing, totals={basis: {ccy: dict(low=str(v[0]), high=str(v[1])) for ccy, v in sums.items()}
                                 for basis, sums in totals.items()}, lines=lines)


def stamp(path):
    try:
        stat = path.stat()
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


def read_json(path):
    try:
        with path.open(encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _receipt_key(path):
    # A repaired or missing blob changes the bill even if its pointer never changed.
    ref = read_json(path)
    if not isinstance(ref, dict) or not isinstance(ref.get('provider'), str):
        return None, None, None
    blob = ref.get('blob')
    try:
        return ref['provider'], blob, stamp(raw_log.blob_path(path.parent.parent, blob))
    except raw_log.RawLogError:
        return ref['provider'], None, None


@lru_cache(maxsize=512)
def _exa_amount(run, blob, version):
    response = raw_log.load_blob(run, blob)['response']
    cost = response.get('costDollars')
    dollars = cost.get('total') if isinstance(cost, dict) else None
    if type(dollars) in (int, float):
        amount = Decimal(str(dollars))
        if amount.is_finite() and amount >= 0:
            return amount
    return None


def _model_at(time, current, history):
    time = pricing.timestamp(time)
    if time is None and any(previous != current for _, previous in history):
        return None
    for changed, previous in history:
        if time and changed and time < changed:
            return previous
    return current


@lru_cache(maxsize=128)
def _search_lines(run, stage, trace_version, receipts, model, history, expected_model, expected_search):
    book = Charges(stage)
    models, starts, providers = {}, {}, {}
    counts = Counter()
    broken = False
    if trace_version:
        try:
            with (run / 'trace.jsonl').open(encoding='utf-8') as trace:
                for line in trace:
                    try:
                        row = json.loads(line)
                    except ValueError:
                        broken = True
                        continue
                    if not isinstance(row, dict):
                        broken = True
                        continue
                    action, time = row.get('action'), row.get('time')
                    number = row.get('model_call')
                    if number is None and action in {'model_response', 'model_attempt', 'action_error'}:
                        number = ('legacy', len(models))
                    if action == 'model_started':
                        starts[number] = time
                    elif action == 'model_attempt' or (number not in models and (
                        action == 'model_response' or (action == 'action_error' and row.get('usage')
                            and not row.get('usage_recorded_in_response')))):
                        # A transport attempt and its enclosing response describe the same charge.
                        usage = row.get('attempt_usage' if action == 'model_attempt' else 'usage')
                        models[number] = (usage, time, row.get('duration_seconds'))
                    elif action == 'rerank_response':
                        book.model(row.get('model') or '历史重排', row.get('usage'))
                    elif action == 'embedding_batch':
                        service, tokens = row.get('model') or '向量模型', row.get('input_tokens')
                        if (row.get('provider') == 'ark' and service == pricing.ARK_TEXT_EMBEDDING
                                and pricing.token_count(tokens)):
                            fee = tokens * pricing.EMBEDDING_PRICE / pricing.MILLION
                            book.add(service, 'estimated', 'CNY', fee, fee, pricing.ARK, tokens=(tokens, None, None))
                        else:
                            book.unknown(service, '向量用量或价格缺报')
                    elif action == 'provider_started':
                        counts['started'] += 1
                        providers[counts['started']] = (row.get('provider'), None)
                    elif action == 'provider_result':
                        # Search transports run in order; failed attempts also reserve a number.
                        n = counts['started']
                        if n == 0 or providers[n][1] is not None:
                            counts['started'] += 1
                            n = counts['started']
                        providers[n] = (row.get('provider'), row.get('status'))
        except (OSError, UnicodeError):
            broken = True
    for number in dict.fromkeys((*starts, *models)):
        usage, end, elapsed = models.get(number, ({}, None, None))
        start = starts.get(number)
        finished, began = pricing.timestamp(end), pricing.timestamp(start)
        if finished and not began and type(elapsed) in (int, float) and 0 <= elapsed < 365 * 86400:
            began = finished - timedelta(seconds=elapsed)
        book.model(_model_at(start or end, model, history), usage, began, finished)
    seen_models = len(set(starts) | set(models))
    if expected_model > seen_models:
        book.unknown('模型', '缺少调用记录', expected_model - seen_models)
    # Receipt filenames are the global outgoing search-request number. Cache hits have none.
    amounts = {}
    for number, provider, blob, version in receipts:
        previous, status = providers.get(number, (None, None))
        if version is None:
            providers[number] = (previous or provider, 'damaged')
            continue
        providers[number] = (provider, status if previous == provider and status else 'received')
        if provider == 'exa':
            try:
                amount = _exa_amount(run, blob, version)
            except (raw_log.RawLogError, KeyError, TypeError, AttributeError):
                providers[number] = (provider, 'damaged')
                continue
            if amount is not None:
                amounts[number] = amount
    for number, (service, status) in providers.items():
        if number in amounts:
            amount = amounts[number]
            book.add(service, 'reported', 'USD', amount, amount, pricing.EXA)
        elif status == 'damaged':
            book.unknown(service or '搜索渠道', '搜索回执或原始响应损坏')
        elif status in {'success', 'no_results', 'received'} and service in pricing.SEARCH_PRICES:
            unit, source = pricing.SEARCH_PRICES[service]
            book.add(service, 'estimated', 'CNY', Decimal(unit), Decimal(unit), source)
        else:
            book.unknown(service or '搜索渠道', '渠道未返回金额' if status in {'success', 'no_results', 'received'}
                         else '请求缺少计费回执')
    if expected_search > len(providers):
        book.unknown('搜索渠道', '缺少请求记录', expected_search - len(providers))
    if broken:
        book.unknown('运行记录', '部分日志无法读取')
    return book.lines()


def _from_search(run, data, stage):
    history = tuple((pricing.timestamp(entry['time']), entry['config'].get('lm_name'))
                    for entry in data.get('config_history', []))
    receipts = tuple(sorted((int(p.stem), *_receipt_key(p)) for p in (run / 'responses').glob('*.json')
                            if p.stem.isascii() and p.stem.isdigit()))
    usage = data.get('usage') or {}
    trace = stamp(run / 'trace.jsonl')
    lines = _search_lines(run, stage, trace, receipts, data.get('config', {}).get('lm_name'), history,
                          usage.get('model', 0), usage.get('search', 0))
    if not trace and data.get('status') not in {'ready', 'cancelled'} and (
            not {'model', 'search'} <= usage.keys() or any(usage.get(k) for k in ('model', 'search'))):
        book = Charges(stage)
        book.unknown('运行记录', '缺少检索日志，无法核对向量等调用')
        return lines + book.lines()
    return lines


def pending_cost():
    return {**summarize([]), 'status': 'pending'}


def search_cost(run, data, *, active=False):
    if active:
        return pending_cost()
    return summarize(_from_search(Path(run), data, '检索'))


def _call_times(call):
    start = pricing.timestamp(call.get('started_at'))
    elapsed = call.get('duration_seconds', call.get('elapsed_seconds'))
    end = pricing.timestamp(call.get('finished_at'))
    if end is None and start and type(elapsed) in (int, float) and 0 <= elapsed < 365 * 86400:
        end = start + timedelta(seconds=elapsed)
    return start, end


@lru_cache(maxsize=128)
def _ledger(path, version):
    rows = read_json(path)
    return rows if isinstance(rows, list) else None


@lru_cache(maxsize=128)
def _supplement_meta(path, version):
    data = read_json(path) if version else None
    if isinstance(data, dict):
        return {key: data[key] for key in ('status', 'config', 'usage', 'config_history') if key in data}
    return None


def build_stage(task):
    task = (task or '').removeprefix('revised.')
    if task == 'consolidate.review':
        return '组织前复核'
    if task.startswith('consolidate.') and '.correct.' in task:
        return '归并纠错'
    return {'extract': '正文抽取', 'whole-corpus': '全文补读', 'consolidate': '事实归并',
            'organize': '阶段组织', 'relate': '关系发现', 'repair': '最终修正',
            'supplement': '补证处理'}.get(task.split('.')[0], '构建')


def build_cost(workspace, row):
    if row['status'] in {'running', 'queued'}:
        return pending_cost()
    body = row['body']
    directory = Path(body.get('artifact_directory') or Path(workspace) / 'builds' / row['id'])
    book = Charges('构建')
    by_stage = {}
    extra = []
    if body.get('kind') == 'person_event':
        state = body.get('run_state') or {}
        if row['status'] in {'interrupted', 'failed'} or 'calls' not in state:
            live = read_json(directory / 'state.json')
            if isinstance(live, dict):
                state = live
        model = (state.get('config') or body.get('person_config') or {}).get('lm_name')
        calls = state.get('calls', body.get('usage'))
        sub = directory / 'supplement/public-search/runs/initial'
        search_data = _supplement_meta(sub / 'run.json', stamp(sub / 'run.json'))
        if isinstance(search_data, dict):
            extra = _from_search(sub, search_data, '构建补搜')
        elif (sub.exists() or any(((state.get('supplement') or {}).get('search') or {}).get(k)
                                  for k in ('model', 'search'))):
            book.unknown('构建补搜', '补搜运行记录缺失')
    else:
        model = body.get('config', {}).get('lm_name')
        run = body.get('run_directory')
        if run:
            ledger = Path(run) / 'CallLedger.json'
        else:
            # A failed worker may have persisted charges before returning a run directory.
            files = list((directory / 'output').glob('build_output_*/CallLedger.json'))
            ledger = files[0] if len(files) == 1 else None
        calls = _ledger(ledger, stamp(ledger)) if ledger else None
        usage = body.get('usage') or {}
        if isinstance(calls, list) and isinstance(usage, dict) and pricing.token_count(usage.get('calls')):
            if usage['calls'] > len(calls):
                book.unknown(model or '模型', '缺少部分逐次调用记录', usage['calls'] - len(calls))
        if calls is None and isinstance(usage, dict) and pricing.token_count(usage.get('calls')):
            n = usage['calls']
            if n and model in pricing.FLAT:
                book.model(model, usage, count=n)
            elif n:
                book.unknown(model or '模型', '缺少逐次调用记录', n)
            calls = []
        if calls is None and body.get('error_type') in {
                'MissingProviderCredential', 'InputOrApprovalChanged', 'CodeChangedSinceTaskCreation'}:
            calls = []  # These preflight exits precede the model transport.
    if isinstance(calls, list):
        for call in calls:
            if isinstance(call, dict):
                stage = build_stage(call.get('task_id')) if body.get('kind') == 'person_event' else '构建'
                charges = book if stage == '构建' else by_stage.setdefault(stage, Charges(stage))
                charges.model(model, call.get('usage', call), *_call_times(call))
            else:
                book.unknown(model or '模型', '调用记录无法读取')
    elif row['status'] not in {'ready', 'cancelled'}:
        book.unknown(model or '模型', '缺少构建调用记录')
    return summarize(book.lines() + [row for charges in by_stage.values() for row in charges.lines()] + extra)
