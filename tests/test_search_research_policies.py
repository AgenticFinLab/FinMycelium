"""No paid calls: direction accounting and versioned reading policy."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from finmy.search import research_direction as rd
from finmy.search.adaptive_reading import select_mode, section_spans, auto_section


def fake():
    class State:
        config=SimpleNamespace(research_direction={'enabled':True},adaptive_reading={'enabled':True},max_read_chars=16000)
        def __init__(self):
            self.data=dict(sources={'s':{'version':'v','read_ranges':[]}, 't':{'version':'v','read_ranges':[]}},
                           usage={'model':0},priority_passages=[],fact_checks=[])
            self.events=[]
        def trace(self,e): self.events.append(e)
        def save(self): pass
    return State()


def mark(s='s',start=0,end=20,version='v'):
    return dict(source_id=s,version=version,block=0,start=start,end=end)


def action(q='2013 warrant settlement explanation',source='s',query='warrants exercise shares'):
    return dict(action='read_source',source=source,question=q,query=query)


def attempt(state,a,spans=(),new_chars=0):
    state.data['usage']['model']+=1
    rid,row=rd.find_direction(state,a)
    result=dict(source_id=a['source'],version=state.data['sources'][a['source']]['version'],
                spans=list(spans),progress={'new_chars':new_chars})
    rd.record_attempt(state,a,rid,row,result,marks_before=[rd.loc(m) for m in state.data['priority_passages']],sources_before=set(state.data['sources']))
    return rid,row


def test_wait_for_presentation_then_credit_origin_not_current_direction():
    s=fake(); r,x=attempt(s,action(),[mark()],20)
    rd.reconcile(s,[mark()]);assert x['attempts'][0]['outcome'] is None
    _,y=attempt(s,action('2011 dividend reaction','t','dividend income'),[mark('t')],20)
    s.data['priority_passages']=[mark()]
    rd.reconcile(s,[mark('t')]);assert x['gains']==1 and y['gains']==0
    rd.reconcile(s,[]);assert y['consecutive_no_gain']==1


def test_deferred_repeated_path_new_source_version_query_allowed():
    s=fake();a=action()
    for _ in range(4):r,x=attempt(s,a)
    assert x['status']=='deferred' and rd.guard(s,a,r,x)['operation_deferred']
    assert rd.guard(s,dict(a,source='t'),r,x) is None
    assert rd.guard(s,dict(a,query='warrants exercise shares 13062594'),r,x) is None
    s.data['sources']['s']['version']='v2'
    assert rd.guard(s,a,r,x) is None


def test_same_question_alias_and_cross_source():
    s=fake();r,x=attempt(s,action())
    s.data['fact_checks']=[dict(question='amendment explanation',replaces=['2013 warrant settlement explanation'])]
    r2,_=rd.find_direction(s,action('amendment explanation','t'))
    assert r2==r


def test_unrelated_progress_does_not_reset_direction():
    s=fake();a=action()
    for _ in range(4):r,x=attempt(s,a)
    _,y=attempt(s,action('2011 dividend reaction','t','dividend income'),[mark('t')],20)
    s.data['priority_passages']=[mark('t')];rd.reconcile(s,[])
    assert x['consecutive_no_gain']==4 and y['gains']==1


def test_no_double_credit_and_extend_mark():
    s=fake();r,x=attempt(s,action(),[mark()],20)
    s.data['priority_passages']=[mark(end=10)];rd.reconcile(s,[])
    _,x=attempt(s,action(),[mark()],0);rd.reconcile(s,[])
    assert x['gains']==1
    _,x=attempt(s,action(),[mark()],0)
    s.data['priority_passages'].append(mark());rd.reconcile(s,[])
    assert x['gains']==2


def test_new_lead_not_evidence_gain():
    s=fake();a=dict(action='search',query='Goldman redemption',question='redemption reaction')
    r,x=rd.find_direction(s,a); before=set(s.data['sources']);s.data['sources']['new']={}
    rd.record_attempt(s,a,r,x,{},marks_before=[],sources_before=before)
    assert x['gains']==0 and x['attempts'][-1]['outcome']=='new_lead'


def test_guard_cursor_preserves_unread_tail():
    s=fake();a=action();a.pop('query');a['location']={'block':0,'offset':20}
    for _ in range(4):r,x=attempt(s,a)
    assert rd.guard(s,a,r,x) is None
    s.data['sources']['s']['read_ranges']=[dict(version='v',block=0,start=0,end=30)]
    assert rd.guard(s,a,r,x)


def test_disabled_direction_is_noop():
    s=fake();s.config.research_direction={'enabled':False};old=deepcopy(s.data)
    assert rd.execute_research(s,action(),lambda:{'ok':True})=={'ok':True}
    assert s.data==old


def test_view_bounded_and_full_ledger_preserved():
    s=fake()
    for i in range(30):rd.find_direction(s,action(q='unique'+str(i)))
    old=deepcopy(s.data);v=rd.view(s)
    assert len(v['directions'])<=10 and v['total']==30 and s.data==old


def doc(texts,status='success'):
    return dict(version='v',status=status,blocks=[dict(text=x) for x in texts])


def test_short_query_full_long_focused_and_partial_status():
    s=fake();d=doc(['notice','Buffett statement'],'partial')
    assert select_mode(s.config,d,query='terms')=='full'
    assert d['status']=='partial'
    assert select_mode(s.config,doc(['a'*7000]),query='terms')=='focused'
    assert select_mode(s.config,d,query='terms',ranges=[dict(version='v',block=i,start=0,end=len(b['text'])) for i,b in enumerate(d['blocks'])])=='focused'
    assert select_mode(s.config,d,query='terms',requested='focused')=='focused'


def test_section_exact_coordinates_and_budget():
    d=doc(['Q: why?', 'A: cash and shares.', 'other'])
    hit=dict(block=1,start=0,end=8,text=d['blocks'][1]['text'][:8])
    assert auto_section(d,[hit])
    spans=section_spans(d,[hit],30)
    assert sum(s['end']-s['start'] for s in spans)<=30
    for s in spans:assert s['text']==d['blocks'][s['block']]['text'][s['start']:s['end']]
    assert any(s['block']==0 for s in spans)


def test_section_and_full_mode_validation():
    s=fake();d=doc(['a'])
    with pytest.raises(ValueError):select_mode(s.config,d,'full',query='q')
    with pytest.raises(ValueError):select_mode(s.config,d,'section')
    s.config.adaptive_reading={'enabled':False}
    assert select_mode(s.config,d,query='q')=='focused'
