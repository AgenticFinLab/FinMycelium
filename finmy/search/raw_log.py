"""Append-only Search observations and committed memory. One writer per task."""
import argparse
from copy import deepcopy
import gzip
import json
import os
from pathlib import Path
import re
from types import SimpleNamespace
import zlib

from .state import digest, now


class RawLogError(RuntimeError):
    """Storage failures must not become failed tools or invalid model actions."""


def _encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':')).encode()


def blob_path(run_dir, key):
    if not isinstance(key, str) or not re.fullmatch('[0-9a-f]{64}', key):
        raise RawLogError('Invalid raw blob ID')
    return Path(run_dir) / 'raw_blobs' / (key + '.json.gz')


def load_blob(run_dir, key):
    path = blob_path(run_dir, key)
    try:
        raw = gzip.decompress(path.read_bytes())
        if digest(raw) != key:
            raise RawLogError(f'Raw blob digest mismatch: {key}')
        return json.loads(raw)
    except (OSError, EOFError, zlib.error, ValueError) as exc:
        raise RawLogError(f'Missing or damaged raw blob: {key}') from exc


def _store(run_dir, payload):
    try:
        raw = _encode(payload)
        key = digest(raw)
        path = blob_path(run_dir, key)
        path.parent.mkdir(mode=0o700, exist_ok=True)
        if not path.exists():
            temp = path.with_suffix('.tmp')
            with temp.open('wb') as stream:
                stream.write(gzip.compress(raw, compresslevel=3, mtime=0))
                stream.flush()
                os.fsync(stream.fileno())
            temp.replace(path)
        return key
    except (OSError, TypeError, ValueError) as exc:
        raise RawLogError('Could not persist raw payload') from exc


def events(run_dir):
    """Verify ordering before consuming a record. Never repair by silently skipping lines."""
    previous = None
    with (Path(run_dir) / 'raw_events.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            try:
                row = json.loads(line)
                identity = row.pop('id')
            except (KeyError, ValueError, TypeError, AttributeError) as exc:
                raise RawLogError('Malformed raw event') from exc
            if (not line.endswith('\n') or row['schema'] != 1 or row['previous'] != previous
                    or digest(row) != identity):
                raise RawLogError('Broken raw event chain')
            previous = row['id'] = identity
            yield row


def _append(state, row):
    if row['previous'] != state._raw_head:
        raise RawLogError('Raw log and saved commit disagree')
    try:
        with (state.run_dir / 'raw_events.jsonl').open('ab') as stream:
            stream.write(_encode(row) + b'\n')
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        raise RawLogError('Could not append raw event') from exc
    state._raw_head = row['id']


def resume(state):
    """Finish an interrupted commit after run.json was replaced but before append."""
    if not hasattr(state, '_raw_head'):
        head = last = None
        if (state.run_dir / 'raw_events.jsonl').exists():
            for row in events(state.run_dir):
                head = row['id']
                if row['kind'] == 'memory_commit':
                    last = row
        state._raw_head = head
        state._raw_commit = last
    saved = state.data.get('raw_commit')
    if state._raw_commit and not saved:
        raise RawLogError('Missing saved raw commit reference')
    if saved and saved != state._raw_commit:
        if (saved['kind'] != 'memory_commit' or
                digest({k: v for k, v in saved.items() if k != 'id'}) != saved['id']):
            raise RawLogError('Invalid saved commit reference')
        load_blob(state.run_dir, saved['blob'])
        _append(state, saved)
        state._raw_commit = saved
        state._raw_memory = None


def _event(state, kind, payload, **fields):
    resume(state)
    row = dict(schema=1, previous=state._raw_head, time=now(), kind=kind,
               decision_call=getattr(state, '_trace_decision', None),
               model_call=state.data['usage']['model'], blob=_store(state.run_dir, payload), **fields)
    row['id'] = digest(row)
    return row


def record(state, kind, payload, **fields):
    row = _event(state, kind, payload, **fields)
    _append(state, row)
    return row


# The seven recall views in memory._records plus their evidence and review ledgers.
# Exclude credentials, vectors, caches, temporary pending actions and transport state.
FIELDS = ('sources', 'read_sources', 'fact_checks', 'priority_passages', 'passage_reviews',
          'actions', 'substantive_progress', 'research_directions', 'research_path_rejections',
          'active_research_direction', 'research_progress', 'research_resets', 'source_recovery',
          'finish_gap_review', 'finish_delivery_review', 'scope_contract', 'person_evidence',
          'source_lead_review', 'proposed_gap_notes')


def projection(data):
    result = {k: data[k] for k in FIELDS if k in data}
    enabled = data.get('config', {}).get('research_direction', {}).get('embedding', {}).get('enabled', False)
    result['config'] = dict(research_direction=dict(embedding=dict(enabled=bool(enabled))))
    return result


def _delta(old, new, path=()):
    # A rename or merge may remove an old key. Preserve list order and duplicates.
    for key in old.keys() - new.keys():
        yield [path + (key,), 'delete']
    for key, value in new.items():
        loc = path + (key,)
        if key not in old:
            yield [loc, 'set', value]
        elif old[key] != value:
            before = old[key]
            if isinstance(value, dict) and isinstance(before, dict):
                yield from _delta(before, value, loc)
            elif isinstance(value, list) and isinstance(before, list) and value[:len(before)] == before:
                yield [loc, 'extend', value[len(before):]]
            else:
                yield [loc, 'set', value]


def commit(state):
    """Replace the final per-decision save, never the provisional saves inside a tool."""
    current = projection(state.data)
    previous = getattr(state, '_raw_memory', None)
    if previous is None and state.data.get('raw_commit'):
        previous = replay(state.run_dir)
    row = _event(state, 'memory_commit', list(_delta(previous or {}, current)),
                 memory_sha256=digest(current))
    state.data['raw_commit'] = row
    try:
        state.save()
    except Exception:
        if state._raw_commit:
            state.data['raw_commit'] = state._raw_commit
        else:
            del state.data['raw_commit']
        raise
    _append(state, row)
    state._raw_commit = row
    state._raw_memory = deepcopy(current)


def replay(run_dir, decision=None, *, verify_blobs=False):
    """Rebuild the last committed projection at an exact decision ID. No SearchState or API."""
    memory = {}
    committed = False
    for event in events(run_dir):
        if event['kind'] != 'memory_commit':
            if verify_blobs:
                load_blob(run_dir, event['blob'])
            continue
        for path, op, *values in load_blob(run_dir, event['blob']):
            dst = memory
            for part in path[:-1]:
                dst = dst[part]
            if op == 'delete':
                del dst[path[-1]]
            elif op == 'extend':
                dst[path[-1]].extend(values[0])
            elif op == 'set':
                dst[path[-1]] = values[0]
            else:
                raise RawLogError('Unknown memory operation')
        committed = True
        last = event['decision_call']
        if digest(memory) != event['memory_sha256']:
            raise RawLogError(f'Memory mismatch at decision {last}')
        if decision is not None and last == decision:
            return memory
    if not committed or decision is not None:
        raise RawLogError('No such committed decision')
    return memory


def verify_sources(run_dir, memory):
    """Check original bytes and parser versions, including older evidence coordinates."""
    from .sources import SourceStore

    state = SimpleNamespace(root=Path(run_dir).parent.parent, data=memory,
                            config=SimpleNamespace(allow_network=False))
    store = SourceStore(state)
    for sid, source in memory.get('sources', {}).items():
        for version in source['versions']:
            if not re.fullmatch('[0-9a-f]{24}', sid) or not re.fullmatch('[0-9a-f]{64}', version):
                raise RawLogError('Invalid versioned source reference')
            store.document(sid, version)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_dir', type=Path)
    parser.add_argument('--decision', type=int)
    parser.add_argument('--output', type=Path, help='New file only. Never replaces a live checkpoint.')
    args = parser.parse_args()
    memory = replay(args.run_dir, args.decision, verify_blobs=True)
    verify_sources(args.run_dir, memory)
    if args.output:
        with args.output.open('x', encoding='utf-8') as stream:
            json.dump(memory, stream, ensure_ascii=False, indent=2)
    print(json.dumps(dict(memory_sha256=digest(memory), facts=len(memory.get('fact_checks', [])),
                          marks=len(memory.get('priority_passages', [])))))


if __name__ == '__main__':
    main()
