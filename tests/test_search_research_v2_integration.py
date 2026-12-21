"""Exercise the V2 wrapper over the real SearchState and cached source tools."""
import pytest
from finmy.search.agent import execute_action, context_for
from finmy.search import research_path
from test_search_research_policies_integration import setup


def test_fallback_executes_only_one_research_action(tmp_path, monkeypatch):
    state,tools,sid=setup(tmp_path)
    state.config.research_direction.update(version='v2',decision_policy=True)
    other=tools.sources.register('https://example.org/second',title='Other notice')
    tools.sources.save_raw(other,b'second','txt',parsed=dict(status='success',blocks=[dict(text='Other original evidence.')] ))
    monkeypatch.setattr(research_path,'guard',lambda st,a: {'kind':'research_path_exhausted','operation_deferred':True} if a.get('source')==sid else None)
    result=execute_action(state,tools,dict(action='read_source',source=sid,query='investment terms',
        fallback_action=dict(action='read_source',source=other,query='other evidence')))
    assert result['executed_action']['source']==other
    assert state.data['read_sources']==[other]
    assert state.data['usage']['search']==0
    assert sum(len(r['attempts']) for r in state.data['research_directions'].values())==1
    assert state.data['research_policy_rejections']==0


def test_rejection_finalization_is_separate_from_global_progress(tmp_path):
    state,tools,_=setup(tmp_path)
    state.config.research_direction.update(version='v2',decision_policy=True)
    state.data['research_policy_rejections']=5
    state.data['research_progress']={'consecutive_no_gain':0}
    context=context_for(state)
    assert context['phase']=='finalize'
    assert context['finalization_reason']=='research_path_stall'
    with pytest.raises(ValueError,match='Reserved finalization'):
        state.data['finalization_trigger']='research_path_stall'
        execute_action(state,tools,dict(action='read_source',source='https://example.org/third',query='something'))


def test_bm25_path_preview_uses_next_unread_matches(tmp_path):
    from finmy.search.retrieval import RetrievalSession
    state,tools,sid=setup(tmp_path)
    state.config.research_direction.update(version='v2',decision_policy=True)
    state.config.adaptive_reading['enabled']=False
    state.config.retrieval.update(mode='bm25',top_k=1)
    blocks=[dict(text='Investment committee roster.'),
            dict(text='Investment committee roster includes Ada Vale and other named members.')]
    doc=tools.sources.save_raw(sid,b'roster','txt',parsed=dict(status='success',blocks=blocks))
    action=dict(action='read_source',source=sid,query='investment committee roster')
    hits,_=RetrievalSession(state).rank(doc,action['query'])
    assert [h['block'] for h in hits]==[0]
    state.data['sources'][sid]['read_ranges']=[dict(version=doc['version'],block=0,start=0,end=len(blocks[0]['text']))]
    state.data['research_directions']={'R1':dict(attempts=[
        dict(call=i,operation='read_source',source_id=sid,version=doc['version'],
             query='investment committee',outcome='no_gain',ranges=[])
        for i in range(1,5)])}

    # A new discriminating term still has to occur in an unread match.
    assert research_path.guard(state,action) is None
    result=tools.read_source(sid,query=action['query'],agent_feedback=True)
    assert [s['block'] for s in result['spans']]==[1]
    assert result['progress']['new_chars']==len(blocks[1]['text'])
    assert research_path.guard(state,action)['operation_deferred']
