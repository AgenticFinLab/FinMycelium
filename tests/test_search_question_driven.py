"""Offline tests for the question-driven policy, without a model or network."""
from copy import deepcopy
from types import SimpleNamespace
import sys
import pytest
from finmy.search import decision_policy as policy, research_gain as gain
from finmy.search import research_path as path, research_direction as direction
from finmy.search import source_family as family
from finmy.search.memory import fact_memory_id


def make_state():
    s = SimpleNamespace(config=SimpleNamespace(research_direction=dict(enabled=True, version='v2',
        question_driven=True, substantive_gain=True, source_family=True)),
        data=dict(usage={'model': 1}, fact_checks=[], sources={}, priority_passages=[],
                  research_directions={}), save=lambda: None, trace=lambda event: None)
    return s


def fact(q, status='missing', **kw):
    return dict(question=q, status=status, detail='Original support needed.', source_ids=[], **kw)


def test_old_config_remains_disabled():
    s = make_state()
    s.config.research_direction.pop('question_driven')
    assert not direction.question_driven(s)
    assert gain.guidance(s) == gain.GUIDANCE
    s.data['fact_checks'] = [fact('When was delivery completed?')]
    policy.record_deferrals(s, {'When was delivery completed?': 'No viable route'})
    assert 'question_deferrals' not in s.data


def test_deferral_is_not_fact_resolution_and_reopens():
    s = make_state(); q = 'When was delivery completed?'
    s.data['fact_checks'] = [fact(q), fact('What was the investment amount?', 'supported')]
    before = deepcopy(s.data['fact_checks'])
    policy.record_deferrals(s, {fact_memory_id(q): 'Available document has been exhausted',
                                'What was the investment amount?': 'Already known', 'unknown': 'ignored'})
    assert s.data['fact_checks'] == before
    view = policy.workspace_view(s)
    assert not view['frontier']['open_questions']
    assert view['frontier']['deferred_questions'][0]['status'] == 'missing'
    assert view['frontier']['deferred_count'] == 1
    # Alias-aware after the normal fact-check replacement mechanism.
    replacement = 'When did the actual delivery occur?'
    s.data['fact_checks'][0] = fact(replacement, replaces=[q])
    assert policy.workspace_view(s)['frontier']['deferred_count'] == 1
    policy.reopen_question(s, {'question': replacement})
    assert policy.workspace_view(s)['frontier']['open_questions'][0]['question'] == replacement


def test_temporary_intent_is_not_an_open_question():
    s = make_state(); q = 'When was delivery completed?'
    s.data['fact_checks'] = [fact(q)]
    temporary = 'What does the 2013 letter say?'
    s.data['research_directions'] = {'R': dict(label=temporary, questions=[temporary], attempts=[
        dict(call=1, operation='search', source_id=None, question=temporary,
             query='letter 2013', outcome='new_lead', provider_queries={})])}
    s.data['active_research_direction'] = 'R'
    view = policy.workspace_view(s)
    assert view['goal']['question'] is None
    assert view['goal']['temporary_intent'] == temporary
    assert [r['question'] for r in view['frontier']['open_questions']] == [q]


def test_stalled_question_does_not_displace_untried_gap():
    s = make_state(); q = 'What does the specified report say?'; other = 'What did the executive do?'
    s.data['fact_checks'] = [fact(q), fact(other)]
    s.data['research_directions'] = {'R': dict(label=q, questions=[q], attempts=[
        dict(call=i, operation='search', source_id=None, question=q, query='specified report',
             outcome='no_gain', provider_queries={}) for i in range(1, 5)])}
    s.data['active_research_direction'] = 'R'
    rows = policy.workspace_view(s)['frontier']['open_questions']
    assert rows[0]['question'] == other
    assert rows[1]['question'] == q and rows[1]['needs_alternative']
    assert rows[1]['status'] == 'missing'


@pytest.fixture
def gain_state(monkeypatch):
    s = make_state(); ref = dict(source_id='s', version='v', block=0, start=0, end=12)
    s.data['sources']['s'] = dict(version='v', versions=['v'])
    s.data['priority_passages'] = [ref.copy()]
    monkeypatch.setitem(sys.modules, 'finmy.search.inspection', SimpleNamespace(
        presented_ranges=lambda st,sid,v: [ref]))
    monkeypatch.setitem(sys.modules, 'finmy.search.evidence', SimpleNamespace(
        validate_passage=lambda st,item: item.copy()))
    monkeypatch.setattr(gain, '_text', lambda st,r: 'An original statement.')
    return s, ref


def test_context_only_preserves_marks_without_credit(gain_state):
    s, ref = gain_state
    result = gain.review(s, [dict(ref, kind='context', detail='Routine notice wording')], [])
    assert not result['accepted'] and not result['rejected']
    assert len(result['context_only']) == 1
    assert result['consecutive_no_gain'] == 1
    assert s.data['priority_passages'] == [ref]
    assert gain.gains(s) == []
    assert gain.summary(s)['context_only_count'] == 1


def test_material_gain_resets_existing_stall(gain_state):
    s, ref = gain_state
    gain.review(s, [], [])
    s.data['usage']['model'] = 2
    result = gain.review(s, [dict(ref, kind='new', detail='Confirms the actual completion of the transaction')], [])
    assert result['consecutive_no_gain'] == 0 and len(result['accepted']) == 1


def test_pending_review_context_verdict_settles_without_credit(gain_state):
    s, ref = gain_state
    claim = dict(ref, kind='new', detail='A minor administrative provision')
    rid = gain.review_id(claim)
    s.data['substantive_progress'] = dict(consecutive_no_gain=4, history=[], semantic_pending=[
        dict(id=rid, status='pending', claim=claim, related=[], created_call=0)])
    result = gain.review(s, [], [gain.loc(ref)], semantic_reviews=[
        dict(id=rid, verdict='context', reason='New wording, not a material process change')], offered_ids=[rid])
    assert result['consecutive_no_gain'] == 5
    assert not result['accepted'] and not result['rejected']
    assert s.data['substantive_progress']['semantic_pending'] == []
    assert s.data['substantive_progress']['semantic_review_records'][rid]['status'] == 'context'


def test_context_credit_rejected_without_grounding(gain_state):
    s, ref = gain_state; s.data['priority_passages'] = []
    result = gain.review(s, [dict(ref, kind='context', detail='Unsupported')], [])
    assert result['rejected'] and not result['context_only']


@pytest.fixture
def path_state(monkeypatch):
    s = make_state()
    s.data['sources'] = {'s': dict(title='Acme 2013 shareholder letter', version='v', status='success')}
    q = 'What was the actual receipt?'
    s.data['research_directions'] = {'R': dict(label=q, questions=[q], attempts=[
        dict(call=i, operation='read_source', source_id='s', version='v', question=q,
             query='Acme warrant settlement shares 123', outcome='no_gain', location=None)
        for i in range(1, 5)])}
    s.data['usage']['model'] = 5
    monkeypatch.setattr(family, 'members', lambda st,sid,candidates: [sid])
    return s


def test_cross_tool_repetition_and_alternatives(path_state):
    s = path_state
    action = dict(action='search', query='Acme 2013 shareholder letter warrant settlement shares 123')
    blocked = path.guard(s, action)
    assert blocked and blocked['source_ids'] == ['s']
    assert path.guard(s, dict(action, query='Acme 2013 10-K warrant settlement shares 123')) is None
    assert path.guard(s, dict(action, query=action['query']+' revised appendix')) is None
    assert path.guard(s, dict(action, query=action['query']+' 999')) is None
    assert path.guard(s, dict(action, provider_queries={'baidu':'Acme 2013年股东信 权证结算'}))
    assert path.guard(s, dict(action, provider_queries={'baidu':'Acme 2013年股东信 附录'})) is None
    s.data['sources']['s']['status'] = 'partial'
    assert path.guard(s, action) is None


def test_cross_tool_rejection_keeps_original_path_history(path_state):
    s = path_state
    a = dict(action='search', query='Acme 2013 shareholder letter warrant settlement shares 123',
             question='What was the actual receipt?')
    blocked = path.guard(s, a)
    saved = path.record_rejection(s, a, blocked)
    record = s.data['research_path_rejections'][saved['path_id']]
    assert record['operation'] == 'read_source'
    assert record['attempts'][0]['operation'] == 'search'
    assert record['attempts'][0]['question'] == a['question']
    assert saved['cumulative_rejections'] == 1
