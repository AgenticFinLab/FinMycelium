"""Open exploration retains evidence checks without a scope-review gate."""
from copy import deepcopy
import json
import pytest
from finmy.search.agent import context_for, execute_action, run_agent, SYSTEM_PROMPT, model_context
from finmy.search.progress import query_read_feedback, record_query_read
from finmy.search.review import record_checks
from finmy.search.state import SearchState
from test_search_candidate_review import setup, saved, finish, offline
from test_search_evidence_routing import check
from test_search_integrated_review import mark


def supported(tmp_path, **options):
    state, tools = setup(tmp_path, **options)
    text = 'Ada Vale required local consent before approving Orion.'
    sid, _ = saved(tools, 'consent', text, read=True)
    record_checks(state, [check('What consent was required?', sid, mark(sid, 0, text))])
    return state, tools, sid


@pytest.mark.parametrize('legacy', [None, {}, {'summary': 'Old review', 'followups': []}])
def test_finish_without_scope_gate_preserves_delivered_support(tmp_path, legacy):
    state, tools, sid = supported(tmp_path)
    action = finish([sid])
    action.pop('scope_review')
    if legacy is not None:
        action['scope_review'] = legacy
    run_agent(state, tools, lambda _: deepcopy(action))
    assert state.data['usage']['model'] == 1
    assert state.data['status'] == 'finished' and state.data['stop_reason'] == 'supported'
    selection = json.loads((state.run_dir / 'selection.json').read_text())
    assert selection['fact_checks'][0]['citation_status'] == 'delivered'
    assert not any('Task-scope coverage' in g for g in selection['gaps'])


def test_old_checkpoint_review_flags_do_not_gate_finish_or_hide_gaps(tmp_path):
    state, tools, sid = supported(tmp_path)
    state.data.update(scope_review_requested=True, scope_review={'summary': 'Old', 'followups': []})
    record_checks(state, [check('Was funding confirmed?', status='missing', detail='No confirmation.')])
    state.save()
    resumed = SearchState(tmp_path, 'case')
    context = context_for(resumed)
    assert 'task_scope_review' not in context and 'next_steps' not in context
    assert context['task'] == state.data['task']
    action = finish([sid]); action.pop('scope_review')
    # The persisted fact ledger, not a saved review, still determines missing support.
    from finmy.search.tools import SearchTools
    result = execute_action(resumed, SearchTools(resumed), action)
    assert resumed.data['status'] == 'finished' and resumed.data['stop_reason'] == 'low_gain'
    assert 'Was funding confirmed?' in str(result['gaps'])


def test_search_new_lead_without_registered_question(tmp_path):
    state, tools, sid = supported(tmp_path, providers=['exa'])
    from finmy.search.tools import SearchTools
    requests = []
    def transport(provider, payload, config):
        requests.append(payload)
        return {'results': []}
    tools = SearchTools(state, transport=transport)
    for query in ['Orion consent records', 'Ada Orion response interview']:
        execute_action(state, tools, dict(action='search', query=query, gap='Follow a task-relevant new lead.'))
    assert len(requests) == 2
    assert len(state.data['fact_checks']) == 1


def test_each_inspected_source_can_offer_context_outside_active_question(tmp_path):
    state, tools = setup(tmp_path)
    texts = ['Orion received funding after Ada Vale approved the budget.',
             'Ada Vale explained why Orion participation required local consent.',
             'Ada Vale described her response after Orion completed its education program.']
    ids = [saved(tools, str(i), text, read=True)[0] for i, text in enumerate(texts)]
    state.data['priority_passages'] = []
    state.data['actions'] = [dict(action='read_source', source=ids[0], query='Orion funding budget')]
    record_checks(state, [check('What funding was available?', status='missing')])
    context = context_for(state)
    shown = {s['source_id'] for s in context['sources'] if s.get('read_evidence')}
    assert shown == set(ids)
    assert len(SYSTEM_PROMPT) + len(model_context(context)) <= state.config.max_model_context_chars
    assert sum(len(json.dumps(s.get('read_evidence', []))) for s in context['sources']) <= state.config.max_read_chars


def test_same_question_different_query_allowed_but_rename_cannot_bypass_repeat_guard(tmp_path):
    state, tools, sid = supported(tmp_path)
    result = tools.read_source(sid, location={'block': 0})
    for _ in range(2):
        record_query_read(state, sid, 'Orion consent requirement', result, question='Orion background')
    assert query_read_feedback(state, sid, 'Orion consent requirement', question='renamed')
    for query in ['Orion funding expenditure', 'Orion consent requirement 2021', 'Orion consent not required']:
        assert query_read_feedback(state, sid, query, question='Orion background') is None
