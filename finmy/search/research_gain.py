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


def review(state, claims, before, *, semantic_reviews=None, offered_ids=(), offered_targets=None,
           pending_material=False):
    """Evidence commit precedes gain review. Reviews reference only offered IDs.

    Pending comparisons persist until a valid verdict or terminal handoff.
    Semantic verdicts are model judgments, never fact verification. Coordinates,
    actual presentation, retained marks and duplicate-credit checks are repeated
    at settlement. Pending work suspends the no-gain counter within a separate
    bounded review window; it never earns credit or resets accumulated no-gain.
    """
    from . import semantic_memory, redundant_sources
    comparison_configured = semantic_memory.options(state)['enabled'] and semantic_memory.options(state)['novelty']
    call = state.data['usage']['model']
    ledger = state.data.setdefault('substantive_progress', dict(consecutive_no_gain=0, history=[]))
    if ledger.get('last_call') == call:
        return ledger.get('latest', {})
    marks = snapshot(state)
    credited, rejected, redundant = [], [], 0
    contextual = []
    materiality = question_driven(state)
    kinds = ('new', 'strengthening', 'redundant') + (('context',) if materiality else ())
    verdicts = kinds + ('unsupported', 'unresolved')
    pending = {p['id']: p for p in pending_reviews(state)}
    resolved = ledger.get('semantic_review_records', {}).copy()
    handled = set()
    decisions = []
    offered = set(offered_ids)

    # The offer describes actual text in the final serialized context, not all
    # originally retrieved neighbors. Summary-only fallback cannot certify equivalence.
    offered_targets = offered_targets or {}

    def candidates(claim, target=None):
        # Keep the configured embedding threshold and two-candidate limit.
        # Existing overlap/exact-detail shortcuts now trigger review rather
        # than suppressing gain. Consider accepted gains, not newly saved marks.
        records = semantic_memory.gain_records(state, credited)
        hinted = []
        if target is not None:
            if not isinstance(target, str) or target not in records:
                raise ValueError('duplicate_of must name an existing gain')
            hinted.append(target)
        ref = loc(claim)
        for gid, old in records.items():
            if gid in hinted:
                continue
            try:
                prior = loc(old)
                if (claim['detail'] == old['detail'] or
                        _duplicate(state, ref, [prior]) or _duplicate(state, prior, [ref])):
                    hinted.append(gid)
            except (ValueError, KeyError, TypeError, IndexError, OSError):
                continue
            if len(hinted) >= 2:
                break
        matches = []
        for gid in hinted[:2]:
            old = records[gid]
            matches.append(dict(gain_id=gid, kind=old['kind'], detail=old['detail'],
                                evidence={k: old[k] for k in FIELDS}))
        if len(matches) < 2 and semantic_memory.enabled(state,'novelty'):
            for hit in semantic_memory.comparison_needed(state, claim['detail'], credited):
                if hit['gain_id'] not in hinted:
                    matches.append(hit)
                    if len(matches) >= 2:
                        break
        return matches

    def finish_review(row, verdict, reason, target=None):
        rid = row['id']
        result = dict(row, status=verdict, reason=reason[:300], resolved_call=call)
        decision = dict(id=rid, status=verdict, reason=reason[:300])
        if target is not None:
            result['duplicate_of'] = decision['duplicate_of'] = target
        resolved[rid] = result
        pending.pop(rid, None)
        decisions.append(decision)

    def settle(row, verdict, reason, target=None, whole_span_redundant=False):
        nonlocal redundant
        rid = row['id']
        claim = row['claim']
        if verdict in ('new', 'strengthening', 'context'):
            # A source-only duplicate proposal may turn out to contain new
            # information. The model can mark its inspected original normally
            # in this response before a positive/context verdict is committed.
            ref = _grounded(state, claim, marks)
        else:
            ref = redundant_sources.presented_ref(state, claim)
        if verdict in ('new', 'strengthening'):
            exact = redundant_sources.exact_match(state, claim, credited)
            if exact is not None:
                redundant_sources.remember(state, claim, credited, target=exact,
                    match='exact_original', reason='Identical original and proposition', review_id=rid)
                redundant += 1
                finish_review(row, 'redundant', 'Identical original and proposition', exact)
                return
            # Preserve the original one-credit-per-located-span convention.
            # Do not label a different proposition redundant merely because its
            # coordinates were already credited; it needs a distinct support span.
            if ref in gains(state) + [loc(c) for c in credited]:
                finish_review(row, 'unresolved', 'Previously credited exact span; use a distinct support range for a different proposition')
                return
            # Preserve the existing recheck for newly accepted related knowledge.
            known = {h['gain_id']: h for h in row['related']}
            fresh = candidates(claim)
            additions = [h for h in fresh if h['gain_id'] not in known]
            if additions:
                row['related'] = list(known.values()) + additions
                pending[rid] = row
                decisions.append(dict(id=rid, status='pending', reason='New related knowledge needs comparison'))
                return
            credited.append(dict(claim, kind=verdict, semantic_review_id=rid,
                                 compared_to={h['gain_id']: reason[:300] for h in row['related']}))
        elif verdict == 'redundant':
            allowed = {h['gain_id'] for h in row['related']}
            if (not isinstance(target, str) or target not in allowed or
                    target not in offered_targets.get(rid, ())):
                # No verified target pair was visible. Do not claim equivalence
                # or remove evidence. Resolve as unknown rather than force extra calls.
                finish_review(row, 'unresolved', 'Redundancy requires duplicate_of and both offered originals')
                return
            redundant_sources.remember(state, claim, credited, target=target,
                match='reviewed_equivalence', reason=reason, review_id=rid,
                whole_span_redundant=whole_span_redundant)
            redundant += 1
        elif verdict == 'context':
            contextual.append(dict(claim, kind='context', semantic_review_id=rid, reason=reason[:300]))
        finish_review(row, verdict, reason, target if verdict == 'redundant' else None)

    if semantic_reviews is None:
        semantic_reviews = []
    if not isinstance(semantic_reviews, list):
        rejected.append('semantic_reviews must be a list')
        semantic_reviews = []
    reviewed_ids = set()
    for item in semantic_reviews:
        try:
            if (not isinstance(item,dict) or not {'id','verdict','reason'} <= set(item)
                    or set(item)-{'id','verdict','reason','duplicate_of','whole_span_redundant'}):
                raise ValueError('Semantic review requires id, verdict, reason; duplicate_of for redundant')
            rid, verdict, reason = item['id'], item['verdict'], item['reason']
            if not isinstance(rid,str) or rid not in offered or rid not in pending or rid in reviewed_ids:
                raise ValueError('Semantic review ID must be a pending item shown in this response context, once')
            if verdict not in verdicts or not isinstance(reason,str) or not reason.strip():
                raise ValueError('Semantic review requires a valid verdict and concrete reason')
            reviewed_ids.add(rid)
            settle(pending[rid], verdict, reason, item.get('duplicate_of'),
                   whole_span_redundant=item.get('whole_span_redundant') is True)
        except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
            rejected.append(str(exc)[:180])

    if not isinstance(claims, list):
        claims = []
        rejected.append('information_gain must be a list')
    for item in claims:
        try:
            required = (set(FIELDS) - {'version'}) | {'kind','detail'}
            if (not isinstance(item,dict) or not required <= set(item) or
                    set(item)-required-{'version','duplicate_of'}-({'comparison'} if comparison_configured else set())):
                raise ValueError('Use kind, detail, source_id, block, start, end; version is optional when unambiguous')
            kind, detail = item['kind'], item['detail']
            if kind not in kinds or not isinstance(detail,str) or not detail.strip():
                raise ValueError('Provide a gain kind and a concrete knowledge delta')
            ref = (redundant_sources.presented_ref(state, item) if kind == 'redundant'
                   else _grounded(state, item, marks))
            if ref in handled:
                continue  # Repeated submission is not a semantic judgment.
            handled.add(ref)
            claim = dict(**dict(zip(FIELDS,ref)),kind=kind,detail=detail[:300])
            rid = review_id(claim)
            if rid in pending or rid in resolved:
                # Keep stable review IDs and do not bypass a previous review.
                continue
            if kind == 'context':
                contextual.append(claim)
                continue
            exact = redundant_sources.exact_match(state, claim, credited)
            if exact is not None:
                reason = 'Identical original and proposition'
                redundant_sources.remember(state, claim, credited, target=exact,
                    match='exact_original', reason=reason, review_id=rid)
                redundant += 1
                finish_review(dict(id=rid, claim=claim, related=[], created_call=call),
                              'redundant', reason, exact)
                continue
            matches = candidates(claim, item.get('duplicate_of') if kind == 'redundant' else None)
            if matches:
                # Same ordinary review pipeline; no independent Judge or tool action.
                pending[rid] = dict(id=rid, status='pending', claim=claim, related=matches, created_call=call)
                continue
            if kind == 'redundant':
                finish_review(dict(id=rid, claim=claim, related=[], created_call=call),
                              'unresolved', 'No prior proposition available for redundancy comparison')
                continue
            credited.append(claim)
        except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
            rejected.append(str(exc)[:180])
    unclassified = {loc(r) for r in ledger.get('unclassified_ranges', [])}
    if 'unclassified_ranges' not in ledger:
        # Upgrade older checkpoints: an existing mark is not proof that its
        # usefulness was adjudicated. Preserve the old history and budgets.
        reviewed = [loc(r) for row in ledger.get('history', [])
                    for r in row.get('accepted', []) + row.get('context_only', [])]
        reviewed += [loc(row['claim']) for row in [*pending.values(), *resolved.values()]
                     if row.get('claim')]
        unclassified.update(m for m in marks if not covered(m, reviewed))
    unclassified.update(m for m in marks if not covered(m, before))
    classified = handled | {loc(r) for r in credited + contextual}
    unclassified = {r for r in unclassified if r in marks and r not in classified}
    ledger['unclassified_ranges'] = [dict(zip(FIELDS, r)) for r in sorted(unclassified)]
    waiting = bool(pending or unclassified or pending_material)
    outcome = 'gain' if credited else 'pending_review' if waiting else 'no_gain'
    count = 0 if credited else ledger['consecutive_no_gain'] + (not waiting)
    pending_rounds = ledger.get('pending_rounds', 0) + 1 if waiting and not credited else 0
    row = dict(call=call, accepted=credited, redundant=redundant,
               new_mark_ranges=sum(not covered(m,before) for m in marks),
               unclassified=bool(unclassified), outcome=outcome, pending_rounds=pending_rounds,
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
    ledger.update(last_call=call, consecutive_no_gain=count, pending_rounds=pending_rounds, latest=row)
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
    ledger = state.data.get('substantive_progress', {})
    count = ledger.get('consecutive_no_gain', 0)
    waiting = waiting or ledger.get('semantic_pending') or ledger.get('unclassified_ranges')
    if waiting:
        # Older checkpoints may have charged their pending rounds as no-gain.
        return ledger.get('pending_rounds', count) >= STALL + REVIEW_GRACE
    return count >= STALL


def summary(state):
    p = state.data.get('substantive_progress',{})
    last = p.get('latest',{})
    return dict(consecutive_no_gain=p.get('consecutive_no_gain',0),
                outcome=last.get('outcome'), pending_rounds=p.get('pending_rounds',0),
                unclassified_ranges=p.get('unclassified_ranges',[])[:4],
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
    'Use exact coordinates of presented originals (kept for new/strengthening/context). Version is optional when uniquely inferable; '
    'if supplied it must be correct. A gain classification does not itself keep evidence. '
    'New means a material fact/action/condition learned; strengthening means a meaningful new detail or independent '
    'support, not another copy. Do not inflate gains by splitting or renaming fact checks. '
    'For redundant, state the shared proposition and include duplicate_of (an existing G-... ID) if known. '
    'Preserve new details in mixed passages; a shared topic, similar wording or a planned versus completed '
    'act is insufficient for equivalence. Do not discard useful text awaiting review. '
    'If neither gain nor a redundant source is found, return information_gain: []. Before choosing the next action ask what it can add beyond known facts. '
    'Prefer a genuinely different gap or finish with honest gaps over repeating a low-yield path. '
    'Six settled decisions without substantive gains trigger a bounded recovery check. '
    'Unclassified originals and pending semantic comparisons are pending_review, not no_gain. '
    'Classify unclassified_ranges through information_gain and settle offered comparisons. '
    'Eight consecutive pending-review decisions exhaust the review window; hard budgets still apply.')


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
