import json

from finmy.search import agent, memory_trace
from finmy.search.memory import fact_memory_id
from test_search_candidate_review import setup, offline


def events(state, action):
    lines = (state.run_dir / 'trace.jsonl').read_text(encoding='utf-8').splitlines()
    return [r for r in map(json.loads, lines) if r['action'] == action]


def test_only_sent_view_is_traced_and_explicit_results_arrive_next_decision(tmp_path, monkeypatch):
    state, tools = setup(tmp_path, research_direction=dict(enabled=True, version='v2', substantive_gain=True))
    sid = tools.sources.register('https://example.org/1', title='Orion "档案"')
    state.data['actions'] = [dict(action='search', query='Orion')]
    state.data['fact_checks'] = [dict(question='Orion 何时？', status='missing', source_ids=[], detail='未定')]
    expected = agent.model_context(agent.prepare_context(state, tools))
    prepare = agent.prepare_context
    def rebuild(state, tools):
        prepare(state, tools)  # Simulate a discarded projection.
        return prepare(state, tools)
    monkeypatch.setattr(agent, 'prepare_context', rebuild)
    inputs = []
    def model(context):
        inputs.append(agent.model_context(context))
        return dict(action='recall', type='source', query='Orion')
    agent.run_agent(state, tools, model, max_steps=2)
    assert inputs[0] == expected and len(inputs) == 2
    assert state.data['usage'] == {'search': 0, 'model': 2}
    first, second = [r['memory_trace'] for r in events(state, 'context_size')]
    assert [r['kind'] for r in first['rankings']] == ['fact', 'source']
    assert all(r['mode'] == 'auto' for r in first['rankings'])
    assert 'Orion' not in str(first) and 'records' not in first['injected']
    page = events(state, 'memory_recall')[0]
    assert page['decision_call'] == 1 and page['returned'] == [sid]
    assert page['rankings'][0]['mode'] == 'explicit'
    assert second['injected']['records'][0]['id'] == sid
    for text, trace in zip(inputs, (first, second)):
        for field, rows in trace['injected'].items():
            obj = json.loads(text)
            actual = obj['feedback']['records'] if field == 'records' else obj[field]
            assert [json.loads(text[r['start']:r['start'] + r['chars']]) for r in rows] == actual
    assert state._rank_trace is None and state._memory_before is None
    assert 'memory_trace' not in json.dumps(state.data)


def test_budget_downgrade_and_omissions_are_distinct(tmp_path):
    state, tools = setup(tmp_path, max_model_context_chars=32000, max_read_chars=5000,
                         research_direction=dict(enabled=True, version='v2', substantive_gain=True))
    state.data['actions'] = [dict(action='search', query='Orion')]
    checks = [dict(question=f'Orion {i}', status='missing', source_ids=[], detail='x' * 25000)
              for i in range(10)]
    checks.extend(dict(question=f'Q {i}', status='supported', source_ids=[], detail='saved') for i in range(160))
    state.data['fact_checks'] = checks
    agent.run_agent(state, tools, lambda ctx: dict(action='recall', type='source'), max_steps=1)
    row, = events(state, 'context_size')
    trace = row['memory_trace']
    visible = {r['id']: r['level'] for r in trace['injected']['fact_checks']}
    hidden = set(trace['omitted']['fact_checks'])
    assert visible and hidden and hidden.isdisjoint(visible)
    assert set(visible) | hidden == {fact_memory_id(c['question']) for c in checks}
    assert trace['detail_denied'] and all(visible.get(k) != 'detail' for k in trace['detail_denied'])
    assert row['memory']['base_after_chars'] < row['memory']['base_before_chars']


def test_reset_and_legacy_wire_positions(tmp_path):
    state, _ = setup(tmp_path)
    context = dict(task={'query': '中文'}, sources=[dict(source_id='s', title='T', url='https://example.org')],
                   fact_checks=[dict(question='why?')], prior_actions=[{}],
                   research_workspace=dict(goal=dict(question='why?'), frontier=dict(paths=[dict(path_id='p')])))
    state._rank_trace, state._memory_before = [], memory_trace.snapshot(context)
    context.update(context_reset=dict(mode='reflexion'), prior_actions=[], research_workspace={})
    wire = agent.model_context(context)
    trace = memory_trace.report(state, context, wire)
    assert trace['reset']['before']['paths'] == ['p'] and trace['work']['paths'] == []
    assert trace['reset']['before']['prior'] == 1 and trace['work']['prior'] == 0
    for key, entries in trace['injected'].items():
        item, = entries
        assert json.loads(wire[item['start']:item['start']+item['chars']]) == json.loads(wire)[key][0]
