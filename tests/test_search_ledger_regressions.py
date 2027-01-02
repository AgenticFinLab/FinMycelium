"""Offline regressions for search decisions that depend on earlier ledger entries."""

import pytest

from finmy.search import memory, question_plan, research_direction, source_recovery
from finmy.search.agent import context_for, execute_action
from finmy.search.fact_ledger import record_checks
from finmy.search.inspection import commit_evidence
from finmy.search.retrieval import cached_candidates
from test_search_candidate_review import finish, offline as offline, setup
from test_search_evidence_commit import check, shown
from test_search_question_driven import fact
from test_search_source_recovery import action_for


def research(tmp_path, **options):
    return setup(tmp_path, allow_network=False, research_direction=dict(
        enabled=True, version='v2', question_driven=True, substantive_gain=True
    ), **options)


def original(tools, name, *blocks):
    sid = tools.sources.register('https://example.org/' + name)
    tools.sources.save_raw(sid, '\n'.join(blocks).encode(), 'txt', parsed=dict(
        status='success', blocks=[dict(text=text) for text in blocks]))
    return sid


def test_reread_cannot_claim_an_earlier_cache_gain(tmp_path):
    state, tools = research(tmp_path)
    sid, doc, _, ref = shown(tools, 'Ada signed the agreement.')
    mark = dict(ref, version=doc['version'])
    state.data['priority_passages'] = [mark]
    state.data['substantive_progress'] = dict(history=[dict(call=6, accepted=[mark])])
    state.data['usage']['model'] = 15
    action = dict(action='read_source', source=sid, question='Who signed?')
    result = research_direction.execute_research(state, action, lambda: tools.read_source(sid))
    assert result['progress']['new_chars'] == 0 and result['spans']
    research_direction.reconcile(state)
    row, = state.data['research_directions'].values()
    assert row['attempts'][0]['outcome'] == 'no_gain'
    assert (row['gains'], row['consecutive_no_gain']) == (0, 1)


@pytest.mark.parametrize('bad', [None, 1, 'invalid', []])
def test_bad_evidence_is_rejected_without_losing_valid_originals(tmp_path, bad):
    state, tools = research(tmp_path)
    sid, _, _, ref = shown(tools, 'Ada required local consent.')
    proposal = check(sid, ref)
    proposal['evidence'].append(bad)
    question = proposal['question']
    record_checks(state, [fact(question)])
    state.data['active_research_direction'], _ = research_direction.find_direction(
        state, dict(action='read_source', source=sid, question=question))
    commit_evidence(state, dict(fact_checks=[proposal, fact('Who signed?')]))
    report = state.data['evidence_feedback']['fact_checks']
    assert report['accepted'] == 1 and report['rejected'][0]['index'] == 0
    assert state.data['fact_checks'][0]['status'] == 'missing'
    assert len(state.data['priority_passages']) == 1
    context_for(state)


def test_fact_id_has_one_owner_across_rename_and_recall(tmp_path):
    state, _ = research(tmp_path)
    record_checks(state, [fact('A')])
    rename = fact('B', replaces=['A'])
    record_checks(state, [rename, fact('C', replaces=['A']), fact('D')])
    old = memory.fact_memory_id('A')

    def owner():
        plan = question_plan.resolve_question(state, dict(question_id=old))
        row, = memory.recall_memory(state, dict(type='fact', ids=[old]))['records']
        assert plan['question'] == row['record']['question']
        return plan['question']

    assert owner() == 'B'
    assert state.data['evidence_feedback']['fact_checks']['rejected'][0]['index'] == 1
    assert [c['question'] for c in state.data['fact_checks']] == ['B', 'D']
    record_checks(state, [rename])  # An idempotent retry still succeeds.
    assert state.data['evidence_feedback']['fact_checks']['accepted'] == 1
    record_checks(state, [fact('A')])
    assert state.data['evidence_feedback']['fact_checks']['accepted'] == 0
    record_checks(state, [fact('E', replaces=['B'])])
    assert owner() == 'E'
    record_checks(state, [fact('A', replaces=['E'])])
    assert owner() == 'A'
    assert state.data['fact_checks'][-1]['replaces'] == ['E', 'B']


def test_rejected_rename_cannot_claim_an_alias_or_merge_two_required_questions(tmp_path):
    state, _ = research(tmp_path)
    state.data['scope_contract'] = dict(requirements=[dict(question=q) for q in ('A', 'B')])
    record_checks(state, [fact('A'), fact('B')])
    record_checks(state, [fact('Invalid', status='supported', replaces=['A']),
                          fact('C', replaces=['A']), fact('C', replaces=['B'])])
    assert [r['index'] for r in state.data['evidence_feedback']['fact_checks']['rejected']] == [0, 2]
    assert state.data['fact_checks'] == [fact('B'), fact('C', replaces=['A'])]


@pytest.mark.parametrize('offset', [{}, {'offset': 0}])
def test_unrelated_cursor_does_not_spend_target_read_allowance(tmp_path, offset):
    state, tools = setup(tmp_path)
    kept = original(tools, 'kept', 'The Orion program began in 2020.')
    tools.read_source(kept)
    question = 'Orion investment committee'
    record_checks(state, [fact(question)])
    sid = original(tools, 'report', 'Ada Vale chairs the Orion investment committee.',
                   *(f'Appendix {i}. Hotel lobby furnishings.' for i in range(3)))
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    assert step['source'] == sid and step['location'] == dict(block=0, offset=0)
    case = state.data['source_recovery']['cases'][0]
    for block in (3, 2, 1):
        state.data['usage']['model'] += 1
        result = execute_action(state, tools, dict(action_for(step), location=dict(block=block, **offset)))
        assert result['spans'] and all(s['block'] != 0 for s in result['spans'])
    assert not case['read_attempts'] and source_recovery.recovery_steps(state) == [step]
    execute_action(state, tools, action_for(step))
    assert len(case['read_attempts']) == 1


def test_gain_paging_survives_its_own_calls_but_not_edited_records(tmp_path):
    state, tools = research(tmp_path)
    history = [dict(call=i, accepted=[], rejected=['details ' * 400]) for i in range(1, 6)]
    state.data['substantive_progress'] = dict(history=history, consecutive_no_gain=0, last_call=5)
    state.data['usage']['model'] = 5

    def page(**fields):
        state.data['usage']['model'] += 1
        return execute_action(state, tools, dict(action='recall', type='gain', **fields))

    result = page()
    first_cursor = result['next_cursor']
    assert first_cursor
    ids = []
    while True:
        ids.extend(row['memory_id'] for row in result['records'])
        if not result['next_cursor']:
            break
        assert state.data['usage']['model'] < 11
        result = page(cursor=result['next_cursor'])
    assert ids == [f'G-{i:06d}' for i in range(1, 6)]
    assert state.data['substantive_progress']['consecutive_no_gain'] == state.data['usage']['model'] - 5
    assert page(ids=['G-000006'])['records'][0]['record']['call'] == 6
    history[4]['rejected'] = ['changed']
    with pytest.raises(ValueError, match='records changed'):
        page(cursor=first_cursor)


def test_cached_duplicate_on_reserved_source_survives_full_budget(tmp_path):
    state, tools = setup(tmp_path, max_read_sources=1)
    body = 'Ada Vale signed the Orion program commitment on Friday.'
    a = original(tools, 'a', body)
    b = original(tools, 'b', 'Introduction.', body)
    state.reading(b)
    for order in ((a, b), (b, a)):
        state.data['sources'] = {sid: state.data['sources'][sid] for sid in order}
        rows = cached_candidates(state, dict(question='signed Friday'), unread_only=True)
        assert [(c['source_id'], c['spans'][-1]['text']) for c in rows] == [(b, body)]
        assert state.data['read_sources'] == [b]


def test_first_preview_can_spend_the_last_source_slot_before_deduplication(tmp_path):
    state, tools = setup(tmp_path, max_read_sources=1)
    body = 'Ada Vale signed the Orion program commitment on Friday.'
    original(tools, 'a', body)
    b = original(tools, 'b', 'The committee confirmed the timetable on Wednesday.', body)
    request = dict(query='timetable Wednesday', fact_checks=[fact('signed Friday')])
    rows = cached_candidates(state, request, unread_only=True)
    assert [(c['source_id'], c['spans'][-1]['block']) for c in rows] == [(b, 0), (b, 1)]
    assert not state.data['read_sources']
