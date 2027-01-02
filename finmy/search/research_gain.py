"""Substantive progress is a reviewed, grounded proxy, not a truth evaluator."""

import json
import re
from collections import Counter
from hashlib import sha256

from .attempt_ledger import loc
from .policy_limits import REVIEW_GRACE as REVIEW_GRACE
from .policy_limits import SUBSTANTIVE_STALL as STALL
from .research_direction import question_driven

FIELDS = ('source_id', 'version', 'block', 'start', 'end')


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
    from .source_family import shingles, words

    cache = getattr(state, '_gain_signatures', None)
    if cache is None:
        cache = state._gain_signatures = {}

    def sig(key):
        if key not in cache:
            text = _text(state, key)
            # Preserve numeric and negative qualifiers when comparing copies.
            qualifiers = tuple(
                re.findall(
                    r'[-+]?\d[\d,.]*|\b(?:not|no|never|without|unless|only|planned|actual|received)\b',
                    text.lower(),
                )
            )
            cache[key] = (' '.join(words(text)), shingles(text), qualifiers)
        return cache[key]

    normalized, signature, qualifiers = sig(ref)
    for old in prior:
        if covered(ref, [old]):
            return True
        old_text, old_signature, old_qualifiers = sig(old)
        if qualifiers != old_qualifiers:
            continue
        if normalized and (normalized == old_text or (len(normalized) >= 80 and normalized in old_text)):
            return True
        if len(signature) >= 12 and len(signature & old_signature) / len(signature) >= 0.95:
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
        if (
            not isinstance(item['version'], str)
            or not item['version']
            or item['version'] != entry.get('version')
        ):
            raise ValueError('Gain source version differs')
        return {k: item[k] for k in FIELDS}
    candidates = []
    for version in dict.fromkeys([*entry.get('versions', []), entry.get('version')]):
        if not isinstance(version, str) or not version:
            continue
        ref = (sid, version, block, start, end)
        shown = [
            loc(dict(r, source_id=sid))
            for r in presented_ranges(state, sid, version)
            if r.get('version') == version
        ]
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
    from .evidence import validate_passage
    from .inspection import presented_ranges

    ref = loc(validate_passage(state, gain_coordinates(state, item)))
    shown = [loc(dict(r, source_id=ref[0])) for r in presented_ranges(state, ref[0], ref[1])]
    if not covered(ref, marks) or not covered(ref, shown):
        raise ValueError('Gain needs a committed, actually presented original')
    return ref


def pending_gap(state):
    count = len(pending_reviews(state))
    return (
        [
            f'{count} semantic gain comparisons remain unresolved; retained originals are not certified as novel knowledge. See substantive_progress.semantic_review_records.'
        ]
        if count
        else []
    )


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


def review(
    state,
    claims,
    before,
    *,
    semantic_reviews=None,
    offered_ids=(),
    offered_targets=None,
    classification_offer=(),
    repair_only=False,
    gain_recall=False,
):
    """Evidence commit precedes gain review. Reviews reference only offered IDs.

    Pending comparisons persist until a valid verdict or terminal handoff.
    Semantic verdicts are model judgments, never fact verification. Coordinates,
    actual presentation, retained marks and duplicate-credit checks are repeated
    at settlement. Queue membership alone never suspends the no-gain counter.
    """
    from . import semantic_memory

    comparison_configured = (
        semantic_memory.options(state)['enabled'] and semantic_memory.options(state)['novelty']
    )
    call = state.data['usage']['model']
    ledger = state.data.setdefault('substantive_progress', dict(consecutive_no_gain=0, history=[]))
    if ledger.get('last_call') == call:
        return ledger.get('latest', {})
    batch = _GainReview(state, call, ledger, comparison_configured, offered_ids, offered_targets)
    batch.review_pending(semantic_reviews)
    batch.review_claims(claims)
    return batch.commit(before, classification_offer, repair_only, gain_recall)


class _GainReview:
    """Transient state for one paid decision. Nothing here survives a restart.

    Settle offered comparisons before new claims so an earlier verdict can
    inform later duplicate checks. Only commit publishes the progress row.
    """

    def __init__(self, state, call, ledger, comparison_configured, offered_ids, offered_targets):
        self.state = state
        self.call = call
        self.ledger = ledger
        self.comparison_configured = comparison_configured
        self.marks = snapshot(self.state)
        self.credited, self.rejected, self.redundant = [], [], 0
        self.contextual = []
        self.materiality = question_driven(self.state)
        self.kinds = ('new', 'strengthening', 'redundant') + (('context',) if self.materiality else ())
        self.verdicts = self.kinds + ('unsupported', 'unresolved')
        self.pending = {p['id']: p for p in pending_reviews(self.state)}
        self.resolved = self.ledger.get('semantic_review_records', {}).copy()
        self.handled = set()
        self.decisions = []
        self.offered = set(offered_ids)

        # The offer describes actual text in the final serialized context, not all
        # originally retrieved neighbors. Summary-only fallback cannot certify equivalence.
        self.offered_targets = offered_targets or {}

    def candidates(self, claim, target=None):
        from . import semantic_memory

        # Keep the configured embedding threshold and two-candidate limit.
        # Existing overlap/exact-detail shortcuts now trigger review rather
        # than suppressing gain. Consider accepted gains, not newly saved marks.
        records = semantic_memory.gain_records(self.state, self.credited)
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
                if (
                    claim['detail'] == old['detail']
                    or _duplicate(self.state, ref, [prior])
                    or _duplicate(self.state, prior, [ref])
                ):
                    hinted.append(gid)
            except (ValueError, KeyError, TypeError, IndexError, OSError):
                continue
            if len(hinted) >= 2:
                break
        matches = []
        for gid in hinted[:2]:
            old = records[gid]
            matches.append(
                dict(gain_id=gid, kind=old['kind'], detail=old['detail'], evidence={k: old[k] for k in FIELDS})
            )
        if len(matches) < 2 and semantic_memory.enabled(self.state, 'novelty'):
            for hit in semantic_memory.comparison_needed(self.state, claim['detail'], self.credited):
                if hit['gain_id'] not in hinted:
                    matches.append(hit)
                    if len(matches) >= 2:
                        break
        return matches

    def finish_review(self, row, verdict, reason, target=None):
        rid = row['id']
        result = dict(row, status=verdict, reason=reason[:300], resolved_call=self.call)
        decision = dict(id=rid, status=verdict, reason=reason[:300])
        if target is not None:
            result['duplicate_of'] = decision['duplicate_of'] = target
        self.resolved[rid] = result
        self.pending.pop(rid, None)
        self.decisions.append(decision)

    def _record_exact_duplicate(self, row, target):
        from . import redundant_sources

        reason = 'Identical original and proposition'
        redundant_sources.remember(
            self.state, row['claim'], self.credited, target=target,
            match='exact_original', reason=reason, review_id=row['id'],
        )
        self.redundant += 1
        self.finish_review(row, 'redundant', reason, target)

    def _settle_credit(self, row, ref, verdict, reason):
        """A comparison may have acquired new neighbors since it was offered."""
        from . import redundant_sources

        rid, claim = row['id'], row['claim']
        exact = redundant_sources.exact_match(self.state, claim, self.credited)
        if exact is not None:
            self._record_exact_duplicate(row, exact)
            return
        # Preserve the original one-credit-per-located-span convention.
        # Do not label a different proposition redundant merely because its
        # coordinates were already credited; it needs a distinct support span.
        if ref in gains(self.state) + [loc(c) for c in self.credited]:
            self.finish_review(
                row,
                'unresolved',
                'Previously credited exact span; use a distinct support range for a different proposition',
            )
            return
        # Preserve the existing recheck for newly accepted related knowledge.
        known = {h['gain_id']: h for h in row['related']}
        fresh = self.candidates(claim)
        additions = [h for h in fresh if h['gain_id'] not in known]
        if additions:
            row['related'] = list(known.values()) + additions
            self.pending[rid] = row
            self.decisions.append(
                dict(id=rid, status='pending', reason='New related knowledge needs comparison')
            )
            return
        self.credited.append(
            dict(
                claim,
                kind=verdict,
                semantic_review_id=rid,
                compared_to={h['gain_id']: reason[:300] for h in row['related']},
            )
        )
        self.finish_review(row, verdict, reason)

    def _settle_redundancy(self, row, reason, target, whole_span_redundant):
        from . import redundant_sources

        rid, claim = row['id'], row['claim']
        allowed = {h['gain_id'] for h in row['related']}
        if (
            not isinstance(target, str)
            or target not in allowed
            or target not in self.offered_targets.get(rid, ())
        ):
            # No verified target pair was visible. Do not claim equivalence
            # or remove evidence. Resolve as unknown rather than force extra calls.
            self.finish_review(
                row, 'unresolved', 'Redundancy requires duplicate_of and both offered originals'
            )
            return
        redundant_sources.remember(
            self.state,
            claim,
            self.credited,
            target=target,
            match='reviewed_equivalence',
            reason=reason,
            review_id=rid,
            whole_span_redundant=whole_span_redundant,
        )
        self.redundant += 1
        self.finish_review(row, 'redundant', reason, target)

    def settle(self, row, verdict, reason, target=None, whole_span_redundant=False):
        from . import redundant_sources

        rid, claim = row['id'], row['claim']
        # Positive and context decisions need a retained mark. All remaining
        # verdicts still require a presented original, including unresolved.
        if verdict in ('new', 'strengthening', 'context'):
            ref = _grounded(self.state, claim, self.marks)
        else:
            redundant_sources.presented_ref(self.state, claim)
        if verdict in ('new', 'strengthening'):
            return self._settle_credit(row, ref, verdict, reason)
        if verdict == 'redundant':
            return self._settle_redundancy(row, reason, target, whole_span_redundant)
        if verdict == 'context':
            self.contextual.append(dict(claim, kind='context', semantic_review_id=rid, reason=reason[:300]))
        self.finish_review(row, verdict, reason)

    def review_pending(self, semantic_reviews):
        if semantic_reviews is None:
            semantic_reviews = []
        if not isinstance(semantic_reviews, list):
            self.rejected.append('semantic_reviews must be a list')
            semantic_reviews = []
        self.reviewed_ids = set()
        for item in semantic_reviews:
            try:
                if (
                    not isinstance(item, dict)
                    or not {'id', 'verdict', 'reason'} <= set(item)
                    or set(item) - {'id', 'verdict', 'reason', 'duplicate_of', 'whole_span_redundant'}
                ):
                    raise ValueError('Semantic review requires id, verdict, reason; duplicate_of for redundant')
                rid, verdict, reason = item['id'], item['verdict'], item['reason']
                if (
                    not isinstance(rid, str)
                    or rid not in self.offered
                    or rid not in self.pending
                    or rid in self.reviewed_ids
                ):
                    raise ValueError(
                        'Semantic review ID must be a pending item shown in this response context, once'
                    )
                if verdict not in self.verdicts or not isinstance(reason, str) or not reason.strip():
                    raise ValueError('Semantic review requires a valid verdict and concrete reason')
                self.reviewed_ids.add(rid)
                self.settle(
                    self.pending[rid],
                    verdict,
                    reason,
                    item.get('duplicate_of'),
                    whole_span_redundant=item.get('whole_span_redundant') is True,
                )
            except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
                self.rejected.append(str(exc)[:180])

    def _validate_claim(self, item):
        from . import redundant_sources

        required = (set(FIELDS) - {'version'}) | {'kind', 'detail'}
        if (
            not isinstance(item, dict)
            or not required <= set(item)
            or set(item)
            - required
            - {'version', 'duplicate_of'}
            - ({'comparison'} if self.comparison_configured else set())
        ):
            raise ValueError(
                'Use kind, detail, source_id, block, start, end; version is optional when unambiguous'
            )
        kind, detail = item['kind'], item['detail']
        if kind not in self.kinds or not isinstance(detail, str) or not detail.strip():
            raise ValueError('Provide a gain kind and a concrete knowledge delta')
        ref = (
            redundant_sources.presented_ref(self.state, item)
            if kind == 'redundant'
            else _grounded(self.state, item, self.marks)
        )
        return ref, kind, detail

    def _review_claim(self, item):
        from . import redundant_sources

        ref, kind, detail = self._validate_claim(item)
        if ref in self.handled:
            return  # Repeated submission is not a semantic judgment.
        self.handled.add(ref)
        claim = dict(**dict(zip(FIELDS, ref)), kind=kind, detail=detail[:300])
        rid = review_id(claim)
        if rid in self.pending or rid in self.resolved:
            # Keep stable review IDs and do not bypass a previous review.
            return
        if kind == 'context':
            self.contextual.append(claim)
            return
        exact = redundant_sources.exact_match(self.state, claim, self.credited)
        if exact is not None:
            self._record_exact_duplicate(dict(id=rid, claim=claim, related=[], created_call=self.call), exact)
            return
        matches = self.candidates(claim, item.get('duplicate_of') if kind == 'redundant' else None)
        if matches:
            # Same ordinary review pipeline; no independent Judge or tool action.
            self.pending[rid] = dict(
                id=rid, status='pending', claim=claim, related=matches, created_call=self.call
            )
            return
        if kind == 'redundant':
            self.finish_review(
                dict(id=rid, claim=claim, related=[], created_call=self.call),
                'unresolved',
                'No prior proposition available for redundancy comparison',
            )
            return
        self.credited.append(claim)

    def review_claims(self, claims):
        if not isinstance(claims, list):
            self.rejected.append('information_gain must be a list')
            return
        for item in claims:
            try:
                self._review_claim(item)
            except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
                self.rejected.append(str(exc)[:180])

    def _progress_counts(self, classification_offer, repair_only):
        """Compute both streaks before replacing the previous pending queue."""
        attempted = bool(classification_offer or self.offered)
        # A newly requested comparison or one actually shown and still pending
        # has its own allowance. A skipped classification is a settled no-gain.
        waiting = bool(self.offered & self.pending.keys()) or (
            bool(self.pending) and not self.ledger.get('semantic_pending')
        )
        outcome = 'gain' if self.credited else 'pending_review' if waiting else 'no_gain'
        # A bad proposal still settles evidence and real review opportunities.
        # With no executable candidate it cannot add a failed exploration.
        count = 0 if self.credited else self.ledger['consecutive_no_gain'] + int(not waiting and not repair_only)
        pending_rounds = 0 if self.credited else self.ledger.get('pending_rounds', 0) + int(attempted)
        return outcome, count, pending_rounds

    def commit(self, before, classification_offer, repair_only, gain_recall):
        from . import classification

        # Only validated results or a real handoff to semantic review cover a mark.
        # A malformed proposal may already be in "handled" for duplicate filtering.
        classified = self.credited + self.contextual + [v['claim'] for v in self.pending.values()]
        classified += [v['claim'] for v in self.resolved.values() if v.get('claim')]
        classification.settle(self.state, classification_offer, classified=classified)
        unclassified = self.ledger['unclassified_ranges']
        outcome, count, pending_rounds = self._progress_counts(classification_offer, repair_only)
        row = dict(
            call=self.call,
            accepted=self.credited,
            redundant=self.redundant,
            new_mark_ranges=sum(not covered(m, before) for m in self.marks),
            classification_offered=[classification.coordinates(r) for r in classification_offer],
            unclassified=bool(unclassified),
            outcome=outcome,
            pending_rounds=pending_rounds,
            rejected=self.rejected,
            consecutive_no_gain=count,
        )
        if repair_only:
            row['repair_only'] = True
        # Keep the paid call and its streak, but don't let paging grow its own result set.
        if gain_recall and not (
            self.credited or self.contextual or self.redundant or self.rejected
            or self.decisions or row['new_mark_ranges']
        ):
            row['recall_only'] = True
        if self.materiality:
            row['context_only'] = self.contextual
        if self.comparison_configured or self.pending or 'semantic_pending' in self.ledger or self.decisions:
            self.ledger['semantic_pending'] = list(self.pending.values())
            self.ledger['semantic_review_records'] = self.resolved
            row['semantic_pending_count'] = len(self.pending)
            row['semantic_reviews'] = self.decisions
            row['semantic_reviews_offered'] = sorted(self.offered)
            row['semantic_reviews_omitted'] = sorted((self.offered & self.pending.keys()) - self.reviewed_ids)
        self.ledger.update(
            last_call=self.call, consecutive_no_gain=count, pending_rounds=pending_rounds, latest=row
        )
        self.ledger['history'].append(row)
        self.state.trace(dict(action='substantive_progress', **row))
        self.state.save()
        return row


def gains(state):
    return [
        loc(m) for row in state.data.get('substantive_progress', {}).get('history', []) for m in row['accepted']
    ]


def stalled(state, waiting=None):
    """Legacy callers can still pass waiting. Only settled counters control stops."""
    if not enabled(state):
        return False
    ledger = state.data.get('substantive_progress', {})
    count = ledger.get('consecutive_no_gain', 0)
    return count >= STALL or ledger.get('pending_rounds', 0) >= STALL + REVIEW_GRACE


def summary(state):
    p = state.data.get('substantive_progress', {})
    last = p.get('latest', {})
    return dict(
        consecutive_no_gain=p.get('consecutive_no_gain', 0),
        outcome=last.get('outcome'),
        pending_rounds=p.get('pending_rounds', 0),
        unclassified_ranges=[],  # Filled after memory projection and budget checks.
        latest=[dict(kind=r['kind'], detail=r['detail']) for r in last.get('accepted', [])[:6]],
        latest_total=len(last.get('accepted', [])),
        counts=dict(Counter(r['kind'] for r in last.get('accepted', []))),
        **({'context_only_count': len(last.get('context_only', []))} if question_driven(state) else {}),
        semantic_pending_count=len(p.get('semantic_pending', [])),
        redundant=last.get('redundant', 0),
        unclassified=last.get('unclassified', False),
        rejected=last.get('rejected', [])[:3],
    )


GUIDANCE = (
    'Operational gain (new URLs, read/shown characters, marks, reviewed text) is NOT substantive gain. '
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
    'Classify the offered unclassified_ranges via information_gain in this same response. '
    'Copy coordinates only, omit original_text. Skipped ranges leave automatic review after one offer. '
    'You may submit information_gain later for a specific deferred original. Settle offered semantic comparisons. '
    'Eight review opportunities without a gain exhaust the review window; hard budgets still apply.'
)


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
        'Do not discard useful evidence just because it earns no gain. Continue only for a promising material gap.'
    )
