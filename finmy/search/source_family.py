"""Conservative same-document detection over cached immutable originals.

No network, no source merging, no shared evidence coordinates. Families are a
rebuildable view of current versions; a changed version is a new reading path.
"""
from hashlib import sha256
import re
import unicodedata


def words(text):
    return re.findall(r'[a-z0-9]+|[\u3400-\u9fff]', unicodedata.normalize('NFKC', text).casefold())


def shingles(text, n=6):
    tokens = words(text)
    return frozenset(hash(tuple(tokens[i:i+n])) for i in range(len(tokens)-n+1))


def same_document(a, b):
    if not a or not b:
        return False
    if a == b:
        return True
    overlap = len(a & b)
    return min(len(a), len(b)) >= 100 and overlap / min(len(a), len(b)) >= .90 and overlap / len(a | b) >= .75


def document(state, sid):
    from .sources import SourceStore
    return SourceStore(state).document(sid)


def fingerprint(state, sid):
    entry = state.data.get('sources', {}).get(sid, {})
    version = entry.get('version')
    if not version or entry.get('status') not in ('success', 'partial'):
        return None
    cache = getattr(state, '_v2_family_cache', None)
    if cache is None:
        cache = state._v2_family_cache = {}
    key = (sid, version)
    if key not in cache:
        doc = document(state, sid)
        cache[key] = shingles(' '.join(b['text'] for b in doc['blocks']))
    return cache[key]


def members(state, sid, candidates):
    """Pairwise, not transitive: a similar intermediate cannot merge two documents."""
    result = [sid]
    base = fingerprint(state, sid)
    if base:
        for other in sorted(set(candidates) - {sid}):
            if same_document(base, fingerprint(state, other)):
                result.append(other)
    return sorted(result)


def family_id(ids):
    # Membership-derived ID, not an evidence ID. May change as members are found.
    return 'F-' + sha256('\0'.join(sorted(ids)).encode()).hexdigest()[:16]
