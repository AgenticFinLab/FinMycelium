"""Find public copies of failed structured seed documents without generating query words."""

import argparse
from dataclasses import asdict, replace
from pathlib import Path, PurePosixPath
import re
from unittest.mock import patch
from urllib.parse import urlsplit

from date_search import base, merge_handoff, read, reallocate_handoff
from finmy.search.sources import canonical_url
from finmy.search.state import SearchState, write_json


def failed_seed_queries(state):
    sources = {s['url']: s for s in state.data['sources'].values()}
    keywords = state.data['task']['key_words']
    for hint in state.data['task']['seed_urls']:
        url = canonical_url(hint)
        source = sources.get(url, {})
        name = PurePosixPath(urlsplit(url).path)
        if source.get('status') != 'fetch_failed' or name.suffix.lower() != '.pdf':
            continue
        if len(name.stem) >= 8 and re.search(r'\d', name.stem):
            yield url, ' '.join(filter(None, [keywords[0] if keywords else '', name.stem]))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--baseline', type=Path, required=True)
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--execute', action='store_true')
    args = parser.parse_args()
    baseline = args.baseline.resolve()
    baseline_state = SearchState(baseline / 'runs', read(baseline / 'report.json')['task_id'])
    task = baseline_state.data['task']
    master = base.PROJECT.parent / 'EPG-dataset/event-epg/events.csv'
    live_task = next(base.master_tasks(master, [task['event_id']]))[1]
    if live_task != task or baseline_state.data['status'] != 'finished':
        raise ValueError('The baseline must match the current master row and be completed')
    links = dict(failed_seed_queries(baseline_state))
    queries = list(dict.fromkeys(links.values()))[:2]
    if not queries:
        print('No failed PDF seed with a distinct document identifier')
        return
    retry_task = {**task, 'seed_urls': [], 'search_queries': queries}
    config = replace(baseline_state.config, providers=['exa'], max_search_requests=len(queries),
                     publication_start=None, publication_end=None)
    plan = {'task': retry_task, 'config': asdict(config), 'failed_seed_query_map': links}
    if not args.execute:
        for query in queries:
            print(query)
        return
    from dotenv import load_dotenv
    env = base.PROJECT / '.env'
    load_dotenv(env, override=False)
    with base.staged_output(args.output_dir) as stage:
        saved_plan = stage / 'plan.json'
        if saved_plan.exists() and read(saved_plan) != plan:
            raise ValueError('Use a different output directory for a new seed recovery plan')
        write_json(saved_plan, plan)
        if not (stage / 'report.json').exists():
            try:
                with patch('finmy.search.tools.SearchTools', base.ResumeSearchTools):
                    base.run_one(stage, retry_task, config, env)
            except RuntimeError:
                checkpoint = read(stage / 'checkpoint.json')
                recovery_state = SearchState(stage / 'runs', checkpoint['task_id'])
                if recovery_state.data['status'] != 'insufficient':
                    raise
                write_json(stage / 'insufficient.json', {'reason': 'No usable recovery body'})
                return
        if not (stage / 'reallocated-report.json').exists():
            merge_handoff(baseline, stage, stage, task, baseline_state.config, attachment_fetches={})
            reallocate_handoff(stage)


if __name__ == '__main__':
    main()
