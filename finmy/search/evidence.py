"""Located selection advice from the Search Agent, separate from source evidence."""
from bisect import bisect_left
from functools import lru_cache
import re
from .reading import unread_ranges
from .sources import SourceStore


class UninspectedPassage(ValueError):
    """A valid saved location still needs to be read before it can be marked."""


def source_pool(state, proposed, exclusions=None):
    """Account for every inspected current version before character allocation.

    An inspected body is a candidate, not verified evidence. Explicit reasoned
    exclusions win; merely forgetting an ID cannot silently discard its body.
    """
    if not isinstance(proposed, list) or any(not isinstance(s, str) for s in proposed):
        raise ValueError('Finish needs source_ids: a list of inspected source IDs')
    exclusions = {} if exclusions is None else exclusions
    if (not isinstance(exclusions, dict)
            or any(not isinstance(sid, str) or not isinstance(reason, str)
                   or not reason.strip() or len(reason) > 300 for sid, reason in exclusions.items())):
        raise ValueError('source_exclusions must map known source IDs to brief nonempty reasons (up to 300 characters)')
    sources = state.data['sources']
    store = SourceStore(state)
    for sid in sources:
        store.synchronize_ocr_references(sid)
    inspected = {sid:entry['version'] for sid,entry in sources.items()
                 if entry.get('version') and entry.get('status') in {'success','partial'}
                 and store.target_match(sid) != 'mismatch'
                 and any(r['version']==entry['version'] and r['end']>r['start']
                         for r in entry.get('read_ranges',[]))}
    for sid in set(proposed) | set(exclusions):
        if sid not in sources:
            raise ValueError('Unknown source ID: ' + sid)
    # A title/partial view cannot discard a returned body that never reached the
    # model. Keep the exclusion as a scoped note; only explicit marks deliver text.
    from .inspection import unpresented_passages
    from .topic import POLICY
    unseen = ({r['source_id'] for r in unpresented_passages(state)}
              if state.data.get('retrieval_plan', {}).get('policy') == POLICY else set())
    partial = {sid:dict(reason=reason, status='partially_presented', evidence_reviewed=False)
               for sid,reason in exclusions.items() if sid in unseen}
    exclusions = {sid:reason for sid,reason in exclusions.items() if sid not in partial}
    # A reasoned exclusion overrides the proposed pool, including unread IDs.
    # Normalize before the inspection check; excluded candidates need no retry.
    overlap = sorted(set(proposed) & set(exclusions))
    proposed = list(dict.fromkeys(sid for sid in proposed if sid not in exclusions))
    for sid in proposed:
        if sid not in inspected:
            raise ValueError('Inspect this source before retaining it: ' + sid)
    uninspected = {sid: dict(reason=reason, status='uninspected', evidence_reviewed=False)
                   for sid,reason in exclusions.items() if sid not in inspected}
    exclusions = {sid:reason for sid,reason in exclusions.items() if sid in inspected}
    recovered = sorted(set(inspected) - set(proposed) - set(exclusions))
    retained = proposed + recovered
    review = dict(policy='inspected_source_pool_v1', proposed_source_ids=proposed,
                  automatically_retained=recovered, exclusions=dict(exclusions),
                  inspected_versions=inspected, uninspected_exclusions=uninspected,
                  note='Inspected candidates, not factual verification; cleanup and character allocation follow')
    if overlap:
        review['excluded_from_proposed'] = overlap
    if partial:
        review['partial_exclusions'] = partial
    return retained, review


_ABBREVIATION = re.compile(r'\b(?:Mr|Mrs|Ms|Dr|Prof|Sr|Jr|St|Inc|Ltd|Co|Corp|No|vs|e\.g|i\.e|[A-Z])\.\Z', re.I)


def closed_sentences(text):
    """Yield original offsets for complete prose sentences."""
    left = 0
    last_content_end = len(text.rstrip())
    for match in re.finditer(r'''\n[ \t]*\n|(?:[。！？]+|[.!?]+(?=["'”’»）)\]」』]*(?:\s|$)))["'”’»）)\]」』]*''', text):
        if match.group().isspace():
            left = match.end()
            continue
        # Decimal points are excluded above. Titles/initials are not sentence ends.
        # The final initial in a dotted name has its own word boundary.
        # Each alternative (including its period) is at most five characters.
        dot_end = match.start() + 1
        if (text[match.start()] == '.' and match.end() < last_content_end
                and _ABBREVIATION.search(text, max(0, dot_end - 5), dot_end)):
            continue
        right = match.end()
        yield left, right
        left = right
        while left < len(text) and text[left].isspace():
            left += 1


@lru_cache(maxsize=8)
def _sentence_offsets(text):
    return tuple(closed_sentences(text))


def sentence_bounds(block, start, end):
    """Expand clipped prose to closed sentences; keep tables and unfinished tails."""
    text = block['text']
    if (start == 0 and end == len(text)) or block.get('table') or block.get('cells') or '|' in text:
        return start, end
    # Do not retain unusually large filings in the process-wide LRU.
    offsets = _sentence_offsets(text) if len(text) <= 512_000 else tuple(closed_sentences(text))
    for pos in (start, end):
        index = bisect_left(offsets, (pos,)) - 1
        if index >= 0:
            left, right = offsets[index]
            if left < pos < right:
                if pos == start and text[left:start].strip():
                    start = left
                if pos == end:
                    end = right
    return start, end


def _passage_fields(item):
    """Normalize the singular fact_id alias on a copy before source validation."""
    if not isinstance(item, dict):
        raise ValueError('Each priority passage must be an object')
    if 'fact_id' in item:
        item = dict(item)
        fact_id = item.pop('fact_id')
        if 'fact_ids' in item and (not isinstance(item['fact_ids'], list) or fact_id not in item['fact_ids']):
            raise ValueError('fact_id conflicts with fact_ids; use fact_ids: ["fact-key"]')
        item.setdefault('fact_ids', [fact_id])
    unknown = set(item) - {
        'source_id', 'version', 'block', 'start', 'end', 'passage_id', 'reason',
        'fact_ids', 'claim_id', 'evidence_role', 'independence_key',
    }
    if unknown:
        raise ValueError('Unknown priority passage fields: ' + ', '.join(sorted(map(str, unknown))))
    return item


def _inspected_location(state, item, versions, align):
    """Verify the exact citation before extending either end to a read sentence."""
    sid = item.get('source_id')
    if not isinstance(sid,str) or sid not in state.data['sources']:
        raise ValueError('Unknown passage source')
    entry = state.data['sources'][sid]
    version = (versions or {}).get(sid) or entry.get('version')
    if not version or item.get('version',version) != version:
        raise ValueError('Passage source version differs')
    block,start,end = (item.get(k) for k in ('block','start','end'))
    if any(type(v) is not int for v in (block,start,end)):
        raise ValueError('Passage block/start/end must be integers copied from a read')
    doc = SourceStore(state).document(sid,version,for_evidence=True)
    if not 0<=block<len(doc['blocks']) or not 0<=start<end<=len(doc['blocks'][block]['text']):
        raise ValueError('Passage lies outside the saved original')
    ranges = [r for r in entry.get('read_ranges',[]) if r['version']==version and r['block']==block]
    if any(unread_ranges(block,start,end,ranges)):
        raise UninspectedPassage('Priority passage was not inspected in this version')
    if 'passage_id' in item:
        from .inspection import passage_id_covers
        if not passage_id_covers(state, item['passage_id'], sid, version, block, start, end):
            raise ValueError('passage_id must identify a shown passage covering these coordinates; '
                             'copy the matching ID or submit the inspected coordinates alone')
    if align:
        left, right = sentence_bounds(doc['blocks'][block],start,end)
        if not any(unread_ranges(block,left,start,ranges)):
            start = left
        if not any(unread_ranges(block,end,right,ranges)):
            end = right
    return sid, version, block, start, end


def validate_passage(state, item, *, versions=None, align=False):
    """Keep saved coordinates exact; new annotations may complete inspected sentences."""
    item = _passage_fields(item)
    sid, version, block, start, end = _inspected_location(state, item, versions, align)
    reason = item.get('reason', '')
    if not isinstance(reason, str):
        raise ValueError('Passage reason must be text')
    reason = reason[:300]  # Bound the explanation, never discard or truncate the source evidence.
    from .coverage import annotation

    return dict(source_id=sid, version=version, block=block, start=start, end=end,
                reason=reason, **annotation(item))


def _merge_passage(saved, original, item):
    """Update the first matching mark in place and keep the original list order."""
    fields = ('source_id', 'version', 'block', 'start', 'end')
    identity = tuple(item[k] for k in fields)
    original_identity = identity[:3] + (original['start'], original['end'])
    matches = [x for x in saved if tuple(x[k] for k in fields) in {identity, original_identity}]
    if not matches:
        saved.append(item)
        return
    matches[0].update(item)
    for duplicate in matches[1:]:
        saved.remove(duplicate)


def record_passages(state, items):
    """Reject individual bad annotations without rejecting a valid tool action."""
    accepted, rejected = [], []
    if not isinstance(items,list):
        rejected.append(dict(index=None,reason='priority_passages must be a list'))
    else:
        for index,item in enumerate(items):
            try:
                accepted.append((item,validate_passage(state,item,align=True)))
            except (ValueError,KeyError,IndexError,TypeError,OSError) as exc:
                rejected.append(dict(index=index,reason=str(exc) if isinstance(exc,ValueError)
                                     else 'Passage cannot be resolved in the saved source'))
    saved = state.data.setdefault('priority_passages', [])
    for original, item in accepted:
        _merge_passage(saved, original, item)
    report = dict(accepted=len(accepted),rejected=rejected)
    state.data['priority_feedback'] = report
    state.trace(dict(action='priority_passages',**report))
    return report


def retained_passages(state, versions):
    """Freeze only advice applicable to the explicitly retained source versions."""
    accepted, omitted = [], []
    for item in state.data.get('priority_passages',[]):
        try:
            if item['source_id'] not in versions:
                raise ValueError('Source not retained by final selection')
            accepted.append(validate_passage(state,item,versions=versions))
        except (ValueError,KeyError,IndexError,TypeError,OSError) as exc:
            from .ocr_references import needs_review, REVIEW_REASON
            reason = (REVIEW_REASON if needs_review(state, item) else
                      str(exc) if isinstance(exc, ValueError) else 'Saved annotation is unavailable')
            omitted.append(dict(passage=item, reason=reason))
    return accepted,omitted
