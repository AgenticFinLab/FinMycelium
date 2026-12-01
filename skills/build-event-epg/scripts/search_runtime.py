"""Run model-free FinMycelium search using frozen queries from the event master."""

from collections import Counter
from contextlib import contextmanager
import csv
from dataclasses import replace
from datetime import datetime
import json
import os
from pathlib import Path
from shutil import copytree, rmtree
import sys
from time import perf_counter
from urllib.parse import urlsplit
from uuid import uuid4

PROJECT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(PROJECT))

from finmy.search.budget import LEGACY_POLICY
from finmy.search.handoff import derive_input, prepare_complete_sources
from finmy.search.sources import SourceStore, canonical_url
from finmy.search.state import SearchConfig, SearchState, digest, write_json
from finmy.search.tools import BAIDU_QUERY_UNITS, SearchTools, query_units
from finmy.workbench.domain import FIELDS, SCOPE_FIELDS, display_name, event_record
from located_seed import LocatedSeedStore, seed_locators


@contextmanager
def staged_output(destination):
    """Keep resumable paid steps on the Linux filesystem until the copy succeeds."""
    import fcntl

    destination = destination.resolve()
    default = Path.home() / '.local/state/finmycelium/search-staging'
    spool = Path(os.environ.get('FINMY_SEARCH_SPOOL', default)).resolve()
    spool.mkdir(parents=True, exist_ok=True, mode=0o700)
    key = digest(str(destination))
    stage = spool / key
    if stage.is_relative_to(destination) or destination.is_relative_to(stage):
        raise ValueError('Run output and the Linux stage must be separate directories')
    with (spool / f'{key}.lock').open('a', encoding='utf-8') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not stage.exists():
            incoming = spool / f'{key}.init-{uuid4().hex}'
            incoming.mkdir(mode=0o700)
            if destination.exists():
                copytree(destination, incoming, dirs_exist_ok=True)
            incoming.rename(stage)
        try:
            yield stage
        finally:
            copytree(stage, destination, dirs_exist_ok=True)
            published = spool / f'{key}.published-{uuid4().hex}'
            stage.rename(published)
            rmtree(published)


def provider_query(task, provider, query):
    query = ' '.join(query.split())
    if provider != 'baidu' or query_units(query) <= BAIDU_QUERY_UNITS:
        return query
    words = []
    for part in task['key_words']:
        part = ' '.join(part.split())
        if query_units(' '.join([*words, part])) <= BAIDU_QUERY_UNITS:
            words.append(part)
    title = ' '.join(task['target_name'].split())
    return ' '.join(words) or (title if query_units(title) <= BAIDU_QUERY_UNITS else '')


class ResumeSearchTools(SearchTools):
    """Continue body reads without rebilling completed provider queries."""

    def __init__(self, state, *, transport=None, fetcher=None):
        super().__init__(state, transport=transport, fetcher=fetcher)
        self.sources = LocatedSeedStore(state, fetcher)

    def search(self, query):
        from finmy.search.eval import read_jsonl

        config = self.state.config
        trace = read_jsonl(self.state.run_dir / 'trace.jsonl')
        planned = {p: provider_query(self.state.data['task'], p, query) for p in config.providers}
        sent = {r['provider'] for r in trace if r['action'] == 'provider_started'
                and r['query'] == planned.get(r['provider'])}
        pending = [p for p, q in planned.items() if q and p not in sent]
        if not pending:
            return
        self.state.config = replace(config, providers=pending)
        try:
            return super().search(query, provider_queries={p: planned[p] for p in pending})
        finally:
            self.state.config = config


def master_tasks(master, event_ids):
    with master.open(encoding='utf-8-sig', newline='') as stream:
        records = {}
        for row in csv.DictReader(stream):
            if event_ids is not None and row['event_id'] not in event_ids:
                continue
            if row['event_id'] in records:
                raise ValueError(f'Duplicate event ID in master: {row["event_id"]}')
            records[row['event_id']] = row
    if event_ids is None:
        event_ids = records
    for event_id in event_ids:
        if event_id not in records:
            raise ValueError(f'{event_id} is absent from the event master')
        row = records[event_id]
        event = event_record({k: v for k, v in row.items() if k in FIELDS})
        name = display_name(event)
        title = event['event_name_en'] or event['event_name_zh']
        keywords = [part.strip() for part in event['keywords'] if part.strip()]
        keyword_query = ' '.join(keywords) or title
        task = {'event_id': event_id, 'target_type': 'event', 'target_name': name,
                'query_text': event['description'], 'key_words': keywords,
                'seed_urls': [u for u in event['source_hints'] if u.startswith(('http://', 'https://'))],
                'scope_hash': digest({k: event[k] for k in SCOPE_FIELDS})}
        task.update({k: event[k] for k in ('coverage_start', 'coverage_end', 'scope_include',
                                           'scope_exclude', 'aliases') if event[k]})
        if locators := seed_locators(event['source_hints']):
            task['seed_locators'] = locators
        if row.get('is_duplicate', '').strip().casefold() == 'true':
            task['master_is_duplicate'] = True
        yield event_id, {**task, 'search_queries': [keyword_query]}


def short_baidu_exclusions(state):
    """Require a missing master phrase before retaining a shortened-Baidu-only body."""
    task = state.data['task']
    full = ' '.join(task['search_queries'][0].split())
    short = provider_query(task, 'baidu', full)
    if not short or short == full:
        return {}
    def normalize(value):
        return ' '.join(value.casefold().split())

    omitted = [q for q in map(normalize, task['key_words']) if f' {q} ' not in f' {normalize(short)} ']
    seeds = {canonical_url(url) for url in task['seed_urls']}
    excluded = {}
    store = SourceStore(state)
    for sid, entry in state.data['sources'].items():
        discoveries = entry['discoveries']
        if (entry['url'] in seeds or not entry.get('version') or not discoveries
                or any(d.get('provider') != 'baidu' or d.get('query') != short for d in discoveries)):
            continue
        doc = store.document(sid)
        checked = {r['block'] for r in entry.get('read_ranges', []) if r['version'] == entry['version']}
        body = normalize(entry.get('title', '') + ' ' + ' '.join(doc['blocks'][i]['text'] for i in sorted(checked)))
        if not any(word in body for word in omitted):
            excluded[sid] = entry['url']
    return excluded


def balance_input(root, task_id, budget):
    """Repeat the same 75/25 seed-host allocation previously used in event30."""
    started = perf_counter()
    state = SearchState(root, task_id)
    excluded = short_baidu_exclusions(state)
    seed_hosts = {urlsplit(url).hostname for url in state.data['task']['seed_urls']}
    preferred, other = [], []
    for sid, source in state.data['sources'].items():
        ranges = source.get('read_ranges', [])
        if sid not in excluded and any(r['version'] == source.get('version') and r['start'] < r['end'] for r in ranges):
            group = preferred if urlsplit(source['url']).hostname in seed_hosts else other
            group.append(sid)
    groups = [(preferred or other, budget)]
    if preferred and other:
        seed_budget = budget * 3 // 4
        groups = [(preferred, seed_budget), (other, budget - seed_budget)]
    samples = []
    for source_ids, limit in groups:
        _, complete = prepare_complete_sources(state, source_ids, reason='seed_host_budget')
        payload, _ = derive_input(state, complete, max_chars=limit, allocation_policy=LEGACY_POLICY)
        samples.extend(payload['samples'])
    return {**payload, 'samples': samples}, round(perf_counter() - started, 3)


def run_one(folder, task, config, env_file):
    from finmy.search.control import SearchController
    from finmy.search.eval import read_jsonl

    started = perf_counter()
    controller = SearchController(folder / 'runs', env_file=env_file)
    checkpoint = folder / 'checkpoint.json'
    if checkpoint.exists():
        task_id = json.loads(checkpoint.read_text(encoding='utf-8'))['task_id']
    else:
        task_id = controller.create(task, config, mode='simple')
        write_json(checkpoint, {'task_id': task_id})
    print(folder.relative_to(folder.parents[1]), 'started', task_id, flush=True)
    trace_path = controller.root / task_id / 'runs/initial/trace.jsonl'
    initial_state = controller.inspect(task_id)
    prior_seconds = 0
    if initial_state['status'] == 'failed' and initial_state.get('completed_at') and trace_path.exists():
        first = read_jsonl(trace_path)[0]['time']
        prior_seconds = (datetime.fromisoformat(initial_state['completed_at']) - datetime.fromisoformat(first)).total_seconds()
    if initial_state['status'] not in {'finished', 'insufficient'}:
        controller.start(task_id)
        controller.threads[task_id].join()
    state = controller.inspect(task_id)
    search_seconds = round(perf_counter() - started, 2)
    trace = read_jsonl(trace_path)
    sent = Counter((r['provider'], r['query']) for r in trace if r['action'] == 'provider_started')
    allowed = {(provider, actual) for provider in config.providers for query in task['search_queries']
               if (actual := provider_query(task, provider, query))}
    if state['usage']['model'] or set(sent) - allowed or any(count > 1 for count in sent.values()):
        raise ValueError('Unexpected query, duplicate request or model call')
    calls = Counter(provider for provider, _ in sent)
    results = [r for r in trace if r['action'] == 'provider_result']
    returned = {(r['provider'], r['query']) for r in results}
    if state['status'] != 'finished' or set(sent) != allowed or returned - allowed or len(results) != len(returned):
        raise RuntimeError(f'Incomplete retrieval {folder.name}: {state["status"]}')
    results += [dict(provider=provider, query=query, status='uncertain')
                for provider, query in sorted(allowed - returned)]

    def metrics(payload):
        by_source = Counter()
        for sample in payload['samples']:
            by_source[state['sources'][sample['raw_data_id']]['url']] += len(sample['content'])
        characters = sum(by_source.values())
        if characters > config.max_builder_material_chars:
            raise ValueError('Builder handoff exceeded character limit')
        return {'characters': characters, 'samples': len(payload['samples']), 'by_source': dict(by_source)}

    balanced, balance_seconds = balance_input(controller.root, task_id, config.max_builder_material_chars)
    write_json(folder / 'balanced-input.json', balanced)
    report = {'task_id': task_id, 'status': state['status'], 'seconds': search_seconds,
              'prior_attempt_seconds': round(prior_seconds, 2),
              'balance_seconds': balance_seconds, 'model_calls': state['usage']['model'],
              'search_calls': dict(calls), 'provider_results': results,
              'candidates': len(state['sources']), 'read_attempts': len(state['read_sources']),
              'filtered_short_baidu': short_baidu_exclusions(SearchState(controller.root, task_id)),
              'automatic': metrics(state['builder_input']), 'balanced': metrics(balanced)}
    write_json(folder / 'report.json', report)
    print(folder.relative_to(folder.parents[1]), 'finished', search_seconds, flush=True)
    return report
