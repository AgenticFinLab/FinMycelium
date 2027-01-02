"""Progress contracts from f494503. All inputs and decisions are local."""

from types import SimpleNamespace

from test_search_candidate_review import offline as offline, setup
from test_search_evidence_commit import shown

from finmy.search import attempt_ledger, inspection, progress, research_gain


def test_repair_only_preserves_streak_but_cannot_hide_an_actual_gain(tmp_path):
    state, tools = setup(tmp_path)
    state.config.research_direction.update(
        enabled=True, version='v2', substantive_gain=True, question_driven=True, embedding={'enabled': False}
    )
    _, _, _, ref = shown(tools, 'The board approved the transfer.')
    events = []
    state.trace = events.append
    state.data['usage']['model'] = 1
    research_gain.review(state, [], [])
    progress.record_progress(state, 'search', {})
    state.data['usage']['model'] = 2
    progress.record_progress(state, 'search', {'repair_only': True})
    correction = research_gain.review(state, [], [], repair_only=True)
    assert correction['outcome'] == 'no_gain'
    assert correction['consecutive_no_gain'] == state.data['research_progress']['consecutive_no_gain'] == 1

    state.data['usage']['model'] = 3
    inspection.commit_evidence(state, dict(priority_passages=[ref]))
    claim = dict(ref, kind='new', detail='Board approval')
    row = research_gain.review(state, [claim, claim], [], repair_only=True)
    assert row['repair_only'] and row['outcome'] == 'gain'
    assert row['new_mark_ranges'] == len(row['accepted']) == 1
    assert row['consecutive_no_gain'] == 0
    assert state.data['research_progress']['consecutive_no_gain'] == 1
    assert research_gain.review(state, [], []) == row
    assert [e['call'] for e in events if e['action'] == 'substantive_progress'] == [1, 2, 3]


def test_split_credit_is_global_and_resolves_in_origin_order():
    events = []
    claim = dict(source_id='s', version='v', block=0, start=3, end=14, kind='new', detail='Terms')

    def direction(call, start, end):
        attempt = dict(call=call, ranges=[['s', 'v', 0, start, end]])
        return dict(attempts=[attempt], status='active', gains=0, consecutive_no_gain=0)

    # A partly overlapping range retains the whole intersection if any part is new.
    directions = {'later': direction(2, 6, 20), 'first': direction(1, 0, 8), 'repeat': direction(3, 3, 14)}
    state = SimpleNamespace(
        data=dict(usage={'model': 5}, research_directions=directions,
                  substantive_progress={'history': [dict(call=4, accepted=[claim])]}),
        config=SimpleNamespace(research_direction=dict(enabled=True, version='v2', substantive_gain=True)),
        trace=events.append,
    )
    attempt_ledger.reconcile(state, pending=[claim])
    assert [e['origin_call'] for e in events] == [1, 2]
    assert directions['first']['attempts'][0]['credited'] == [['s', 'v', 0, 3, 8]]
    assert directions['later']['attempts'][0]['credited'] == [['s', 'v', 0, 6, 14]]
    state.data['usage']['model'] = 6
    attempt_ledger.reconcile(state)
    attempt_ledger.reconcile(state)
    assert [(e['origin_call'], e['resolved_call'], e['outcome'], e['gain_ids']) for e in events] == [
        (1, 5, 'gain', ['G-000004-001']),
        (2, 5, 'gain', ['G-000004-001']),
        (3, 6, 'no_gain', []),
    ]
