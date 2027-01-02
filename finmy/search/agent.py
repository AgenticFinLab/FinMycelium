"""Search runtime. Freeze, request, persist, execute, commit, then checkpoint."""

import time
from copy import deepcopy
from dataclasses import asdict

from . import (
    classification,
    dispatch,
    finalization,
    raw_log,
    reflexion,
    research_gain,
    stopping,
    working_context,
)
from .errors import EmbeddingUnavailable, SearchConfigurationError
from .handoff import derive_input
from .inspection import (
    accept_presentation,
    commit_evidence,
    pending_passages,
    review_context,
)
from .model_transport import LmbaseModel, ModelIdleTimeout, call_model
from .policy_limits import SOFT_FINALIZATION as SOFT_FINALIZATION
from .policy_limits import finalization_reserve as finalization_reserve
from .progress import record_progress
from .prompt import SYSTEM_PROMPT
from .protocol import model_context, model_messages, parse_action
from .state import LimitReached, digest, search_fingerprint, write_json
from .stopping import pending_review_available as pending_review_available
from .stopping import source_recovery_steps as source_recovery_steps
from .working_context import _model_task as _model_task
from .working_context import compact_context, context_sizes
from .working_context import research_attempts as research_attempts


def context_for(state, *, finalize=False):
    decision = stopping.evaluate(state, finalize=finalize)
    return working_context.build_context(state, decision, compact=compact_context)


def prepare_context(state, tools):
    """Complete at most the offered cache sources before a model freezes their offsets."""
    context = context_for(state)

    if stopping.resume_research(state, context):
        context = context_for(state)
    if len(SYSTEM_PROMPT) + len(model_context(context)) > state.config.max_model_context_chars:
        return context_for(state, finalize=True)
    candidates = context.get('cached_evidence', [])
    pending = list(
        dict.fromkeys(
            c['source_id'] for c in candidates if tools.sources.needs_partial_completion(c['source_id'])
        )
    )
    if not pending:
        return context
    for sid in pending:
        tools.sources.complete_partial(sid)
    # Expansion may change both paragraph offsets and the locally ranked candidates.
    # Rebuild before sending anything; acquisition alone never establishes a read.
    context = context_for(state)
    if context.get('cached_evidence'):
        # Newly ranked partial sources wait for the next call, bounding HTTP work
        # to the original offer rather than recursively fetching the candidate pool.
        context['cached_evidence'] = [
            c for c in context['cached_evidence'] if not tools.sources.needs_partial_completion(c['source_id'])
        ]
        if not context['cached_evidence']:
            context.pop('cached_evidence')
    return review_context(state, context, model_context, len(SYSTEM_PROMPT))


def execute_action(
    state, tools, action, *, semantic_review_ids=(), semantic_review_targets=None, classification_offer=()
):
    return dispatch.execute(
        state,
        tools,
        action,
        semantic_review_ids=semantic_review_ids,
        semantic_review_targets=semantic_review_targets,
        classification_offer=classification_offer,
        commit_evidence=commit_evidence,
        derive_input=derive_input,
    )


def _execute_action(state, tools, action):
    return dispatch.dispatch(state, tools, action, derive_input=derive_input)


def action_fingerprint(action, feedback):
    """Identify the executed operation independently of explanations and cache hits."""
    kind = action['action']
    if kind == 'search':
        queries = {
            r['provider']: ' '.join(r['query'].split())
            for r in feedback.get('providers', [])
            if 'provider' in r and isinstance(r.get('query'), str)
        }
        args = queries or [action.get('query'), action.get('provider_queries')]
    elif kind == 'read_source':
        loc = action.get('location') or {}
        args = [
            feedback.get('source_id', action.get('source')),
            feedback.get('version'),
            loc.get('block', action.get('block', 0)),
            loc.get('offset', action.get('offset', 0)),
            action.get('query') or None,
            action.get('reading_mode', 'auto'),
        ]
    elif kind == 'recall':
        args = [action.get(k) for k in ('type', 'ids', 'query', 'cursor')]
    else:
        args = action
    return digest([kind, args])


def run_agent(state, tools, model=None, *, max_steps=None):
    raw_log.resume(state)
    try:
        return _run_agent(state, tools, model, max_steps=max_steps)
    except EmbeddingUnavailable as exc:
        # Also covers context preparation, which precedes the action try block.
        state.data.update(status='paused', stop_reason='embedding_unavailable')
        state.data['embedding_pause'] = dict(
            error=type(exc).__name__,
            detail=str(exc),
            stage='action' if state.data.get('pending_action') else 'context',
        )
        state.trace(dict(action='embedding_paused', **state.data['embedding_pause']))
        state.save()
        _save_checkpoint(state)
        return state.data
    finally:
        state._trace_decision = None
        state._rank_trace = state._memory_before = None


def _run_agent(state, tools, model=None, *, max_steps=None):
    if max_steps is not None and (type(max_steps) is not int or max_steps < 1):
        raise ValueError('max_steps must be positive')
    if state.data['status'] in {'finished', 'insufficient'}:
        return state.data

    model, synchronize = _start_run(state, tools, model)
    steps = 0
    while max_steps is None or steps < max_steps:
        state._trace_decision = None
        if (state.root / 'pause_requested').exists():
            state.data.update(status='paused', stop_reason='user_pause')
            break
        pending = state.data.get('pending_action')
        if not pending and state.data['usage']['model'] >= state.config.max_model_calls:
            state.data.update(status='limit', stop_reason='model_limit')
            break
        if pending:
            state._trace_decision = pending.get('decision_call', state.data['usage']['model'])
            context = pending['context']
        else:
            # Include preparation and embedding retries without charging a model call.
            state._trace_decision = state.data['usage']['model'] + 1
            # Once per run, after replaying any paid action, before projection.
            if synchronize and research_gain.enabled(state):
                for sid, entry in state.data['sources'].items():
                    if entry.get('ocr_versions'):
                        synchronize(sid)
                synchronize = None

            context = _prepare_call(state, tools)
            if context is None:
                break
        steps += 1
        _run_step(state, tools, model, context, pending)
        if state.data['status'] in {'finished', 'insufficient', 'failed', 'paused'}:
            break
    else:
        state.data.update(status='paused', stop_reason='checkpoint')
    if (
        research_gain.enabled(state)
        and (state.data['status'] == 'limit' or state.data.get('stop_reason') == 'model_context_limit')
        and not (state.root / 'pause_requested').exists()
    ):
        finalization.emergency_handoff(state, state.data.get('stop_reason') or 'model_limit')
        # Closing pending reviews can change memory without another model decision.
        state._trace_decision = None
        raw_log.commit(state)
    else:
        state.save()
    _save_checkpoint(state)
    return state.data


def _start_run(state, tools, model):
    # Upgrade an unfinished legacy search only when it actually runs. Opening
    # an old handoff for inspection or replay must preserve its decisions.
    if not state.data.get('handoff_revision'):
        from .scope import initialize

        if initialize(state):
            state.save()
    direction = state.config.research_direction
    if direction.get('embedding', {}).get('provider') == 'ark':
        from .semantic_memory import strict_embedding_issue

        issue = strict_embedding_issue(direction)
        if issue:
            raise SearchConfigurationError(issue)
    # An older checkpoint may need the optional OCR reference upgrade.
    synchronize = getattr(getattr(tools, 'sources', None), 'synchronize_ocr_references', None)
    model = model or LmbaseModel(state.config)
    if state.data['status'] == 'failed':
        # Only an explicit invocation resumes a failed task. Error counts are
        # diagnostic; request limits, evidence and the trace remain cumulative.
        state.trace(
            dict(
                action='retry_started',
                previous_stop_reason=state.data.get('stop_reason'),
                previous_invalid_actions=state.data.get('invalid_actions', 0),
                model_calls_used=state.data['usage']['model'],
            )
        )
    state.data.pop('embedding_pause', None)
    state.data.pop('stop_reason', None)
    state.data.pop('completed_at', None)
    state.data['status'] = 'running'
    profile = dict(
        schema=1,
        code_sha256=search_fingerprint(),
        prompt_sha256=digest(SYSTEM_PROMPT.encode()),
        config_sha256=digest(asdict(state.config)),
    )
    raw_log.record(state, 'profile', profile)
    state.trace(dict(action='trace_profile', **profile))

    return model, synchronize


def _prepare_call(state, tools):
    """Reserve the request only after the final context, including review offers, fits."""
    from .semantic_memory import enrich_context

    state._rank_trace = []
    context = prepare_context(state, tools)
    # Retrieve comparison candidates over the actual forthcoming excerpts,
    # after all existing presentation and review-budget decisions.
    context = enrich_context(state, context, model_context, len(SYSTEM_PROMPT))
    if len(SYSTEM_PROMPT) + len(model_context(context)) > state.config.max_model_context_chars:
        context = context_for(state, finalize=True)
        context = enrich_context(state, context, model_context, len(SYSTEM_PROMPT))
    if len(SYSTEM_PROMPT) + len(model_context(context)) > state.config.max_model_context_chars:
        state.data.update(status='paused', stop_reason='model_context_limit')
        return None
    if context['phase'] == 'finalize' and not state.data.get('finalization_trigger'):
        state.data['finalization_trigger'] = context['finalization_reason']
        state.trace(dict(action='finalization_started', trigger=context['finalization_reason']))
        state.save()
    try:
        state.consume('model')
    except LimitReached:
        state.data.update(status='limit', stop_reason='model_limit')
        return None

    return context


def _run_step(state, tools, model, context, pending):
    response_recorded = False
    try:
        if pending:
            # An incomplete checkpoint must fail before attributing a paid response.
            action = deepcopy(pending['action'])
            reflection = pending['reflection']
            presented_chars = pending['presented_chars']
            response_recorded = True
        else:
            raw, presented_chars = _request(state, model, context)
            response_recorded = True
            action, pending = _persist_decision(state, model, context, raw, presented_chars)
            reflection = pending['reflection']
        _execute_with_rollback(
            state,
            tools,
            context,
            action,
            reflection=reflection,
            presented_chars=presented_chars,
            classification_offer=pending.get('classification_offer', ()),
        )
    except (raw_log.RawLogError, EmbeddingUnavailable):
        raise
    except ModelIdleTimeout as exc:
        state.data.update(
            status='paused',
            stop_reason=('user_pause' if (state.root / 'pause_requested').exists() else 'model_idle_timeout'),
        )
        state.data['feedback'] = dict(error='ModelIdleTimeout', hint=str(exc))
    except LimitReached as exc:
        state.data['feedback'] = {'error': 'limit', 'kind': str(exc)}
        state.trace(
            dict(action='action_limited', model_call=state.data['usage']['model'], error=state.data['feedback'])
        )
    except Exception as exc:
        configuration_error = isinstance(exc, (SearchConfigurationError, PermissionError))
        if not configuration_error:
            state.data['invalid_actions'] = state.data.get('invalid_actions', 0) + 1
        # Error classes and validation messages, never provider/credential exceptions.
        state.data['feedback'] = {
            'error': type(exc).__name__,
            'hint': str(exc)
            if isinstance(exc, (ValueError, KeyError))
            else (
                'Execution access is denied; check external-call permission and local file access before retrying.'
                if isinstance(exc, PermissionError)
                else 'Operation failed; inspect local status'
            ),
        }
        state.trace(
            dict(
                action='action_error',
                model_call=state.data['usage']['model'],
                error=state.data['feedback'],
                recoverable=not configuration_error,
                usage=None if response_recorded else getattr(model, 'last_usage', None),
                usage_recorded_in_response=response_recorded,
                finish_reason=getattr(model, 'last_finish_reason', None),
                request_options=getattr(model, 'last_request_options', None),
            )
        )
        if configuration_error:
            state.data.update(status='failed', stop_reason='configuration_error')
    state.data.pop('pending_action', None)
    if getattr(model, 'last_request_options', None):
        state.data['last_model_request_options'] = model.last_request_options
    if (
        research_gain.enabled(state)
        and context['phase'] == 'finalize'
        and state.data['status'] == 'running'
        and response_recorded
        and (pending.get('finish_reason') if pending else getattr(model, 'last_finish_reason', None))
        == 'length'
        and not (state.root / 'pause_requested').exists()
    ):
        finalization.emergency_handoff(state, 'finalization_truncated')
    raw_log.commit(state)


def _request(state, model, context):
    started = time.monotonic()
    sizes = context_sizes(context, model_context, state=state, system=SYSTEM_PROMPT)
    state.trace(dict(action='context_size', model_call=state.data['usage']['model'], **sizes))
    state._rank_trace = state._memory_before = None
    raw, response_blob = call_model(
        state, model, context, messages=model_messages(context), token_profile=sizes['token_profile']
    )
    # A failed request or discarded oversized context never establishes a read.
    presented_chars = accept_presentation(state, context)
    state.trace(
        dict(
            action='model_response',
            response_blob=response_blob,
            usage=getattr(model, 'last_usage', None),
            finish_reason=getattr(model, 'last_finish_reason', None),
            request_options=getattr(model, 'last_request_options', None),
            model_call=state.data['usage']['model'],
            duration_seconds=round(time.monotonic() - started, 3),
        )
    )

    return raw, presented_chars


def _persist_decision(state, model, context, raw, presented_chars):
    """A paid decision survives a crash before its action is committed."""
    from .scope_schedule import bind_assignment

    try:
        action = parse_action(raw)
        if classification.batch(context) and action.get('action') not in (
            'search',
            'read_source',
            'recall',
            'finish',
        ):
            raise ValueError('Unknown model decision')
    except ValueError:
        classification.failed_attempt(state, context)
        raise
    reflection = action.pop('strategy_reflection', None) if isinstance(action, dict) else None

    action = stopping.adjust_finish(state, context, action)
    action = bind_assignment(state, context, action)
    pending = dict(
        action=deepcopy(action),
        reflection=reflection,
        decision_call=state._trace_decision,
        presented_chars=presented_chars,
        classification_offer=[classification.coordinates(r) for r in classification.batch(context)],
        finish_reason=getattr(model, 'last_finish_reason', None),
        context={
            k: deepcopy(context[k])
            for k in ('phase', 'finalization_reason', 'context_reset', 'semantic_gain_review')
            if k in context
        },
    )
    state.data['pending_action'] = pending
    state.save()

    return action, pending


def _execute_with_rollback(state, tools, context, action, **review):
    # Embedding calls in action execution occur before external search/read
    # operations. Roll back partial evidence/gain/direction mutations on
    # transport exhaustion; the paid response and vector cache survive.
    action_snapshot = deepcopy(state.data)

    try:
        _apply_decision(state, tools, context, action, **review)
    except EmbeddingUnavailable:
        diagnostic = state.data.get('semantic_memory_status')
        state.data = action_snapshot
        if diagnostic is not None:
            state.data['semantic_memory_status'] = diagnostic
        raw_log.record(state, 'action_rolled_back', {'reason': 'embedding_unavailable'})
        raise


def _apply_decision(state, tools, context, action, *, reflection, presented_chars, classification_offer):
    from .semantic_memory import offered_duplicate_targets, offered_review_ids

    sources_before = len(state.data['sources'])
    marks_before = len(state.data.get('priority_passages', []))
    pending_before = sum(r['end'] - r['start'] for r in pending_passages(state))
    state._rank_trace = [] if isinstance(action, dict) and action.get('action') == 'recall' else None
    feedback = execute_action(
        state,
        tools,
        action,
        classification_offer=classification_offer,
        semantic_review_ids=offered_review_ids(context),
        semantic_review_targets=offered_duplicate_targets(context),
    )
    action = feedback.pop('executed_action', action)
    raw_log.record(
        state,
        'action_deferred' if feedback.get('operation_deferred') else 'tool_result',
        dict(action=action, feedback=feedback),
    )
    if feedback.get('kind') == 'memory_recall':
        state.trace(
            dict(
                action='memory_recall',
                kind=feedback['type'],
                rankings=state._rank_trace,
                returned=[r['memory_id'] for r in feedback['records']],
                total=feedback['total'],
                has_more=bool(feedback['next_cursor']),
            )
        )
    state._rank_trace = None
    progress_feedback = dict(
        feedback,
        progress=dict(
            feedback.get('progress', {}),
            new_chars=feedback.get('progress', {}).get('new_chars', 0) + presented_chars,
        ),
    )
    deferred = feedback.get('operation_deferred', False)
    if reflexion.active(context):
        reflexion.record(state, context['context_reset'], reflection, action, deferred=deferred)
    record_progress(
        state,
        'review_passages' if deferred else action['action'],
        progress_feedback,
        new_sources=len(state.data['sources']) - sources_before,
        new_marks=len(state.data.get('priority_passages', [])) - marks_before,
        reviewed_chars=max(0, pending_before - sum(r['end'] - r['start'] for r in pending_passages(state))),
    )
    state.data['invalid_actions'] = 0
    if not deferred:
        state.data.setdefault('actions', []).append(action)
    state.data['feedback'] = feedback
    state.trace(
        dict(
            action='action_deferred' if deferred else 'action_completed',
            model_call=state.data['usage']['model'],
            action_sha256=None if deferred else action_fingerprint(action, feedback),
            operation=action['action'],
            sample_count=feedback.get('sample_count'),
        )
    )


def _save_checkpoint(state):
    write_json(
        state.run_dir / 'checkpoint.json',
        dict(
            status=state.data['status'],
            stop_reason=state.data.get('stop_reason'),
            termination_trigger=state.data.get('termination_trigger'),
            finalization_trigger=state.data.get('finalization_trigger'),
            usage=state.data['usage'],
            read_sources=state.data['read_sources'],
            feedback=state.data.get('feedback'),
            handoff_created=(state.run_dir / 'builder_input.json').exists(),
            pending_action=bool(state.data.get('pending_action')),
            embedding_pause=state.data.get('embedding_pause'),
            review_required=True,
        ),
    )
