"""Run the master-keyword baseline and select a source-aware supplement automatically."""

import argparse
from collections import Counter
from contextlib import contextmanager
from dataclasses import asdict
from importlib.metadata import PackageNotFoundError, version
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from uuid import uuid4

from date_search import HERE, base, date_window, merge_saved_supplements, read, search_config, suitable_providers
from finmy.search.sources import canonical_url
from finmy.search.state import SearchState, digest, write_json
from located_seed import archive_entries
from recover_seeds import failed_seed_queries


def execute(filename, *args):
    subprocess.run([sys.executable, '-B', str(HERE / filename), *map(str, args), '--execute'], check=True)


def run(event_id, event, task, config):
    baseline = event / 'baseline'
    if not (baseline / 'report.json').exists():
        baseline = event / 'primary' / event_id / 'baseline'
        if not (baseline / 'report.json').exists():
            execute('date_search.py', '--event-id', event_id, '--mode', 'baseline', '--output-dir', event / 'primary')
    state = SearchState(baseline / 'runs', read(baseline / 'report.json')['task_id'])
    if state.data['task'] != task or state.config != suitable_providers(task, config):
        raise ValueError('Saved baseline differs from the current master row or search profile')
    supplement_issues = []
    recovered = None
    recovered_delivered = False
    broken = {url for url, _ in failed_seed_queries(state)}
    if broken:
        recovery = event / 'seed-recovery'
        quote = recovery / 'reallocated-input.json'
        if not quote.exists() and not (recovery / 'insufficient.json').exists():
            try:
                execute('recover_seeds.py', '--baseline', baseline, '--output-dir', recovery)
            except subprocess.CalledProcessError:
                supplement_issues.append('seed_recovery_failed')
        if quote.exists():
            merged = SearchState(recovery / 'union-attachments', 'all')
            delivered = {s['raw_data_id'] for s in read(quote)['samples']}
            restored = {s['url'] for sid, s in merged.data['sources'].items() if sid in delivered}
            if broken <= restored:
                return 'seed-recovery', quote, supplement_issues
            recovered_delivered = bool(broken & restored)
            if any(s['url'] in broken and s['status'] in {'success', 'partial'} and
                   any(r['version'] == s.get('version') and r['end'] > r['start'] for r in s.get('read_ranges', []))
                   for s in merged.data['sources'].values()):
                recovered = quote

    if len(state.data['task'].get('coverage_start', '')) == 10:
        output = event / 'date-supplement'
        quote = output / event_id / 'date-window' / 'reallocated-input.json'
        if not quote.exists():
            try:
                execute('date_search.py', '--event-id', event_id, '--mode', 'date-window',
                        '--primary-dir', baseline.parent.parent, '--output-dir', output, '--follow-attachments')
            except subprocess.CalledProcessError:
                supplement_issues.append('date_window_failed')
        if quote.exists():
            if recovered:
                merged_output = event / 'combined-supplements'
                merged_quote = merged_output / 'reallocated-input.json'
                if not merged_quote.exists():
                    merged_quote = merge_saved_supplements([recovered.parent, quote.parent],
                                                          merged_output, task, state.config)
                return 'combined-supplements', merged_quote, supplement_issues
            return 'date-window', quote, supplement_issues
    if recovered_delivered:
        return 'seed-recovery', recovered, supplement_issues
    return 'baseline', baseline / 'balanced-input.json', supplement_issues


@contextmanager
def event_lock(path):
    import fcntl

    with path.open('a', encoding='utf-8') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def workflow_digest():
    paths = [*HERE.glob('*.py'), *(base.PROJECT / 'finmy/search').glob('*.py')]
    source_hashes = {p.relative_to(base.PROJECT).as_posix(): digest(p.read_bytes()) for p in paths}
    return digest({'scripts': source_hashes, 'parsers': parser_versions('pypdf', 'PyPDF2')})


def parser_versions(*names):
    parsers = {}
    for name in names:
        try:
            parsers[name] = version(name)
        except PackageNotFoundError:
            parsers[name] = None
    return parsers


def workbook_inputs():
    archive = {}
    if location := os.environ.get('FINMY_WORKBOOK_ARCHIVE'):
        root = Path(location).resolve()
        receipt = digest((root / 'drive-energy.jsonl').read_bytes())
        files = archive_entries(root, receipt)
        archive = {url: digest((root / name).read_bytes()) for url, (length, name) in files.items()
                   if (root / name).is_file() and (root / name).stat().st_size == length}
    return parser_versions('xlrd'), archive


def fingerprint(task, config, workflow, workbooks=None):
    body = {'task': task, 'config': asdict(config), 'workflow': workflow}
    located = [url for url, loc in task.get('seed_locators', {}).items() if loc['kind'] == 'xls']
    if located:
        parsers, archive = workbooks if workbooks is not None else workbook_inputs()
        body['workbooks'] = {'parsers': parsers, 'sources': {url: archive.get(url) for url in located}}
    return digest(body)


def publish_builder_input(revision, payload, task, scope):
    query = payload['user_query']
    if query['query_text'] != task['query_text'] or query.get('key_words', []) != task['key_words']:
        raise ValueError('Handoff query does not match the master event')
    period_fields = (('Coverage start', 'coverage_start'), ('Coverage end', 'coverage_end'),
                     ('Include', 'scope_include'), ('Exclude', 'scope_exclude'))
    boundary = [f'{label}: {scope[key]}' for label, key in period_fields if scope[key]]
    text = '\n\n'.join([query['query_text'], *boundary])
    extras = {**query.get('extras', {}), 'event_id': task['event_id'], 'event_scope': scope}
    path = revision / 'builder-input.json'
    write_json(path, {**payload, 'user_query': {**query, 'query_text': text, 'extras': extras}})
    return path


def handoff_record(output, revision, handoff, task, config, supplement_issues):
    payload = read(handoff)
    samples = payload['samples']
    if not samples or any(not isinstance(s.get('content'), str) or not s['content'].strip() for s in samples):
        raise RuntimeError('Builder handoff contains empty evidence')
    characters = sum(len(s['content']) for s in samples)
    if characters > config.max_builder_material_chars or len({s['sample_id'] for s in samples}) != len(samples):
        raise RuntimeError('Builder handoff fails the character cap or has duplicate sample IDs')
    if handoff.name == 'balanced-input.json':
        state = SearchState(handoff.parent / 'runs', read(handoff.parent / 'report.json')['task_id'])
    else:
        state = SearchState(handoff.parent / 'union-attachments', 'all')
    sources = state.data['sources']
    delivered = {sid: sources[sid] for sid in sorted({s['raw_data_id'] for s in samples})}
    hints = {url: canonical_url(url) for url in task['seed_urls']}
    known_sources = {s['url']: s for s in sources.values()}
    delivered_urls = {s['url'] for s in delivered.values()}
    seed_status = {url: {'canonical_url': canon, 'status': known_sources.get(canon, {}).get('status', 'unavailable'),
                         'in_handoff': canon in delivered_urls} for url, canon in hints.items()}
    for url, entry in seed_status.items():
        canonical = hints[url]
        locator = task.get('seed_locators', {}).get(canonical)
        if locator:
            details = known_sources.get(canonical, {}).get('document_metadata', {})
            entry.update(locator=locator, locator_status=details.get('seed_locator_status', 'unavailable'),
                         source_origin=details.get('source_origin'))
    unresolved_seeds = [url for url, status in seed_status.items()
                        if status['status'] not in {'success', 'partial'}
                        or ('locator' in status and (status['locator_status'] != 'matched' or not status['in_handoff']))]
    issues = [item for path in sorted(revision.rglob('report.json')) for item in read(path).get('provider_results', [])
              if item['status'] not in {'success', 'no_results'}]
    scope = {k: task.get(k, '') for k in ('coverage_start', 'coverage_end', 'scope_include', 'scope_exclude')}
    builder_input = publish_builder_input(revision, payload, task, scope)
    return {'status': 'review_required' if issues or unresolved_seeds or supplement_issues else 'assembled',
            'coverage': 'unassessed', 'builder_input': builder_input.relative_to(output).as_posix(),
            'source_handoff': handoff.relative_to(output).as_posix(),
            'input_sha256': digest(builder_input.read_bytes()), 'material_characters': characters, 'scope': scope,
            'seed_status': seed_status, 'unresolved_seeds': unresolved_seeds, 'provider_issues': issues,
            'supplement_issues': supplement_issues,
            'sources': {sid: {k: entry.get(k) for k in ('url', 'title', 'status', 'version')}
                        for sid, entry in delivered.items()}}


def run_batch(tasks, output, config):
    workflow = workflow_digest()
    workbooks = workbook_inputs()
    plan = {eid: fingerprint(task, config, workflow, workbooks) for eid, task in tasks.items()}
    plan_id = digest(plan)[:16]
    batch_dir = output / 'batches' / plan_id / uuid4().hex
    write_json(batch_dir / 'plan.json', {'event_revisions': plan, 'events': len(plan)})
    outcomes = {}
    for eid, task in tasks.items():
        event = output / eid
        event.mkdir(parents=True, exist_ok=True)
        revision_id = plan[eid]
        revision = event / 'revisions' / revision_id[:20]
        meta = {'event_id': eid, 'scope_hash': task['scope_hash'], 'revision': revision_id,
                'master_is_duplicate': task.get('master_is_duplicate', False)}
        manifest = event / 'final-handoff.json'
        try:
            with event_lock(event / '.search.lock'):
                write_json(manifest, {**meta, 'status': 'in_progress'})
                try:
                    strategy, handoff, issues = run(eid, revision, task, config)
                    result = {**meta, 'strategy': strategy,
                              **handoff_record(output, revision, handoff, task, config, issues)}
                except (OSError, ValueError, RuntimeError, KeyError, subprocess.SubprocessError) as exc:
                    error = type(exc).__name__
                    print(f'{eid} {error}: {exc}', file=sys.stderr, flush=True)
                    result = {**meta, 'status': 'failed', 'error_type': error}
                write_json(manifest, result)
                outcomes[eid] = result['status']
        except BlockingIOError:
            outcomes[eid] = 'busy'
        print(eid, outcomes[eid], flush=True)
    write_json(batch_dir / 'summary.json', {'counts': dict(Counter(outcomes.values())), 'events': outcomes})
    print(f'Batch summary: {batch_dir / "summary.json"}', flush=True)
    return int(any(value in {'failed', 'busy'} for value in outcomes.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument('--event-id', action='append')
    selection.add_argument('--all-events', action='store_true', help='Process each row in master order')
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--workbook-archive', type=Path, help='Existing curation originals with drive-energy.jsonl')
    parser.add_argument('--execute', action='store_true', help='Send searches to the configured providers')
    args = parser.parse_args()
    if any(not re.fullmatch(r'event[1-9][0-9]*', value) for value in (args.event_id or [])):
        parser.error('Use master event IDs such as event2')
    if args.workbook_archive:
        if not (args.workbook_archive / 'drive-energy.jsonl').is_file():
            parser.error('The workbook archive is missing drive-energy.jsonl')
        os.environ['FINMY_WORKBOOK_ARCHIVE'] = str(args.workbook_archive.resolve())
    config = search_config()
    master = base.PROJECT.parent / 'EPG-dataset/event-epg/events.csv'
    tasks = dict(base.master_tasks(master, None if args.all_events else dict.fromkeys(args.event_id)))
    if not args.execute:
        preview = []
        workflow = workflow_digest()
        workbooks = workbook_inputs()
        for task in tasks.values():
            options = date_window(task, config)
            preview.append({'event_id': task['event_id'], 'scope_hash': task['scope_hash'],
                            'revision': fingerprint(task, config, workflow, workbooks),
                            'queries': task['search_queries'], 'seed_urls': task['seed_urls'],
                            'provider_queries': {p: base.provider_query(task, p, task['search_queries'][0])
                                                 for p in suitable_providers(task, config).providers},
                            'seed_locators': task.get('seed_locators', {}),
                            'master_is_duplicate': task.get('master_is_duplicate', False),
                            'date_window': [options.publication_start, options.publication_end] if options else None})
        settings = asdict(config)
        for key in ('generation_config', 'max_model_calls', 'max_model_context_chars', 'allow_network'):
            settings.pop(key)
        print(json.dumps({'mode': 'simple', 'model_calls': 0, 'config': settings, 'events': preview},
                         ensure_ascii=False, indent=2))
        return
    from dotenv import load_dotenv
    from finmy.search.tools import ENDPOINTS

    load_dotenv(base.PROJECT / '.env', override=False)
    missing = [ENDPOINTS[p][1] for p in config.providers if not os.getenv(ENDPOINTS[p][1])]
    if missing:
        parser.error('Missing configured search credentials: ' + ', '.join(missing))
    return run_batch(tasks, args.output_dir.resolve(), config)


if __name__ == '__main__':
    raise SystemExit(main())
