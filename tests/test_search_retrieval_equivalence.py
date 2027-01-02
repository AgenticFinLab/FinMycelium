"""Observable contracts at the boundaries of provider, navigation and read code."""

import pytest

from finmy.search.errors import SearchConfigurationError
from finmy.search.retrieval import cached_candidates
from finmy.search.state import SearchConfig, SearchState
from finmy.search.tools import SearchTools


def make_state(path, **options):
    return SearchState(
        path,
        'case',
        task=dict(
            target_type='event',
            target_name='Orion Works settlement',
            query_text='Orion Works settlement date and conditions',
            key_words=['Orion Works'],
        ),
        config=SearchConfig(**options),
    )


def test_batch_preflight_rejects_late_configuration_error_before_dispatch(tmp_path):
    state = make_state(tmp_path, providers=['exa', 'bocha'], include_domains=['example.org'])
    tools = SearchTools(state, transport=lambda *_: pytest.fail('No transport before batch validation'))
    with pytest.raises(SearchConfigurationError, match='Bocha domain filter'):
        tools.search('terms')
    assert state.data['usage']['search'] == 0
    assert state.data['cache'] == {}


def test_skip_cache_and_limit_order_survives_resume(tmp_path):
    state = make_state(tmp_path, providers=['exa', 'baidu', 'bocha'], max_search_requests=1)
    calls = []

    def transport(provider, payload, config):
        calls.append((provider, payload['query']))
        return {'results': [{'url': 'https://example.org/terms', 'text': 'Orion Works signed on Friday.'}]}

    for expected in ('success', 'cached'):
        tools = SearchTools(state, transport=transport)
        result = tools.search('Orion   Works', provider_queries={'baidu': '图' * 37})
        assert [(p['provider'], p['status']) for p in result['providers']] == [
            ('baidu', 'skipped_length'),
            ('exa', expected),
            ('bocha', 'limit'),
        ]
        assert state.data['usage']['search'] == 1
        assert len(result['source_ids']) == 1 and not state.data['read_sources']
        state = SearchState(tmp_path, 'case')
    assert calls == [('exa', 'Orion Works')]


@pytest.mark.parametrize('mode', ['bm25', 'topic'])
def test_navigation_does_not_spend_a_read_and_cursor_coverage_is_versioned(tmp_path, mode):
    state = make_state(tmp_path, retrieval=dict(mode=mode), max_read_sources=1)
    tools = SearchTools(state)
    text = 'Orion Works signed the settlement on Friday.'
    sid = tools.sources.register('https://example.org/terms')
    version = tools.sources.save_raw(sid, text.encode(), 'txt')['version']
    candidates = cached_candidates(state, dict(question='settlement date'), unread_only=True)
    assert [(c['source_id'], c['slot'], c['version']) for c in candidates] == [(sid, 'current', version)]
    assert not state.data['read_sources'] and not state.data.get('priority_passages')
    assert 'read_ranges' not in state.data['sources'][sid]

    cursor = candidates[0]['spans'][0]['read_location']
    result = tools.read_source(sid, cursor)
    assert result['progress']['new_chars'] == len(text)
    assert result['next_location'] is None
    assert cached_candidates(state, dict(question='settlement date'), unread_only=True) == []

    resumed = SearchState(tmp_path, 'case')
    reread = SearchTools(resumed).read_source(sid, query='settlement')
    assert reread['progress']['new_chars'] == 0
    assert reread['version'] == version
    assert resumed.data['read_sources'] == [sid]


def test_cache_slots_share_space_without_reordering_or_recording_reads(tmp_path):
    state = make_state(tmp_path)
    tools = SearchTools(state)
    texts = [
        'Orion Works signed on Friday.',
        'Local consent was required for the settlement.',
        'Orion Works paid.',
    ]
    ids = []
    for i, text in enumerate(texts):
        sid = tools.sources.register(f'https://example.org/{i}')
        tools.sources.save_raw(sid, text.encode(), 'txt')
        ids.append(sid)
    request = dict(query='signed Friday', fact_checks=[dict(question='local consent', status='missing')])
    # The task gap exceeds its first share and borrows the remainder after exploration.
    result = cached_candidates(state, request, max_chars=sum(map(len, texts)))
    assert [(c['slot'], c['source_id']) for c in result] == [
        ('current', ids[0]), ('exploration', ids[2]), ('task_gap', ids[1])
    ]
    assert state.data['read_sources'] == []
    assert all('read_ranges' not in state.data['sources'][sid] for sid in ids)


def test_bm25_trace_matches_returned_ids_on_replay_and_skips_excluded_blocks(tmp_path):
    from finmy.search.retrieval import RetrievalSession, read_retrieved
    from finmy.search.state import digest

    state = make_state(tmp_path, retrieval=dict(mode='bm25', top_k=1))
    state.data['task']['retrieval_constraints'] = dict(event_id='X')
    events = []
    state.trace = events.append
    blocks = [dict(text='Orion settlement date.') for _ in range(3)]
    blocks[1]['evidence_scope'] = dict(event_id='Y')
    doc = dict(blocks=blocks, version='v')
    ranges = []
    for block, replayed in [(0, False), (2, False), (0, True)]:
        spans, reading = read_retrieved(RetrievalSession(state), doc, 'settlement', 100, ranges)
        assert reading['replayed'] is replayed
        assert [s['block'] for s in spans] == [block]
        uid = digest(dict(source='', version='v', block=block, start=0, end=len(blocks[block]['text'])))[:24]
        assert reading['ranking']['bm25_ids'] == reading['ranking']['ranked_ids'] == [uid]
        assert events.pop() == dict(action='passage_retrieval', **reading['ranking'])
        assert not events
        assert reading['ranking']['metadata_exclusions'] == [
            dict(block=1, start=0, end=len(blocks[1]['text']), reason='event_id')
        ]
        ranges.append(dict(block=block, start=0, end=len(blocks[block]['text']), version='v'))
