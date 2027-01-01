"""One task-level reorientation per substantive-stall episode.

Only the model-facing projection changes. The authoritative evidence, gain,
question, path and usage ledgers are neither cleared nor rewritten.
"""
from copy import deepcopy

from .policy_limits import MAX_REFLECTION_CHARS as MAX_REFLECTION_CHARS
from .policy_limits import REFLECTION_TRIGGER as TRIGGER


def mode(state):
    opts = getattr(state.config, 'research_direction', {})
    if (getattr(state.config, 'memory_mode', 'tiered') == 'tiered'
            and opts.get('enabled', False) and opts.get('version') == 'v2'
            and opts.get('substantive_gain', False) and opts.get('question_driven', False)):
        return opts.get('context_reset', 'off')
    return 'off'


def _brief(action):
    """Record intent/location, not original text or evidence decisions."""
    result = {}
    for key in ('action', 'operation', 'question', 'query', 'source', 'source_id', 'outcome'):
        value = action.get(key)
        if isinstance(value, str) and value:
            result[key] = value[:180] if key in ('question', 'query') else value[:240]
    if isinstance(action.get('location'), dict):
        result['location'] = {k:v for k,v in action['location'].items()
                              if k in ('block', 'offset') and type(v) is int}
    if type(action.get('call')) is int:
        result['call'] = action['call']
    if type(action.get('new_chars')) is int:
        result['new_chars'] = action['new_chars']
    return result


def offer(state, *, finalizing=False):
    """Read-only offer: rebuilding a view does not consume a reset."""
    policy = mode(state)
    if policy not in ('reset', 'reflexion') or finalizing or state.data.get('finalization_trigger'):
        return None
    progress = state.data.get('substantive_progress', {})
    count = progress.get('consecutive_no_gain', 0)
    if count < TRIGGER:
        return None
    # One stable episode ID even if requests fail or context is rebuilt.
    last_gain = max((r['call'] for r in progress.get('history', []) if r.get('accepted')), default=0)
    if any(r.get('last_gain_call') == last_gain for r in state.data.get('research_resets', [])):
        return None
    attempts = sorted((a for r in state.data.get('research_directions', {}).values()
                       for a in r.get('attempts', []) if a.get('call', 0) >= last_gain),
                      key=lambda a: a['call'])[-TRIGGER:]
    recent = []
    for a in attempts:
        row = _brief(a)
        row.setdefault('outcome', 'awaiting_review')
        recent.append(row)
    instruction = ('Reorient once using the original task, established knowledge and unresolved questions. '
                   'Recent attempts and their outcomes are navigation history, not proof of absence. '
                   'Review all offered originals and pending comparisons normally. Choose one ordinary action. '
                   'The previous path remains available if a concrete new lead justifies it.')
    if policy == 'reflexion':
        instruction += (' In the same action object, include strategy_reflection: a brief explanation '
                        'of why recent research has stalled and what change of approach or concrete '
                        'new lead makes the next action worthwhile for the whole task (at most 500 characters). '
                        'This is a strategy note, not a factual conclusion or new gain.')
    return dict(mode=policy, last_gain_call=last_gain, consecutive_no_gain=count,
                recent_attempts=recent, instruction=instruction)


def active(context):
    return context.get('phase') == 'research' and bool(context.get('context_reset'))


def reset_workspace(workspace):
    """Decenter the active question without inventing or deferring questions."""
    if workspace is None:
        return None
    result = deepcopy(workspace)
    result['goal'] = dict(question=None, objective='Reconsider the original task and open questions')
    result['progress'].pop('supported_questions', None)
    # The reset offer carries a compact recent-attempt record. The full path
    # ledger remains available by recall, and all ordinary guards stay active.
    result['frontier'].pop('paths', None)
    return result


def keep_feedback(feedback):
    """Explicit recall, failures and review obligations must survive the reset."""
    return bool(isinstance(feedback, dict) and (feedback.get('error')
                or feedback.get('operation_deferred')
                or feedback.get('kind') in ('memory_recall', 'pending_evidence', 'research_actions_rejected')))


def notes(state):
    if mode(state) != 'reflexion':
        return []
    rows = [r for r in state.data.get('research_resets', []) if r.get('strategy_reflection')]
    return [dict(call=r['call'], strategy_reflection=r['strategy_reflection'],
                 executed_action=deepcopy(r['action']) if r['executed'] else None,
                 note='Earlier strategy advice; reassess against current evidence and gaps.') for r in rows[-2:]]


def record(state, reset, reflection, action, *, deferred=False):
    """Persist a completed response's actual reset once, even if it was deferred.

    The caller passes the offer from the context actually sent, not a freshly
    derived offer (a gain may have been accepted during this response).
    An omitted or malformed note never invalidates evidence or a tool action.
    """
    if not reset or reset.get('mode') != mode(state):
        return None
    rows = state.data.setdefault('research_resets', [])
    if any(r['last_gain_call'] == reset['last_gain_call'] for r in rows):
        return None
    row = dict(last_gain_call=reset['last_gain_call'], call=state.data['usage']['model'],
               mode=reset['mode'], consecutive_no_gain=reset['consecutive_no_gain'],
               recent_attempts=deepcopy(reset['recent_attempts']), action=_brief(action),
               executed=not deferred)
    if reset['mode'] == 'reflexion':
        if isinstance(reflection, str) and reflection.strip() and len(reflection.strip()) <= MAX_REFLECTION_CHARS:
            row['strategy_reflection'] = reflection.strip()
            row['reflection_status'] = 'recorded'
        else:
            row['reflection_status'] = 'omitted' if reflection is None else 'invalid'
    rows.append(row)
    state.trace(dict(action='context_reset_decision', model_call=row['call'], reset=deepcopy(row)))
    return row
