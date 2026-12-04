"""Provenance for repeated knowledge, with optional whole-span delivery equivalence."""
from copy import deepcopy

FIELDS = ('source_id', 'version', 'block', 'start', 'end')


def coordinates(item):
    return {k: item[k] for k in FIELDS}


def presented_ref(state, item):
    """A provenance-only source need not have a delivery mark."""
    from .research_gain import gain_coordinates, covered, loc
    from .inspection import presented_ranges
    from .evidence import validate_passage
    ref = loc(validate_passage(state, gain_coordinates(state, item)))
    shown = [loc(dict(r, source_id=ref[0]))
             for r in presented_ranges(state, ref[0], ref[1])]
    if not covered(ref, shown):
        raise ValueError('Redundancy needs an actually presented original')
    return ref


def _norm(text):
    return ' '.join(text.split())


def exact_match(state, claim, current=()):
    """Only identical proposition AND original permit automatic redundancy.

    A generated detail alone, a substring, or a near-copy is not equivalence.
    Avoid equating potentially truncated 300-character details.
    """
    from . import research_gain as gain, semantic_memory as sm
    detail = _norm(claim['detail'])
    if not detail or len(claim['detail']) >= 300:
        return None
    matches = [(gid, old) for gid, old in sm.gain_records(state, current).items()
               if len(old.get('detail', '')) < 300 and _norm(old.get('detail', '')) == detail]
    if not matches:
        return None
    original = _norm(gain._text(state, gain.loc(claim)))
    if not original:
        return None
    for gid, old in matches:
        try:
            prior = gain._grounded(state, coordinates(old), gain.snapshot(state))
            if original == _norm(gain._text(state, prior)):
                return gid
        except (ValueError, KeyError, TypeError, IndexError, OSError):
            continue
    return None


def remember(state, claim, current=(), *, target, match, reason, review_id=None,
             whole_span_redundant=False):
    """Persist a reviewed equivalence or exact copy; no citation substitution.

    The controller validates the offered review ID and target before calling
    this function. Revalidate both located originals against current versions.
    No number/word-set equality gate on reviewed semantic matches.
    """
    from . import research_gain as gain, semantic_memory as sm
    records = sm.gain_records(state, current)
    if not isinstance(target, str) or target not in records:
        raise ValueError('duplicate_of must name an existing gain')
    if match not in {'exact_original', 'reviewed_equivalence'}:
        raise ValueError('Unknown redundancy match type')
    ref = presented_ref(state, claim)
    representative = gain._grounded(state, coordinates(records[target]), gain.snapshot(state))
    if not gain._text(state, ref).strip() or not gain._text(state, representative).strip():
        raise ValueError('Both original spans must be available')
    if match == 'exact_original':
        # The controller supplies the exact match; independently check it here.
        old = records[target]
        if (_norm(old['detail']) != _norm(claim['detail']) or len(claim['detail']) >= 300
                or len(old['detail']) >= 300
                or _norm(gain._text(state, ref)) != _norm(gain._text(state, representative))):
            raise ValueError('Automatic redundancy requires identical original and detail')
    if ref[0] == representative[0]:
        return False  # A repeated span in one source is not an additional source.
    row = dict(gain_id=target, representative=dict(zip(FIELDS, representative)),
               source=dict(zip(FIELDS, ref)), match=match, detail=claim['detail'],
               reason=reason[:300], review_id=review_id,
               resolved_call=state.data['usage']['model'])
    if match == 'exact_original' or (review_id and whole_span_redundant is True):
        row['whole_span_redundant'] = True
    links = state.data.setdefault('substantive_progress', {}).setdefault('additional_sources', [])
    if not any(r['gain_id'] == target and r['source'] == row['source'] for r in links):
        links.append(row)
        state.trace(dict(action='redundant_source_link', **row))
        return True
    return False


def snapshot(state):
    links = state.data.get('substantive_progress', {}).get('additional_sources', [])
    # Freeze source metadata in the manifest, including unselected sources.
    result = []
    for link in links:
        entry = state.data.get('sources', {}).get(link['source']['source_id'], {})
        result.append(dict(deepcopy(link), url=entry.get('url'), title=entry.get('title')))
    return {'additional_sources': result} if result else {}


def source_records(state, complete, selected):
    """Sidecar only. Explicitly distinguish actual delivery from provenance."""
    from .research_gain import loc, covered
    from .review import selection_ranges
    def is_delivered(ref):
        for entry in selected:
            if entry['source_id'] != ref['source_id'] or entry['version'] != ref['version']:
                continue
            ranges = [loc(dict(r, source_id=entry['source_id'], version=entry['version']))
                      for r in selection_ranges(state, entry)]
            if covered(loc(ref), ranges):
                return True
        return False
    return [dict(link, representative_delivered=is_delivered(link['representative']),
                 source_delivered=is_delivered(link['source']))
            for link in complete.get('additional_sources', [])]
