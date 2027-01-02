"""Black-box contracts recorded on bd57503, with one persisted decision per run."""

import json
import socket
from datetime import datetime

import pytest
from finmy.search import agent, raw_log
from finmy.search import state as storage
from finmy.search.state import SearchConfig, SearchState, digest
from finmy.search.tools import SearchTools

TEXT = 'Ada Vale approved the Orion education program in 2020.'
QUESTION = 'Who approved the Orion education program?'
TASK = dict(
    target_type='event',
    target_name='Orion education program',
    query_text=QUESTION,
    key_words=['Orion', 'Ada Vale'],
    catalog=dict(kind='person_event', person_name='Ada Vale', event_name='Orion education program'),
)


class FixedTime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2020, 1, 1, tzinfo=tz)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(storage, 'datetime', FixedTime)
    monkeypatch.setattr(socket.socket, 'connect', lambda *_: pytest.fail('Unexpected network request'))


def initial(root):
    config = SearchConfig.from_profile(
        research_direction={'embedding': {'enabled': False}}, providers=['exa'], max_model_calls=10
    )
    return SearchState(root, 'case', task=TASK, config=config)


def transport(provider, payload, config):
    return dict(results=[dict(url='https://example.org/notice', title='Orion education program', text=TEXT)])


def step(state, action):
    tools = SearchTools(state, transport=transport)
    tools.sources.can_complete_partial = False
    agent.run_agent(state, tools, lambda context: action, max_steps=1)
    checkpoint = json.loads((state.run_dir / 'checkpoint.json').read_bytes())
    assert checkpoint['status'] == state.data['status']
    assert checkpoint['usage'] == state.data['usage']
    assert raw_log.replay(state.run_dir, verify_blobs=True) == raw_log.projection(state.data)
    return state.data['feedback']


def test_request_bytes_and_committed_memory_across_five_checkpoints(tmp_path):
    state = initial(tmp_path)
    feedback = step(state, dict(action='search', query='Orion program board approval', question=QUESTION))
    (sid,) = feedback['source_ids']
    read = dict(action='read_source', source=sid, location={'block': 0}, question=QUESTION)
    mark = dict(source_id=sid, block=0, start=0, end=len(TEXT))
    assert step(SearchState(tmp_path, 'case'), read)['kind'] == 'pending_evidence'
    result = step(SearchState(tmp_path, 'case'), dict(read, priority_passages=[mark]))
    assert result['spans'][0]['text'] == TEXT
    recall = dict(action='recall', type='source', ids=[sid])
    assert step(SearchState(tmp_path, 'case'), recall)['kind'] == 'memory_recall'
    state = SearchState(tmp_path, 'case')
    finish = dict(
        action='finish',
        reason='supported',
        source_ids=[sid],
        gaps=[],
        fact_checks=[
            dict(question=QUESTION, status='supported', detail=TEXT, source_ids=[sid], evidence=[mark])
        ],
        person_evidence=dict(status='supported', questions=[QUESTION], detail=TEXT),
        scope_review=dict(summary=TEXT, followups=[]),
    )
    assert step(state, finish)['sample_count'] == 1
    assert state.data['status'] == 'finished'
    assert state.data['usage'] == {'search': 1, 'model': 5}
    assert [a['action'] for a in state.data['actions']] == ['search', 'read_source', 'recall', 'finish']

    # Compare ordered request bytes (including prompt and JSON key order) and every
    # committed projection. Event IDs incorporate the changing source code fingerprint.
    events = list(raw_log.events(state.run_dir))
    requests = [row['blob'] for row in events if row['kind'] == 'model_request']
    memory = [row['memory_sha256'] for row in events if row['kind'] == 'memory_commit']
    assert len(requests) == len(memory) == 5
    # The 168,000-character target leaves 149,952 after the original-preview reserve.
    assert digest(requests) == '6510b91b7d55f70cc2de2c0ae6871df8e7f85402b48cb285c22e80b1ae3bb075'
    # From checkpoint 3 on, the reread retains the mark committed before the tool ran.
    direction, = state.data['research_directions'].values()
    reread = direction['attempts'][-1]
    assert reread['marks_before'] == [[sid, result['version'], 0, 0, len(TEXT)]]
    assert digest(memory) == 'fc1098df1fbb08b5d6a80ac85d3279660868484e37b41909f34cc5cfe348e355'
    for filename, expected in {
        'builder_input.json': 'eab2c8b5f95999f1fc21527b2297227c5d83ac0fa57918d3ab7f499e8dd0ea68',
        'complete_material.json': '6b7ddbcf46a047220be95d2309e65f7027b03df54dca1aca82e999729697e1f4',
    }.items():
        assert digest((state.run_dir / filename).read_bytes()) == expected


@pytest.mark.parametrize('missing', ['presented_chars', 'reflection'])
def test_incomplete_pending_decision_cannot_trigger_truncation_handoff(tmp_path, missing):
    state = initial(tmp_path)
    state.data['usage']['model'] = 9
    pending = dict(
        action=dict(action='finish'),
        context=dict(phase='finalize', finalization_reason='model_call_budget'),
        decision_call=9,
        reflection=None,
        presented_chars=0,
        finish_reason='length',
    )
    del pending[missing]
    state.data['pending_action'] = pending
    state.save()
    state = SearchState(tmp_path, 'case')

    def model(_):
        pytest.fail('The decision was already paid for')

    agent.run_agent(state, SearchTools(state), model, max_steps=1)
    assert state.data['feedback'] == dict(error='KeyError', hint=repr(missing))
    assert state.data['status'] == 'paused'
    assert state.data['usage']['model'] == 9
    assert not (state.run_dir / 'builder_input.json').exists()
    trace = [json.loads(line) for line in (state.run_dir / 'trace.jsonl').read_bytes().splitlines()]
    (error,) = [row for row in trace if row['action'] == 'action_error']
    assert error['usage_recorded_in_response'] is False


@pytest.mark.parametrize(
    'saved, used, no_gain, rejects, expected',
    [
        ('research_path_stall', 9, 6, 5, 'research_path_stall'),
        (None, 8, 6, 5, 'model_call_budget'),
        (None, 7, 6, 5, 'substantive_stall'),
        (None, 7, 5, 5, 'research_path_stall'),
        (None, 7, 5, 4, 'context_limit'),
    ],
)
def test_competing_stop_triggers_keep_the_original_order(tmp_path, saved, used, no_gain, rejects, expected):
    state = initial(tmp_path)
    state.data['usage']['model'] = used
    state.data['research_policy_rejections'] = rejects
    state.data['substantive_progress'] = dict(consecutive_no_gain=no_gain, history=[])
    if saved:
        state.data['finalization_trigger'] = saved
    context = agent.context_for(state, finalize=True)
    assert context['phase'] == 'finalize'
    assert context['finalization_reason'] == expected
