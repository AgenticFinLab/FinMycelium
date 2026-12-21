"""Offline tests of one-shot context reorientation and durable strategy notes."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from finmy.search import reflexion


def make_state(policy='reflexion', count=3):
    config = SimpleNamespace(memory_mode='tiered', research_direction=dict(
        enabled=True, version='v2', substantive_gain=True,
        question_driven=True, context_reset=policy))
    data = dict(usage={'model': 12, 'search': 2},
                substantive_progress=dict(consecutive_no_gain=count,
                    history=[dict(call=9, accepted=[{'kind': 'new'}])]),
                research_directions={'R-a': dict(attempts=[
                    dict(call=10+i, operation='read_source', source_id='s',
                         query='local question', outcome='no_gain') for i in range(3)])},
                fact_checks=[{'question': 'global gap', 'status': 'missing'}],
                priority_passages=[{'source_id': 's', 'block': 0}])
    traces = []
    return SimpleNamespace(config=config, data=data, trace=traces.append, traces=traces)


@pytest.mark.parametrize('count', [0, 1, 2])
def test_trigger_at_three_reviews(count):
    assert reflexion.offer(make_state(count=count)) is None


def test_offer_is_pure_and_one_per_episode():
    state = make_state()
    before = deepcopy(state.data)
    offer = reflexion.offer(state)
    assert offer == reflexion.offer(state)
    assert offer['last_gain_call'] == 9
    assert len(offer['recent_attempts']) == 3
    assert state.data == before
    state.data['usage']['model'] = 13
    note = 'Try a different unresolved part of the event with a fresh query.'
    row = reflexion.record(state, offer, note, {'action': 'search', 'query': 'global gap'})
    assert row['reflection_status'] == 'recorded'
    assert row['executed']
    assert reflexion.offer(state) is None
    assert reflexion.record(state, offer, note, {'action': 'search'}) is None
    assert len(state.data['research_resets']) == len(state.traces) == 1
    assert reflexion.notes(state)[0]['strategy_reflection'] == note
    for field in ('substantive_progress', 'fact_checks', 'priority_passages', 'research_directions'):
        assert state.data[field] == before[field]
    assert state.data['usage']['search'] == 2


def test_same_response_gain_preserves_episode_identity():
    state = make_state()
    offer = reflexion.offer(state)
    # A review in the reset response can itself earn a gain.
    state.data['usage']['model'] = 13
    progress = state.data['substantive_progress']
    progress['history'].append(dict(call=13, accepted=[{'kind': 'strengthening'}]))
    progress['consecutive_no_gain'] = 0
    assert reflexion.record(state, offer, 'Change focus.', {'action': 'search'})['last_gain_call'] == 9
    assert reflexion.offer(state) is None
    progress['consecutive_no_gain'] = 3
    assert reflexion.offer(state)['last_gain_call'] == 13


@pytest.mark.parametrize('policy', ['off', 'legacy', None])
def test_off_and_saved_legacy_config(policy):
    state = make_state()
    if policy is None:
        state.config.research_direction.pop('context_reset')
    else:
        state.config.research_direction['context_reset'] = policy
    assert reflexion.offer(state) is None
    assert not reflexion.notes(state)


@pytest.mark.parametrize('gate,value', [('enabled', False), ('question_driven', False),
                                        ('substantive_gain', False), ('version', 'v1')])
def test_existing_policy_gates(gate, value):
    state = make_state()
    state.config.research_direction[gate] = value
    assert reflexion.offer(state) is None


def test_finalization_and_legacy_memory_take_precedence():
    state = make_state()
    assert reflexion.offer(state, finalizing=True) is None
    state.data['finalization_trigger'] = 'substantive_stall'
    assert reflexion.offer(state) is None
    del state.data['finalization_trigger']
    state.config.memory_mode = 'legacy'
    assert reflexion.offer(state) is None
    assert not reflexion.active({'phase': 'finalize', 'context_reset': {'mode': 'reflexion'}})


@pytest.mark.parametrize('value,status', [(None, 'omitted'), ('', 'invalid'),
                                          (['bad'], 'invalid'), ('x'*501, 'invalid')])
def test_invalid_reflection_does_not_block_action(value, status):
    state = make_state()
    row = reflexion.record(state, reflexion.offer(state), value, {'action': 'read_source'}, deferred=True)
    assert row['reflection_status'] == status
    assert not row['executed']
    assert reflexion.offer(state) is None
    assert reflexion.notes(state) == []


def test_reset_only_control_has_no_reflection():
    state = make_state('reset')
    offer = reflexion.offer(state)
    assert 'strategy_reflection' not in offer['instruction']
    row = reflexion.record(state, offer, 'Ignore in reset-only arm.', {'action': 'search'})
    assert 'strategy_reflection' not in row
    assert reflexion.notes(state) == []


def test_workspace_keeps_global_frontier_and_review_status():
    workspace = dict(goal={'question': 'local', 'objective': 'old'},
        progress={'supported_questions': ['a'], 'accepted': 5},
        frontier={'paths': ['local path'], 'open_questions': [{'question_id': 'q'}],
                  'deferred_questions': [{'question_id': 'r'}]})
    before = deepcopy(workspace)
    view = reflexion.reset_workspace(workspace)
    assert view['goal']['question'] is None
    assert view['progress']['accepted'] == 5
    assert view['frontier']['open_questions'] == before['frontier']['open_questions']
    assert view['frontier']['deferred_questions'] == before['frontier']['deferred_questions']
    assert 'paths' not in view['frontier']
    assert workspace == before


@pytest.mark.parametrize('feedback', [{'error': 'bad input'}, {'kind': 'memory_recall'},
                                        {'operation_deferred': True}, {'kind': 'pending_evidence'}])
def test_error_and_recall_feedback_survives(feedback):
    assert reflexion.keep_feedback(feedback)


def test_ordinary_tool_feedback_can_be_reprojected():
    assert not reflexion.keep_feedback({'kind': 'read_source', 'source_id': 's'})


def test_integration_global_memory_projection(monkeypatch):
    """Exercise the production projector with the existing offline memory fixtures."""
    from test_search_memory import make_state as memory_state, make_context, project
    from finmy.search.memory import fact_memory_id
    from finmy.search import structural_memory

    state = memory_state(n=8, m=9)
    state.config.memory_mode = 'tiered'
    state.config.research_direction = dict(enabled=True, version='v2', question_driven=True,
                                           substantive_gain=True, hybrid_memory=True,
                                           context_reset='reflexion')
    state.data['substantive_progress'] = dict(consecutive_no_gain=3, history=[])
    context = make_context(state)
    context['context_reset'] = reflexion.offer(state)
    open_checks = [c for c in state.data['fact_checks'] if c['status'] != 'supported']
    context['research_workspace'] = dict(goal={'question': 'old local question'},
        progress={'supported_questions': []}, frontier={
            'open_questions': [{'question_id': fact_memory_id(c['question'])} for c in open_checks],
            'deferred_questions': [], 'paths': []})
    context['feedback'] = {'kind': 'read_source', 'source_id': 's-0000'}
    context['prior_actions'] = [{'action': 'read_source', 'query': 'old local query'}]
    context['search_attempts'] = [{'query': 'old local query'}]
    context['evidence_feedback'] = {'error': 'review diagnostic'}
    queued = [{'source_id': 's-0007'}]
    before = deepcopy(state.data)
    monkeypatch.setattr(structural_memory, 'rank', lambda *a, **k: pytest.fail('Reset used optional semantic recall'))
    hot = project(state, context, queued=queued)
    assert hot['research_workspace']['goal']['question'] is None
    assert hot['memory_view']['retrieval_mode'] == 'task_scope_reset'
    assert hot['sources'][0]['source_id'] == 's-0007'
    assert 'feedback' not in hot and 'prior_actions' not in hot and 'search_attempts' not in hot
    assert hot['evidence_feedback'] == context['evidence_feedback']
    assert {fact_memory_id(c['question']) for c in open_checks} <= {r['memory_id'] for r in hot['fact_checks']}
    assert state.data == before
