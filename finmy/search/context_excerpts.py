"""Allocate a single excerpt allowance in priority order, without marking reads."""

import json

from . import classification, reflexion
from .adaptive_reading import short_completion_candidates
from .inspection import (
    excluded_ranges,
    passage_id,
    pending_passages,
    pending_preview,
    presented_ranges,
    review_context,
)
from .prompt import SYSTEM_PROMPT
from .protocol import model_context
from .reading import located_preview
from .stopping import Decision


def add_excerpts(state, context, decision: Decision, *, sources, documents, questions, queued, located):
    available = _offer_reviews(state, context, queued, decision)
    if available is not None:
        available = _offer_queue(state, context, queued, available)
        if not reflexion.active(context):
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


def _offer_queue(state, context, queued, available):
    # Reserve the existing shared allowance for returned but unseen originals
    # BEFORE allocating cache hints or fair-share previews. Clipped tails stay
    # in the derived queue until a successful model response records visibility.
    by_id = {s['source_id']: s for s in context['sources']}
    # Paging the source catalog cannot discard queued originals. The queue is
    # still derived from ALL persistent ranges; this call can display the
    # visible carriers and the remainder stays queued for subsequent decisions.
    visible_queue = [r for r in queued if r['source_id'] in by_id]
    for preview in pending_preview(state, visible_queue, max(0, available - 32), read_metadata=True):
        sid = preview.pop('source_id')
        preview.pop('version')  # Inherited from the enclosing source.
        cost = _excerpt_cost(preview)
        if cost > available:
            continue
        by_id[sid].setdefault('read_evidence', []).append(preview)
        available -= cost

    return available


def _offer_cached(state, context, queued, documents, finalizing, available):
    prior = [a for a in state.data.get('actions', []) if a.get('action') != 'recall']
    active = prior[-1].get('query') if prior else None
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
        for candidate in completing + candidates:
            for span in candidate['spans']:
                span['passage_id'] = passage_id(candidate['source_id'], candidate['version'], span)
            trial = shown + [candidate]
            cost = _excerpt_cost(trial)
            if cost <= quota:
                shown = trial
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
    remaining = len(eligible)
    for source in eligible:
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
            + by_id[sid].get('read_evidence', []),
            unmarked_only=True,
        )
        for preview in excerpts:
            preview['passage_id'] = passage_id(sid, source['version'], preview)
            cost = _excerpt_cost(preview)
            if cost <= quota and cost <= available:
                by_id[sid].setdefault('read_evidence', []).append(preview)
                available -= cost
                quota -= cost
        remaining -= 1
