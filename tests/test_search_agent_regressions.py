"""Offline regressions for generic multi-provider search and bounded handoff."""
import json
import socket
from dataclasses import asdict
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from finmy.search.agent import SYSTEM_PROMPT, context_for, run_agent
from finmy.search.pipeline import run_search
from finmy.search.sources import SourceStore
from finmy.search.state import SearchConfig, SearchState
from finmy.search.tools import SearchTools, request_payload


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket.socket, 'connect', lambda *a: pytest.fail('Unexpected network'))


def task(kind='event'):
    return dict(target_type=kind, target_name='Example '+kind,
                query_text='Trace actions and unresolved outcomes; preserve uncertainty')


def transport(provider, payload, config):
    item=dict(url='https://example.org/'+provider, title=provider,
              name=provider, text='Expansion was announced. Completion is not confirmed.')
    if provider=='baidu': return {'references':[item]}
    if provider=='bocha': return {'data':{'webPages':{'value':[item]}}}
    return {'results':[item]}


def model(context):
    if context['phase']=='finalize':
        return dict(action='finish',source_ids=[s['source_id'] for s in context['sources'] if s['reviewed']],
                    gaps=['Completion remains unconfirmed'],reason='low_gain')
    if not context['sources']: return dict(action='search',query='example milestones')
    source=next(s for s in context['sources'] if not s['reviewed'])
    return dict(action='read_source',source=source['source_id'])


@pytest.mark.parametrize('kind',['event','person','company'])
def test_joint_full_chain_resume_and_independent_source_text(tmp_path,kind):
    options=dict(root=tmp_path,task_id='case',model=model,transport=transport,
                 fetcher=lambda u:(b'Expansion was announced. Completion is not confirmed.','txt','utf-8'))
    config=SearchConfig(providers=['baidu','bocha','exa'],max_search_requests=3,max_model_calls=5)
    first=run_search(task(kind),config=config,max_steps=3,**options)
    assert first['status']=='paused'
    final=run_search(**options)
    assert final['status']=='finished'
    assert final['usage']=={'model':5,'search':3}
    payload=json.loads(Path(final['builder_input_path']).read_text())
    assert set(payload)=={'user_query','samples'}
    assert len(payload['samples'])==1  # Identical documents are packaged once; aliases are recorded.
    assert all('Completion is not confirmed.' in s['content'] for s in payload['samples'])
    from finmy.generic import DataSample,UserQueryInput
    UserQueryInput(**payload['user_query'])
    for sample in payload['samples']: DataSample(**sample)
    state=SearchState(tmp_path,'case')
    assert any(s['status']=='partial' for s in state.data['sources'].values())
    assert json.loads((state.run_dir/'checkpoint.json').read_text())['review_required']


def test_selected_provider_constraints_match_validation(tmp_path):
    state=SearchState(tmp_path,'case',task=task(),config=SearchConfig(providers=['exa','baidu','bocha']))
    c=context_for(state)['tool_constraints']
    assert c['requests_per_new_query']==3 and c['provider_query_max_units']['baidu']==72
    variant = c['search_template']['provider_queries']['baidu']
    request_payload('baidu', variant, state.config)
    request_payload('baidu','中'*36,state.config)
    with pytest.raises(ValueError):request_payload('baidu','中'*37,state.config)
    state.config.providers=['exa','bocha']
    c = context_for(state)['tool_constraints']
    assert c['query_max_units'] is None
    assert 'provider_queries' not in c['search_template'] and 'provider_query_max_units' not in c


def test_eof_is_not_partial_and_reread_does_not_duplicate_ranges(tmp_path):
    state=SearchState(tmp_path,'case',task=task())
    store=SourceStore(state);sid=store.register('https://example.org/a')
    store.save_raw(sid,b'Only extracted text.','txt',partial=True)
    first=store.read(sid)
    assert first['status']=='partial' and first['at_end_of_saved_text']
    assert context_for(state)['sources'][0]['read_progress']['at_end_of_saved_text']
    with pytest.raises(ValueError,match='End of saved text'):store.read(sid,block=1)
    with pytest.raises(ValueError,match='End of saved text'):store.read(sid,block=0,offset=20)
    store.read(sid,block=0)
    assert len(state.data['sources'][sid]['read_ranges'])==1


def test_last_call_cannot_spend_search_budget_or_fabricate_handoff(tmp_path):
    result=run_search(task(),root=tmp_path,task_id='case',config={'max_model_calls':1},
        model=lambda c:dict(action='search',query='extra'),transport=lambda *a:pytest.fail('No research in finalization'))
    assert result['status']=='limit' and result['usage']=={'model':1,'search':0}
    assert result['builder_input_path'] is None
    checkpoint=json.loads((Path(result['run_dir'])/'checkpoint.json').read_text())
    assert checkpoint['handoff_created'] is False


def test_finalization_recovers_earlier_read_text_and_retries_invalid_ids(tmp_path):
    config=SearchConfig(max_model_calls=8)
    state=SearchState(tmp_path,'case',task=task(),config=config)
    store=SourceStore(state)
    for name,text in [('a',b'First action was conditional.'),('b',b'Later action remains unknown.')]:
        sid=store.register('https://example.org/'+name);store.save_raw(sid,text,'txt');store.read(sid)
    state.data['usage']['model']=6;state.data['feedback']={'source_id':sid};state.save()
    calls=[]
    def decide(c):
        calls.append(c)
        assert c['phase']=='finalize'
        assert any('conditional' in ' '.join(p['text'] for p in e.get('read_evidence',[])) for e in c['sources'])
        return dict(action='finish',source_ids=['bad'] if len(calls)==1 else [s['source_id'] for s in c['sources']],gaps=['Unresolved'],reason='low_gain')
    run_agent(state,SearchTools(state),decide)
    assert state.data['status']=='finished' and state.data['usage']['model']==8
    assert calls[1]['feedback']['hint']=='Unknown source ID: bad'


def test_document_budget_omits_whole_paragraphs_and_records_gap(tmp_path):
    config=SearchConfig(max_model_calls=1,max_builder_material_chars=500,max_model_context_chars=len(SYSTEM_PROMPT)+2000)
    state=SearchState(tmp_path,'case',task=task(),config=config);store=SourceStore(state)
    for name,text in [('small',b'Not yet approved.'),('big',b'x'*2000)]:
        sid=store.register('https://example.org/'+name);store.save_raw(sid,text,'txt');store.read(sid)
    c=context_for(state)
    assert len(SYSTEM_PROMPT)+len(json.dumps(c,ensure_ascii=False))<=config.max_model_context_chars
    assert all('read_ranges' not in source for source in c['sources'])
    assert all(len(json.dumps(source.get('read_evidence',[]),ensure_ascii=False)) <= 3200 for source in c['sources'])
    run_agent(state,SearchTools(state),model)
    selection=json.loads((state.run_dir/'selection.json').read_text())
    assert any('omitted' in g for g in selection['gaps'])


def test_tampered_evidence_cannot_enter_finalization_context(tmp_path):
    state=SearchState(tmp_path,'case',task=task(),config=SearchConfig(max_model_calls=1))
    store=SourceStore(state);sid=store.register('https://example.org/a')
    doc=store.save_raw(sid,b'Original.','txt');store.read(sid)
    (state.root/'sources'/sid/doc['version']/'raw').write_bytes(b'Changed.')
    with pytest.raises(ValueError,match='integrity'): context_for(state)


def test_search_model_does_not_overwrite_builder_model(tmp_path,monkeypatch):
    from finmy.runner import search_pipeline_runner as runner
    seen=[]
    class FakeModel:
        def __init__(self,config):seen.append(config.lm_name)
        def __call__(self,context):return model(context)
    monkeypatch.setattr('finmy.search.agent.LmbaseModel',FakeModel)
    build=Mock();build.lm_build_pipeline_with_contents.return_value={'fixture':'graph'}
    factory=Mock(return_value=build);monkeypatch.setattr(runner,'_create_pipeline',factory)
    cfg=dict(builder_config={'lm_name':'ark/builder-test'},search_config=dict(mode='agent',enhancement=dict(
        lm_name='ark/search-test',providers=['baidu','bocha','exa'],max_model_calls=5)))
    result=runner.run_search_pipeline(cfg,'Example',[],tmp_path,search_dependencies=dict(
        transport=transport,fetcher=lambda u:(b'Not completed.','txt','utf-8')))
    assert result['status']=='finished' and seen==['ark/search-test']
    assert factory.call_args.args[0]['builder_config']['lm_name']=='ark/builder-test'


def test_default_search_profile_enables_bm25_and_leaves_network_off():
    repo=Path(__file__).resolve().parents[1]
    saved=yaml.safe_load((repo/'configs/search.yml').read_text())
    assert asdict(SearchConfig(**saved)) == saved
    assert saved['retrieval'] == {'mode': 'bm25'}
    assert saved['lm_name'] == 'ark/deepseek-v4-1-flash-261017'
    assert saved['generation_config'] == {'max_tokens':16384}
    assert saved['allow_network'] is False
    assert saved['max_builder_material_chars'] == 90000
    for name in ('build_only_agent.yml','build_only_sparse.yml'):
        builder=yaml.safe_load((repo/'configs'/name).read_text())
        assert builder['builder_config']['lm_name']!=saved['lm_name']


def test_daily_limits_and_followup_gap_guard(tmp_path):
    from finmy.search.agent import execute_action
    cfg=SearchConfig(providers=['baidu','bocha','exa'])
    assert (cfg.max_results,cfg.max_search_requests,cfg.max_read_sources,cfg.max_model_calls)==({'baidu':3,'bocha':3,'exa':5},24,40,80)
    state=SearchState(tmp_path,'case',task=task(),config=cfg)
    calls=[]
    def observed(provider,payload,config):
        calls.append(provider)
        return transport(provider,payload,config)
    tools=SearchTools(state,transport=observed)
    execute_action(state,tools,dict(action='search',query='announcement'))
    assert state.data['usage']['search']==3
    for gap in (None,'', '  ',42):
        action=dict(action='search',query='closing')
        if gap is not None:action['gap']=gap
        with pytest.raises(ValueError,match='Follow-up search requires gap'):
            execute_action(state,tools,action)
    assert calls==['baidu','bocha','exa']
    execute_action(state,tools,dict(action='search',query='closing',gap='No current source confirms whether the announced conditions were fulfilled'))
    assert calls==['baidu','bocha','exa']*2
    assert state.data['usage']['search']==6


def test_existing_task_keeps_previously_saved_limits(tmp_path):
    old=SearchConfig(max_results=10,max_search_requests=50,max_read_sources=12,max_model_calls=30,max_builder_material_chars=60000)
    SearchState(tmp_path,'case',task=task(),config=old)
    restored=SearchState(tmp_path,'case')
    assert asdict(restored.config)==asdict(old)


def test_oversize_query_skips_only_baidu_without_model_repair(tmp_path):
    config=SearchConfig(providers=['baidu','bocha','exa'],max_model_calls=6)
    state=SearchState(tmp_path,'case',task=task(),config=config)
    too_long='合并' * 19
    calls=[]
    contexts=[]
    def observed(provider,payload,config):
        calls.append(provider)
        return transport(provider,payload,config)
    def decide(context):
        contexts.append(context)
        if len(contexts)==1:return dict(action='search',query=too_long)
        if len(contexts)==2:
            assert calls==['bocha','exa']
            assert context['feedback']['providers'][0]['status']=='skipped_length'
        return dict(action='finish',source_ids=[],gaps=['Sources not yet inspected'],reason='insufficient')
    run_agent(state,SearchTools(state,transport=observed),decide)
    assert state.data['status']=='insufficient'
    assert state.data['usage']=={'model':2,'search':2}
    assert calls==['bocha','exa']
