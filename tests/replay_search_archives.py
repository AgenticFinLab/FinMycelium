"""Compare prepare_context on archived memory commits in two trusted local checkouts.

Run python tests/replay_search_archives.py ../baseline . cases/*.zip [--limit 3].
This projects saved states offline. It does not execute historical actions or call a model.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from zipfile import ZipFile


def unpack(archive, root):
    """Copy only regular file contents at known relative names into an empty temporary tree."""
    marker = 'runs/initial/run.json'
    with ZipFile(archive) as source:
        (prefix,) = [
            name[: -len(marker)] for name in source.namelist() if name == marker or name.endswith('/' + marker)
        ]
        for member in source.infolist():
            name = member.filename
            if not name.startswith(prefix):
                continue
            relative = name[len(prefix) :]
            if not re.fullmatch(
                r'sources/[a-f0-9]{24}/[a-f0-9]{64}/(raw|parsed\.json)'
                r'|runs/initial/(run\.json|raw_events\.jsonl|raw_blobs/[a-f0-9]{64}\.json\.gz)',
                relative,
            ):
                continue
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open(member) as src, target.open('xb') as dst:
                shutil.copyfileobj(src, dst)


def apply_delta(memory, changes):
    for path, op, *values in changes:
        dest = memory
        for key in path[:-1]:
            dest = dest[key]
        key = path[-1]
        if op == 'set':
            dest[key] = values[0]
        elif op == 'extend':
            dest[key].extend(values[0])
        elif op == 'delete':
            del dest[key]
        else:
            raise ValueError('Invalid delta')


def project(root, limit):
    from finmy.search import agent, raw_log
    from finmy.search.state import SearchConfig, digest
    from finmy.search.tools import SearchTools

    run = root / 'runs/initial'
    saved = json.loads((run / 'run.json').read_bytes())
    config = SearchConfig(**deepcopy(saved['config']))
    config.allow_network = False
    config.research_direction.setdefault('embedding', {})['enabled'] = False
    memory, feedback, history = {}, {}, []
    searches = commits = 0
    for event in raw_log.events(run):
        if event['kind'] == 'provider_response':
            searches += 1
        if event['kind'] in ('tool_result', 'action_deferred'):
            feedback = raw_log.load_blob(run, event['blob'])['feedback']
        if event['kind'] != 'memory_commit':
            continue
        apply_delta(memory, raw_log.load_blob(run, event['blob']))
        if digest(memory) != event['memory_sha256']:
            raise ValueError('Invalid memory digest')
        data = deepcopy(memory)
        data.update(
            mode='agent',
            task=saved['task'],
            retrieval_plan=saved['retrieval_plan'],
            config=saved['config'],
            usage={'model': event['model_call'], 'search': searches},
            feedback=deepcopy(feedback),
            cache={},
        )
        state = SimpleNamespace(
            root=root, run_dir=root, config=config, data=data, trace=history.append, save=lambda: None
        )
        tools = SearchTools(state)
        tools.sources.can_complete_partial = False
        context = agent.prepare_context(state, tools)
        yield {
            'decision': event['decision_call'],
            'phase': context['phase'],
            'model_context': digest(agent.model_context(context).encode()),
            'system_prompt': digest(agent.SYSTEM_PROMPT.encode()),
            'model_messages': digest(agent.model_messages(context)),
            'state': digest(state.data),
            'trace': digest(history),
        }
        commits += 1
        if commits == limit:
            break
    if not commits:
        raise ValueError('No memory commits')


def offline(event, args):
    if event.startswith('socket.'):
        raise RuntimeError('Network disabled during replay')


def worker(checkout, archive, limit):
    sys.addaudithook(offline)
    if not (Path(checkout) / 'finmy/search/agent.py').is_file():
        raise ValueError('Invalid checkout')
    sys.path.insert(0, str(Path(checkout).resolve()))
    with TemporaryDirectory() as folder:
        root = Path(folder)
        unpack(archive, root)
        print(json.dumps(list(project(root, int(limit)))))


def collect(checkout, archive, limit, label):
    # Separate interpreters prevent imports and module caches crossing between checkouts.
    result = subprocess.run(
        [sys.executable, '-B', __file__, '--worker', checkout, archive, str(limit)],
        env=dict(os.environ, PYTHONHASHSEED='0'),
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise SystemExit(f'{label} failed to replay. Check the checkout, dependencies and archive integrity.')
    return json.loads(result.stdout)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('baseline')
    parser.add_argument('candidate')
    parser.add_argument('archives', nargs='+')
    parser.add_argument('--limit', type=int, help='Maximum memory commits per archive')
    args = parser.parse_args()
    if args.limit is not None and args.limit <= 0:
        parser.error('--limit must be positive')
    for number, archive in enumerate(args.archives, 1):
        label = f'Archive {number}'
        old = collect(args.baseline, archive, args.limit or 0, label + ' baseline')
        new = collect(args.candidate, archive, args.limit or 0, label + ' candidate')
        for index, (left, right) in enumerate(zip(old, new), 1):
            if left != right:
                fields = ', '.join(k for k in left if left[k] != right[k])
                raise SystemExit(f'{label}, commit {index} differs in {fields}')
        if len(old) != len(new):
            raise SystemExit(f'{label} commit count differs')
        print(f'{label}: {len(old)} commits matched', flush=True)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--worker']:
        worker(*sys.argv[2:])
    else:
        main()
