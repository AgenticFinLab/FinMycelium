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
