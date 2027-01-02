"""Offline scheduling across actual scope, decision, dispatch and stopping gates."""

import json

import pytest

from finmy.search import decision_policy, raw_log, research_direction, stopping
from finmy.search.agent import context_for, execute_action, prepare_context, run_agent
from finmy.search.memory import fact_memory_id
from finmy.search.protocol import model_context
from finmy.search.scope import coverage
from finmy.search.scope_schedule import schedule
from finmy.search.source_recovery import prepare_source_recovery, recovery_steps
from finmy.search.state import SearchState
from test_search_candidate_review import finish
from test_search_scope_contract import CASES, original, scoped, support
from test_search_source_recovery_v2 import decision


def setup_scope(tmp_path, event=None):
    opts = dict(enabled=True, version='v2', decision_policy=True, substantive_gain=True,
                embedding={'enabled': False}, question_driven=True, context_reset='reflexion')
    state, tools = scoped(tmp_path, event, research_direction=opts, memory_mode='tiered')
    return state, tools, state.data['scope_contract']['requirements']


def search(row, suffix=''):
    return dict(action='search', question=row['question'], query='archival records ' + suffix,
                gap='The supporting original is missing.')


def history(state, row, count):
    state.data.setdefault('actions', []).extend(search(row, str(i)) for i in range(count))


@pytest.mark.parametrize('case', CASES, ids=lambda c: c['event']['event_id'])
def test_scope_first_pass_survives_reset_and_never_exceeds_eight(tmp_path, case):
    state, _, rows = setup_scope(tmp_path, case['event'])
    rows = sorted(rows, key=lambda r: not r['required'])
    state.data['substantive_progress'] = dict(consecutive_no_gain=3, history=[])
    for i, row in enumerate(rows):
        view = context_for(state)
        assert view['context_reset']
        core = json.loads(model_context(view))['core_scope']
        assert core['schedule']['max_actions'] == 8
        assert core['schedule']['assigned_question'] == row['question']
        available = {r['question'] for r in core['requirements'] if r['scheduling'] == 'eligible'}
        assert available == {r['question'] for r in rows[i:]}
        assert all(s['question'] in available for s in view['next_research_steps'])
        history(state, row, 1)
        if i < len(rows) - 1:
            assert schedule(state).check(search(row))
    assert len(schedule(state).eligible) == len(rows)
    for row in rows:
        history(state, row, 7)
        assert schedule(state).check(search(row, 'new path'))
    assert state.data['substantive_progress']['consecutive_no_gain'] == 3
    assert context_for(state)['allowed_actions'] == ['finish']
    assert not coverage(state)['ready']


def test_one_read_then_rotate_fallback_charged_only_once(tmp_path, monkeypatch):
    state, tools, (first, second, *_) = setup_scope(tmp_path)
    sid = tools.sources.register('https://example.org/filing')
    hits = []
    monkeypatch.setattr(tools, 'search', lambda *a, **k: hits.append('search') or dict(source_ids=[sid]))
    monkeypatch.setattr(tools, 'read_source', lambda *a, **k: hits.append('read') or dict(source_id=sid))
    state.data['feedback'] = decision(state, tools, search(first))
    read = dict(action='read_source', source=sid, question=first['question'])
    decision(state, tools, read)
    result = decision(state, tools, dict(read, fallback_action=search(second)))
    assert hits == ['search', 'read', 'search']
    assert result['executed_action']['requirement_id'] == second['requirement_id']
    assert schedule(state).used == {first['requirement_id']: 2, second['requirement_id']: 1}
    assert not state.data.get('research_path_rejections')
    assert state.data['substantive_progress']['consecutive_no_gain'] == 3


def test_final_question_cannot_renew_via_alias_recovery_or_resume(tmp_path, monkeypatch):
    state, tools, (first, *others) = setup_scope(tmp_path)
    for r in others:
        history(state, r, 8)
    prepare_source_recovery(state)
    assert recovery_steps(state)
    history(state, first, 7)
    replacement = 'Restated original'
    state.data['fact_checks'][0].update(question=replacement, replaces=[first['question']])
    hits = []
    monkeypatch.setattr(tools, 'search', lambda *a, **k: hits.append(1) or dict(source_ids=[]))
    decision(state, tools, dict(search(first), question=replacement))
    state.save()
    state = SearchState(tmp_path, 'case')
    assert schedule(state).used[first['requirement_id']] == 8
    assert not recovery_steps(state)
    action = search(first, 'different sources')
    alt = dict(action, question_id=fact_memory_id(first['question']))
    del alt['question']
    res = decision(state, tools, dict(action, fallback_action=alt))
    assert res['operation_deferred'] and len(res['rejected']) == 2
    assert hits == [1]
    assert not state.data.get('research_policy_rejections')
    direct = research_direction.execute_research(state, action, lambda: pytest.fail('ninth call'))
    assert direct['operation_deferred']
    assert prepare_context(state, tools)['finalization_reason'] == 'scope_research_closed'
    assert not stopping.resume_research(state, context_for(state))


def test_deferred_version_and_review_do_not_consume_an_action(tmp_path, monkeypatch):
    state, tools, rows = setup_scope(tmp_path)
    sid = tools.sources.register('https://example.org/notice')
    monkeypatch.setattr(tools, 'read_source', lambda *a, **k: dict(
        source_id=sid, operation_deferred=True, kind='source_version_changed',
        progress={'source_version_changed': True}))
    read = dict(action='read_source', source=sid, question=rows[0]['question'])
    assert decision(state, tools, read)['operation_deferred']
    assert not schedule(state).used
    assert not schedule(state).check(read)
    assert schedule(state).check(dict(read, question='invented separate question'))
    assert schedule(state).check(dict(action='search', query='no assignment'))


def test_context_assignment_persists_and_support_can_cover_more_than_one_question(tmp_path, monkeypatch):
    state, tools, rows = setup_scope(tmp_path)
    monkeypatch.setattr(tools, 'search', lambda *a, **k: dict(source_ids=[]))
    run_agent(state, tools, lambda ctx: dict(action='search', query='annual reports'), max_steps=1)
    resumed = SearchState(tmp_path, 'case')
    assert resumed.data['actions'][0]['requirement_id'] == rows[0]['requirement_id']
    assert sum(schedule(resumed).used.values()) == 1
    assert raw_log.replay(state.run_dir)['actions'] == resumed.data['actions']
    _, ref = original(tools, 'https://example.org/report', 'The executive signed the agreement.')
    for r in rows[:2]:
        support(state, r['question'], ref)
    assert all(schedule(state).check(search(r)) for r in rows[:2])
    assert sum(schedule(state).used.values()) == 1


@pytest.mark.parametrize('soft_stop', [True, False])
def test_one_recovery_window_for_an_untouched_secondary_gap(tmp_path, soft_stop):
    state, tools, rows = setup_scope(tmp_path)
    sid, ref = original(tools, 'https://example.org/report', 'A named officer signed the decision.')
    secondary = next(r for r in rows if not r['required'])
    for r in rows:
        if r != secondary:
            support(state, r['question'], ref)
    assert coverage(state)['ready']
    if soft_stop:
        state.data['finalization_trigger'] = 'substantive_stall'
        steps = prepare_context(state, tools)['source_recovery']['next_steps']
    else:
        steps = execute_action(state, tools, finish([sid]))['next_steps']
    assert [s['question'] for s in steps] == [secondary['question']]
    started = state.data['source_recovery']['started_call']
    state.data['usage']['model'] = started + 6
    prepare_source_recovery(state)
    assert not recovery_steps(state)
    assert state.data['source_recovery']['started_call'] == started
    state.data['usage']['model'] = state.config.max_model_calls - 2
    assert context_for(state)['finalization_reason'] == 'model_call_budget'


def test_eighth_read_is_reviewed_in_finish_even_if_it_earns_gain(tmp_path):
    from search_review_fixture import review_sources

    state, tools, (first, *others) = setup_scope(tmp_path)
    for row in others:
        history(state, row, 8)
    history(state, first, 7)
    phases = []
    url = 'https://example.org/final-report'
    sid = tools.sources.register(url)
    tools.sources.fetcher = lambda u: (b'The committee approved the amended agreement in May.', 'txt', 'utf-8')

    def model(ctx):
        phases.append(ctx['phase'])
        if len(phases) == 1:
            return dict(action='read_source', source=sid, question=first['question'])
        review = review_sources(ctx, [sid])
        gains = [dict(ref, kind='new', detail='The committee approved the amended agreement in May.')
                 for ref in review['priority_passages']]
        return dict(finish([sid], information_gain=gains, **review), reason='insufficient')

    run_agent(state, tools, model, max_steps=3)
    assert phases == ['research', 'finalize']
    assert state.data['termination_trigger'] == 'scope_research_closed'
    assert state.data['status'] == 'insufficient'
    assert not state.data.get('source_recovery')
    attempt = next(iter(state.data['research_directions'].values()))['attempts'][0]
    assert attempt['outcome'] == 'gain'
    assert schedule(state).used[first['requirement_id']] == 8
    assert not schedule(state).eligible


def test_unnamed_follow_up_belongs_to_returned_source_not_the_next_question(tmp_path, monkeypatch):
    state, tools, rows = setup_scope(tmp_path)
    sid = tools.sources.register('https://example.org/result')
    monkeypatch.setattr(tools, 'search', lambda *a, **k: dict(source_ids=[sid]))
    monkeypatch.setattr(tools, 'read_source', lambda *a, **k: dict(source_id=sid))
    replies = iter([dict(action='search', query='notice'), dict(action='read_source', source=sid)])
    run_agent(state, tools, lambda ctx: next(replies), max_steps=2)
    assert schedule(state).used == {rows[0]['requirement_id']: 2}
    assert len(schedule(state).untried) == len(rows) - 1


def test_deferral_can_reopen_but_cannot_reset_the_cap(tmp_path, monkeypatch):
    state, tools, (first, *others) = setup_scope(tmp_path)
    history(state, first, 7)
    decision_policy.record_deferrals(state, {first['question']: 'Prior route failed.'})
    assert schedule(state).check(search(first))
    for r in others:
        history(state, r, 1)
    monkeypatch.setattr(tools, 'search', lambda *a, **k: dict(source_ids=[]))
    decision(state, tools, search(first, 'alternative archive'))
    assert not state.data['question_deferrals']
    assert schedule(state).used[first['requirement_id']] == 8
    decision_policy.record_deferrals(state, {first['question']: 'Still no support.'})
    assert schedule(state).check(search(first, 'another archive'))


def test_same_reply_settles_question_before_choosing_action(tmp_path, monkeypatch):
    state, tools, (first, second, *_) = setup_scope(tmp_path)
    sid, ref = original(tools, 'https://example.org/notice', 'The decision was disclosed.')
    checked = dict(question=first['question'], status='supported', source_ids=[sid],
                   evidence=[ref], detail='The decision was disclosed.')
    seen = []
    monkeypatch.setattr(tools, 'search', lambda query, **k: seen.append(query) or dict(source_ids=[]))
    decision(state, tools, dict(search(first), fact_checks=[checked], fallback_action=search(second, 'other')))
    assert seen == ['archival records other']
    assert schedule(state).used == {second['requirement_id']: 1}
    assert schedule(state).status[first['requirement_id']] == 'covered'
