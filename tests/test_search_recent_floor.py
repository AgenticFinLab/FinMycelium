"""Offline tests of action history under the shared tiered-memory limit."""
from copy import deepcopy

import pytest

from finmy.search.memory import fact_memory_id
from test_search_memory import make_context, make_state, project, serialize


def history_fixture(n=1, *, phase='research'):
    state = make_state(n, n)
    state.data['actions'] = [
        dict(action='search', query='first'),
        dict(action='search', query='second'),
        dict(action='read_source', source='s-0000', query='third'),
        dict(action='read_source', source='s-0000', location=dict(block=1, offset=4)),
    ]
    context = make_context(state, phase=phase)
    context.update(
        research_workspace=dict(goal=dict(question='Orion'), progress=dict(accepted=1), frontier={}),
        prior_actions=deepcopy(state.data['actions']),
        search_attempts=[dict(query='first'), dict(query='second')],
        feedback=dict(source_id='s-0000', progress=dict(new_chars=87)),
        evidence_feedback=dict(rejected=['Review the coordinates.']))
    return state, context


def test_pressure_keeps_one_operation_after_queued_carrier_and_feedback():
    state, context = history_fixture(40)
    context['prior_actions'][-2]['gap'] = 'older reason ' * 200
    context['prior_actions'][-1]['gap'] = 'latest purpose ' * 25
    state.data['actions'] = deepcopy(context['prior_actions'])
    before = deepcopy((state.data, context))
    queued = [dict(source_id='s-0039')] * 2
    hot = project(state, context, queued=queued, max_chars=20_000, reserve_chars=0)
    report = hot['memory_view']
    assert report['source_visible'] < report['source_total']
    assert report['base_after_chars'] == 14_000 + len(serialize(hot)) <= report['base_limit_chars']
    assert [row['source_id'] for row in hot['sources']].count('s-0039') == 1
    assert hot['sources'][0]['source_id'] == 's-0039'
    assert hot['sources'][0]['version'] == 'a' * 64
    assert hot['prior_actions'] == context['prior_actions'][-1:]
    assert hot['research_workspace'] == context['research_workspace']
    assert hot['feedback'] == context['feedback']
    assert hot['evidence_feedback'] == context['evidence_feedback']
    assert (state.data, context) == before


def test_long_source_queue_does_not_displace_the_last_action():
    state, context = history_fixture(40)
    queued = [dict(source_id=s['source_id']) for s in context['sources']]
    hot = project(state, context, queued=queued, max_chars=20_000, reserve_chars=0)
    assert hot['sources'][0]['source_id'] == queued[0]['source_id']
    assert hot['prior_actions'] == context['prior_actions'][-1:]


def test_roomy_view_restores_three_in_order_once():
    state, context = history_fixture()
    hot = project(state, context)
    assert hot['prior_actions'] == context['prior_actions'][-3:]
    assert hot['search_attempts'] == context['search_attempts']
    assert serialize(hot).count('"new_chars":87') == 1


@pytest.mark.parametrize('oversized', [-2, -3])
def test_fill_keeps_only_the_contiguous_tail(oversized):
    state, context = history_fixture()
    context['prior_actions'][oversized]['gap'] = 'x' * 100_000
    state.data['actions'] = deepcopy(context['prior_actions'])
    assert project(state, context)['prior_actions'] == context['prior_actions'][oversized+1:]


def test_oversized_latest_uses_exact_selector_or_history_id():
    state, context = history_fixture()
    selector = context['prior_actions'][-1]
    context['prior_actions'][-1] = dict(selector, gap='x' * 100_000)
    state.data['actions'] = deepcopy(context['prior_actions'])
    assert project(state, context)['prior_actions'][-1] == selector
    context['prior_actions'][-1] = dict(action='search', query='y' * 100_000)
    state.data['actions'] = deepcopy(context['prior_actions'])
    context['feedback'] = dict(error='limit')
    hot = project(state, context)
    assert hot['prior_actions'][-1] == dict(action='search', memory_id='H-000004')
    assert hot['feedback'] == context['feedback']


@pytest.mark.parametrize('phase', ['research', 'finalize'])
def test_reset_and_compact_finish_keep_their_original_history_policy(phase):
    state, context = history_fixture(phase=phase)
    if phase == 'research':
        context['context_reset'] = dict(mode='reflexion')
    hot = project(state, context)
    assert 'prior_actions' not in hot and 'search_attempts' not in hot
    assert 'feedback' not in hot and hot['evidence_feedback'] == context['evidence_feedback']


def test_only_recover_missing_reason_for_current_open_question():
    state, context = history_fixture()
    state.config.research_direction = dict(enabled=True, version='v2', question_driven=True)
    goal = context['research_workspace']['goal']
    goal.update(question_status='missing')
    action = dict(action='read_source', question=goal['question'], gap='Check the original wording')
    state.data['actions'] = [action] + [dict(action='read_source', question=goal['question'])] * 3
    context['prior_actions'] = state.data['actions']
    before = deepcopy((state.data, context))
    hot = project(state, context)
    assert list(hot['research_workspace'])[-1] == 'progress'
    assert hot['research_workspace']['progress']['decision_reason'] == dict(
        decision='read_source', question_id=fact_memory_id(goal['question']), reason=action['gap'])
    assert serialize(hot).count(action['gap']) == 1
    assert (state.data, context) == before
    for change in (dict(phase='finalize'), dict(context_reset={'mode':'reflexion'}),
                   dict(search_attempts=[action]), dict(feedback={'hint':action['gap']})):
        assert 'decision_reason' not in project(state, dict(context, **change))['research_workspace']['progress']
    goal['question_status'] = 'supported'
    assert 'decision_reason' not in project(state, context)['research_workspace']['progress']


def test_deferred_reason_uses_only_spare_space_after_projection():
    state, context = history_fixture(3)
    state.config.research_direction = dict(enabled=True, version='v2', question_driven=True)
    rows = [dict(question_id=str(i), question=f'Q{i}', reason=f'Pause {i}') for i in range(7)]
    context['research_workspace']['frontier']['deferred_questions'] = rows
    hot = project(state, context)
    assert hot['research_workspace']['progress']['decision_reason'] == dict(decision='defer', **rows[-1])
    assert all(serialize(hot).count(r['reason']) == 1 for r in rows)
    assert hot['memory_view']['base_after_chars'] == 14_000 + len(serialize(hot))
    reset = project(state, dict(context, context_reset={'mode': 'reflexion'}))
    assert 'decision_reason' not in reset['research_workspace']['progress']
    rows[-1]['reason'] = 'x' * 300
    tight = project(state, context, max_chars=20_000, reserve_chars=0)
    assert 'decision_reason' not in tight['research_workspace']['progress']
    assert tight['memory_view']['base_after_chars'] <= tight['memory_view']['base_limit_chars']
