"""Search action compatibility without real model, search or download calls."""
from copy import deepcopy
import json

import pytest

from finmy.person_epg.build import Model
from finmy.person_epg.event.runtime import EventBuildConfig
from finmy.search.agent import LmbaseModel, run_agent
from finmy.search.pipeline import run_search
from finmy.search.protocol import InvalidActionOutput, parse_action
from finmy.search.state import SearchConfig, SearchState, digest
from finmy.search.tools import SearchTools
from test_model_api import offline, transport


TASK = dict(target_type='event', target_name='Synthetic acquisition',
            query_text='Trace the announcement and closing of an invented acquisition.')
READ = {'action': 'read_source', 'source': 'https://example.org/notice',
        'location': {'block': 0, 'offset': 0}}
DSML = ('<｜｜DSML｜｜ calls><｜｜DSML｜｜ invoke name="read_source">'
        '<｜｜DSML｜｜ parameter name="source" string="true">source-b'
        '</｜｜DSML｜｜ parameter></｜｜DSML｜｜ invoke></｜｜DSML｜｜ calls>')
FENCE = chr(96) * 3


@pytest.mark.parametrize('raw', [json.dumps(READ), '\n ' + json.dumps(READ) + '\t',
    FENCE + 'json\n' + json.dumps(READ) + '\n' + FENCE,
    FENCE + '\n' + json.dumps(READ) + '\n' + FENCE, READ])
def test_one_plain_or_fenced_action(raw):
    assert parse_action(raw) == READ


@pytest.mark.parametrize('raw', [
    None, '', ' \n\t ', DSML, json.dumps(READ) + '\n' + DSML,
    json.dumps(READ) + '\n<commentary>More text</commentary>',
    json.dumps(READ) + '\n' + json.dumps(READ),
    'Here is the action:\n' + json.dumps(READ),
    FENCE + 'json\n' + json.dumps(READ) + '\n' + FENCE + '\nextra',
    json.dumps([READ]), 'null', '42', '"action"',
    '{"action":"search","action":"finish","query":"test"}',
    '{"action":"read_source","source":"source-a","location":{"offset":0,"offset":4}}',
    '{"action":"read_source","source":"source-a","location":{"offset":NaN}}',
])
def test_ambiguous_or_malformed_output_is_rejected(raw):
    with pytest.raises(InvalidActionOutput):
        parse_action(raw)


@pytest.mark.parametrize('remote', ['deepseek/deepseek-flash', 'deepseek-v4-pro-202606'])
def test_json_policy_is_search_only_and_survives_sdk_extra_body_merge(transport, remote):
    original = dict(max_tokens=4096, response_format={'type':'text'}, thinking={'type':'enabled'},
                    enable_thinking=True, reasoning_effort='high',
                    extra_body={'response_format':{'type':'text'}, 'thinking':{'type':'enabled'},
                                'enable_thinking':True, 'thinking_budget':8192, 'reasoning_effort':'high'})
    snapshot = deepcopy(original)
    config = SearchConfig(lm_name='tokenhub/'+remote, allow_network=True, generation_config=original)
    model = LmbaseModel(config)
    transport['content'] = json.dumps(READ)
    assert parse_action(model({'task':TASK})) == READ
    _, body = transport['requests'][-1]
    assert body['model'] == remote
    assert body['response_format'] == {'type':'json_object'}
    assert body['thinking'] == {'type':'disabled'}
    assert not {'enable_thinking','thinking_budget','reasoning_effort','tools','tool_choice'} & body.keys()
    assert (body['temperature'], body['top_p'], body['max_tokens']) == (1.0, 1.0, 4096)
    assert model.adapter.client.max_retries == 0
    assert config.generation_config == original == snapshot
    assert model.last_request_options['response_format'] == {'type':'json_object'}
    assert model.last_request_options['thinking'] == {'type':'disabled'}
    assert 'synthetic-tokenhub-key' not in json.dumps(model.last_request_options)
    builder = Model(EventBuildConfig(lm_name='tokenhub/'+remote))
    builder('Return a JSON object.', 'Synthetic input', 'Extract')
    _, build_body = transport['requests'][-1]
    assert 'response_format' not in build_body and 'thinking' not in build_body
    assert build_body['max_tokens'] == 12288


@pytest.mark.parametrize('remote,effort', [
    ('deepseek-v4-1-flash-261017', 'high'), ('glm-5-3-flash-260828', 'low')])
@pytest.mark.parametrize('prefix', ['', 'ark/'])
@pytest.mark.parametrize('conflicting', [False, True])
def test_ark_search_thinking_and_json_policy_on_actual_wire(transport, remote, effort, prefix, conflicting):
    options = {'max_tokens': 2048}
    if conflicting:
        options.update(response_format={'type': 'json_object'}, thinking={'type': 'disabled'},
                       reasoning_effort='none', enable_thinking=False,
                       extra_body={'thinking': {'type': 'disabled'}, 'reasoning_effort': 'max',
                                   'response_format': {'type': 'text'}, 'thinking_budget': 8192,
                                   'enable_thinking': False})
    before = deepcopy(options)
    model = LmbaseModel(SearchConfig(lm_name=prefix+remote, allow_network=True,
                                    generation_config=options))
    transport['content'] = json.dumps(READ)
    assert parse_action(model({'task': TASK})) == READ
    request, body = transport['requests'][-1]
    assert str(request.url) == 'https://ark.cn-beijing.volces.com/api/v3/chat/completions'
    assert body['model'] == remote
    assert body['thinking'] == {'type': 'enabled'}
    assert body['reasoning_effort'] == effort
    assert (body['temperature'], body['top_p'], body['max_tokens']) == (1.0, 0.95, 2048)
    assert not {'enable_thinking', 'thinking_budget', 'tools', 'tool_choice'} & body.keys()
    if remote.startswith('deepseek'):
        assert body['response_format'] == {'type': 'json_object'}
        assert model.last_request_options['response_format'] == body['response_format']
    else:
        assert 'response_format' not in body
        assert 'response_format' not in model.last_request_options
    assert model.last_request_options['thinking'] == {'type': 'enabled'}
    assert model.last_request_options['reasoning_effort'] == effort
    assert options == before
    builder = Model(EventBuildConfig(lm_name=prefix+remote))
    builder('Return JSON', 'Synthetic evidence', 'Extract')
    _, build_body = transport['requests'][-1]
    assert not {'thinking', 'reasoning_effort', 'response_format'} & build_body.keys()
    assert build_body['max_tokens'] == 12288


@pytest.mark.parametrize('name', ['ark/doubao-seed-2-1-lite-260915', 'tokenhub/glm-5.3-flash',
                                 'tokenhub/synthetic-other'])
def test_other_models_keep_their_supplied_protocol(transport, name):
    options = {'max_tokens':4096, 'extra_body':{'thinking':{'type':'enabled'}}}
    model = LmbaseModel(SearchConfig(lm_name=name, allow_network=True, generation_config=options))
    model({'task':TASK})
    _, body = transport['requests'][-1]
    assert 'response_format' not in body
    assert body['thinking'] == {'type':'enabled'}


def test_sdk_loop_search_read_finish_preserves_provider_and_budget_rules(tmp_path, transport):
    url = READ['source']
    sid = digest(url)[:24]
    transport['contents'] = iter([
        json.dumps({'action':'search','query':'synthetic acquisition closing'}),
        FENCE + 'json\n' + json.dumps(READ) + '\n' + FENCE,
        json.dumps({'action':'finish','source_ids':[sid],'gaps':[],'reason':'supported'}),
    ])
    calls = []
    def provider(name, payload, config):
        calls.append(name)
        item = {'url':url, 'title':'Synthetic announcement', 'name':'Synthetic announcement'}
        return {'references':[item]} if name == 'baidu' else (
            {'data':{'webPages':{'value':[item]}}} if name == 'bocha' else {'results':[item]})
    config = SearchConfig(lm_name='tokenhub/deepseek/deepseek-flash', allow_network=True,
                          providers=['baidu','bocha','exa'], max_search_requests=3, max_model_calls=6)
    model = LmbaseModel(config)
    result = run_search(TASK, root=tmp_path, task_id='synthetic', config=config, model=model,
        transport=provider, fetcher=lambda url:(b'The fictional deal closed on 1 February 2024.', 'txt', 'utf-8'))
    assert result['status'] == 'finished'
    assert result['usage'] == {'model':3,'search':3}
    assert calls == ['baidu','bocha','exa'] and len(transport['requests']) == 3
    state = SearchState(tmp_path, 'synthetic')
    payload = json.loads((state.run_dir/'builder_input.json').read_text())
    assert len(payload['samples']) == 1
    assert 'fictional deal closed' in payload['samples'][0]['content']
    trace = [json.loads(line) for line in (state.run_dir/'trace.jsonl').read_text().splitlines()]
    responses = [r for r in trace if r['action'] == 'model_response']
    assert all(r['request_options']['response_format'] == {'type':'json_object'} for r in responses)
    assert all(r['request_options']['thinking'] == {'type':'disabled'} for r in responses)


def test_empty_json_mode_content_stops_at_total_call_budget(tmp_path, transport):
    transport['content'] = '  \n  '
    config = SearchConfig(lm_name='tokenhub/deepseek/deepseek-flash', allow_network=True, max_model_calls=8)
    result = run_search(TASK, root=tmp_path, task_id='empty', config=config,
                        model=LmbaseModel(config), transport=lambda *a:pytest.fail('No valid search action'))
    assert result['status'] == 'limit' and result['usage'] == {'model':8,'search':0}
    assert result['builder_input_path'] is None and len(transport['requests']) == 8
    state = SearchState(tmp_path, 'empty')
    assert state.data['feedback']['error'] == 'InvalidActionOutput'
    assert 'Empty' in state.data['feedback']['hint']
    trace = [json.loads(line) for line in (state.run_dir/'trace.jsonl').read_text().splitlines()]
    assert sum(r['usage']['total_tokens'] for r in trace if r['action']=='model_response') == 280


def test_legacy_failed_task_preserves_history_source_bytes_and_cumulative_calls(tmp_path):
    state = SearchState(tmp_path, 'resume', task=TASK, config=SearchConfig(max_model_calls=30))
    responses = iter([json.dumps(READ)+'\nextra', json.dumps(READ)+DSML, json.dumps(READ),
                      DSML, DSML, DSML])
    tools = SearchTools(state, transport=lambda *a:pytest.fail('No search action'),
                        fetcher=lambda url:(b'Original synthetic evidence.', 'txt', 'utf-8'))
    run_agent(state, tools, lambda context:next(responses), max_steps=6)
    assert state.data['status'] == 'paused'
    # Snapshot left by the previous three-error policy; do not rewrite old runs.
    state.data.update(status='failed', stop_reason='repeated_invalid_action')
    state.save()
    assert state.data['usage'] == {'model':6,'search':0}
    sid = state.data['read_sources'][0]
    source = deepcopy(state.data['sources'][sid])
    original_trace = (state.run_dir/'trace.jsonl').read_bytes()
    originals = {p:p.read_bytes() for p in (state.root/'sources').rglob('*') if p.is_file()}
    resumed = SearchState(tmp_path, 'resume')
    retry = iter([DSML, json.dumps({'action':'finish','source_ids':[sid],'gaps':[],'reason':'supported'})])
    run_agent(resumed, SearchTools(resumed, fetcher=lambda *a:pytest.fail('Do not refetch')),
              lambda context:next(retry))
    assert resumed.data['status'] == 'finished'
    assert resumed.data['usage'] == {'model':8,'search':0}
    trace = [json.loads(line) for line in (state.run_dir/'trace.jsonl').read_text().splitlines()]
    retries = [row for row in trace if row['action']=='retry_started']
    assert len(retries)==1 and retries[0]['previous_invalid_actions']==3
    assert retries[0]['model_calls_used']==6
    assert resumed.data['sources'][sid] == source
    assert (state.run_dir/'trace.jsonl').read_bytes().startswith(original_trace)
    assert all(p.read_bytes() == data for p, data in originals.items())


@pytest.mark.parametrize('trailing', [json.dumps(READ), DSML])
def test_rejected_sequence_and_catalog_id_do_not_execute_before_corrected_action(tmp_path, trailing):
    task = {**TASK, 'seed_urls':[READ['source']],
            'research_notes':'SRC-5 was read during planning; this is not a runtime ID.'}
    sid = digest(READ['source'])[:24]
    contexts, fetched = [], []
    responses = iter([
        json.dumps(READ) + trailing,
        json.dumps({'action':'read_source','source':'SRC-5'}),
        json.dumps({'action':'read_source','source':sid}),
        json.dumps({'action':'finish','source_ids':[sid],'gaps':[],'reason':'supported'}),
    ])
    def model(context):
        contexts.append(deepcopy(context))
        if len(contexts)<=3:
            assert fetched==[] and not context['sources'][0]['reviewed']
        return next(responses)
    def fetch(url):
        fetched.append(url)
        return b'The fictional acquisition closed.', 'txt', 'utf-8'
    result = run_search(task, root=tmp_path, task_id='case', model=model, fetcher=fetch,
                        transport=lambda *a:pytest.fail('No search action'))
    assert result['status']=='finished' and result['usage']=={'model':4,'search':0}
    assert fetched==[READ['source']]
    assert 'No action was executed' in contexts[1]['feedback']['hint']
    assert 'Research-plan citations are not runtime IDs' in contexts[2]['feedback']['hint']
    state = SearchState(tmp_path, 'case')
    assert list(state.data['sources'])==[sid]
    assert [a['action'] for a in state.data['actions']]==['read_source','finish']


@pytest.mark.parametrize('source', ['SRC-5', 'unknown-id', 'file:///tmp/source.txt'])
def test_unknown_read_id_is_rejected_without_mutation_or_fetch(tmp_path, source):
    state = SearchState(tmp_path, 'case', task=TASK)
    tools = SearchTools(state, fetcher=lambda *a:pytest.fail('No fetch for an unknown ID'))
    tools.sources.register(READ['source'])
    before = deepcopy(state.data)
    files = {p:p.read_bytes() for p in state.root.rglob('*') if p.is_file()}
    with pytest.raises(ValueError, match='Unknown runtime source ID'):
        tools.read_source(source)
    assert state.data==before
    assert files=={p:p.read_bytes() for p in state.root.rglob('*') if p.is_file()}


def test_checkpoints_preserve_error_streak_and_retry_cannot_reset_total_budget(tmp_path):
    state = SearchState(tmp_path, 'case', task=TASK, config=SearchConfig(max_model_calls=5))
    tools = SearchTools(state, transport=lambda *a:pytest.fail('No valid action'))
    model = lambda context:DSML
    for expected in (1,2,3):
        run_agent(state, tools, model, max_steps=1)
        state = SearchState(tmp_path, 'case')
        tools = SearchTools(state)
        assert state.data['invalid_actions']==expected
        assert state.data['status']=='paused'
    run_agent(state, tools, model)
    assert state.data['status']=='limit' and state.data['stop_reason']=='model_limit'
    assert state.data['usage']=={'model':5,'search':0}
    assert state.data['invalid_actions']==5
    run_agent(state, tools, lambda *a:pytest.fail('No calls left'))
    assert state.data['usage']['model']==5


@pytest.mark.parametrize('detail', [None, 'Canonical explanation takes precedence.'])
def test_explanatory_action_fields_preserve_reading_finish_and_evidence(tmp_path, detail):
    from finmy.search.sources import SourceStore
    state=SearchState(tmp_path,'explanations',task=TASK,config=SearchConfig(max_model_calls=2))
    store=SourceStore(state)
    sid=store.register('https://example.org/notice')
    store.save_raw(sid,b'The fictional acquisition closed, subject to disclosed conditions.','txt')
    gap='READING_ADVICE_ONLY: inspect conditions.'
    alias='FINISH_ADVICE_ONLY: material supports a draft.'
    finish=dict(action='finish',source_ids=[sid],gaps=[],reason='supported',finalization_reason=alias)
    if detail is not None:finish['reason_detail']=detail
    actions=iter([dict(action='read_source',source=sid,query='conditions',gap=gap),finish])
    run_agent(state,SearchTools(state),lambda context:next(actions))
    assert state.data['status']=='finished'
    assert state.data['usage']=={'model':2,'search':0}
    assert state.data['stop_reason']=='supported'
    assert state.data['stop_detail']==(detail or alias)
    assert state.data['actions'][0]['gap']==gap
    assert state.data['actions'][1]['finalization_reason']==alias
    payload=json.loads((state.run_dir/'builder_input.json').read_text())
    evidence=' '.join(s['content'] for s in payload['samples'])
    assert 'subject to disclosed conditions' in evidence
    assert gap not in evidence and alias not in evidence
    if detail:assert detail not in evidence
    trace=[json.loads(line) for line in (state.run_dir/'trace.jsonl').read_text().splitlines()]
    assert not any(e['action']=='action_error' for e in trace)


@pytest.mark.parametrize('action,hint', [
    ({'action':[]},'Unknown action'),
    ({'action':'download'},'choose search, read_source, finish, recall'),
    ({'action':'search'},'Missing fields for search: query'),
    ({'action':'read_source'},'Missing fields for read_source: source'),
    ({'action':'read_source','source':'saved-id','qury':'conditions'},'Unknown fields for read_source: qury'),
    ({'action':'finish','source_id':'saved-id'},'Unknown fields for finish: source_id'),
    ({'action':'read_source','source':'saved-id','gap':{'query':'injected'}},'read_source gap must be nonempty text'),
    ({'action':'finish','finalization_reason':{'action':'search'}},'finish finalization_reason must be nonempty text'),
    ({'action':'finish','reason_detail':''},'finish reason_detail must be nonempty text'),
])
def test_action_field_feedback_is_specific_before_any_tool_effect(tmp_path,action,hint):
    from finmy.search.agent import execute_action
    from unittest.mock import Mock
    state=SearchState(tmp_path,'invalid-fields',task=TASK)
    before=deepcopy(state.data);tools=Mock()
    with pytest.raises(ValueError,match=hint):execute_action(state,tools,action)
    assert not tools.mock_calls and state.data==before


def test_explanatory_alias_cannot_replace_required_stop_reason_or_source_checks(tmp_path):
    from finmy.search.agent import execute_action
    state=SearchState(tmp_path,'required-fields',task=TASK)
    action=dict(action='finish',source_ids=['invented'],gaps=[],finalization_reason='supported')
    tools=SearchTools(state)
    with pytest.raises(ValueError,match='explicit stop reason'):execute_action(state,tools,action)
    action['reason']='supported'
    with pytest.raises(ValueError,match='Unknown source ID'):execute_action(state,tools,action)
    assert not (state.run_dir/'builder_input.json').exists()
