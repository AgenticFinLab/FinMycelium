"""Offline checks for the gain ledger and conservative recovery primitives."""
from types import SimpleNamespace
import sys
import pytest
from finmy.search import research_gain as gain, research_path as path
from finmy.search.finalization import merge_ranges, validated_marks, prepare_finish


def mark(s='a', start=0, end=15):
    return dict(source_id=s,version='v',block=0,start=start,end=end)


@pytest.fixture
def state(monkeypatch):
    st=SimpleNamespace(config=SimpleNamespace(research_direction=dict(enabled=True,version='v2',substantive_gain=True)),
        data=dict(usage={'model':1},priority_passages=[],fact_checks=[],sources={s:dict(version='v') for s in ('a','b','c')}),
        save=lambda:None,trace=lambda e:None)
    st.shown={'a':[mark()], 'b':[mark('b')], 'c':[]}
    monkeypatch.setitem(sys.modules,'finmy.search.inspection',SimpleNamespace(presented_ranges=lambda st,s,v:st.shown[s]))
    monkeypatch.setitem(sys.modules,'finmy.search.evidence',SimpleNamespace(validate_passage=lambda st,m:m.copy()))
    monkeypatch.setattr(gain,'_text',lambda st,r:'A confirmed act' if r[0] in ('a','b') else 'A different act')
    return st


def claim(s='a',kind='new'):
    return dict(mark(s),kind=kind,detail='Confirmed an action')


def test_gain_requires_kept_presented_original(state):
    state.data['priority_passages']=[mark(),mark('c')]
    result=gain.review(state,[claim(),claim('c')],[])
    assert len(result['accepted'])==1 and len(result['rejected'])==1
    assert result['consecutive_no_gain']==0


def test_same_text_other_host_is_not_gain(state):
    state.data['priority_passages']=[mark(),mark('b')]
    assert gain.review(state, [claim()], [])['accepted']
    state.data['usage']['model'] += 1
    result = gain.review(state, [claim('b')], [gain.loc(mark())])
    assert not result['accepted'] and result['redundant'] == 1
    assert state.data['substantive_progress']['additional_sources'][0]['source']['source_id'] == 'b'


def test_operational_progress_does_not_reset_streak(state):
    for i in range(1,9):
        state.data['usage']['model']=i
        state.data['research_progress']={'new_chars':1000,'consecutive_no_gain':0}
        gain.review(state,[],[])
        assert gain.stalled(state,False)==(i>=6)
        assert not gain.stalled(state,True)  # Newly pending work has its own bounded counter.
    assert gain.review(state,[],[])['consecutive_no_gain']==8


def test_pending_material_never_counts_as_no_gain_and_is_bounded(state):
    state.data['substantive_progress'] = dict(consecutive_no_gain=4, history=[])
    for call in range(1, 9):
        state.data['usage']['model'] = call
        row = gain.review(state, [], [], pending_material=True)
        assert row['outcome'] == 'pending_review' and row['consecutive_no_gain'] == 4
        assert row['pending_rounds'] == call and not row['accepted']
        assert gain.stalled(state, True) == (call == 8)


def test_unclassified_mark_remains_pending_until_adjudicated(state):
    state.data['priority_passages'] = [mark()]
    row = gain.review(state, [], [])
    assert row['outcome'] == 'pending_review' and row['consecutive_no_gain'] == 0
    state.data['usage']['model'] += 1
    row = gain.review(state, [], gain.snapshot(state))
    assert row['unclassified'] and row['pending_rounds'] == 2
    state.data['usage']['model'] += 1
    row = gain.review(state, [claim()], gain.snapshot(state))
    assert row['accepted'] and row['outcome'] == 'gain' and not row['unclassified']


def test_legacy_mark_without_a_judgment_resumes_as_pending(state):
    state.data['priority_passages'] = [mark()]
    state.data['substantive_progress'] = dict(consecutive_no_gain=6, history=[])
    row = gain.review(state, [], gain.snapshot(state))
    assert row['outcome'] == 'pending_review' and row['unclassified']
    assert row['consecutive_no_gain'] == 6 and not row['accepted']
    assert not gain.stalled(state, False)


def test_actual_gain_resets_streak(state):
    gain.review(state,[],[])
    state.data['usage']['model']=2
    state.data['priority_passages']=[mark()]
    assert gain.review(state,[claim()],[])['consecutive_no_gain']==0


def test_recovery_ranges_and_presented_validation(state):
    state.data['priority_passages']=[mark(),mark('c')]
    accepted,omitted=validated_marks(state)
    assert accepted==[mark()] and len(omitted)==1
    assert merge_ranges([mark(end=10),mark(start=8,end=15),mark(start=20,end=25)])==[mark(),mark(start=20,end=25)]


def test_rejection_survives_intervening_actions(state):
    blocked=dict(path_id='P-a',source_ids=['a','b'])
    action=dict(action='read_source',source='a',query='warrant settlement')
    assert path.record_rejection(state,action,blocked)['cumulative_rejections']==1
    state.data['usage']['model']=4
    action['source']='b'
    assert path.record_rejection(state,action,dict(blocked,path_id='P-b'))['cumulative_rejections']==2
    assert len(state.data['research_path_rejections'])==1


def test_finish_inherits_kept_sources(state,monkeypatch):
    monkeypatch.setitem(sys.modules,'finmy.search.review',SimpleNamespace(check_gaps=lambda checks,gaps:gaps))
    state.data['priority_passages']=[mark()]
    state.data['finalization_trigger']='substantive_stall'
    action=prepare_finish(state,dict(action='finish',reason='supported'))
    assert action['source_ids']==['a'] and action['reason']=='low_gain' and action['gaps']==[]
