"""Substantive progress is a reviewed, grounded proxy, not a truth evaluator."""
from collections import Counter
from hashlib import sha256
import json
import re
from .research_direction import loc, question_driven

FIELDS = ('source_id', 'version', 'block', 'start', 'end')
STALL = 6
# A bounded opportunity to review outstanding originals; not another budget.
REVIEW_GRACE = 2


def enabled(state):
    opts = getattr(state.config, 'research_direction', {})
    return opts.get('enabled', False) and opts.get('version') == 'v2' and opts.get('substantive_gain', False)


def covered(ref, refs):
    """Union coverage on one immutable source block."""
    cursor = ref[3]
    for r in sorted((r for r in refs if r[:3] == ref[:3]), key=lambda r: r[3]):
        if r[3] > cursor:
            break
        cursor = max(cursor, r[4])
        if cursor >= ref[4]:
            return True
    return False


def snapshot(state):
    return [loc(m) for m in state.data.get('priority_passages', [])]


def _text(state, ref):
    from .sources import SourceStore
    sid, version, block, start, end = ref
    cache = getattr(state, '_gain_originals', None)
    if cache is None:
        cache = state._gain_originals = {}
    key = (sid, version)
    if key not in cache:
        cache[key] = SourceStore(state).document(sid, version)
    return cache[key]['blocks'][block]['text'][start:end]


def _duplicate(state, ref, prior):
    # Exact and near-verbatim overlap across hosts. Never use family identity
    # alone: a sibling document may contain a genuinely new paragraph.
    from .source_family import words, shingles
    cache = getattr(state,'_gain_signatures',None)
    if cache is None:
        cache = state._gain_signatures = {}
    def sig(key):
        if key not in cache:
            text = _text(state,key)
            # Preserve numeric and negative qualifiers when comparing copies.
            qualifiers = tuple(re.findall(r'[-+]?\d[\d,.]*|\b(?:not|no|never|without|unless|only|planned|actual|received)\b', text.lower()))
            cache[key] = (' '.join(words(text)),shingles(text),qualifiers)
        return cache[key]
    normalized,signature,qualifiers = sig(ref)
    for old in prior:
        if covered(ref, [old]):
            return True
        old_text,old_signature,old_qualifiers = sig(old)
        if qualifiers != old_qualifiers:
            continue
        if normalized and (normalized == old_text or
                           (len(normalized) >= 80 and normalized in old_text)):
            return True
        if len(signature) >= 12 and len(signature & old_signature)/len(signature) >= .95:
            return True
    return False



def gain_coordinates(state, item):
    """Resolve an omitted version only from uniquely presented coordinates.

    Explicit versions are never repaired. The existing validator still checks
    the current immutable document, read coverage and original offsets.
    """
    from .inspection import presented_ranges
    sid = item['source_id']
    block, start, end = (item[k] for k in ('block', 'start', 'end'))
    if not isinstance(sid, str) or sid not in state.data['sources']:
        raise ValueError('Unknown gain source')
    if any(type(v) is not int for v in (block, start, end)) or not (block >= 0 and 0 <= start < end):
        raise ValueError('Invalid gain original coordinates')
    entry = state.data['sources'][sid]
    if 'version' in item:
        if not isinstance(item['version'], str) or not item['version'] or item['version'] != entry.get('version'):
            raise ValueError('Gain source version differs')
        return {k:item[k] for k in FIELDS}
    candidates = []
    for version in dict.fromkeys([*entry.get('versions', []), entry.get('version')]):
        if not isinstance(version, str) or not version:
            continue
        ref = (sid, version, block, start, end)
        shown = [loc(dict(r, source_id=sid)) for r in presented_ranges(state, sid, version)
                 if r.get('version') == version]
        if covered(ref, shown):
            candidates.append(version)
    if len(candidates) != 1:
        raise ValueError('Gain version cannot be inferred uniquely from presented originals')
    if candidates[0] != entry.get('version'):
        raise ValueError('Gain points to a stale presented version; use current original coordinates')
    return dict(source_id=sid, version=candidates[0], block=block, start=start, end=end)

def review_id(claim):
    # One located original may earn credit once, regardless of paraphrasing.
    return 'SR-' + sha256(json.dumps(loc(claim), ensure_ascii=False).encode()).hexdigest()[:24]


def pending_reviews(state):
    """Legacy pending rows are readable without mutating a saved checkpoint."""
    rows = state.data.get('substantive_progress', {}).get('semantic_pending', [])
    return [dict(row, id=row.get('id') or review_id(row['claim']), status='pending') for row in rows]


def _grounded(state, item, marks):
    from .inspection import presented_ranges
    from .evidence import validate_passage
    ref = loc(validate_passage(state, gain_coordinates(state, item)))
    shown = [loc(dict(r, source_id=ref[0])) for r in presented_ranges(state, ref[0], ref[1])]
    if not covered(ref, marks) or not covered(ref, shown):
        raise ValueError('Gain needs a committed, actually presented original')
    return ref


def pending_gap(state):
    count = len(pending_reviews(state))
    return ([f'{count} semantic gain comparisons remain unresolved; retained originals are not certified as novel knowledge. See substantive_progress.semantic_review_records.']
            if count else [])


def close_pending(state):
    """Called only on terminal handoff, not pause, failure or checkpoint."""
    rows = pending_reviews(state)
    if not rows:
        return
    ledger = state.data['substantive_progress']
    records = ledger.setdefault('semantic_review_records', {})
    for row in rows:
        records[row['id']] = dict(row, status='unresolved', resolved_call=state.data['usage']['model'])
    ledger['semantic_pending'] = []
    state.trace(dict(action='semantic_reviews_closed', ids=[r['id'] for r in rows], status='unresolved'))
    state.save()


def review(state, claims, before, *, semantic_reviews=None, offered_ids=()):
    """Evidence commit precedes gain review. Reviews reference only offered IDs.

    Pending comparisons persist until a valid verdict or terminal handoff.
    Semantic verdicts are model judgments, never fact verification. Coordinates,
    actual presentation, retained marks and duplicate-credit checks are repeated
    at settlement. Pending alone never resets the no-gain counter.
    """
    from . import semantic_memory
    comparison_configured = semantic_memory.options(state)['enabled'] and semantic_memory.options(state)['novelty']
    call = state.data['usage']['model']
    ledger = state.data.setdefault('substantive_progress', dict(consecutive_no_gain=0, history=[]))
    if ledger.get('last_call') == call:
        return ledger.get('latest', {})
    marks = snapshot(state)
    previous = list(before)
    credited, rejected, redundant = [], [], 0
    contextual = []
    materiality = question_driven(state)
    kinds = ('new', 'strengthening', 'redundant') + (('context',) if materiality else ())
    verdicts = kinds + ('unsupported',)
    pending = {p['id']: p for p in pending_reviews(state)}
    resolved = ledger.get('semantic_review_records', {}).copy()
    handled = set()
    decisions = []
    offered = set(offered_ids)

    def settle(row, verdict, reason):
        nonlocal redundant
        rid = row['id']
        claim = row['claim']
        ref = _grounded(state, claim, marks)
        if verdict in ('new', 'strengthening'):
            prior = gains(state) + [loc(c) for c in credited]
            if covered(ref, prior) or _duplicate(state, ref, prior) or semantic_memory.exact_detail(state, claim['detail'], credited):
                verdict, reason = 'redundant', 'Already credited original or exact knowledge statement.'
            else:
                # A different pending candidate may have been credited since
                # this item was queued. Require comparison to any new matching
                # accepted propositions before awarding another credit.
                known = {h['gain_id']: h for h in row['related']}
                fresh = semantic_memory.comparison_needed(state, claim['detail'], credited) if semantic_memory.enabled(state,'novelty') else []
                additions = [h for h in fresh if h['gain_id'] not in known]
                if additions:
                    row['related'] = list(known.values()) + additions
                    pending[rid] = row
                    decisions.append(dict(id=rid, status='pending', reason='New related knowledge needs comparison'))
                    return
                credited.append(dict(claim, kind=verdict, semantic_review_id=rid,
                                     compared_to={h['gain_id']: reason[:300] for h in row['related']}))
                previous.append(ref)
        if verdict == 'redundant':
            redundant += 1
        elif verdict == 'context':
            contextual.append(dict(claim, kind='context', semantic_review_id=rid, reason=reason[:300]))
        result = dict(row, status=verdict, reason=reason[:300], resolved_call=call)
        resolved[rid] = result
        pending.pop(rid, None)
        decisions.append(dict(id=rid, status=verdict, reason=reason[:300]))

    if semantic_reviews is None:
        semantic_reviews = []
    if not isinstance(semantic_reviews, list):
        rejected.append('semantic_reviews must be a list')
        semantic_reviews = []
    reviewed_ids = set()
    for item in semantic_reviews:
        try:
            if not isinstance(item,dict) or set(item) != {'id','verdict','reason'}:
                raise ValueError('Semantic review requires id, verdict, reason')
            rid, verdict, reason = item['id'], item['verdict'], item['reason']
            if not isinstance(rid,str) or rid not in offered or rid not in pending or rid in reviewed_ids:
                raise ValueError('Semantic review ID must be a pending item shown in this response context, once')
            if verdict not in verdicts or not isinstance(reason,str) or not reason.strip():
                raise ValueError('Semantic review requires a valid verdict and concrete reason')
            reviewed_ids.add(rid)
            settle(pending[rid], verdict, reason)
        except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
            rejected.append(str(exc)[:180])

    if not isinstance(claims, list):
        claims = []
        rejected.append('information_gain must be a list')
    for item in claims:
        try:
            required = (set(FIELDS) - {'version'}) | {'kind','detail'}
            if (not isinstance(item,dict) or not required <= set(item) or
                    set(item)-required-{'version'}-({'comparison'} if comparison_configured else set())):
                raise ValueError('Use kind, detail, source_id, block, start, end; version is optional when unambiguous')
            kind, detail = item['kind'], item['detail']
            if kind not in kinds or not isinstance(detail,str) or not detail.strip():
                raise ValueError('Provide a gain kind and a concrete knowledge delta')
            ref = _grounded(state, item, marks)
            if ref in handled:
                redundant += 1
                continue
            handled.add(ref)
            claim = dict(**dict(zip(FIELDS,ref)),kind=kind,detail=detail[:300])
            rid = review_id(claim)
            if rid in pending:
                # Old-format resubmissions must not silently overwrite a
                # candidate or settle it without the offered ID verdict.
                continue
            if rid in resolved or kind == 'redundant':
                redundant += 1
                continue
            if kind == 'context':
                # The located original is still retained by independent evidence
                # commit; useful background must not reset the research stall.
                contextual.append(claim)
                continue
            if covered(ref, previous) or _duplicate(state,ref,previous):
                redundant += 1
                continue
            if semantic_memory.enabled(state,'novelty'):
                if semantic_memory.exact_detail(state,claim['detail'],credited):
                    redundant += 1
                    continue
                matches = semantic_memory.comparison_needed(state,claim['detail'],credited)
                if matches:
                    # Always review matched candidates against actual prior
                    # statements and evidence; arbitrary comparison strings in
                    # the original claim no longer bypass the review gate.
                    pending[rid] = dict(id=rid, status='pending', claim=claim, related=matches, created_call=call)
                    continue
            credited.append(claim)
            previous.append(ref)
        except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
            rejected.append(str(exc)[:180])
    count = 0 if credited else ledger['consecutive_no_gain'] + 1
    row = dict(call=call, accepted=credited, redundant=redundant,
               new_mark_ranges=sum(not covered(m,before) for m in marks),
               unclassified=not claims and any(not covered(m,before) for m in marks),
               rejected=rejected, consecutive_no_gain=count)
    if materiality:
        row['context_only'] = contextual
    if comparison_configured or pending or 'semantic_pending' in ledger or decisions:
        ledger['semantic_pending'] = list(pending.values())
        ledger['semantic_review_records'] = resolved
        row['semantic_pending_count'] = len(pending)
        row['semantic_reviews'] = decisions
        row['semantic_reviews_offered'] = sorted(offered)
        row['semantic_reviews_omitted'] = sorted((offered & pending.keys()) - reviewed_ids)
    ledger.update(last_call=call, consecutive_no_gain=count, latest=row)
    ledger['history'].append(row)
    state.trace(dict(action='substantive_progress', **row))
    state.save()
    return row


def gains(state):
    return [loc(m) for row in state.data.get('substantive_progress',{}).get('history',[])
            for m in row['accepted']]


def stalled(state, waiting):
    if not enabled(state):
        return False
    count = state.data.get('substantive_progress',{}).get('consecutive_no_gain',0)
    waiting = waiting or state.data.get('substantive_progress',{}).get('semantic_pending')
    return count >= STALL and (not waiting or count >= STALL + REVIEW_GRACE)


def summary(state):
    p = state.data.get('substantive_progress',{})
    last = p.get('latest',{})
    return dict(consecutive_no_gain=p.get('consecutive_no_gain',0),
                latest=[dict(kind=r['kind'],detail=r['detail']) for r in last.get('accepted',[])[:6]],
                latest_total=len(last.get('accepted',[])),
                counts=dict(Counter(r['kind'] for r in last.get('accepted',[]))),
                **({'context_only_count': len(last.get('context_only', []))} if question_driven(state) else {}),
                semantic_pending_count=len(p.get('semantic_pending', [])),
                redundant=last.get('redundant',0), unclassified=last.get('unclassified',False),
                rejected=last.get('rejected',[])[:3])


GUIDANCE = ('Operational gain (new URLs, read/shown characters, marks, reviewed text) is NOT substantive gain. '
    'With each action, review the shown evidence normally and submit information_gain: '
    '[{"kind":"new|strengthening|redundant","detail":"specific new knowledge or why it is redundant",'
    '"source_id":"...","block":0,"start":0,"end":100}]. '
    'Use exact coordinates of newly kept presented originals. Version is optional when uniquely inferable; '
    'if supplied it must be correct. A gain classification does not itself keep evidence. '
    'New means a material fact/action/condition learned; strengthening means a meaningful new detail or independent '
    'support, not another copy. Do not inflate gains by splitting or renaming fact checks. '
    'If no gain, return information_gain: []. Before choosing the next action ask what it can add beyond known facts. '
    'Prefer a genuinely different gap or finish with honest gaps over repeating a low-yield path. '
    'Six consecutive review decisions without substantive gains trigger finalization, with bounded review grace.')


def guidance(state):
    if not question_driven(state):
        return GUIDANCE
    return GUIDANCE.replace('new|strengthening|redundant', 'new|strengthening|redundant|context') + (
        ' Materiality is relative to the original task, not the current source or question. '
        'For new/strengthening, describe what materially changes the reconstruction of the requested process '
        'or the confidence in an important claim. A novel but peripheral detail, routine legal provision, '
        'or extra confirmation of a sufficiently supported claim may be retained without extending research: '
        'use context for such supported information. Redundant means the same knowledge. '
        'Do not manufacture gains from new question wording, incidental details or higher source counts. '
        'Do not discard useful evidence just because it earns no gain. Continue only for a promising material gap.')
