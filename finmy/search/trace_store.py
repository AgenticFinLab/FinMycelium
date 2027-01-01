"""Content-addressed JSON blobs and validation of the ordered Search event stream."""

import gzip
import json
import os
import re
import zlib
from pathlib import Path

from .state import digest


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
            if (
                not line.endswith('\n')
                or row['schema'] != 1
                or row['previous'] != previous
                or digest(row) != identity
            ):
                raise RawLogError('Broken raw event chain')
            previous = row['id'] = identity
            yield row
