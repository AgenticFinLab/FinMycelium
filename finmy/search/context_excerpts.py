"""Allocate a single excerpt allowance in priority order, without marking reads."""

import json

from . import classification, memory, reflexion
from .adaptive_reading import short_completion_candidates
from .inspection import (
    context_passages,
    excluded_ranges,
    passage_id,
    pending_passages,
    pending_preview,
    presented_ranges,
    review_context,
    with_passage_decisions,
)
from .prompt import SYSTEM_PROMPT
from .protocol import model_context
from .reading import located_preview
from .stopping import Decision


def add_excerpts(state, context, decision: Decision, *, sources, documents, questions, queued, fresh_count, located):
    available = _offer_reviews(state, context, queued, decision)
    if available is not None:
        available = _offer_queue(state, context, queued, fresh_count, available)
        if available > 0 and not reflexion.active(context):
            available = _offer_cached(state, context, queued, documents, decision.finalizing, available)
            _offer_previews(state, context, sources, documents, questions, located, available)
    return review_context(state, context, model_context, len(SYSTEM_PROMPT))


def _excerpt_cost(value):
    """Charge the JSON representation and the existing envelope allowance."""
    return len(json.dumps(value, ensure_ascii=False)) + 32


def _offer_gap_evidence(state, context, queued, outstanding, available):
    from .review import saved_gap_evidence

    queries = state.data.get('proposed_gap_notes', []) + [
        c['question'] for c in state.data.get('fact_checks', []) if c['status'] != 'supported'
    ]
    scoped_review = state.data.get('scope_contract', {}).get('version') == 2
    if scoped_review:
        disputed = [
            c['question'] for c in state.data.get('fact_checks', []) if c['status'] == 'conflicting'
        ]
        core = [r['question'] for r in state.data['scope_contract']['requirements'] if r['required']]
        queries = list(dict.fromkeys(disputed + core + queries))
    if not queries:
        queries = [c['question'] for c in state.data.get('fact_checks', [])]
    # A long presentation queue used to leave zero room to compare the
    # actual evidence at a person-event stop. Share the same excerpt limit.
    allowance = 0 if queued else available
    if outstanding or (queued and scoped_review):
        allowance = available // 2
    excerpts = saved_gap_evidence(state, queries, max_chars=allowance)
    if excerpts:
        context['saved_gap_evidence'] = excerpts
        available -= _excerpt_cost(excerpts)
    return available


def _offer_reviews(state, context, queued, decision):
    """Outstanding decisions take precedence over every optional preview."""
    finalizing, finalization_reason = decision.finalizing, decision.reason
    gain_enabled = decision.gain_enabled
    # Spend only the remaining context allowance on located originals. This works
    # at finalization too, after the latest feedback spans have been removed.
    available = max(
        0, state.config.max_model_context_chars - len(SYSTEM_PROMPT) - len(model_context(context)) - 512
    )
    # One excerpt budget across all sources. Reading more sources cannot enlarge it.
    available = min(available, max(3200, state.config.max_read_chars))
    outstanding = pending_passages(state)
    if gain_enabled:
        # Revisit kept text in the normal decision. Leave room for first presentation.
        available -= classification.offer(
            state, context, model_context, available // 2 if outstanding or queued else available
        )
    if finalizing or state.data.get('finish_gap_review'):
        available = _offer_gap_evidence(state, context, queued, outstanding, available)
    if outstanding:
        context['pending_evidence'] = pending_preview(state, outstanding, max(0, available - 32))
        context['pending_evidence_count'] = len(outstanding)
        if not context['pending_evidence']:
            context.update(
                phase='finalize',
                allowed_actions=['finish'],
                finalization_reason=finalization_reason or 'context_limit',
            )

        return None
    return available


def _review_slots(state, context):
    # Estimate capacity across all new passages. Leave a quarter of the output
    # for the action and facts, and allow 128 tokens per ID plus rationale.
    if 'memory_view' not in context or 'evidence_review' not in context:
        return None
    generation = state.config.generation_config or {}
    tokens = generation.get('max_new_tokens') or generation.get('max_completion_tokens') or generation.get('max_tokens')
    if type(tokens) is int and tokens > 0:
        capacity = max(1, tokens * 3 // 4 // 128)
        return max(0, capacity - sum(1 for _ in context_passages(context)))


def _offer_queue(state, context, queued, fresh_count, available):
    """Spend spare working space on the latest explicit read only."""
    if not queued:
        return available
    by_id = {s['source_id']: s for s in context['sources']}
    grouped = 'memory_view' in context and 'evidence_review' in context
    visible = [r for r in queued if r['source_id'] in by_id
               and (not grouped or by_id[r['source_id']].get('version') == r['version'])]
    if not visible:
        return available
    if not grouped:
        # Preserve the flat/legacy allowance and wire format.
        for row in pending_preview(state, visible, max(0, available - 32), read_metadata=True):
            sid = row.pop('source_id')
            row.pop('version')
            cost = _excerpt_cost(row)
            if cost <= available:
                by_id[sid].setdefault('read_evidence', []).append(row)
                available -= cost
        return available

    # Measure the change of schema once. pending_preview charges the nested
    # rows, per-source envelopes and IDs in their actual serialized form.
    before = len(model_context(context))
    review = with_passage_decisions(context['evidence_review'])
    overhead = len(model_context(dict(context, evidence_review=review))) - before
    room = min(memory.WORKING_TARGET, state.config.max_model_context_chars) - len(SYSTEM_PROMPT) - before
    allowance = min(available, max(room, 3200))
    slots = _review_slots(state, context)
    # A paged-out or obsolete carrier must never grant spare room to an old read.
    if (not slots or visible[0] != queued[0]
            or state.data.get('substantive_progress', {}).get('semantic_pending')):
        fresh_count = 0

    rows = pending_preview(state, visible[:slots], allowance - overhead, read_metadata=True,
                           grouped=True, fresh_count=fresh_count, fresh_limit=room - overhead)
    for row in rows:
        sid = row.pop('source_id')
        row.pop('version')
        by_id[sid].setdefault('read_evidence', []).append(row)
    if len(rows) < len(visible) or rows[-1]['end'] != visible[-1]['end']:
        return 0  # Keep any undisplayed suffix ahead of cache suggestions.
    review['required_passage_ids'] = [r['passage_id'] for r in rows]
    spent = len(model_context(dict(context, evidence_review=review))) - before
    return max(0, allowance - spent)


def _offer_cached(state, context, queued, documents, finalizing, available):
    prior = [a for a in state.data.get('actions', []) if a.get('action') != 'recall']
    active = prior[-1].get('query') if prior else None
    slots = _review_slots(state, context)
    if slots == 0:
        return 0
    if not finalizing and state.config.retrieval.get('mode') == 'bm25' and available > 400:
        from .retrieval import cached_candidates

        action = dict(
            fact_checks=state.data.get('fact_checks', []),
            query=active,
            provider_queries=prior[-1].get('provider_queries', {}) if prior else {},
        )
        quota = min(3200, available // 2 if documents else available)
        # One already-marked short source can offer previously unseen originals.
        # Keep the same aggregate candidate allowance and reserve at least half
        # for ordinary task-gap/current/exploration candidates.
        completing = short_completion_candidates(state, quota // 2) if not queued else []
        rest = max(0, quota - (_excerpt_cost(completing) if completing else 0))
        candidates = cached_candidates(state, action, unread_only=True, max_chars=min(2400, rest))
        if completing:
            candidates = [c for c in candidates if c['source_id'] != completing[0]['source_id']]
        shown = []
        # A cached prefix can be shorter than the explicit read of the same
        # block. Compare coordinates, not just IDs or text, and keep the main span.
        offered = {}
        for row in context_passages(context):
            offered.setdefault((row['source_id'], row['version'], row['block']), []).append(row)
        for candidate in completing + candidates:
            sid, version = candidate['source_id'], candidate['version']
            spans = []
            for span in candidate['spans']:
                overlaps = offered.get((sid, version, span['block']), ())
                if any(r['start'] < span['end'] and span['start'] < r['end'] for r in overlaps):
                    if span is candidate['spans'][-1]:
                        spans.clear()
                    continue
                spans.append(dict(span, passage_id=passage_id(sid, version, span)))
            if not spans:
                continue
            if slots is not None:
                spans = spans[-slots:]
            trial = shown + [dict(candidate, spans=spans)]
            cost = _excerpt_cost(trial)
            if cost <= quota:
                shown = trial
                for span in spans:
                    offered.setdefault((sid, version, span['block']), []).append(span)
                if slots is not None:
                    slots -= len(spans)
                    if not slots:
                        break
        if shown:
            context['cached_evidence'] = shown
            available -= _excerpt_cost(shown)

    return available


def _offer_previews(state, context, sources, documents, questions, located, available):
    # Give each inspected source a turn under the SAME shared excerpt allowance.
    # Rotate the start so small budgets do not permanently starve later sources.
    by_id = {s['source_id']: s for s in context['sources']}
    eligible = [s for s in sources if s['source_id'] in documents and s['source_id'] in by_id]
    if eligible:
        start = state.data['usage']['model'] % len(eligible)
        eligible = eligible[start:] + eligible[:start]
    recent = state.data.get('feedback') or {}
    current_source = recent.get('source_id')
    eligible.sort(key=lambda s: s['source_id'] != current_source)
    slots = _review_slots(state, context)
    remaining = len(eligible)
    for source in eligible:
        if slots == 0 or available <= 0:
            break
        sid = source['source_id']
        quota = min(3200, max(0, available // max(remaining, 1)))
        queries = list(dict.fromkeys([state.data['task']['query_text']] + questions.get(sid, [])))
        shown = presented_ranges(state, sid, documents[sid]['version']) if located else []
        excerpts = located_preview(
            documents[sid],
            state.data['sources'][sid].get('read_ranges', []),
            queries,
            max(0, quota - 100),
            source['priority_passages']
            + excluded_ranges(state, sid, documents[sid]['version'])
            + shown
            + by_id[sid].get('read_evidence', [])
            + [span for c in context.get('cached_evidence', [])
               if c['source_id'] == sid and c['version'] == source['version'] for span in c['spans']],
            unmarked_only=True,
        )
        for preview in excerpts[:slots]:
            preview['passage_id'] = passage_id(sid, source['version'], preview)
            cost = _excerpt_cost(preview)
            if cost <= quota and cost <= available:
                by_id[sid].setdefault('read_evidence', []).append(preview)
                available -= cost
                quota -= cost
                if slots is not None:
                    slots -= 1
        remaining -= 1
