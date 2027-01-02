"""Direction trace attribution over synthetic, versioned read ranges."""
from types import SimpleNamespace

import pytest

from finmy.search import research_direction as directions
from finmy.search.memory import fact_memory_id


@pytest.fixture
def state():
    events = []
    return SimpleNamespace(
        config=SimpleNamespace(research_direction=dict(enabled=True, version='v2', substantive_gain=True)),
        data=dict(sources={'s': {'version': 'v'}}, usage={'model': 2}, priority_passages=[]),
        trace=events.append, events=events)


def mark(start, end, version='v'):
    return dict(source_id='s', version=version, block=0, start=start, end=end)


def read(state, question):
    action = dict(action='read_source', source='s', question=question)
    rid, row = directions.find_direction(state, action)
    result = dict(spans=[mark(2, 4), mark(6, 9)])
    directions.record_attempt(state, action, rid, row, result, marks_before=[], sources_before={'s'})
    return rid


def test_review_links_only_new_intersections_to_the_original_read(state):
    first = read(state, 'Who signed?')
    event = state.events[-1]
    assert event['origin_call'] == 2 and event['outcome'] is None
    assert event['question_id'] == fact_memory_id('Who signed?')
    state.data['usage']['model'] = 3
    second = read(state, 'When was payment due?')
    progress = dict(history=[], semantic_pending=[dict(claim=mark(1, 7))])
    state.data['substantive_progress'] = progress
    directions.reconcile(state)
    assert not any(e['action'] == 'direction_review' for e in state.events)

    # One claim spans both read ranges. Another adds nothing to either range.
    progress['semantic_pending'] = []
    progress['history'].append(dict(call=6, accepted=[
        mark(1, 9, 'old'), mark(1, 7), mark(0, 4), mark(7, 11)]))
    state.data['usage']['model'] = 7
    directions.reconcile(state)
    directions.reconcile(state)
    reviews = [e for e in state.events if e['action'] == 'direction_review']
    assert [(e['direction_id'], e['origin_call'], e['resolved_call'], e['outcome'], e['gain_ids'])
            for e in reviews] == [
        (first, 2, 7, 'gain', ['G-000006-002', 'G-000006-004']),
        (second, 3, 7, 'no_gain', [])]
    attempt = state.data['research_directions'][first]['attempts'][0]
    assert 'gain_ids' not in attempt and 'question_id' not in attempt


@pytest.mark.parametrize('outcome', ['gain', 'no_gain'])
def test_first_classification_settles_the_original_read_once(state, outcome):
    rid = read(state, 'Who signed?')
    row = state.data['research_directions'][rid]
    claim = mark(3, 5)
    progress = dict(history=[], unclassified_ranges=[claim])
    state.data['substantive_progress'] = progress
    state.data['usage']['model'] = 3
    directions.reconcile(state)
    assert row['attempts'][0]['outcome'] is None and row['consecutive_no_gain'] == 0

    state.data['usage']['model'] = 4
    progress['unclassified_ranges'] = []
    progress['history'].append(dict(call=4, accepted=[claim] if outcome == 'gain' else []))
    directions.reconcile(state)
    directions.reconcile(state)
    reviews = [e for e in state.events if e['action'] == 'direction_review']
    assert [(e['origin_call'], e['resolved_call'], e['outcome']) for e in reviews] == [(2, 4, outcome)]


def test_immediate_search_does_not_invent_a_question_from_query(state):
    action = dict(action='search', query='filing date')
    rid, row = directions.find_direction(state, action)
    directions.record_attempt(state, action, rid, row, {}, marks_before=[], sources_before={'s'})
    event = state.events[-1]
    assert event['action'] == 'direction_attempt' and event['outcome'] == 'no_gain'
    assert event['origin_call'] == 2 and event['question_id'] is None


@pytest.mark.parametrize('substantive', [True, False])
def test_unidentified_marks_keep_legacy_credit_without_gain_ids(state, substantive):
    state.config.research_direction['substantive_gain'] = substantive
    read(state, 'Who signed?')
    state.data['usage']['model'] = 3
    state.data['priority_passages'] = [mark(2, 4)]
    state.data['substantive_progress'] = dict(history=[dict(accepted=[mark(2, 4)])])
    directions.reconcile(state)
    event = state.events[-1]
    assert event['outcome'] == 'gain' and event['gain_ids'] == []
