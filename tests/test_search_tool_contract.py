"""The same arguments must work in the response schema, policy and dispatcher."""
import jsonschema
import pytest

from finmy.search import agent, decision_policy
from test_search_candidate_review import setup, offline


def task(tmp_path, adaptive=True):
    return setup(tmp_path, providers=['exa'], memory_mode='tiered', adaptive_reading=dict(enabled=adaptive),
                 research_direction=dict(enabled=True, version='v2', substantive_gain=True, question_driven=True))


def test_gap_is_conditional_and_repair_keeps_the_question(tmp_path):
    state, tools = task(tmp_path)
    requests = []
    tools.transport = lambda *args: requests.append(args) or {'results': []}
    initial = dict(action='search', query='notice')
    ctx = agent.context_for(state)
    jsonschema.validate(initial, ctx['evidence_review']['response_schema'])
    agent.execute_action(state, tools, initial)
    follow = dict(action='search', query='minutes', question='Who approved?')
    ctx = agent.context_for(state)
    schema = ctx['evidence_review']['response_schema']
    jsonschema.validate(ctx['tool_constraints']['search_template'], schema)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(follow, schema)
    feedback = agent.execute_action(state, tools, follow)
    assert feedback['operation_deferred'] and 'Keep the same question' in feedback['hint']
    assert 'gap' in feedback['hint'] and len(requests) == 1
    corrected = dict(follow, gap='The notice does not name the approver.')
    jsonschema.validate(corrected, schema)
    result = agent.execute_action(state, tools, dict(follow, fallback_action=corrected))
    assert result['executed_action'] == corrected and len(requests) == 2


@pytest.mark.parametrize('action', [
    dict(action='search', query='notice', provider_queries={'other': 'unknown provider'}),
    dict(action='read_source', source='https://example.org', location={'block':0}, query='notice'),
    dict(action='read_source', source='https://example.org', reading_mode='section'),
    dict(action='read_source', source='https://example.org', reading_mode='full', query='notice'),
    dict(action='recall', type='fact', ids=['example'], query='notice'),
    dict(action='recall', type='unknown'),
])
def test_invalid_arguments_spend_no_tool_budget(tmp_path, action):
    state, tools = task(tmp_path)
    schema = agent.context_for(state)['evidence_review']['response_schema']
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(action, schema)
    if action['action'] == 'recall':
        with pytest.raises(ValueError):
            agent.execute_action(state, tools, action)
    else:
        assert agent.execute_action(state, tools, action)['operation_deferred']
    assert not state.data['read_sources'] and not state.data['usage']['search']


def test_disabled_mode_and_finish_only_context(tmp_path):
    state, _ = task(tmp_path, adaptive=False)
    read = dict(action='read_source', source='https://example.org', reading_mode='auto')
    ctx = agent.context_for(state)
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(read, ctx['evidence_review']['response_schema'])
    _, feedback = decision_policy.choose(state, read)
    assert 'Omit reading_mode' in feedback['hint']
    final = agent.context_for(state, finalize=True)
    assert 'allOf' not in final['evidence_review']['response_schema']
