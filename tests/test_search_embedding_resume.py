"""Offline transport exhaustion, persistent checkpoints and exact action replay."""
import json

import httpx
import pytest

from finmy.search import agent, semantic_memory as memory
from finmy.search.embedding import ARK_MODEL, ark
from finmy.search.errors import EmbeddingUnavailable
from finmy.search.pipeline import run_search
from finmy.search.state import SearchState
from finmy.search.eval import search_usage
from test_search_ark_embedding import make_state


@pytest.fixture
def wire(monkeypatch):
    calls, sleeps = [], []
    failing = set()
    monkeypatch.setenv('ARK_API_KEY', 'test-key')
    monkeypatch.setattr(ark.time, 'sleep', sleeps.append)

    def post(url, *, json, **kwargs):
        text = json['input'][0]['text']
        calls.append(text)
        if text in failing:
            raise httpx.ConnectTimeout('private transport details')
        return httpx.Response(200, request=httpx.Request('POST', url), json={
            'model': ARK_MODEL, 'data': {'embedding': [1.] + [0.] * (json['dimensions'] - 1)},
            'usage': {'prompt_tokens': 7}})

    monkeypatch.setattr(ark.httpx, 'post', post)
    return calls, sleeps, failing


def test_exhaustion_keeps_paid_vectors_and_trace(tmp_path, wire):
    calls, sleeps, failing = wire
    state = make_state(tmp_path)
    failing.add('two')
    with pytest.raises(EmbeddingUnavailable, match='ConnectTimeout'):
        memory.measured(state, 'memory', lambda s: s.vectors(['one', 'two']))
    assert calls == ['one', 'two', 'two', 'two'] and sleeps == [2, 5]
    failing.clear()
    resumed = SearchState(tmp_path, 'trial')
    assert len(memory.session(resumed).vectors(['one', 'two'])) == 2
    assert calls == ['one', 'two', 'two', 'two', 'two']
    usage = search_usage(resumed)['embedding']
    assert (usage['ark_requests'], usage['ark_succeeded'], usage['ark_reported_input_tokens']) == (5, 2, 14)
    trace = (state.run_dir/'trace.jsonl').read_text()
    assert 'private transport details' not in trace and 'test-key' not in trace


@pytest.mark.parametrize('failures', [1, 2])
def test_retry_succeeds_within_bound(tmp_path, wire, monkeypatch, failures):
    calls, sleeps, failing = wire
    original = ark.httpx.post
    failing.add('one')
    def post(*args, **kwargs):
        if len(calls) == failures:
            failing.clear()
        return original(*args, **kwargs)
    monkeypatch.setattr(ark.httpx, 'post', post)
    assert len(memory.session(make_state(tmp_path)).vectors(['one'])) == 1
    assert len(calls) == failures + 1 and sleeps == [2, 5][:failures]


def test_context_pause_and_fresh_process_resume(tmp_path, wire, monkeypatch):
    calls, _, failing = wire
    state = make_state(tmp_path)
    real_prepare = agent.prepare_context
    def prepare(state, tools):
        memory.measured(state, 'memory', lambda s: s.vectors(['context']))
        return real_prepare(state, tools)
    monkeypatch.setattr(agent, 'prepare_context', prepare)
    decisions = []
    def model(context):
        decisions.append(context)
        return {'action': 'read_source', 'source': 'https://example.org/evidence'}
    failing.add('context')
    from finmy.search.control import SearchController
    controller = SearchController(tmp_path, model=model)
    controller.start('trial')
    controller.threads['trial'].join(timeout=10)
    assert not controller.active('trial')
    assert controller.inspect('trial')['status'] == 'paused' and not decisions
    saved = SearchState(tmp_path, 'trial')
    assert saved.data['stop_reason'] == 'embedding_unavailable'
    assert saved.data['embedding_pause']['stage'] == 'context'
    assert saved.data['usage'] == {'search': 0, 'model': 0}
    assert json.loads((saved.run_dir/'checkpoint.json').read_text())['status'] == 'paused'
    failing.clear()
    run_search(root=tmp_path, task_id='trial', model=model, max_steps=1,
               fetcher=lambda url: (b'Evidence.', 'txt', 'utf-8'))
    assert len(decisions) == 1
    assert 'embedding_pause' not in SearchState(tmp_path, 'trial').data


def test_action_resume_reuses_response_at_model_budget_and_rolls_back_review(tmp_path, wire, monkeypatch):
    calls, _, failing = wire
    # Keep policy minimal; inject the network failure at the evidence-commit
    # boundary, before the real read_source operation.
    state = SearchState(tmp_path, 'trial', task={
        'target_type': 'event', 'target_name': 'Test', 'query_text': 'Find original evidence'},
        config={'max_model_calls': 10, 'allow_network': True, 'research_direction': {
            'embedding': {'provider': 'ark', 'enabled': True, 'dimensions': 1024, 'on_error': 'raise'}}})
    real_commit = agent.commit_evidence
    def commit(state, action):
        state.data.setdefault('test_reviews', []).append('reviewed')
        memory.measured(state, 'novelty', lambda s: s.vectors(['paid', 'action']))
        return real_commit(state, action)
    monkeypatch.setattr(agent, 'commit_evidence', commit)
    decisions, fetched = [], []
    def model(context):
        decisions.append(context)
        return {'action': 'read_source', 'source': 'https://example.org/evidence'}
    def fetch(url):
        fetched.append(url)
        return b'The decision was approved.', 'txt', 'utf-8'
    failing.add('action')
    result = run_search(root=tmp_path, task_id='trial', model=model, fetcher=fetch)
    assert result['status'] == 'paused' and len(decisions) == 1 and not fetched
    saved = SearchState(tmp_path, 'trial')
    assert saved.data['embedding_pause']['stage'] == 'action'
    assert saved.data['pending_action']['action']['action'] == 'read_source'
    assert not saved.data.get('test_reviews') and saved.data['usage']['model'] == 1
    # Lower the remaining model budget after the decision was already paid for.
    saved.data['config']['max_model_calls'] = 1
    saved.save()
    # Exhaust again on a fresh invocation; do not generate a new decision.
    run_search(root=tmp_path, task_id='trial', model=model, fetcher=fetch)
    assert len(decisions) == 1 and not fetched
    failing.clear()
    run_search(root=tmp_path, task_id='trial', model=model, fetcher=fetch, max_steps=1)
    saved = SearchState(tmp_path, 'trial')
    assert len(decisions) == 1 and len(fetched) == 1
    assert saved.data['usage']['model'] == 1
    assert saved.data['test_reviews'] == ['reviewed']
    assert len(saved.data['actions']) == 1
    assert 'pending_action' not in saved.data and 'embedding_pause' not in saved.data
    assert calls.count('paid') == 1
