"""Integration contracts for the previous presentation/selection patch plus memory."""
from copy import deepcopy

import pytest

from finmy.search.agent import SYSTEM_PROMPT, context_for, execute_action, model_context, run_agent
from finmy.search.inspection import accept_presentation, context_passages, unpresented_passages
from finmy.search.memory import fact_memory_id
from finmy.search.state import SearchState
from test_search_candidate_review import setup, saved, offline


def pressure(state, sid):
    state.data['fact_checks'] = [dict(question=f'Orion question {i}', status='supported',
        source_ids=[sid], detail=f'Detailed saved answer {i}. ' * 110) for i in range(90)]
    state.save()


def test_tiered_context_recovers_budget_and_preserves_queue(tmp_path):
    state, tools = setup(tmp_path, memory_mode='tiered')
    sid, _ = saved(tools, 'first', 'The Orion program launched in 2020.', read=True)
    pressure(state, sid)
    fresh = tools.sources.register('https://example.org/notice', title='Amendment notice')
    text = 'The amended terms protect the educational commitment. ' * 100
    tools.sources.save_raw(fresh, text.encode(), 'txt', parsed=dict(status='success',blocks=[dict(text=text)]))
    state.data['feedback'] = tools.read_source(fresh, location={'block':0})
    state.save()
    before = deepcopy(state.data)
    queued = unpresented_passages(state)
    context = context_for(state)
    assert context['phase'] == 'research'
    assert context['memory_view']['fact_total'] == 90
    assert len(SYSTEM_PROMPT) + len(model_context(context)) <= state.config.max_model_context_chars
    rows = list(context_passages(context))
    assert any(r['source_id'] == fresh for r in rows)
    assert state.data == before
    assert unpresented_passages(state) == queued
    state = SearchState(tmp_path, 'case')
    assert context_for(state) == context
    # Explicit reads already count these characters. Presentation records visibility.
    assert queued and accept_presentation(state, context) == 0
    assert unpresented_passages(state) != queued
    assert state.data['sources'][fresh]['presented_ranges']


def test_local_recall_uses_model_budget_without_read_or_search(tmp_path):
    state, tools = setup(tmp_path, memory_mode='tiered')
    sid, _ = saved(tools, 'first', 'The Orion program launched in 2020.', read=True)
    pressure(state, sid)
    original = deepcopy(state.data['fact_checks'][0])
    mid = fact_memory_id(original['question'])
    # No unhandled new original: the previously selected saved source is kept.
    request = dict(action='recall', type='fact', ids=[mid])
    usage = deepcopy(state.data['usage'])
    reads = deepcopy(state.data['read_sources'])
    result = execute_action(state,tools,request)
    assert result['records'][0]['record'] == original
    assert state.data['usage'] == usage and state.data['read_sources'] == reads
    # The run loop, unlike direct execution, charges one model decision.
    def fake(context):
        return dict(request, passage_exclusions={r['passage_id']:'Already kept.'
                    for r in context_passages(context)})
    run_agent(state,tools,fake,max_steps=1)
    assert state.data['usage']['model'] == usage['model']+1
    assert state.data['usage']['search'] == usage['search']
    assert state.data['read_sources'] == reads
    assert state.data['fact_checks'][0] == original


def test_recall_respects_legacy_and_reserved_finish(tmp_path):
    state, tools = setup(tmp_path, memory_mode='legacy')
    with pytest.raises(ValueError,match='Unknown action'):
        execute_action(state,tools,dict(action='recall',type='fact'))
    state, tools = setup(tmp_path/'other', memory_mode='tiered')
    state.data['finalization_trigger'] = 'model_call_budget'
    with pytest.raises(ValueError,match='Reserved finalization'):
        execute_action(state,tools,dict(action='recall',type='fact'))
