"""Integration over the existing state/read/presentation protocol; no external calls."""
from finmy.search.agent import execute_action, context_for, model_context
from finmy.search.state import SearchState, SearchConfig
from finmy.search.tools import SearchTools
from finmy.search.inspection import accept_presentation
from finmy.search.evidence import record_passages
from finmy.search.adaptive_reading import short_completion_candidates


def setup(tmp_path):
    cfg=SearchConfig(research_direction={'enabled':True},adaptive_reading={'enabled':True,'short_document_max_chars':6000})
    task=dict(target_type='event',target_name='Orion investment',query_text='Research Orion investment conditions and decisions.',key_words=['Orion'],catalog=dict(kind='person_event',person_name='Ada Vale',event_name='Orion investment'),research_scope=dict(include='Orion investment'))
    state=SearchState(tmp_path,'case',task=task,config=cfg)
    tools=SearchTools(state)
    sid=tools.sources.register('https://example.org/notice',title='Orion investment notice')
    blocks=[dict(text='Orion investment terms are 10 percent.'),dict(text='Ada Vale said the management was excellent.')]
    tools.sources.save_raw(sid,b'notice','txt',parsed=dict(status='success',blocks=blocks))
    return state,tools,sid


def test_auto_short_read_returns_both_blocks_without_marking(tmp_path):
    state,tools,sid=setup(tmp_path)
    result=execute_action(state,tools,dict(action='read_source',source=sid,query='investment terms',question='Orion terms'))
    assert result['reading']['adaptive_mode']=='full'
    assert {s['block'] for s in result['spans']}=={0,1}
    assert not state.data.get('priority_passages')
    assert not state.data.get('passage_reviews')
    assert state.data['usage']['search']==0
    assert len(state.data['research_directions'])==1


def test_marked_short_source_offer_does_not_change_state(tmp_path):
    state,tools,sid=setup(tmp_path)
    doc=tools.sources.document(sid)
    # Simulate a previously presented and selected first block; all second-block
    # coordinates must remain unread until the regular accept_presentation step.
    state.reading(sid)
    state.data['sources'][sid]['read_ranges']=[dict(version=doc['version'],block=0,start=0,end=len(doc['blocks'][0]['text']))]
    record_passages(state,[dict(source_id=sid,block=0,start=0,end=len(doc['blocks'][0]['text']))])
    before=list(state.data['sources'][sid]['read_ranges'])
    rows=short_completion_candidates(state,1600)
    assert rows and all(x['block']==1 for x in rows[0]['spans'])
    assert state.data['sources'][sid]['read_ranges']==before
    accept_presentation(state,dict(cached_evidence=rows))
    assert any(r['block']==1 for r in state.data['sources'][sid]['read_ranges'])
