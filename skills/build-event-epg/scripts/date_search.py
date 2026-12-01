"""Run the baseline and an optional date-window search from the event master."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import date, timedelta
import json
import os
from pathlib import Path
from shutil import copytree
from time import perf_counter
from unittest.mock import patch
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
import search_runtime as base

from finmy.search.budget import LEGACY_POLICY, tokens
from finmy.search.handoff import derive_input, prepare_complete_sources
from finmy.search.sources import fetch_public
from finmy.search.state import SearchConfig, SearchState, write_json
from finmy.search.tools import ENDPOINTS, SearchTools


def search_config():
    return SearchConfig(providers=['baidu', 'bocha', 'exa'],
                        max_results={'baidu': 3, 'bocha': 3, 'exa': 5},
                        max_read_sources=40, max_read_chars=16000, timeout=120,
                        max_download_bytes=20000000, retrieval={'mode': 'bm25'},
                        lm_name=None, allow_network=True, baidu_rewrite=False,
                        max_builder_material_chars=70000)


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def date_window(task, config):
    raw = task.get('coverage_start', '')
    if len(raw) != 10:
        return None
    anchor = date.fromisoformat(raw)
    return replace(config,
        publication_start=(anchor - timedelta(days=1)).isoformat(),
        publication_end=(anchor + timedelta(days=7)).isoformat())


def suitable_providers(task, config):
    if all(base.provider_query(task, 'baidu', query) for query in task['search_queries']):
        return config
    providers = [p for p in config.providers if p != 'baidu']
    if not providers:
        raise ValueError('The exact master query exceeds the sole search provider limit')
    return replace(config, providers=providers)


def read_attachments(state, fetches):
    """Read up to two same-site PDFs linked by date-matching candidate pages."""
    anchor = state.data['task'].get('coverage_start')
    candidates = {}
    for source in state.data['sources'].values():
        if not any((d.get('published_at') or '')[:10] == anchor for d in source['discoveries']):
            continue
        host = urlsplit(source['url']).hostname
        title = set(tokens(source['title']))
        metadata = source.get('document_metadata', {})
        links = list(metadata.get('links', []))
        for attempt in source.get('acquisition_attempts', {}).values():
            links.extend(attempt.get('navigation', {}).get('observed_links', []))
        for link in links:
            url = link['url']
            target = urlsplit(url)
            matching = title & set(tokens(link.get('text', '')))
            if (target.scheme == 'https' and target.hostname == host and target.path.lower().endswith('.pdf')
                    and len(matching) >= max(2, (len(title) + 1) // 2)):
                candidates.setdefault(url, (source['url'], link['text'], len(matching)))

    def cached_fetch(url):
        if url not in fetches:
            fetches[url] = fetch_public(url, state.config, timeout=min(20, state.config.timeout))
        return fetches[url]

    tools = SearchTools(state, fetcher=cached_fetch)
    visited = []
    ordered = sorted(candidates.items(), key=lambda item: (-item[1][2], item[0]))
    existing = {source['url'] for source in state.data['sources'].values()}
    for url, (parent, title, _) in [item for item in ordered if item[0] not in existing][:2]:
        sid = tools.sources.register(url, title=title, discovery={'parent_url': parent, 'kind': 'linked_pdf'})
        result = tools.read_source(sid)
        while result.get('next_location') and result.get('spans'):
            result = tools.read_source(sid, result['next_location'])
        visited.append({'url': url, 'parent_url': parent, 'status': result['status']})
    return visited


def copy_inspected_union(states, merged):
    catalog = {}
    for state in states:
        for sid, source in state.data['sources'].items():
            version = source.get('version')
            if version and any(r['version'] == version and r['end'] > r['start']
                               for r in source.get('read_ranges', [])):
                location = state.root / 'sources' / sid
                if sid not in catalog:
                    catalog[sid] = source, location
                    continue
                previous, previous_location = catalog[sid]
                discoveries = [*previous['discoveries'], *(d for d in source['discoveries'] if d not in previous['discoveries'])]
                preferred, preferred_location = (source, location) if (
                    source['status'] == 'success' and previous['status'] != 'success') else (previous, previous_location)
                catalog[sid] = {**preferred, 'discoveries': discoveries}, preferred_location
    merged.data['sources'] = {sid: source for sid, (source, _) in catalog.items()}
    for sid, (_, location) in catalog.items():
        copytree(location, merged.root / 'sources' / sid, dirs_exist_ok=True)
    merged.data['status'] = 'finished'
    merged.save()
    return len(catalog)


def merge_handoff(primary, supplement, output, task, config, attachment_fetches=None):
    """Allocate the same 75/25 budget across the union of inspected originals."""
    started = perf_counter()
    states = [SearchState(folder / 'runs', read(folder / 'report.json')['task_id'])
              for folder in (primary, supplement)]
    with_attachments = attachment_fetches is not None
    merged = SearchState(output / ('union-attachments' if with_attachments else 'union'),
                         'all', task=task, config=config)
    inspected = copy_inspected_union(states, merged)
    visited = read_attachments(merged, attachment_fetches) if with_attachments else []
    payload, _ = base.balance_input(merged.root.parent, merged.root.name, config.max_builder_material_chars)
    prefix = 'attachment' if with_attachments else 'merged'
    write_json(output / f'{prefix}-input.json', payload)
    chars = sum(len(s['content']) for s in payload['samples'])
    if chars > config.max_builder_material_chars:
        raise RuntimeError('Merged handoff exceeded the saved character cap')
    sources = merged.data['sources']
    write_json(output / f'{prefix}-report.json', {
        'characters': chars, 'sources': sorted({sources[s['raw_data_id']]['url'] for s in payload['samples']}),
        'inspected_union': inspected, 'seconds': round(perf_counter() - started, 3), 'attachments': visited,
    })


def merge_saved_supplements(folders, output, task, config):
    """Combine saved evidence from both routes without repeating requests or downloads."""
    states = [SearchState(folder / 'union-attachments', 'all', task=task, config=config)
              for folder in folders]
    merged = SearchState(output / 'union-attachments', 'all', task=task, config=config)
    copy_inspected_union(states, merged)
    reallocate_handoff(output)
    return output / 'reallocated-input.json'


def reallocate_handoff(folder):
    """Keep compact linked originals and release unused seed quota to other sources."""
    started = perf_counter()
    state = SearchState(folder / 'union-attachments', 'all')
    excluded = base.short_baidu_exclusions(state)
    budget = state.config.max_builder_material_chars
    seeds = {urlsplit(u).hostname for u in state.data['task']['seed_urls']}
    linked, preferred, other = [], [], []
    for sid, source in state.data['sources'].items():
        if sid in excluded or not any(r['version'] == source.get('version') and r['end'] > r['start']
                   for r in source.get('read_ranges', [])):
            continue
        if any(d.get('kind') == 'linked_pdf' for d in source['discoveries']):
            linked.append(sid)
        elif urlsplit(source['url']).hostname in seeds:
            preferred.append(sid)
        else:
            other.append(sid)

    samples = []

    def admit(ids, limit):
        if not ids or limit <= 0:
            return 0
        _, record = prepare_complete_sources(state, ids, reason='reallocate_unused_source_quota')
        payload, _ = derive_input(state, record, max_chars=limit, allocation_policy=LEGACY_POLICY)
        samples.extend(payload['samples'])
        return sum(len(s['content']) for s in payload['samples'])

    attachment_chars = admit(linked, budget // 10)
    remaining = budget - attachment_chars
    seed_chars = admit(preferred, remaining * 3 // 4 if other else remaining)
    other_chars = admit(other, remaining - seed_chars)
    task = state.data['task']
    chars = attachment_chars + seed_chars + other_chars
    if chars > budget:
        raise RuntimeError('Reallocated handoff exceeded the saved character cap')
    write_json(folder / 'reallocated-input.json', {
        'user_query': {'query_text': task['query_text'], 'key_words': task['key_words']}, 'samples': samples})
    write_json(folder / 'reallocated-report.json', {
        'characters': chars, 'attachment_chars': attachment_chars, 'seed_chars': seed_chars,
        'other_chars': other_chars, 'sources': len({s['raw_data_id'] for s in samples}),
        'filtered_short_baidu': excluded,
        'seconds': round(perf_counter() - started, 3),
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--event-id', action='append', required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--primary-dir', type=Path, help='Reuse compatible baseline jobs from this directory')
    parser.add_argument('--mode', choices=('baseline', 'date-window'), default='date-window')
    parser.add_argument('--follow-attachments', action='store_true')
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    master = base.PROJECT.parent / 'EPG-dataset/event-epg/events.csv'
    tasks = {f'{eid}/baseline': task for eid, task in base.master_tasks(master, dict.fromkeys(args.event_id))}
    config = search_config()
    jobs = {}
    for path, task in tasks.items():
        jobs[path] = (task, suitable_providers(task, config))
        options = date_window(task, config)
        if args.mode == 'date-window' and options:
            jobs[f'{task["event_id"]}/date-window'] = (task, suitable_providers(task, options))
    plan = {k: {'task': t, 'config': asdict(c)} for k, (t, c) in jobs.items()}
    if not args.execute:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        return
    from dotenv import load_dotenv
    env_file = base.PROJECT / '.env'
    load_dotenv(env_file, override=False)
    if any(not os.getenv(ENDPOINTS[p][1]) for _, c in jobs.values() for p in c.providers):
        raise ValueError('At least one selected search service credential is missing')
    with base.staged_output(args.output_dir) as output:
        plan_file = output / 'plan.json'
        if plan_file.exists() and read(plan_file) != plan:
            raise ValueError('Use a different output directory for a new event or configuration')
        write_json(plan_file, plan)
        folders = {key: output / key for key in jobs}
        if args.primary_dir:
            for key in tasks:
                folder = args.primary_dir.resolve() / key
                checkpoint_path = folder / 'report.json'
                if checkpoint_path.exists():
                    state = SearchState(folder / 'runs', read(checkpoint_path)['task_id'])
                    if (state.data['task'], state.config) != jobs[key] or state.data['status'] != 'finished':
                        raise ValueError('Saved primary run is incompatible with the frozen plan')
                    folders[key] = folder
        with patch('finmy.search.tools.SearchTools', base.ResumeSearchTools), ThreadPoolExecutor(max_workers=4) as pool:
            pending = [pool.submit(base.run_one, folders[key], task, options, env_file)
                       for key, (task, options) in jobs.items() if not (folders[key] / 'report.json').exists()]
            for job in pending:
                job.result()
        attachment_fetches = {} if args.follow_attachments else None
        for key, folder in folders.items():
            if key in tasks:
                continue
            primary_key = key.rsplit('/', 1)[0] + '/baseline'
            task, options = jobs[primary_key]
            report = 'attachment-report.json' if args.follow_attachments else 'merged-report.json'
            if not (folder / report).exists():
                merge_handoff(folders[primary_key], folder, folder, task, options, attachment_fetches)
            if args.follow_attachments and not (folder / 'reallocated-report.json').exists():
                reallocate_handoff(folder)


if __name__ == '__main__':
    main()
