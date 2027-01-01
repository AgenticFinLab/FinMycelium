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


def test_repair_only_rounds_keep_streaks_and_charge_the_model(tmp_path):
    import json
    from finmy.search import raw_log

    state, tools = task(tmp_path)
    state.data.update(
        substantive_progress=dict(consecutive_no_gain=2, history=[]),
        research_policy_rejections=4,
        research_progress=dict(consecutive_no_gain=2),
    )
    state.save()
    requests = []
    tools.transport = lambda *args: requests.append(args) or {'results': []}

    def invalid(context):
        assert context['phase'] == 'research'
        return dict(action='search', query='Orion accounts', passage_exclusions_note=None,
                    fallback_action=dict(action='read_source', source='unknown-id'))

    agent.run_agent(state, tools, invalid, max_steps=6)
    assert state.data['usage'] == {'model': 6, 'search': 0} and not requests
    assert state.data['research_policy_rejections'] == 4
    assert state.data['research_progress']['consecutive_no_gain'] == 2
    assert not state.data.get('research_path_rejections')
    assert not state.data.get('finalization_trigger')
    feedback = state.data['feedback']
    assert feedback['operation_deferred'] and 'passage_exclusions_note' in feedback['hint']
    assert [item['kind'] for item in feedback['rejected']] == ['invalid_arguments'] * 2
    ledger = state.data['substantive_progress']
    assert ledger['consecutive_no_gain'] == 2 and len(ledger['history']) == 6
    rows = [json.loads(line) for line in (state.run_dir / 'trace.jsonl').read_text().splitlines()]
    gains = [row for row in rows if row['action'] == 'substantive_progress']
    assert len(gains) == 6 and all(row['consecutive_no_gain'] == 2 for row in gains)
    assert raw_log.replay(state.run_dir) == raw_log.projection(state.data)


def test_invalid_operation_does_not_discard_a_valid_gain(tmp_path):
    from finmy.search.reading import record_presented
    from test_search_candidate_review import saved

    state, tools = task(tmp_path)
    text = 'Ada Vale approved the Orion program on May 4.'
    sid, doc = saved(tools, 'notice', text)
    state.data['usage']['model'] = 3
    state.data['substantive_progress'] = dict(consecutive_no_gain=2, history=[])
    mark = dict(source_id=sid, version=doc['version'], block=0, start=0, end=len(text))
    record_presented(state, [dict(source_id=sid, version=doc['version'], spans=[dict(mark, text=text)])])
    action = dict(action='search', query='Orion', passage_exclusions_note=None,
                  priority_passages=[mark], information_gain=[dict(mark, kind='new', detail=text)])
    feedback = agent.execute_action(state, tools, action)
    assert feedback['operation_deferred'] and feedback['consecutive_rejections'] == 0
    assert state.data['substantive_progress']['latest']['accepted']
    assert state.data['substantive_progress']['consecutive_no_gain'] == 0


def test_repairable_primary_with_usable_fallback_counts_the_execution(tmp_path):
    state, tools = task(tmp_path)
    state.data['usage']['model'] = 1
    state.data['research_policy_rejections'] = 2
    calls = []
    tools.transport = lambda *args: calls.append(args) or {'results': []}
    alternative = dict(action='search', query='Orion board meeting')
    feedback = agent.execute_action(state, tools, dict(
        action='search', query='Orion', passage_exclusions_note=None, fallback_action=alternative))
    assert feedback['executed_action'] == alternative and len(calls) == 1
    assert state.data['research_policy_rejections'] == 0
    assert state.data['substantive_progress']['consecutive_no_gain'] == 1


def test_budget_error_and_bad_arguments_do_not_exhaust_a_path(tmp_path):
    state, _ = task(tmp_path)
    state.data['usage']['search'] = state.config.max_search_requests
    _, result = decision_policy.choose(state, dict(
        action='search', query='Orion', gap='missing report', fallback_action={'action': 'finish'}))
    assert [r['kind'] for r in result['rejected']] == ['budget_exhausted', 'invalid_arguments']
    assert result['consecutive_rejections'] == 0 and 'budget' in result['hint']


def test_invalid_primary_cannot_mask_a_real_path_rejection(tmp_path, monkeypatch):
    state, tools = task(tmp_path)
    state.data['usage']['model'] = 1
    blocked = dict(kind='research_path_exhausted', path_id='P-1', source_ids=[])
    monkeypatch.setattr(decision_policy.research_path, 'guard', lambda state, action: blocked)
    result = agent.execute_action(state, tools, dict(
        action='search', query='Orion', passage_exclusions_note=None,
        fallback_action=dict(action='search', query='Orion board meeting')))
    assert [r['kind'] for r in result['rejected']] == ['invalid_arguments', 'research_path_exhausted']
    assert result['consecutive_rejections'] == 1 and not result.get('repair_only')
    assert state.data['research_path_rejections']['P-1']['rejected_attempts'] == 1
    assert state.data['substantive_progress']['consecutive_no_gain'] == 1
