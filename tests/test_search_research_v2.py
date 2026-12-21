"""Offline policy tests. All test documents are synthetic versioned originals."""
from copy import deepcopy
from types import SimpleNamespace
import pytest
from finmy.search import research_path as rp, source_family as sf, decision_policy as dp
from finmy.search import research_direction as rd
from finmy.search.memory import fact_memory_id
from finmy.search.embedding.base import EmbeddingProvider
from finmy.search.vector_store.base import VectorStore
from finmy.search.retrievers.base import RetrievalRecord, RetrievalQuery
from finmy.search.retrievers.grep import GrepRetriever
from finmy.search.retrievers.direct import DirectLinkRetriever
from finmy.search.retrievers.bm25 import BM25Retriever
from finmy.search.retrievers.hybrid import HybridRetriever


@pytest.fixture
def state(monkeypatch):
    text=' '.join('document section number '+str(i)+' discusses different accounting disclosures and investment terms' for i in range(120))
    docs={sid:{'version':'v','blocks':[{'text':body}]} for sid,body in [('a',text),('b',text+' unique annex'),('c','different document '+text[:80])]}
    class State:
        config=SimpleNamespace(research_direction={'enabled':True,'version':'v2'},
            adaptive_reading={'enabled':True,'short_document_max_chars':100},
            max_read_chars=16000,retrieval={'mode':'bm25'},max_read_sources=40,
            max_search_requests=24,providers=['exa'],max_model_context_chars=180000)
        def __init__(self):
            self.data=dict(sources={sid:dict(version='v',status='success',url='https://example.org/'+sid,
                read_ranges=[dict(version='v',block=0,start=0,end=len(doc['blocks'][0]['text']))]) for sid,doc in docs.items()},
                research_directions={},priority_passages=[],fact_checks=[],usage={'model':0,'search':1},read_sources=['a','b','c'])
            self.events=[]
        def trace(self,e): self.events.append(e)
        def save(self): pass
    s=State();s.docs=docs
    monkeypatch.setattr(sf,'document',lambda st,sid:st.docs[sid])
    monkeypatch.setattr(rp,'_novel_query',lambda *args:False)
    return s


def read(s='a',query='Goldman warrant shares settlement gain',**kwargs):
    return dict(action='read_source',source=s,query=query,**kwargs)


def record(s, action, rid=None, outcome='no_gain'):
    s.data['usage']['model']+=1
    if rid is None:
        rid,row=rd.find_direction(s,action)
    else:
        row=s.data['research_directions'].setdefault(rid,dict(label=rid,questions=[],attempts=[],gains=0,status='active',consecutive_no_gain=0))
    a=dict(call=s.data['usage']['model'],operation=action['action'],source_id=action.get('source'),version='v',
           query=action.get('query',''),location=action.get('location'),outcome=outcome,new_chars=0,provider_queries={},ranges=[])
    row['attempts'].append(a)
    return rid


def stall(s):
    for i in range(4):record(s,read('a' if i%2==0 else 'b'),rid='R'+str(i%2))


def test_interfaces_remain_abstract():
    with pytest.raises(TypeError):EmbeddingProvider()
    with pytest.raises(TypeError):VectorStore()


def test_same_document_only_high_overlap(state):
    assert sf.members(state,'a',['a','b','c'])==['a','b']
    assert not sf.same_document(sf.shingles('short text'),sf.shingles('other text'))


def test_shared_path_across_direction_ids(state):
    stall(state)
    result=rp.guard(state,read('b','Goldman warrants settlement shares',direction_id='R1'))
    assert result['operation_deferred'] and result['consecutive_no_gain']==4
    assert result['source_ids']==['a','b']
    assert rp.guard(state,read('c')) is None
    assert rp.guard(state,read('a','preferred dividend redemption')) is None


def test_changed_version_or_new_cursor_reopens(state):
    stall(state)
    state.data['sources']['a']['version']='v2';state.docs['a']['version']='v2'
    assert rp.guard(state,read('a')) is None
    state.data['sources']['a']['version']='v';state.docs['a']['version']='v'
    state.data['sources']['a']['read_ranges'][0]['end']=20
    a={'action':'read_source','source':'a','location':{'block':0,'offset':20}}
    assert rp.guard(state,a) is None


def test_new_located_match_can_reopen(state,monkeypatch):
    stall(state);monkeypatch.setattr(rp,'_novel_query',lambda *args:True)
    assert rp.guard(state,read('a','Goldman warrant shares gain net')) is None


def test_gain_not_other_direction_resets_path(state):
    stall(state);record(state,read('c'),outcome='gain')
    assert rp.guard(state,read('a'))
    record(state,read('a'),outcome='gain')
    assert rp.guard(state,read('a')) is None


def test_fallback_selection_does_not_mutate_original_or_budgets(state):
    stall(state)
    a=read(fallback_action=dict(action='search',query='another event interview',gap='missing account'),fact_checks=[])
    old=deepcopy(a);usage=deepcopy(state.data['usage'])
    chosen,error=dp.choose(state,a)
    assert not error and chosen['action']=='search' and chosen['fact_checks']==[]
    assert a==old and state.data['usage']==usage
    assert state.events[-1]['selected']=='fallback'


def test_invalid_fallback_and_stall_count(state):
    stall(state)
    for i in range(dp.LIMIT):
        chosen,err=dp.choose(state,read(fallback_action=dict(action='read_source',source='c',fact_checks=[])))
        assert chosen is None and err['consecutive_rejections']==i+1
    assert dp.stop(state)


def test_search_budget_admits_valid_read_fallback(state):
    state.data['usage']['search']=24
    chosen,error=dp.choose(state,dict(action='search',query='new interview',gap='missing',fallback_action=read('c')))
    assert not error and chosen['source']=='c'


def test_independent_question_identity(state):
    state.data['fact_checks']=[dict(question='shares actually received',status='supported',source_ids=[],detail='actual',replaces=['receipt']),
        dict(question='shares planned',status='planned',source_ids=[],detail='planned')]
    a=read(question_id=fact_memory_id('receipt'))
    chosen,error=dp.choose(state,a)
    assert not error and chosen['question']=='shares actually received'
    with pytest.raises(ValueError):dp.resolve_question(state,dict(a,question='shares planned'))


def test_workspace_exhausted_family_and_question_ids(state):
    stall(state)
    state.data['fact_checks']=[dict(question='actual receipt',status='supported',source_ids=['a'],detail='known'),
        dict(question='personal explanation',status='missing',source_ids=[],detail='unknown')]
    state.data['research_directions']['R0']['questions']=['actual receipt','personal explanation']
    view=dp.view(state)
    assert any(p['status']=='exhausted' and set(p['source_ids'])=={'a','b'} for p in view['paths'])
    row=next(r for r in view['directions'] if r['direction_id']=='R0')
    assert {q['status'] for q in row['questions']}=={'supported','missing'}
    assert any(c['question']=='personal explanation' for c in view['alternative_questions'])


def test_hybrid_retrieval_and_exact_matches():
    rows=[RetrievalRecord('a','13,062,594 shares',{'source_id':'S1','version':'v','block':1,'start':0,'end':17}),
          RetrievalRecord('b','shares planned'),RetrievalRecord('c','different topic')]
    r=HybridRetriever([GrepRetriever(rows),BM25Retriever(rows),DirectLinkRetriever(rows)])
    hits=r.retrieve(RetrievalQuery('13,062,594',top_k=3,linked_ids=['c']))
    assert {h.record.id for h in hits}=={'a','c'}
    assert next(h for h in hits if h.record.id=='a').record.metadata['block']==1
    assert r.retrieve(RetrievalQuery('shares',filters={'source_id':'S1'}))[0].record.id=='a'


def test_hybrid_recall_does_not_turn_hits_into_evidence(state):
    from finmy.search.memory import recall_memory
    state.data['fact_checks']=[dict(question='exact shares',detail='13,062,594',status='supported'),dict(question='planned',detail='shares',status='planned')]
    before=deepcopy(state.data)
    result=recall_memory(state,dict(type='fact',query='13,062,594'))
    assert result['records'][0]['record']['question']=='exact shares'
    assert state.data==before

def test_read_selector_feedback_preserves_question_and_unambiguous_fallback(state):
    action = dict(action='read_source', source='a', question='Which board?', query='appointment',
                  location={'block':0, 'offset':0})
    snapshot = deepcopy(action)
    chosen, feedback = dp.choose(state, action)
    assert chosen is None and 'Keep the same question' in feedback['hint']
    assert action == snapshot and state.data['usage']['search'] == 1
    alternative = dict(action='read_source', source='a', location={'block':0, 'offset':0})
    chosen, feedback = dp.choose(state, dict(action, fallback_action=alternative))
    assert feedback is None and chosen == alternative
