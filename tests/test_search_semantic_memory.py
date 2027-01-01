"""Offline controller tests. The fake provider does not measure Qwen accuracy."""
from types import SimpleNamespace
import json
import sys
import numpy as np
import pytest
from finmy.search import semantic_memory as sm, research_gain as gain, research_direction as direction
from finmy.search.retrievers.base import RetrievalRecord, RetrievalQuery
from finmy.search.retrievers.dense import DenseRetriever
from finmy.search.vector_store.base import VectorRecord
from finmy.search.vector_store.numpy_store import NumPyVectorStore


class Fake:
    model_id='test-model'; dimension=3
    def __init__(self): self.calls=[]
    def _encode(self,texts):
        return [[1.,0.,0.] if ('share' in t.lower() or 'holding' in t.lower()) else [0.,1.,0.] for t in texts]
    def embed_documents(self,texts):
        self.calls.append(('doc',list(texts)));return self._encode(texts)
    def embed_queries(self,texts,*,instruction=None):
        self.calls.append(('query',list(texts),instruction));return self._encode(texts)


def test_store_round_trip_and_filters(tmp_path):
    path=tmp_path/'v.npz';store=NumPyVectorStore('m',3,path)
    store.upsert([VectorRecord('a',[2,0,0],{'kind':'fact'}),VectorRecord('b',[0,1,0],{'kind':'source'})])
    assert store.search([1,0,0],2)[0].id=='a'
    assert store.search([1,0,0],2,filters={'kind':'source'})[0].id=='b'
    store.persist();store=NumPyVectorStore('m',3,path)
    assert np.allclose(store.get('a'),[1,0,0]);store.delete(['a']);store.persist()
    assert NumPyVectorStore('m',3,path).get('a') is None
    with pytest.raises(ValueError):NumPyVectorStore('other',3,path)
    with pytest.raises(ValueError):store.upsert([VectorRecord('bad',[float('nan'),0,1])])
    with pytest.raises(ValueError):store.upsert([VectorRecord('bad',[0,0,0])])


def test_cache_roles_instructions_and_stale_ids(tmp_path):
    p=Fake();cache=NumPyVectorStore(p.model_id,p.dimension,tmp_path/'cache.npz');s=sm.SemanticSession(p,cache)
    docs=[RetrievalRecord('old','shares'),RetrievalRecord('unrelated','building')]
    assert s.rank_many(docs,['shares'],instruction='I')[0][0].id=='old'
    count=len(p.calls);s.rank_many(docs,['shares'],instruction='I');assert len(p.calls)==count
    assert s.rank_many([RetrievalRecord('new','shares')],['shares'],instruction='I')[0][0].id=='new'
    assert len(p.calls)==count
    s.rank_many(docs,['shares'],instruction='different');assert len(p.calls)==count+1
    p2=Fake();s2=sm.SemanticSession(p2,NumPyVectorStore(p2.model_id,p2.dimension,tmp_path/'cache.npz'))
    assert s2.rank_many(docs,['shares'],instruction='I')[0][0].id=='old';assert not p2.calls


def test_dense_retriever_contract():
    p=Fake();s=sm.SemanticSession(p,NumPyVectorStore(p.model_id,p.dimension))
    ret=DenseRetriever([RetrievalRecord('a','shares',{'kind':'fact'}),RetrievalRecord('b','building',{'kind':'source'})],s)
    assert ret.retrieve(RetrievalQuery('holding',2))[0].record.id=='a'
    assert [h.record.id for h in ret.retrieve(RetrievalQuery('holding',2,filters={'kind':'source'}))]==['b']
    assert ret.retrieve(RetrievalQuery('',2))==[]


def mark(s):return dict(source_id=s,version='v',block=0,start=0,end=15)


@pytest.fixture
def state(monkeypatch,tmp_path):
    p=Fake();st=SimpleNamespace(config=SimpleNamespace(research_direction=dict(enabled=True,version='v2',substantive_gain=True,
        embedding=dict(enabled=True)),max_model_context_chars=180000),run_dir=tmp_path,
        data=dict(usage={'model':1},priority_passages=[],fact_checks=[],sources={s:dict(version='v') for s in 'abcd'}),
        save=lambda:None,trace=lambda e:None)
    st._semantic_session=sm.SemanticSession(p,NumPyVectorStore(p.model_id,p.dimension))
    monkeypatch.setitem(sys.modules,'finmy.search.inspection',SimpleNamespace(
        presented_ranges=lambda st,s,v: [mark(s)] if s!='d' else [], context_passages=lambda ctx:ctx.get('originals',[])))
    monkeypatch.setitem(sys.modules,'finmy.search.evidence',SimpleNamespace(validate_passage=lambda st,m:m.copy()))
    monkeypatch.setattr(gain,'_text',lambda st,r:'unique original '+r[0])
    return st


def claim(s,text,kind='new',**kw):return dict(mark(s),detail=text,kind=kind,**kw)


def record_first(state,text='Shares planned for delivery'):
    state.data['priority_passages']=[mark('a')]
    assert gain.review(state,[claim('a',text)],[])['accepted']
    state.data['usage']['model']=2
    state.data['priority_passages'].append(mark('b'))


def offer(state, phase='research'):
    return sm.enrich_context(state, {'phase':phase}, json.dumps, 0)['semantic_gain_review']['pending']


def verdict(state, rid, kind, reason='Material difference in the supplied original.'):
    ctx = sm.enrich_context(state, {'phase':'research'}, json.dumps, 0)
    targets = sm.offered_duplicate_targets(ctx)
    item = dict(id=rid, verdict=kind, reason=reason)
    if kind == 'redundant' and targets.get(rid):
        item['duplicate_of'] = targets[rid][0]
    return gain.review(state, [], gain.snapshot(state), semantic_reviews=[item],
                       offered_ids=sm.offered_review_ids(ctx), offered_targets=targets)


def test_repeat_requires_comparison_and_does_not_reset(state):
    record_first(state,'Shares held at year end')
    row=gain.review(state,[claim('b','Year end holding of shares')],[gain.loc(mark('a'))])
    assert not row['accepted'] and row['semantic_pending_count']==1 and row['consecutive_no_gain']==0
    assert row['outcome'] == 'pending_review'
    item=offer(state)[0]
    assert item['related'][0]['gain_id']=='G-000001-001' and item['original_text']=='unique original b'
    state.data['usage']['model']=3
    row=verdict(state,item['id'],'redundant')
    assert row['redundant']==1 and not row['accepted'] and row['consecutive_no_gain']==1
    assert not row['semantic_pending_count']
    assert state.data['substantive_progress']['semantic_review_records'][item['id']]['status']=='redundant'


def test_planned_actual_high_similarity_does_not_merge(state):
    record_first(state)
    row=gain.review(state,[claim('b','Shares actually received')],[gain.loc(mark('a'))])
    assert not row['accepted']
    rid=offer(state)[0]['id']
    state.data['usage']['model']=3
    row=verdict(state,rid,'new','Previously planned, now documented actual receipt')
    assert len(row['accepted'])==1 and row['consecutive_no_gain']==0
    assert row['accepted'][0]['compared_to'] and row['accepted'][0]['semantic_review_id']==rid
    state.data['usage']['model']=4
    row=gain.review(state,[],gain.snapshot(state),semantic_reviews=[dict(id=rid,verdict='new',reason='again')],offered_ids=[rid])
    assert not row['accepted'] and row['rejected']


def test_pending_persists_across_omission_and_checkpoint(state):
    record_first(state)
    gain.review(state,[claim('b','Shares actually received')],[gain.loc(mark('a'))])
    rid=offer(state)[0]['id']
    state.data['usage']['model']=3
    result=gain.review(state,[],gain.snapshot(state),offered_ids=[rid])
    assert not result['accepted'] and result['semantic_pending_count']==1
    assert result['semantic_reviews_omitted']==[rid]
    state.data=json.loads(json.dumps(state.data))
    state.data['usage']['model']=4
    assert offer(state)[0]['id']==rid
    result=verdict(state,rid,'strengthening')
    assert result['accepted'] and result['semantic_pending_count']==0


def test_pending_review_not_bypassed_by_resubmission(state):
    record_first(state)
    gain.review(state,[claim('b','Shares actually received',comparison={'G-000001-001':'unverified'})],[gain.loc(mark('a'))])
    rid=offer(state)[0]['id']
    state.data['usage']['model']=3
    row=gain.review(state,[claim('b','Different wording',comparison={'G-000001-001':'new'})],gain.snapshot(state))
    assert not row['accepted'] and row['semantic_pending_count']==1 and offer(state)[0]['id']==rid


def test_pending_can_be_reviewed_in_finalization(state):
    record_first(state)
    gain.review(state,[claim('b','Shares actually received')],[gain.loc(mark('a'))])
    rid=offer(state,'finalize')[0]['id']
    state.data['usage']['model']=3
    row=gain.review(state,[],gain.snapshot(state),semantic_reviews=[dict(id=rid,verdict='unsupported',reason='Original does not say actual receipt')],offered_ids=[rid])
    assert not row['accepted'] and not row['semantic_pending_count']
    assert state.data['substantive_progress']['semantic_review_records'][rid]['status']=='unsupported'
    assert mark('b') in state.data['priority_passages']


def test_unoffered_or_stale_review_cannot_credit(state):
    record_first(state)
    gain.review(state,[claim('b','Shares actually received')],[gain.loc(mark('a'))])
    rid=offer(state)[0]['id']; state.data['usage']['model']=3
    review=[dict(id=rid,verdict='new',reason='actual')]
    row=gain.review(state,[],gain.snapshot(state),semantic_reviews=review)
    assert row['rejected'] and row['semantic_pending_count']==1
    state.data['usage']['model']=4
    state.data['priority_passages']=[mark('a')]
    row=gain.review(state,[],gain.snapshot(state),semantic_reviews=review,offered_ids=[rid])
    assert row['rejected'] and row['semantic_pending_count']==1


def test_pending_grace_bounded_and_close(state):
    record_first(state)
    gain.review(state,[claim('b','Shares actually received')],[gain.loc(mark('a'))])
    rid=offer(state)[0]['id']
    for call in range(3,10):
        state.data['usage']['model']=call
        gain.review(state,[],gain.snapshot(state))
    assert gain.stalled(state,False)
    assert gain.pending_gap(state)
    gain.close_pending(state)
    assert not gain.pending_reviews(state)
    assert state.data['substantive_progress']['semantic_review_records'][rid]['status']=='unresolved'


def test_exact_detail_and_unpresented(state):
    record_first(state,'Shares planned for delivery')
    state.data['priority_passages'].append(mark('d'))
    row=gain.review(state,[claim('b','Shares planned for delivery'),claim('d','Shares actually received')],[gain.loc(mark('a'))])
    assert row['redundant']==0 and row['rejected'] and not row['accepted']
    assert row['semantic_pending_count']==1  # Equal detail alone does not prove equivalence.


def test_direction_comparison_respects_years(state,monkeypatch):
    state.data['research_directions']={'R-old':dict(label='2011 shares redemption',questions=['2011 shares redemption conditions'],attempts=[],status='active',gains=0,consecutive_no_gain=0)}
    monkeypatch.setattr(sm,'related_directions',lambda *args:[('R-old',.99)])
    rid,_=direction.find_direction(state,{'action':'search','question':'2013 shares redemption terms'})
    assert rid!='R-old'


def test_context_ceiling(state):
    record_first(state)
    state.config.max_model_context_chars=200
    ctx={'phase':'research','task':'a'*170};original=dict(ctx)
    assert sm.enrich_context(state,ctx,json.dumps,0)==original


def test_disabled_and_validation(state):
    state.config.research_direction['embedding']['enabled']=False
    ctx={'phase':'research'};assert sm.enrich_context(state,ctx,json.dumps,0)==ctx
    with pytest.raises(ValueError):sm.validate_options({'comparison_threshold':2})
    with pytest.raises(ValueError):sm.validate_options({'batch_size':True})


def test_fallback_is_explicit(state):
    state._semantic_session=SimpleNamespace(hits=0,misses=0)
    def bad(s):raise RuntimeError('embedding unavailable')
    assert sm.measured(state,'test',bad) is None
    assert not sm.enabled(state,'memory') and state.data['semantic_memory_status']['mode']=='lexical_fallback'


def test_omitted_version_credited_and_saved(state):
    state.data['priority_passages']=[mark('a')]
    item=claim('a','Shares actually received')
    item.pop('version')
    row=gain.review(state,[item],[])
    assert len(row['accepted'])==1 and row['accepted'][0]['version']=='v'
    assert 'version' not in item  # Never rewrite the model response.


def test_omitted_version_in_pending_review(state):
    record_first(state)
    item=claim('b','Shares actually received');item.pop('version')
    row=gain.review(state,[item],[gain.loc(mark('a'))])
    assert row['semantic_pending_count']==1
    state.data['usage']['model']=3
    rid=offer(state)[0]['id']
    row=verdict(state,rid,'new','Actual receipt, not intended delivery')
    assert len(row['accepted'])==1 and row['accepted'][0]['version']=='v'


@pytest.mark.parametrize('version',[None,'','wrong'])
def test_explicit_invalid_version_is_not_repaired(state,version):
    state.data['priority_passages']=[mark('a')]
    item=dict(claim('a','Shares actually received'),version=version)
    row=gain.review(state,[item],[])
    assert not row['accepted'] and row['rejected']


def test_omitted_version_ambiguous_or_stale(state,monkeypatch):
    entry=state.data['sources']['a'];entry['versions']=['v','old']
    state.data['priority_passages']=[mark('a')]
    item=claim('a','Shares actually received');item.pop('version')
    monkeypatch.setattr(sys.modules['finmy.search.inspection'],'presented_ranges',
                        lambda st,s,v:[dict(mark(s),version=v)])
    with pytest.raises(ValueError,match='uniquely'):
        gain.gain_coordinates(state,item)
    monkeypatch.setattr(sys.modules['finmy.search.inspection'],'presented_ranges',
                        lambda st,s,v:[dict(mark(s),version=v)] if v=='old' else [])
    with pytest.raises(ValueError,match='stale'):
        gain.gain_coordinates(state,item)


def test_omitted_version_does_not_relax_presentation_or_mark_gate(state):
    state.data['priority_passages']=[mark('d')]
    a=claim('a','Unkept shares');a.pop('version')
    d=claim('d','Unshown shares');d.pop('version')
    row=gain.review(state,[a,d],[])
    assert not row['accepted'] and len(row['rejected'])==2


def test_novelty_trace_includes_below_threshold_matches(state):
    record_first(state)
    events=[];state.trace=events.append
    assert not sm.comparison_needed(state,'unrelated building')
    event=next(e for e in events if e['action']=='semantic_novelty')
    assert event['matches'][0]['gain_id']=='G-000001-001'
    assert event['matches'][0]['score']==0
    assert event['threshold']==.78 and not event['comparison_triggered']
    assert event['mode']=='dense' and event['prior_count']==1
    assert sm.comparison_needed(state,'Shares actually received')
    assert events[-1]['comparison_ids']==['G-000001-001']


def test_pairwise_calibration_keeps_related_distinct_as_positive(state):
    from finmy.search.embedding_probe import calibrate
    pairs=[dict(id='a',prior='shares planned',candidate='shares received',label='related_distinct'),
           dict(id='b',prior='shares held',candidate='holding shares',label='redundant'),
           dict(id='c',prior='shares held',candidate='building',label='unrelated')]
    out=calibrate(state._semantic_session,pairs,[.78])
    assert out['thresholds'][0]['tp']==2 and out['thresholds'][0]['tn']==1
    assert out['thresholds'][0]['comparison_recall']==1
    assert not out['thresholds'][0]['missed_ids']


def test_verdict_instructions_only_appear_with_pending_comparisons(state):
    ctx = sm.enrich_context(state, {'phase': 'research'}, json.dumps, 0)
    assert 'semantic_gain_review' not in ctx
    record_first(state)
    ctx = sm.enrich_context(state, {'phase': 'research', 'originals': [
        dict(mark('b'), text='Shares actually received')]}, json.dumps, 0)
    view = ctx['semantic_gain_review']
    assert view['neighbors'] and not view['pending']
    assert 'allowed_verdicts' not in view and 'duplicate_of' not in view['instruction']


def test_semantic_review_schema_and_actual_offer(state):
    record_first(state)
    gain.review(state,[claim('b','Shares actually received')],[gain.loc(mark('a'))])
    ctx=sm.enrich_context(state, {'phase':'research','evidence_review':{'response_schema':{'properties':{},'required':['action']}}},json.dumps,0)
    ids=sm.offered_review_ids(ctx)
    assert ids and ctx['evidence_review']['required_semantic_review_ids']==list(ids)
    assert 'duplicate_of' in ctx['semantic_gain_review']['instruction']
    assert 'semantic_reviews' in ctx['evidence_review']['response_schema']['required']
    state.config.max_model_context_chars=200
    ctx=sm.enrich_context(state, {'phase':'research','task':'x'*170},json.dumps,0)
    assert not sm.offered_review_ids(ctx)
    assert gain.pending_reviews(state)[0]['id']==ids[0]


def test_review_records_accessible_through_gain_registry(state):
    from finmy.search.memory import _records
    record_first(state)
    gain.review(state,[claim('b','Shares actually received')],[gain.loc(mark('a'))])
    rid=offer(state)[0]['id']
    assert _records(state.data,'gain')[rid]['status']=='pending'
    gain.close_pending(state)
    assert _records(state.data,'gain')[rid]['status']=='unresolved'
