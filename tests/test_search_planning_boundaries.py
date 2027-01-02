"""Planning contracts shared by the policy view and research execution."""

from types import SimpleNamespace

import pytest

from finmy.search import decision_policy, progress, question_plan, research_direction, retrieval, semantic_memory
from finmy.search.memory import fact_memory_id
from finmy.search.state import SearchConfig


@pytest.fixture
def state():
    events = []
    return SimpleNamespace(
        config=SearchConfig(research_direction=dict(enabled=True, version='v2', question_driven=True)),
        data=dict(
            usage=dict(model=6, search=0),
            sources={},
            read_sources=[],
            fact_checks=[dict(question='paid', status='missing', replaces=['settled'])],
        ),
        events=events,
        trace=events.append,
        save=lambda: events.append('save'),
    )


def test_exact_alias_beats_explicit_id_and_ties_use_largest_id(state, monkeypatch):
    rows = state.data['research_directions'] = {
        'B': dict(questions=['settled'], attempts=[]),
        'A': dict(questions=['paid'], attempts=[]),
        'C': dict(questions=['amount'], attempts=[]),
    }
    monkeypatch.setattr(semantic_memory, 'related_directions', lambda *args: pytest.fail('already matched'))
    action = dict(question='paid', direction_id='C')
    rid, row = research_direction.find_direction(state, action)
    assert rid == 'B' and row is rows['B'] and row['questions'] == ['settled', 'paid']
    assert research_direction.find_direction(state, action)[1] is row
    assert row['questions'].count('paid') == 1 and not state.events


def test_semantic_match_skips_conflicting_year_and_takes_first_compatible_row(state, monkeypatch):
    state.data['research_directions'] = {
        rid: dict(label='Orion payout ' + year, questions=[], attempts=[])
        for rid, year in [('A', '2010'), ('B', '2011'), ('C', '2011')]
    }
    monkeypatch.setattr(
        semantic_memory, 'related_directions', lambda *args: [('A', 0.99), ('B', 0.85), ('C', 0.91)]
    )
    q = 'Orion payout 2011'
    assert research_direction.find_direction(state, dict(question=q))[0] == 'B'
    assert state.events == [dict(action='semantic_direction_association', direction_id='B', score=0.85, question=q)]


def test_latest_alias_deferral_and_reopening_preserve_fact_and_navigation_order(state):
    state.data['fact_checks'].extend(dict(question=q, status='missing') for q in ['Z', 'A'])
    state.data['question_deferrals'] = {
        'paid': dict(call=2, reason='first'),
        'settled': dict(call=4, reason='later'),
    }
    state.data['active_research_direction'] = 'R'
    state.data['research_directions'] = {'R': dict(questions=['settled'], attempts=[])}
    view = decision_policy.workspace_view(state, finalizing=True)
    assert view['goal']['question'] == 'paid' and view['goal']['question_deferred']
    assert view['frontier']['deferred_questions'][0]['reason'] == 'later'
    assert 'paths' not in view['frontier']
    question_plan.reopen_question(state, dict(question=fact_memory_id('settled')))
    assert state.data['question_deferrals'] == {}
    assert state.events == [dict(action='question_reopened', question='paid'), 'save']
    opened = decision_policy.workspace_view(state)['frontier']['open_questions']
    assert [row['question'] for row in opened] == ['paid', 'Z', 'A']
    assert all(row['status'] == 'missing' for row in opened)


def test_suggestions_skip_used_matches_and_stop_after_three_actual_steps(state, monkeypatch):
    state.data['actions'] = [dict(action='search', query='settled')]
    state.data['fact_checks'].extend(dict(question=q, status='missing') for q in ['B', 'C', 'D', 'E'])
    seen = []

    def cached(st, request, *, max_chars):
        q = request['question']
        seen.append(q)
        if q != 'B':
            return []
        return [
            dict(
                source_id=s,
                version='v',
                reading_status='cached_unread',
                spans=[dict(block=1, start=0), dict(block=2, start=5)],
            )
            for s in ['used', 'new']
        ]

    monkeypatch.setattr(retrieval, 'cached_candidates', cached)
    monkeypatch.setattr(progress, 'query_read_feedback', lambda st, sid, *args, **kw: sid == 'used')
    steps = question_plan.research_steps(state)
    assert seen == ['paid', 'B', 'C', 'D']
    assert [(s['question'], s['remedy']) for s in steps] == [('B', 'read_source'), ('C', 'search'), ('D', 'search')]
    assert steps[0]['source'] == 'new' and steps[0]['location'] == dict(block=2, offset=5)


def test_guarded_execution_still_registers_intent_without_recording_an_attempt(state, monkeypatch):
    from finmy.search import research_path

    blocked = dict(operation_deferred=True)
    monkeypatch.setattr(research_path, 'guard', lambda *args: blocked)
    action = dict(action='search', question='paid', query='statement')
    result = research_direction.execute_research(state, action, lambda: pytest.fail('blocked'))
    assert result is blocked
    [(rid, row)] = state.data['research_directions'].items()
    assert row['questions'] == ['paid'] and row['attempts'] == [] and row['status'] == 'open'
    assert state.events == [dict(action='direction_path_deferred', direction_id=rid, operation='search')]
