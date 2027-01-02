"""Decide when to finalize. Only resume_research opens a recovery window."""

from dataclasses import dataclass

from . import decision_policy, research_gain
from .policy_limits import NO_PROGRESS_LIMIT, SOFT_FINALIZATION, finalization_reserve
from .scope_schedule import schedule


def pending_review_available(state):
    """Pending judgments get a bounded opportunity, never substantive credit."""
    ledger = state.data.get('substantive_progress', {})
    return (
        research_gain.enabled(state)
        and state.data['usage']['model'] < state.config.max_model_calls - finalization_reserve(state.config)
        and not (state.root / 'pause_requested').exists()
        and not research_gain.stalled(state)
        and bool(ledger.get('semantic_pending'))
    )


def source_recovery_steps(state, *, prepare=False):
    """Use existing research actions while preserving hard limits and finish reserve."""
    from .source_recovery import prepare_source_recovery, recovery_steps

    trigger = state.data.get('finalization_trigger')
    if (
        (trigger and trigger not in SOFT_FINALIZATION)
        or state.config.max_model_calls - state.data['usage']['model'] <= finalization_reserve(state.config)
        or (state.root / 'pause_requested').exists()
    ):
        return []
    if prepare:
        prepare_source_recovery(state)
    return recovery_steps(state)


@dataclass(frozen=True)
class Decision:
    remaining_model: int
    gain_enabled: bool
    reason: str | None
    recovery_steps: list[dict]

    @property
    def finalizing(self) -> bool:
        return bool(self.reason)


def _stop_reason(state, remaining_model, gain_enabled, finalize):
    """Determine the trigger before considering the recovery window."""
    stalled = (
        not gain_enabled
        and state.data.get('research_progress', {}).get('consecutive_no_gain', 0) >= NO_PROGRESS_LIMIT
    )
    substantive_stall = gain_enabled and research_gain.stalled(state)
    finalization_reason = state.data.get('finalization_trigger')
    if not finalization_reason:
        if remaining_model <= finalization_reserve(state.config):
            finalization_reason = 'model_call_budget'
        elif substantive_stall:
            finalization_reason = 'substantive_stall'
        elif decision_policy.stop(state):
            finalization_reason = 'research_path_stall'
        elif stalled:
            finalization_reason = 'no_reading_progress'
        else:
            finalization_reason = 'context_limit' if finalize else None
    return finalization_reason


def evaluate(state, *, finalize=False) -> Decision:
    """The saved trigger and hard budget have priority over soft stops."""
    remaining_model = state.config.max_model_calls - state.data['usage']['model']
    gain_enabled = research_gain.enabled(state)
    finalization_reason = _stop_reason(state, remaining_model, gain_enabled, finalize)
    if not finalization_reason or finalization_reason in SOFT_FINALIZATION:
        plan = schedule(state)
        if plan and plan.closed and not pending_review_available(state):
            # A finish call still sees and classifies the last acquired passages.
            # Neither a soft recovery nor a renamed gap can renew the allowance.
            return Decision(remaining_model, gain_enabled, 'scope_research_closed', [])
    recovery_steps = source_recovery_steps(state)
    if finalization_reason in SOFT_FINALIZATION and (recovery_steps or pending_review_available(state)):
        finalization_reason = 'context_limit' if finalize else None

    return Decision(remaining_model, gain_enabled, finalization_reason, recovery_steps)


def resume_research(state, context) -> bool:
    if context.get('finalization_reason') == 'scope_research_closed':
        return False
    if (
        context.get('finalization_reason') in SOFT_FINALIZATION
        or state.data.get('finalization_trigger') in SOFT_FINALIZATION
    ):
        steps = source_recovery_steps(state, prepare=True)
        if steps or pending_review_available(state):
            # A saved soft stop can resume this one bounded recovery window.
            # Its counters remain intact; hard budgets and context limits win.
            trigger = state.data.pop('finalization_trigger', None)
            if trigger:
                state.trace(dict(action='source_recovery_resumed', previous_trigger=trigger))
                state.save()

            return True
    return False


_STOP_GAPS = {
    'substantive_stall': (
        'Research stopped after repeated decisions without a substantive evidence gain; '
        'remaining gaps are not certified complete.'
    ),
    'research_path_stall': (
        'Research stopped after repeated inadmissible research actions; unresolved directions remain open.'
    ),
    'no_reading_progress': (
        'Research stopped after repeated operations added no new originals, candidates or '
        'validated priority marks; remaining leads are not certified complete.'
    ),
}


def adjust_finish(state, context, action):
    """A deterministic stagnation stop must not become a completeness claim."""
    reason = context['finalization_reason']
    if reason not in _STOP_GAPS or not isinstance(action, dict) or action.get('action') != 'finish':
        return action
    if action.get('reason') == 'supported':
        action = dict(action, reason='low_gain')
        state.trace(
            dict(action='stop_reason_adjusted', previous='supported', reason='low_gain', trigger=reason)
        )
    state.data['termination_trigger'] = reason
    if isinstance(action.get('gaps'), list):
        action = dict(action, gaps=action['gaps'] + [_STOP_GAPS[reason]])
    return action
