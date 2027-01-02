"""Defaults, request preview and stop reporting agree without executing services."""
from dataclasses import asdict
import json
from pathlib import Path
import socket

import pytest
import yaml

from finmy.search.memory import WORKING_TARGET
from finmy.search.state import SearchConfig, SearchState
from finmy.search.control import SearchController
from finmy.search.summary import render
from finmy.workbench.search_defaults import load_defaults, save_preferences, clear_search_controls, request_preview, finalization_label


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket.socket,'connect',lambda *a:pytest.fail('No service during configuration'))


def test_evaluation_and_new_form_share_the_repository_search_profile(tmp_path):
    from finmy.search.eval import default_config
    expected=asdict(SearchConfig.from_profile())
    profile = yaml.safe_load((Path(__file__).resolve().parents[1]/'configs/search.yml').read_text())
    assert profile == expected
    assert expected['retrieval'] == {'mode': 'bm25'} and expected['lm_name'] == 'ark/deepseek-v4-1-flash-261017'
    assert load_defaults(tmp_path/'missing-profile.json')==expected
    assert asdict(default_config()) == {**expected, 'allow_network': True}
    assert expected['research_direction']['question_driven'] and expected['adaptive_reading']['enabled']
    assert expected['research_direction']['embedding']['comparison_threshold'] == 0.65
    embedding = expected['research_direction']['embedding']
    assert (embedding['provider'], embedding['model'], embedding['dimensions']) == (
        'ark', 'doubao-embedding-vision-251215', 2048)
    assert embedding['on_error'] == 'raise' and expected['max_search_requests'] == 30
    assert expected['providers']==['baidu','bocha','exa']
    assert (expected['max_read_sources'],expected['max_model_calls'],expected['max_model_context_chars'])==(40,96,240000)
    assert SearchConfig().max_model_context_chars == expected['max_model_context_chars']
    assert WORKING_TARGET * 10 == 7 * expected['max_model_context_chars']
    assert expected['max_read_chars']==16000 and expected['max_builder_material_chars']==90000
    assert expected['generation_config']=={'max_tokens':16384}
    assert not expected['allow_network']
    preview=request_preview(expected['lm_name'],expected['generation_config'])
    assert preview['max_tokens']==16384 and preview['reasoning_effort']=='high'
    assert preview['thinking']=={'type':'enabled'} and preview['response_format']=={'type':'json_object'}
    assert (preview['temperature'],preview['top_p'])==(1.0,0.95)

    local = tmp_path/'profile.json'
    local.write_text(json.dumps({'providers': ['bocha']}))
    assert load_defaults(local) == {**expected, 'providers': ['bocha']}


def test_saved_profile_and_tasks_stay_fixed_and_parameter_widgets_refresh(tmp_path):
    saved = asdict(SearchConfig(
        providers=['bocha'], max_model_calls=60, max_read_sources=30, baidu_rewrite=True,
        max_model_context_chars=120000, generation_config={'max_tokens': 4096}, retrieval={'mode': 'topic'},
    ))
    profile=tmp_path/'profile.json';profile.write_text(json.dumps(saved))
    task=dict(target_type='event',target_name='Example',query_text='Trace public decisions')
    state=SearchState(tmp_path/'tasks','case',task=task,config=SearchConfig(**saved))
    before=(state.run_dir/'run.json').read_bytes()
    effective = load_defaults(profile)
    repository = SearchConfig.from_profile()
    assert effective == {**saved, 'baidu_rewrite': False, 'research_direction': repository.research_direction,
                         'adaptive_reading': repository.adaptive_reading}
    save_preferences(profile, {'max_model_calls': 61})
    written = json.loads(profile.read_text())
    assert 'baidu_rewrite' not in written
    assert 'research_direction' not in written and 'adaptive_reading' not in written
    assert load_defaults(profile) == {**effective, 'max_model_calls': 61}
    assert (state.run_dir/'run.json').read_bytes()==before
    session={'ui-search-tokens':4096,'ui-search-max_model_context_chars':120000,
             'ui-search-max_read_chars':12000,'ui-search-timeout':120,
             'ui-search-count-exa':4,'ui-search-model-provider':'ark',
             'ui-search-draft-event-query':'Keep my scope','ui-search-history':True}
    clear_search_controls(session)
    assert session=={'ui-search-draft-event-query':'Keep my scope','ui-search-history':True}


def test_explicit_local_policy_and_new_task_network_consent(tmp_path):
    path = tmp_path/'profile.json'
    path.write_text(json.dumps({'research_direction': {'enabled': False}, 'allow_network': True}))
    save_preferences(path, {'providers': ['exa']})
    effective = load_defaults(path)
    assert effective['research_direction']['enabled'] is False
    assert effective['adaptive_reading'] == SearchConfig.from_profile().adaptive_reading
    assert effective['allow_network'] is False and effective['providers'] == ['exa']

    explicit = tmp_path/'embedding-profile.json'
    save_preferences(explicit, {'research_direction': {'embedding': {'model_path': '/models/local'}}})
    direction = load_defaults(explicit)['research_direction']
    assert direction['enabled'] and direction['question_driven']
    assert direction['embedding']['provider'] == 'local_qwen'
    assert direction['embedding']['model_path'] == '/models/local'
    assert 'model' not in direction['embedding'] and 'dimensions' not in direction['embedding']


def test_person_controller_and_python_share_profile_and_resume_overrides(tmp_path):
    from finmy.search.pipeline import run_search
    task = dict(target_type='person', target_name='Ada', query_text='Trace her appointment',
                catalog={'kind': 'person_event'})
    controller = SearchController(tmp_path)
    tid = controller.create(task, {})
    assert controller.inspect(tid)['config'] == load_defaults(tmp_path / 'missing.json')
    overrides = {'max_model_calls': 3, 'research_direction': {'embedding': {'enabled': False}}}
    result = run_search(task, root=tmp_path, task_id='api', config=overrides, max_steps=1,
                        model=lambda _: {'action': 'finish', 'reason': 'insufficient', 'source_ids': [],
                                         'gaps': ['No original source was supplied.']})
    saved = SearchState(tmp_path, 'api', config=overrides)
    assert saved.config == SearchConfig.from_profile(**overrides)
    assert saved.data['usage'] == result['usage'] == {'model': 1, 'search': 0}
    assert saved.data['retrieval_plan']['policy'] == 'entity_attribute_windows_v2'
    assert saved.data['handoff_context_revision'] == 'source_context_v2'
    with pytest.raises(ValueError, match='retain saved configuration'):
        SearchState(tmp_path, 'api', config={'max_model_calls': 4})


def test_missing_strict_model_keeps_saved_task_ready_without_spending(tmp_path):
    from finmy.search.errors import SearchConfigurationError
    from finmy.search.semantic_memory import strict_embedding_issue
    config = SearchConfig.from_profile(allow_network=True, research_direction={'embedding': {'provider': 'local_qwen'}})
    embedding = config.research_direction['embedding']
    embedding['model_path'] = str(tmp_path/'missing-model')
    controller = SearchController(tmp_path/'tasks')
    task = dict(target_type='event', target_name='Example', query_text='Trace decisions')
    tid = controller.create(task, config)
    with pytest.raises(SearchConfigurationError, match='missing-model'):
        controller.start(tid)
    saved = controller.inspect(tid)
    assert saved['status'] == 'ready' and saved['usage'] == {'model': 0, 'search': 0}
    assert tid not in controller.threads
    assert saved['config']['research_direction'] == config.research_direction
    embedding['on_error'] = 'lexical'
    assert strict_embedding_issue(config.research_direction) is None


def test_optional_embedding_runs_an_agent_step_without_loading_vectors(tmp_path, monkeypatch):
    from finmy.search import semantic_memory
    profile = tmp_path / 'profile.json'
    save_preferences(profile, {'providers': ['bocha'], 'research_direction': {'embedding': {
        'model_path': str(tmp_path / 'missing-model')}}}, embedding_enabled=False)
    config = load_defaults(profile)
    assert config['research_direction']['question_driven'] and config['adaptive_reading']['enabled']
    assert semantic_memory.strict_embedding_issue(config['research_direction'], check_device=True) is None
    monkeypatch.setattr(semantic_memory, 'session', lambda *_: pytest.fail('Embedding model must stay unloaded'))
    controller = SearchController(tmp_path / 'tasks',
        model=lambda context: {'action': 'search', 'query': 'appointment', 'question': 'Who appointed the director?'},
        transport=lambda *args: {'data': {'webPages': {'value': []}}})
    tid = controller.create({'target_type': 'event', 'target_name': 'Example', 'query_text': 'Trace the appointment'}, config)
    controller.start(tid, steps=1)
    controller.threads[tid].join(5)
    saved = controller.inspect(tid)
    assert not controller.active(tid) and saved['usage'] == {'model': 1, 'search': 1}
    assert saved['config']['research_direction']['embedding']['enabled'] is False
    assert 'semantic_memory_status' not in saved


def test_explicit_budget_increase_reopens_only_the_relevant_finalization(tmp_path):
    controller=SearchController(tmp_path)
    task=dict(target_type='event',target_name='Example',query_text='Trace public decisions')
    tid=controller.create(task,{'max_model_calls':10,'max_model_context_chars':9000})
    state=SearchState(tmp_path,tid);state.data.update(finalization_trigger='context_limit',status='paused')
    state.data['usage']['model']=3;state.save()
    controller.configure(tid,{'max_model_calls':15})
    assert controller.inspect(tid)['finalization_trigger']=='context_limit'
    controller.configure(tid,{'max_model_context_chars':12000})
    current=controller.inspect(tid)
    assert 'finalization_trigger' not in current and current['usage']['model']==3
    assert current['config_history'][-1]['config']['max_model_context_chars']==9000


def test_summary_does_not_confuse_program_limit_and_model_assessment(tmp_path):
    scope={'period':'2000–2005','include':'Public decision','exclude':'Private motive'}
    task=dict(target_type='event',target_name='Example',query_text='Trace public decisions',research_scope=scope,
              catalog={'kind':'event','event_id':'E1','event_name':'Example'})
    state=SearchState(tmp_path,'case',task=task)
    state.data.update(status='finished',stop_reason='supported',termination_trigger='context_limit')
    text,_=render(state.data,'case',{}, {'user_query':{'query_text':task['query_text']},'samples':[]})
    assert 'Program finalization trigger: context_limit' in text
    assert 'model assessment: supported' in text
    assert finalization_label(state.data)=='模型上下文达到上限'
    assert finalization_label({'stop_reason':'supported'})==''


def test_search_timeout_profile_and_workbench_preferences(tmp_path):
    assert SearchConfig.from_profile().search_timeout == 15
    assert SearchConfig.from_profile().research_direction['embedding']['timeout'] == 10
    assert load_defaults(tmp_path / 'missing.json')['search_timeout'] == 15
    profile = tmp_path / 'profile.json'
    profile.write_text(json.dumps({'search_timeout': 23}))
    assert load_defaults(profile)['search_timeout'] == 23


@pytest.mark.parametrize('search_timeout', [None, 23])
def test_search_timeout_saved_run_compatibility(tmp_path, search_timeout):
    task = dict(target_type='event', target_name='Example', query_text='Trace decisions')
    state = SearchState(tmp_path, 'case', task=task, config=SearchConfig(timeout=47))
    path = state.run_dir / 'run.json'
    saved = json.loads(path.read_text())
    if search_timeout is None:
        del saved['config']['search_timeout']
    else:
        saved['config']['search_timeout'] = search_timeout
    saved['usage'] = {'model': 5, 'search': 2}
    path.write_text(json.dumps(saved))
    before = path.read_bytes()
    restored = SearchState(tmp_path, 'case')
    assert restored.config.search_timeout == (15 if search_timeout is None else search_timeout)
    assert restored.config.timeout == 47
    assert restored.data == saved
    assert path.read_bytes() == before


@pytest.mark.parametrize('value', [0, -1, True, 1.5, '15'])
def test_search_timeout_requires_positive_integer(value):
    with pytest.raises(ValueError, match='search_timeout must be a positive integer'):
        SearchConfig(search_timeout=value)


@pytest.mark.parametrize('value', [0, -1, True, 1.5, '10'])
def test_embedding_timeout_requires_positive_integer(value):
    with pytest.raises(ValueError, match='embedding.timeout must be a positive integer'):
        SearchConfig(research_direction={'embedding': {'timeout': value}})


def test_unknown_config_fields_are_still_rejected():
    with pytest.raises(TypeError):
        SearchConfig(search_timeuot=15)
    with pytest.raises(ValueError, match='Invalid research_direction.embedding options'):
        SearchConfig(research_direction={'embedding': {'timeuot': 10}})

def test_pre_split_full_form_keeps_repository_policies_and_user_limits(tmp_path):
    path = tmp_path / 'profile.json'
    saved = asdict(SearchConfig(max_model_calls=61, timeout=42))
    del saved['search_timeout']
    del saved['provider_backoff']
    path.write_text(json.dumps(saved))
    before = path.read_bytes()
    effective = load_defaults(path)
    assert effective['adaptive_reading']['enabled']
    assert effective['research_direction']['enabled']
    assert effective['max_model_calls'] == 61 and effective['timeout'] == 42
    assert effective['search_timeout'] == 15 and path.read_bytes() == before
    path.write_text(json.dumps({'adaptive_reading': {'enabled': False},
                                'research_direction': {'enabled': False}}))
    assert not load_defaults(path)['adaptive_reading']['enabled']
    assert not load_defaults(path)['research_direction']['enabled']


def test_timeout_controls_preserve_nested_options_and_legacy_snapshots(tmp_path):
    from finmy.workbench.search_defaults import runtime_timeouts, with_timeout_values
    path = tmp_path / 'profile.json'
    save_preferences(path, {'timeout': 43, 'search_timeout': 25}, embedding_timeout=9)
    cfg = load_defaults(path)
    assert [x[2] for x in runtime_timeouts(dict(config=cfg, timeout_policy='separate_v1'))] == [43,25,9]
    assert [x[2] for x in runtime_timeouts(dict(config=cfg))] == [43]
    edit = with_timeout_values(cfg, dict(embedding_timeout=17, search_timeout=24))
    new = SearchConfig(**{**cfg, **edit})
    assert new.research_direction['embedding'] == {**cfg['research_direction']['embedding'],'timeout':17}
    assert cfg['research_direction']['embedding']['timeout'] == 9
    assert new.search_timeout == 24 and new.timeout == 43
