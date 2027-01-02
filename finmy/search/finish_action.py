"""Finish intent, review gates and publication of current or legacy selections."""

import json

from .evidence import source_pool
from .handoff import assemble, prepare_complete_sources, save_handoff
from .inspection import require_decisions
from .stopping import pending_review_available, source_recovery_steps


def finish(state, action, *, derive_input):
    """Run the existing gates in order. Deferred finishes keep their proposed gaps."""
    if action.get('reason') not in {'supported', 'low_gain', 'insufficient'}:
        raise ValueError('Finish requires an explicit stop reason')
    if not isinstance(action.get('gaps'), list) or any(not isinstance(g, str) for g in action['gaps']):
        raise ValueError('Finish needs gap strings')
    if ('source_ids' in action) == ('selections' in action):
        raise ValueError('Finish needs source_ids (or legacy selections), not both')
    # Keep proposed wording even when the pending-passage gate defers this finish;
    # the reserved finalization context must still be able to check its originals.
    state.data['proposed_gap_notes'] = list(action['gaps'])
    from .source_recovery import record_lead_decisions, require_source_leads

    if 'source_lead_decisions' in action:
        record_lead_decisions(state, action['source_lead_decisions'])
    feedback = require_decisions(state, action)
    if feedback:
        return feedback
    if state.data['task'].get('catalog', {}).get('kind') == 'person_event':
        review = action.get('person_evidence')
        if (
            isinstance(review, dict)
            and {'status', 'detail'} <= set(review) <= {'status', 'detail', 'questions'}
            and review['status'] in {'supported', 'limited', 'unattempted'}
            and isinstance(review['detail'], str)
            and review['detail'].strip()
            and (
                'questions' not in review
                or isinstance(review['questions'], list)
                and all(isinstance(q, str) and q.strip() for q in review['questions'])
            )
        ):
            state.data['person_evidence'] = dict(review)
        else:
            state.data['person_evidence'] = dict(
                status='not_assessed',
                detail='The model did not provide a valid personal-evidence assessment; review required.',
            )
    from .review import finish_review

    if not state.data.get('finalization_trigger') and pending_review_available(state):
        return dict(
            kind='pending_evidence_review',
            operation_deferred=True,
            hint='Settle offered semantic reviews before finishing. '
            'Pending work has a bounded review allowance; it is not substantive gain.',
        )
    from .scope import coverage
    from .scope_schedule import schedule

    scoped = coverage(state)
    plan = schedule(state, scoped)
    if not plan or plan.eligible:
        feedback = require_source_leads(state)
        if feedback:
            if plan:
                for step in feedback['next_steps']:
                    step['question'] = plan.questions[plan.eligible[0]]
            return feedback
    # An untried secondary question can use the single existing recovery window.
    # It does not change which requirements are mandatory for publication.
    ready = scoped and scoped['ready'] and not (plan and plan.untried)
    steps = [] if ready or (plan and not plan.eligible) else source_recovery_steps(state, prepare=True)
    if steps:
        return dict(
            kind='source_recovery_pending',
            operation_deferred=True,
            next_steps=steps,
            hint='Use ordinary search/read_source to complete the remaining source recovery attempts. '
            'Keep the supplied gap/question; judge returned originals through the existing evidence review.',
        )
    finish_review(state, action)

    return _publish(state, action, derive_input)


def _publish(state, action, derive_input):
    from .review import review_before_finish

    if 'source_ids' in action:
        retained, review = source_pool(state, action['source_ids'], action.get('source_exclusions'))
        _, complete = prepare_complete_sources(
            state, retained, gaps=action['gaps'], reason=action['reason'], source_review=review
        )
        payload, selection = derive_input(state, complete)
        feedback = review_before_finish(
            state, selection.get('delivery_issues', []), gaps=selection['gaps'], selected=selection['selected']
        )
        if feedback:
            return feedback
        if selection.get('delivery_issues') or selection['reason'] != action['reason']:
            action['reason_detail'] = (
                'Some requested support remains unresolved; see fact_checks, person_evidence and gaps.'
            )
        action['reason'], action['gaps'] = selection['reason'], selection['gaps']
        save_handoff(state, complete, payload, selection)
        state.trace(dict(action='source_retention', **review))
    else:
        # Existing explicit callers and historical span-based handoffs remain readable.
        if 'source_exclusions' in action:
            raise ValueError('source_exclusions applies to source_ids, not legacy selections')
        if not isinstance(action['selections'], list):
            raise ValueError('Legacy selections must be a list')
        payload = assemble(state, action['selections'], gaps=action['gaps'], reason=action['reason'])
        if state.data.get('scope_contract'):
            from .scope import annotate

            selection = json.loads((state.run_dir / 'selection.json').read_text(encoding='utf-8'))
            annotate(state, selection, payload)
            action['reason'], action['gaps'] = selection['reason'], selection['gaps']
    state.data.update(
        status='finished' if payload['samples'] and action['reason'] != 'insufficient' else 'insufficient',
        stop_reason=action['reason'],
        termination_trigger=state.data.get('finalization_trigger') or 'model_decision',
    )
    # Accept an older model spelling without replacing the controlled stop reason.
    detail = action.get('reason_detail') or action.get('finalization_reason')
    if detail:
        state.data['stop_detail'] = detail
    return dict(
        sample_count=len(payload['samples']),
        gaps=action['gaps'],
        handoff=str(state.run_dir / 'builder_input.json'),
    )
