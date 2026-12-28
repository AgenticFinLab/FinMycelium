import json

from finmy.search import agent
from finmy.search.state import SearchState, digest, search_fingerprint
from finmy.search.tools import SearchTools
from test_search_candidate_review import setup, offline


def test_retry_pause_resume_and_cache_share_the_right_decision(tmp_path, monkeypatch):
    state, tools = setup(tmp_path, providers=['exa'])
    contexts, requests = [], []

    def model(context):
        contexts.append(agent.model_context(context))
        if len(contexts) == 1:
            raise agent.ModelIdleTimeout('offline')
        return dict(action='search', query='Orion   news', gap='Missing dates')

    with monkeypatch.context() as patch:
        def pause(*args):
            raise agent.EmbeddingUnavailable('offline')
        patch.setattr(agent, 'commit_evidence', pause)
        agent.run_agent(state, tools, model, max_steps=1)
    assert len(contexts) == 2 and contexts[0] == contexts[1]
    assert state.data['pending_action']['decision_call'] == 1
    state = SearchState(tmp_path, 'case')
    tools = SearchTools(state, transport=lambda *args: requests.append(args) or {'results': []})
    agent.run_agent(state, tools, model, max_steps=2)
    assert len(contexts) == 3 and len(requests) == 1
    assert all('decision_call' not in c and 'action_sha256' not in c for c in contexts)
    assert all('token_ledger' not in c and 'token_profile' not in c for c in contexts)
    state.trace(dict(action='outside'))
    rows = [json.loads(line) for line in (state.run_dir/'trace.jsonl').read_text(encoding='utf-8').splitlines()]
    assert 'decision_call' not in rows[-1]
    profile = next(r for r in rows if r['action'] == 'trace_profile')
    assert profile['prompt_sha256'] == digest(agent.SYSTEM_PROMPT.encode())
    assert profile['config_sha256'] == digest(state.data['config'])
    assert profile['code_sha256'] == search_fingerprint()
    for event in ('context_size', 'model_response', 'search', 'action_completed'):
        assert [r['decision_call'] for r in rows if r['action'] == event] == [1, 3]
    profiles = [r['token_profile'] for r in rows if r['action'] == 'context_size']
    assert [sum(p['chars'].values()) for p in profiles] == [
        len(agent.SYSTEM_PROMPT) + len(contexts[i]) for i in (0, 2)]
    attempts = [r for r in rows if r['action'] == 'model_attempt']
    assert [(r['decision_call'], r['model_call']) for r in attempts] == [(1,1), (1,2), (3,3)]
    assert all(r['token_ledger']['input_tokens'] is None for r in attempts)
    done = [r for r in rows if r['action'] == 'action_completed']
    assert [r['model_call'] for r in done] == [2, 3]
    assert done[0]['action_sha256'] == done[1]['action_sha256']
    assert [r['result']['providers'][0]['status'] for r in rows if r['action'] == 'search'] == ['no_results', 'cached']


def test_read_fingerprint_tracks_resolved_version_and_cursor():
    action = dict(action='read_source', source='S1', block=2)
    result = dict(source_id='S1', version='v1')
    signature = agent.action_fingerprint(action, result)
    assert signature == agent.action_fingerprint(dict(action='read_source', source='url',
        gap='another reason', location={'offset': 0, 'block': 2}), result)
    assert signature != agent.action_fingerprint(dict(action, offset=1), result)
    assert signature != agent.action_fingerprint(action, dict(result, version='v2'))
