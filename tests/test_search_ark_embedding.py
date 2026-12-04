"""Ark wire format, research-memory retrieval and paid request accounting, all offline."""
import json

import httpx
import pytest

from finmy.search import semantic_memory as memory
from finmy.search.embedding import ARK_MODEL
from finmy.search.embedding import ark
from finmy.search.errors import SearchConfigurationError
from finmy.search.eval import search_usage
from finmy.search.retrievers.base import RetrievalRecord
from finmy.search.state import SearchConfig, SearchState
from finmy.workbench.records import search_config


def make_state(tmp_path, *, network=True, on_error='raise', dimensions=1024):
    config = SearchConfig.from_profile(allow_network=network, research_direction={
        'embedding': {'enabled': True, 'provider': 'ark', 'dimensions': dimensions, 'on_error': on_error}})
    return SearchState(tmp_path, 'trial', config=config, task={
        'target_type': 'event', 'target_name': 'Test event', 'query_text': 'Trace the public decision.'})


@pytest.fixture
def api(monkeypatch):
    calls, replies = [], []
    monkeypatch.setenv('ARK_API_KEY', 'fixture-key')

    def post(url, *, json, headers, timeout):
        assert url == ark.ENDPOINT and headers == {'Authorization': 'Bearer fixture-key'}
        assert json['model'] == ARK_MODEL and json['encoding_format'] == 'float' and timeout > 0
        part, = json['input']
        assert part['type'] == 'text'
        calls.append(json)
        if replies:
            status, payload = replies.pop(0)
        else:
            vector = [0.] * json['dimensions']
            vector[0 if 'vote' in part['text'] else 1] = 1.
            status, payload = 200, {'model': ARK_MODEL, 'data': {'embedding': vector}, 'usage': {'prompt_tokens': 7}}
        return httpx.Response(status, json=payload, request=httpx.Request('POST', url))

    monkeypatch.setattr(ark.httpx, 'post', post)
    return calls, replies


@pytest.mark.parametrize('dimensions', [1024, 2048])
def test_retrieval_role_cache_and_usage(tmp_path, api, dimensions):
    calls, _ = api
    state = make_state(tmp_path, dimensions=dimensions)
    public = search_config(state.data['config'])['research_direction']['embedding']
    assert (public['provider'], public['model'], public['dimensions']) == ('ark', ARK_MODEL, dimensions)
    assert 'model_path' not in public and 'device' not in public
    assert memory.enabled(state, 'memory')
    records = [RetrievalRecord('x', 'a vote'), RetrievalRecord('y', 'a speech')]
    session = memory.session(state)
    hits, = session.rank_many(records, ['a vote'], instruction='Find a decision.')
    assert [h.id for h in hits] == ['x', 'y']
    assert [c['instructions'] for c in calls] == [ark.CORPUS_INSTRUCTION] * 2 + [
        'Target_modality: text.\nInstruction:Find a decision.\nQuery:']
    assert [c['input'][0]['text'] for c in calls] == ['a vote', 'a speech', 'a vote']
    assert all(c['dimensions'] == dimensions for c in calls)
    other_dimension = 1024 if dimensions == 2048 else 2048
    assert session.provider.model_id != ark.ArkEmbedding(dimensions=other_dimension).model_id
    resumed = SearchState(tmp_path, 'trial')
    memory.session(resumed).rank_many(records, ['a vote'], instruction='Find a decision.')
    assert len(calls) == 3
    memory.session(resumed).rank_many(records, ['a vote'], instruction='Compare attribution.')
    assert len(calls) == 4
    usage = search_usage(resumed)['embedding']
    assert (usage['ark_requests'], usage['ark_succeeded'], usage['ark_reported_input_tokens']) == (4, 4, 28)
    assert resumed.data['usage'] == {'model': 0, 'search': 0}
    trace = (state.run_dir / 'trace.jsonl').read_text()
    assert 'fixture-key' not in trace and 'a vote' not in trace


def test_partial_vectors_survive_later_request_failure(tmp_path, api):
    calls, replies = api
    state = make_state(tmp_path)
    replies.extend([(200, {'model': ARK_MODEL, 'data': {'embedding': [1.] + [0.] * 1023},
                          'usage': {'total_tokens': 3}}), (429, {'error': 'private-response'})])
    with pytest.raises(RuntimeError, match='HTTP 429'):
        memory.measured(state, 'memory', lambda s: s.vectors(['one', 'two']))
    assert state.data['semantic_memory_status']['mode'] == 'failed'
    resumed = SearchState(tmp_path, 'trial')
    assert len(memory.session(resumed).vectors(['one', 'two'])) == 2
    assert [c['input'][0]['text'] for c in calls] == ['one', 'two', 'two']
    summary = search_usage(resumed)['embedding']
    assert (summary['ark_requests'], summary['ark_succeeded'], summary['ark_requests_with_usage'],
            summary['ark_reported_input_tokens']) == (3, 2, 2, 10)
    assert 'private-response' not in (state.run_dir / 'trace.jsonl').read_text()


@pytest.mark.parametrize('strict', [True, False])
def test_remote_rejection_obeys_requested_error_policy(tmp_path, api, strict):
    calls, replies = api
    state = make_state(tmp_path, on_error='raise' if strict else 'lexical')
    replies.append((403, {'error': 'private-response'}))
    if strict:
        with pytest.raises(SearchConfigurationError, match='Ark embedding rejected access'):
            memory.measured(state, 'memory', lambda s: s.vectors(['a vote']))
        assert state.data['semantic_memory_status']['mode'] == 'failed'
    else:
        assert memory.measured(state, 'memory', lambda s: s.vectors(['a vote'])) is None
        assert state.data['semantic_memory_status']['mode'] == 'lexical_fallback' and not memory.enabled(state)
    assert len(calls) == 1 and search_usage(state)['embedding']['ark_reported_input_tokens'] is None


@pytest.mark.parametrize('model,data', [('legacy', {'embedding': [1.] * 1024}), (ARK_MODEL, [{'embedding': [1.]}]),
                                        (ARK_MODEL, {'embedding': [1.]}), (ARK_MODEL, {'embedding': [0.] * 1024})])
def test_reject_mismatched_response(tmp_path, api, model, data):
    _, replies = api
    state = make_state(tmp_path)
    replies.append((200, {'model': model, 'data': data}))
    with pytest.raises(ValueError, match='Ark returned'):
        memory.session(state).vectors(['a vote'])
    assert not list((state.run_dir / 'semantic_memory').glob('*.npz'))
    last = json.loads((state.run_dir / 'trace.jsonl').read_text().splitlines()[-1])
    assert last['status'] == 'failed'


def test_remote_preflight_and_network_consent(tmp_path, monkeypatch, api):
    calls, _ = api
    state = make_state(tmp_path, network=False)
    direction = state.config.research_direction
    monkeypatch.delenv('ARK_API_KEY')
    assert 'ARK_API_KEY' in memory.strict_embedding_issue(direction)
    dotfile = tmp_path / 'credentials'
    dotfile.write_text('ARK_API_KEY=fixture-only\n')
    assert memory.strict_embedding_issue(direction, env_file=dotfile, check_device=True) is None
    monkeypatch.setenv('ARK_API_KEY', 'fixture-key')
    with pytest.raises(SearchConfigurationError, match='external calls'):
        memory.session(state)
    assert not calls


@pytest.mark.parametrize('setting', [{'provider': 'wrong'}, {'provider': 'ark', 'dimensions': 768},
                                     {'provider': 'ark', 'model': 'doubao-embedding-vision-250615'}])
def test_configuration_rejects_unsupported_service_models(setting):
    with pytest.raises(ValueError):
        SearchConfig.from_profile(research_direction={'embedding': setting})
