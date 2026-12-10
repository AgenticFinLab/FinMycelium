"""Recovery shares the question-driven policy and records the action it executes."""
import pytest

from finmy.search import decision_policy, research_path
from finmy.search.agent import execute_action
from finmy.search.inspection import accept_presentation
from finmy.search.review import recovery_steps, source_recovery_gaps
from finmy.search.tools import SearchTools
from test_search_candidate_review import finish, offline
from test_search_source_recovery import action_for, failed_case


def decision(state, tools, action):
    # Mirror the run loop's call accounting and accepted-action history without
    # invoking a model or changing admission decisions in the real policy.
    state.consume('model')
    result = execute_action(state, tools, action)
    if not result.get('operation_deferred'):
        state.data.setdefault('actions', []).append(result.get('executed_action', action))
    return result


@pytest.mark.parametrize('use_fallback', [False, True])
def test_question_driven_recovery_records_executed_search_and_source(tmp_path, use_fallback):
    question = 'Who chaired the Orion investment committee?'
    state, denied, kept, failed = failed_case(tmp_path, max_model_calls=20,
        research_direction=dict(enabled=True, version='v2', decision_policy=True,
            question_driven=True, substantive_gain=True, source_family=True,
            embedding=dict(enabled=False)))
    state.data['fact_checks'] = [dict(question=question, status='missing', source_ids=[],
        detail='A current original is needed.')]
    retained = next(m for m in state.data['priority_passages'] if m['source_id'] == kept)
    background = dict({k:retained[k] for k in ('source_id','version','block','start','end')},
                      kind='context', detail='The retained launch notice is background to the committee question.')
    accept_presentation(state, dict(pending_evidence=[dict(retained,
        text=denied.sources.document(kept)['blocks'][retained['block']]['text'])]))
    failure = decision(state, denied, dict(action='read_source', source=failed, question=question,
                                           information_gain=[background]))
    assert failure['status'] == 'fetch_failed'
    assert state.data['substantive_progress']['latest']['context_only']

    queried = []
    def search(provider, payload, config):
        queried.append(payload['query'])
        if payload['query'] == 'Orion annual report 2020 original':
            return {'results': [dict(url='https://example.org/mirror',
                title='Orion annual report 2020',
                text='Ada Vale chairs the Orion investment committee.')]}
        return {'results': []}
    tools = SearchTools(state, transport=search)
    tools.sources.can_complete_partial = False

    # Exhaust a real prior search route for the same durable question. This
    # must not prevent an alternative route from reopening a deferred question.
    primary = dict(action='search', query='Orion exhausted background query',
        gap='Existing background lacks a named approval.', question=question)
    for _ in range(research_path.STALL):
        assert not decision(state, tools, primary).get('operation_deferred')
    assert research_path.guard(state, primary)['kind'] == 'research_path_exhausted'
    decision_policy.record_deferrals(state, {question: 'No accessible original on the prior route.'})
    step = decision(state, tools, finish([kept]))['next_steps'][0]
    assert step['remedy'] == 'search' and step['question'] == question
    search_action = action_for(step)
    proposed = (dict(primary, gap=step['gap'], fallback_action=search_action)
                if use_fallback else search_action)
    result = decision(state, tools, proposed)
    assert result['executed_action'] == search_action
    candidate = result['source_ids'][0]
    case = state.data['source_recovery']['cases'][0]
    assert len(case['search_attempts']) == 1
    assert case['search_attempts'][0]['query'] == search_action['query']
    assert not state.data['question_deferrals']

    step = recovery_steps(state)[0]
    assert step['remedy'] == 'read_source' and step['source'] == candidate
    read_action = action_for(step)
    # A rejected primary search must not receive the fallback read's receipt.
    proposed = (dict(primary, gap=step['gap'], fallback_action=read_action)
                if use_fallback else read_action)
    result = decision(state, tools, proposed)
    assert result['executed_action'] == read_action
    assert result['source_id'] == candidate and result['spans']
    assert len(case['search_attempts']) == len(case['read_attempts']) == 1
    assert case['read_attempts'][0]['source_id'] == candidate
    assert case['read_attempts'][0]['version'] == result['version']
    assert not recovery_steps(state)
    assert source_recovery_gaps(state) and case['status'] == 'inspected'
    assert queried == [primary['query'], search_action['query']]
    assert state.data['usage']['search'] == 2
    assert state.data['sources'][failed]['status'] == 'fetch_failed'
    assert state.data['fact_checks'][0]['status'] == 'missing'
    attempts = [a for row in state.data['research_directions'].values() for a in row['attempts']]
    assert len(attempts) == research_path.STALL + 3  # Failure, prior searches, recovery search/read.
    assert attempts[-1]['operation'] == 'read_source' and attempts[-1]['source_id'] == candidate
