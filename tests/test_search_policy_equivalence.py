"""Characterize the original policy at boundaries shared by multiple ledgers."""

from types import SimpleNamespace

from finmy.search import (
    decision_policy,
    research_direction,
    research_gain,
    research_path,
    review,
)


def _state(events):
    options = {
        'enabled': True,
        'version': 'v2',
        'substantive_gain': True,
        'question_driven': True,
    }
    return SimpleNamespace(
        config=SimpleNamespace(research_direction=options),
        data={
            'usage': {'model': 3},
            'sources': {},
            'priority_passages': [],
            'fact_checks': [],
        },
        trace=events.append,
        save=lambda: events.append({'action': 'save'}),
    )


def test_delayed_gain_credits_first_reader_once_after_switch_and_rename():
    events = []
    state = _state(events)
    claim = {
        'source_id': 's',
        'version': 'v',
        'block': 0,
        'start': 5,
        'end': 15,
        'kind': 'new',
        'detail': 'Payment date',
    }

    def direction(call, question):
        attempt = {
            'call': call,
            'operation': 'read_source',
            'ranges': [['s', 'v', 0, 5, 15]],
            'question': question,
        }
        return {
            'attempts': [attempt],
            'status': 'active',
            'gains': 0,
            'consecutive_no_gain': 0,
        }

    # Insertion order disagrees with execution order, as after restoring a sorted checkpoint.
    state.data['research_directions'] = {
        'B': direction(2, 'paid'),
        'A': direction(1, 'pledged'),
    }
    state.data['active_research_direction'] = 'B'
    state.data['substantive_progress'] = {'semantic_pending': [{'claim': claim}]}
    research_direction.reconcile(state)
    assert not events
    state.data['substantive_progress'] = {'history': [{'call': 3, 'accepted': [claim]}]}
    research_direction.reconcile(state)
    research_direction.reconcile(state)

    assert state.data['active_research_direction'] == 'B'
    assert [(rid, a['outcome']) for rid, a in research_path.attempts(state)] == [
        ('A', 'gain'),
        ('B', 'no_gain'),
    ]
    assert [(e['direction_id'], e['origin_call'], e['gain_ids']) for e in events] == [
        ('A', 1, ['G-000003-001']),
        ('B', 2, []),
    ]
    assert decision_policy._question_activity(
        state, {'question': 'promise', 'replaces': ['pledged']}
    ) == (1, 0)
    assert decision_policy._question_activity(
        state, {'question': 'payment', 'replaces': ['paid']}
    ) == (1, 1)


def test_replayed_gain_review_does_not_advance_stall_or_save_twice():
    events = []
    state = _state(events)
    for call in range(1, 7):
        state.data['usage']['model'] = call
        row = research_gain.review(state, [], [])
        assert research_gain.review(state, [], []) == row
        assert row['consecutive_no_gain'] == call
        assert research_gain.stalled(state) == (call == 6)
    assert [e['action'] for e in events] == ['substantive_progress', 'save'] * 6


def test_recovery_search_consumes_only_first_eligible_case_on_same_gap():
    events = []
    state = _state(events)
    cases = [
        {
            'gap': 'missing',
            'question': 'payment',
            'search_attempts': [],
            'status': 'pending',
        }
        for _ in range(3)
    ]
    cases[0]['search_attempts'].append({'call': 1})
    state.data['source_recovery'] = {'cases': cases}
    action = {'action': 'search', 'gap': 'missing', 'query': 'payment record'}
    review.record_source_recovery(state, action, {'operation_deferred': True})
    assert not events
    review.record_source_recovery(state, action, {'source_ids': []})
    assert events == [{'action': 'save'}]
    assert [len(case['search_attempts']) for case in cases] == [1, 1, 0]
    assert cases[1]['status'] == 'failed'
    assert cases[2]['status'] == 'pending'
