"""Observable admission order, recovery receipts and stop precedence."""

from types import SimpleNamespace

import pytest

from finmy.search import decision_policy as policy, source_recovery, stopping
from finmy.search.policy_limits import PATH_STALL, REJECTION_LIMIT
from finmy.search.state import SearchConfig


@pytest.fixture
def state(tmp_path):
    events = []
    config = SearchConfig(
        research_direction=dict(enabled=True, version='v2', substantive_gain=True, question_driven=True)
    )
    history = [
        dict(call=i, operation='search', query='annual report', outcome='no_gain')
        for i in range(1, PATH_STALL + 1)
    ]
    return SimpleNamespace(
        config=config,
        root=tmp_path,
        data=dict(
            usage=dict(model=PATH_STALL + 1, search=0),
            sources={},
            read_sources=[],
            research_directions={'R': dict(attempts=history)},
        ),
        events=events,
        trace=lambda event: events.append(event['action']),
        save=lambda: events.append('save'),
    )


def test_fallback_is_lazy_and_inherits_primary_review_only_if_selected(state):
    review = [{'question': 'When?'}]
    primary = dict(action='search', query='new filing', fact_checks=review)
    unused = dict(action='search', query='other', fact_checks=[])
    proposals = policy.Proposals(state, dict(primary, fallback_action=unused))
    assert policy.choose(state, primary, proposals=proposals) == (primary, None)
    assert proposals.rejected == [] and state.events == []

    fallback = dict(action='search', query='other')
    action = dict(primary, query='annual report', fallback_action=fallback)
    chosen, feedback = policy.choose(state, action)
    assert chosen == dict(fallback, fact_checks=review) and feedback is None
    assert chosen['fact_checks'] is review and 'fact_checks' not in fallback
    assert state.events == ['path_rejection_recorded', 'save', 'research_action_selected']
    assert 'research_policy_rejections' not in state.data


def test_shared_path_counts_once_but_traces_both_proposals(state):
    primary = dict(action='search', query='annual report')
    _, feedback = policy.choose(state, dict(primary, fallback_action=primary))
    assert [r['candidate'] for r in feedback['rejected']] == ['primary', 'fallback']
    assert [r['cumulative_rejections'] for r in feedback['rejected']] == [1, 1]
    assert feedback['consecutive_rejections'] == 1
    assert state.events == ['path_rejection_recorded', 'save'] * 2 + ['research_actions_rejected', 'save']


def test_argument_error_then_exhausted_budget_is_not_repair_only(state):
    state.data['usage']['search'] = state.config.max_search_requests
    fallback = dict(action='search', query='filing', gap='missing date')
    _, feedback = policy.choose(state, dict(action='search', fallback_action=fallback))
    assert [r['kind'] for r in feedback['rejected']] == ['invalid_arguments', 'budget_exhausted']
    assert 'repair_only' not in feedback and feedback['consecutive_rejections'] == 0
    assert state.events == ['research_actions_rejected', 'save']


def test_read_touching_only_the_end_of_a_target_spends_no_attempt(state):
    state.data['sources']['s'] = dict(version='v')
    candidate = dict(source_id='s', version='v', ranges=[dict(block=1, start=3, end=8)])
    case = dict(question='date', gap='date', candidates=[candidate], read_attempts=[])
    state.data['source_recovery'] = dict(cases=[case])
    action = dict(action='read_source', source='s', question='date')
    span = dict(block=1, start=8, end=10)
    result = dict(status='failed', spans=[span])
    source_recovery.record_source_recovery(state, action, result)
    assert case['read_attempts'] == [] and state.events == []
    span['start'] = 7
    source_recovery.record_source_recovery(state, action, result)
    assert len(case['read_attempts']) == 1 and candidate['status'] == 'failed'
    assert state.events == ['save']


def test_soft_stop_can_yield_to_recovery_but_context_and_budget_win(state, monkeypatch):
    state.data['research_policy_rejections'] = REJECTION_LIMIT
    steps = [dict(remedy='search')]
    monkeypatch.setattr(source_recovery, 'recovery_steps', lambda st: steps)
    assert stopping.evaluate(state) == stopping.Decision(
        state.config.max_model_calls - state.data['usage']['model'], True, None, steps
    )
    assert stopping.evaluate(state, finalize=True).reason == 'context_limit'
    state.data['usage']['model'] = state.config.max_model_calls - 1
    assert stopping.evaluate(state) == stopping.Decision(1, True, 'model_call_budget', [])
    state.data['finalization_trigger'] = 'context_limit'
    assert stopping.evaluate(state).reason == 'context_limit'
    assert state.events == []
