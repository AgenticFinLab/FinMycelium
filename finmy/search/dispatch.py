"""Review the previous evidence, then validate and dispatch at most one action."""

from . import decision_policy, finalization, research_gain, tool_contract
from . import research_direction as directions
from .finish_action import finish
from .inspection import pending_passages, require_decisions, unpresented_passages
from .memory import recall_memory
from .protocol import normalize_read_cursor
from .source_recovery import record_source_recovery, recovery_steps


def execute(
    state,
    tools,
    action,
    *,
    semantic_review_ids,
    semantic_review_targets,
    classification_offer,
    commit_evidence,
    derive_input,
):
    if not isinstance(action, dict):
        raise ValueError('Action must be an object')
    action = dict(action)  # Derived checks must not rewrite the recorded model decision.
    gain_enabled = research_gain.enabled(state)

    action, proposals = _review(
        state,
        action,
        gain_enabled,
        semantic_review_ids,
        semantic_review_targets,
        classification_offer,
        commit_evidence,
    )
    research = action.get('action') in ('search', 'read_source')
    if decision_policy.v2(state) and research:
        return _research(state, tools, action, derive_input, proposals)
    feedback = dispatch(state, tools, action, derive_input=derive_input)
    if gain_enabled and state.data.get('status') in ('finished', 'insufficient'):
        research_gain.close_pending(state)
    return feedback


def _review(
    state,
    action,
    gain_enabled,
    semantic_review_ids,
    semantic_review_targets,
    classification_offer,
    commit_evidence,
):
    before = research_gain.snapshot(state) if gain_enabled else []
    claims = action.pop('information_gain', []) if gain_enabled else []
    semantic_reviews = action.pop('semantic_reviews', []) if gain_enabled else []
    deferrals = action.pop('defer_questions', None) if directions.question_driven(state) else None
    commit_evidence(state, action)
    decision_policy.record_deferrals(state, deferrals)
    # Gain review reads the committed marks and leaves the passage ledger unchanged.
    pending = pending_passages(state) if state.config.research_direction.get('enabled', False) else None
    proposals = None
    if gain_enabled:
        # Resolve question IDs only after committing this reply's fact checks.
        # A pending-evidence gate or a reserved finish still takes precedence.
        if (
            action.get('action') in ('search', 'read_source')
            and decision_policy.enabled(state)
            and not state.data.get('finalization_trigger')
            and not pending
        ):
            proposals = decision_policy.Proposals(state, action)
        research_gain.review(
            state,
            claims,
            before,
            semantic_reviews=semantic_reviews,
            offered_ids=semantic_review_ids,
            offered_targets=semantic_review_targets,
            classification_offer=classification_offer,
            repair_only=proposals is not None and proposals.repair_only,
            gain_recall=action.get('action') == 'recall' and action.get('type') == 'gain',
        )
        action = finalization.prepare_finish(state, action)
    if pending is not None:
        # Evidence is committed before the next tool action. Charge a mark to
        # the earlier read whose original it actually covers, not this action.
        directions.reconcile(state, pending + unpresented_passages(state))

    return action, proposals


def _research(state, tools, action, derive_input, proposals):
    if state.data.get('finalization_trigger'):
        raise ValueError('Reserved finalization call: return finish, no new research')
    if decision_policy.enabled(state):
        # Commit review exactly once, before selecting a research action.
        feedback = require_decisions(state, action)
        if feedback:
            return feedback
        selected, feedback = decision_policy.choose(state, action, proposals=proposals)
        if feedback:
            record_source_recovery(state, action, feedback)
            return feedback
        action = selected
    else:
        action = decision_policy.resolve_question(state, action)
    feedback = dispatch(state, tools, action, derive_input=derive_input)
    if not feedback.get('operation_deferred'):
        if 'requirement_id' in feedback:
            action['requirement_id'] = feedback.pop('requirement_id')
        decision_policy.reopen_question(state, action)
    if decision_policy.enabled(state) and not feedback.get('operation_deferred'):
        state.data['research_policy_rejections'] = 0
    # The run loop must account for the action actually executed, including
    # fallback research. The model_response trace links to the original proposal.
    return dict(feedback, executed_action=action)


def _validate(state, action):
    kind = action.get('action')
    allowed = ['search', 'read_source', 'finish']
    if state.config.memory_mode == 'tiered':
        allowed.append('recall')
    if not isinstance(kind, str) or kind not in allowed:
        raise ValueError('Unknown action; choose ' + ', '.join(allowed))
    if state.data.get('finalization_trigger') and kind != 'finish':
        raise ValueError('Reserved finalization call: return finish with evidence and gaps; no new search/read')
    if kind == 'read_source':
        action = normalize_read_cursor(state, action)
    fields = {'action', 'priority_passages', 'fact_checks', 'passage_exclusions'}
    if kind == 'finish':
        fields.update(
            {
                'source_ids',
                'source_exclusions',
                'selections',
                'gaps',
                'reason',
                'reason_detail',
                'finalization_reason',
                'source_lead_decisions',
                'scope_review',
                'person_evidence',
            }
        )
    else:
        rule = tool_contract.arguments(state.config, kind, follow_up=bool(state.data['usage']['search']))
        fields.update(rule['properties'])
        if kind != 'recall' and state.config.research_direction.get('enabled', False):
            fields.update({'direction_id', 'direction_label'})
    unknown = set(action) - fields
    if unknown:
        cursor_hint = (
            ' For a position read, put block/offset inside location, '
            'for example location: {"block": 0, "offset": 0}.'
            if kind == 'read_source' and unknown & {'block', 'offset'}
            else ''
        )
        raise ValueError(
            f'Unknown fields for {kind}: {", ".join(sorted(map(str, unknown)))}. '
            f'Allowed fields: {", ".join(sorted(fields))}' + cursor_hint
        )
    if kind == 'finish':
        for field in ('reason_detail', 'finalization_reason'):
            if field in action and (not isinstance(action[field], str) or not action[field].strip()):
                raise ValueError(f'{kind} {field} must be nonempty text')
    elif kind != 'recall' and not decision_policy.enabled(state):
        tool_contract.validate(rule, action)

    return action


def dispatch(state, tools, action, *, derive_input):
    action = _validate(state, action)
    kind = action['action']
    if kind != 'finish':
        feedback = require_decisions(state, action)
        if feedback:
            return feedback
        if kind == 'recall':
            # Local read-only memory; never mark a recalled original as presented.
            # The existing run loop charges the decision and no-progress budget.
            return recall_memory(state, action)
        question = action.get('question')
        known = {q for c in state.data.get('fact_checks', []) for q in [c['question'], *c.get('replaces', [])]}
        if question and question not in known and not directions.question_driven(state):
            # A concrete question named by a tool action must not disappear simply
            # because the model omitted a duplicate missing-check declaration.
            state.data.setdefault('fact_checks', []).append(
                dict(
                    question=question,
                    status='missing',
                    source_ids=[],
                    detail='This question is being investigated; original support is not yet established.',
                )
            )
    if kind == 'search':
        result = directions.execute_research(
            state,
            action,
            lambda: tools.search(action['query'], provider_queries=action.get('provider_queries')),
        )
        record_source_recovery(state, action, result)
        return result
    if kind == 'read_source':
        mode = action.get('reading_mode', 'auto')
        options = {'reading_mode': mode} if state.config.adaptive_reading.get('enabled', False) else {}
        # The read changes which cursor is offered next. Keep the pre-read targets.
        offered = recovery_steps(state) if state.data.get('source_recovery') else ()
        result = directions.execute_research(
            state,
            action,
            lambda: tools.read_source(
                action['source'],
                action.get('location'),
                query=action.get('query'),
                agent_feedback=True,
                question=action.get('question'),
                **options,
            ),
        )
        record_source_recovery(state, action, result, offered=offered)
        return result

    return finish(state, action, derive_input=derive_input)
