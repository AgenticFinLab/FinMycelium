"""No live APIs, vector provider, checkpoints or derived views needed for replay."""
from copy import deepcopy
import json
import shutil
import sys

import pytest

from finmy.search import agent, memory, raw_log
from finmy.search.state import SearchState, digest
from finmy.search.tools import SearchTools
from finmy.workbench.search_history import read_trace, timeline
from test_search_candidate_review import setup, saved, finish, offline
from test_search_evidence_routing import check
from test_search_integrated_review import mark
from test_search_idle_stream import delta, sdk_model, successful


def test_rebuild_every_decision_from_journal_and_versioned_sources_only(tmp_path, monkeypatch):
    state, tools = setup(tmp_path)
    text = 'The Orion program opened after local consent.'
    sid, doc = saved(tools, 'completion', text, read=True)
    old = check('What did the Orion notice promise?', sid, status='planned', detail='Opening planned.')
    current = dict(check('Did Orion open?', sid, mark(sid, 0, text)), replaces=[old['question']])
    actions = [dict(action='read_source', source=sid, location=dict(block=0, offset=0), fact_checks=[old]),
               finish([sid], fact_checks=[current])]
    expected = []
    for action in actions:
        agent.run_agent(state, tools, lambda ctx: deepcopy(action), max_steps=1)
        expected.append(deepcopy(state.data))
        state = SearchState(tmp_path, 'case')
        tools = SearchTools(state)
    assert expected[0]['fact_checks'][0]['status'] == 'planned'
    assert expected[1]['fact_checks'][0]['replaces'] == [old['question']]
    assert expected[1]['priority_passages'][0]['version'] == doc['version']

    # Whitelist the original archive. In particular, do not copy run.json or semantic_memory.
    run = tmp_path / 'archive' / 'runs' / 'initial'
    run.mkdir(parents=True)
    shutil.copytree(state.root/'sources', run.parent.parent/'sources')
    shutil.copytree(state.run_dir/'raw_blobs', run/'raw_blobs')
    shutil.copyfile(state.run_dir/'raw_events.jsonl', run/'raw_events.jsonl')
    for decision, data in enumerate(expected, 1):
        rebuilt = raw_log.replay(run, decision, verify_blobs=True)
        assert digest(rebuilt) == digest(raw_log.projection(data))
        for kind in ('source', 'fact', 'evidence', 'history', 'direction', 'path', 'gain'):
            assert memory._records(rebuilt, kind) == memory._records(data, kind)
        raw_log.verify_sources(run, rebuilt)
    assert raw_log.replay(run) == rebuilt
    output = tmp_path / 'memory.json'
    monkeypatch.setattr(sys, 'argv', ['raw_log', str(run), '--decision', '1', '--output', str(output)])
    raw_log.main()
    assert json.loads(output.read_text(encoding='utf-8')) == raw_log.projection(expected[0])
    with pytest.raises(FileExistsError):
        raw_log.main()
    with pytest.raises(raw_log.RawLogError, match='No such'):
        raw_log.replay(run, 3)
    (run.parent.parent/'sources'/sid/doc['version']/'raw').write_bytes(b'changed')
    with pytest.raises(ValueError, match='integrity'):
        raw_log.verify_sources(run, rebuilt)


def test_actual_sdk_messages_retry_dedup_and_truncated_output(tmp_path):
    state, tools = setup(tmp_path)
    sid, _ = saved(tools, 'notice', 'Ada approved Orion.', read=True)
    model, client, requests, _ = sdk_model(state, [[delta('partial'), 'timeout'], successful(finish([sid]))])
    try:
        agent.run_agent(state, tools, model)
    finally:
        client.close()
    rows = list(raw_log.events(state.run_dir))
    sent = [r for r in rows if r['kind'] == 'model_request']
    received = [r for r in rows if r['kind'] == 'model_response']
    assert len(sent) == len(received) == len(requests) == 2
    assert sent[0]['blob'] == sent[1]['blob']
    assert [r['request'] for r in received] == [r['id'] for r in sent]
    assert [r['status'] for r in received] == ['idle_timeout', 'success']
    assert raw_log.load_blob(state.run_dir, received[0]['blob']) == 'partial'
    for req, event in zip(requests, sent):
        assert raw_log.load_blob(state.run_dir, event['blob']) == json.loads(req.content)['messages']
    assert [(r['decision_call'], r['model_call']) for r in rows if r['kind'] == 'memory_commit'] == [(1, 2)]
    trace = (state.run_dir/'trace.jsonl').read_text(encoding='utf-8')
    reply, = [r for r in map(json.loads, trace.splitlines()) if r['action'] == 'model_response']
    assert 'response' not in reply and reply['response_blob'] == received[1]['blob']
    events, incomplete = read_trace(state.run_dir)
    assert not incomplete
    assert timeline(events, state.data)[-1]['decision']['source_ids'] == [sid]


def test_failed_review_never_commits_and_resume_reuses_response(tmp_path, monkeypatch):
    state, tools = setup(tmp_path)
    sid, _ = saved(tools, 'notice', 'Ada approved Orion.', read=True)

    def fail_review(state, action):
        state.data['fact_checks'] = [{'question': 'not committed'}]
        raise agent.EmbeddingUnavailable('offline')

    with monkeypatch.context() as patch:
        patch.setattr(agent, 'commit_evidence', fail_review)
        agent.run_agent(state, tools, lambda ctx: finish([sid]))
    assert state.data['pending_action']
    with pytest.raises(raw_log.RawLogError, match='No such'):
        raw_log.replay(state.run_dir)
    state = SearchState(tmp_path, 'case')
    agent.run_agent(state, SearchTools(state), lambda ctx: pytest.fail('duplicate model call'))
    rows = list(raw_log.events(state.run_dir))
    assert sum(r['kind'] == 'model_response' for r in rows) == 1
    assert sum(r['kind'] == 'action_rolled_back' for r in rows) == 1
    assert sum(r['kind'] == 'memory_commit' for r in rows) == 1
    assert 'not committed' not in json.dumps(raw_log.replay(state.run_dir))


def test_durable_commit_receipt_repairs_interrupted_append_once(tmp_path, monkeypatch):
    state, tools = setup(tmp_path)
    sid, _ = saved(tools, 'notice', 'Ada approved Orion.', read=True)
    append = raw_log._append

    def fail_commit(state, event):
        if event['kind'] == 'memory_commit':
            raise raw_log.RawLogError('disk full')
        append(state, event)

    with monkeypatch.context() as patch:
        patch.setattr(raw_log, '_append', fail_commit)
        with pytest.raises(raw_log.RawLogError, match='disk full'):
            agent.run_agent(state, tools, lambda ctx: finish([sid]))
    for _ in range(2):
        state = SearchState(tmp_path, 'case')
        agent.run_agent(state, SearchTools(state), lambda ctx: pytest.fail('already finished'))
    assert sum(r['kind'] == 'memory_commit' for r in raw_log.events(state.run_dir)) == 1
    assert raw_log.replay(state.run_dir) == raw_log.projection(state.data)


def test_malformed_model_output_is_preserved_and_corruption_detected(tmp_path):
    state, tools = setup(tmp_path)
    agent.run_agent(state, tools, lambda ctx: 'bad JSON', max_steps=1)
    rows = list(raw_log.events(state.run_dir))
    reply = next(r for r in rows if r['kind'] == 'model_response')
    assert raw_log.load_blob(state.run_dir, reply['blob']) == 'bad JSON'
    (state.run_dir/'raw_blobs'/(reply['blob']+'.json.gz')).write_bytes(b'broken')
    events, incomplete = read_trace(state.run_dir)
    model_row, = [e for e in events if e['action'] == 'model_response']
    assert incomplete == 1 and model_row['response'] is None and model_row['model_call'] == 1
    with pytest.raises(raw_log.RawLogError, match='damaged'):
        raw_log.replay(state.run_dir, verify_blobs=True)
    path = state.run_dir/'raw_events.jsonl'
    path.write_bytes(b''.join(path.read_bytes().splitlines(keepends=True)[1:]))
    with pytest.raises(raw_log.RawLogError, match='chain'):
        raw_log.replay(state.run_dir)
