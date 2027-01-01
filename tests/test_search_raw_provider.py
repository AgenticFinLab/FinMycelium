"""Provider responses survive schema errors without becoming billable receipts."""
import json

import pytest

from finmy.search import raw_log
from finmy.search.errors import SearchConfigurationError
from finmy.search.state import SearchState
from finmy.search.tools import SearchTools


def setup_tools(tmp_path, transport, provider='exa'):
    task = dict(target_type='event', target_name='Test', query_text='Find evidence')
    state = SearchState(tmp_path, 'case', task=task, config={'providers': [provider]})
    return SearchTools(state, transport=transport)


def captures(tools):
    path = tools.state.run_dir
    events = map(json.loads, (path / 'raw_events.jsonl').read_text(encoding='utf-8').splitlines())
    return [(e, raw_log.load_blob(path, e['blob'])) for e in events if e['kind'].startswith('provider_')]


def test_record_before_normalize_and_do_not_reissue_cached_search(tmp_path):
    malformed = {'results': {'unexpected': True}}
    valid = {'results': []}
    replies = iter([malformed, valid])
    tools = setup_tools(tmp_path, lambda *_: next(replies))
    assert tools.search('q')['providers'][0]['status'] == 'failed'
    assert tools.search('q')['providers'][0]['status'] == 'no_results'
    assert tools.search('q')['providers'][0]['status'] == 'cached'
    records = captures(tools)
    assert [(e['provider'], e['search_call']) for e, _ in records] == [('exa', 1), ('exa', 2)]
    assert [body['response'] for _, body in records] == [malformed, valid]
    receipts = tools.state.run_dir / 'responses'
    assert not (receipts / '1.json').exists()
    assert json.loads((receipts / '2.json').read_text()) == dict(provider='exa', blob=records[1][0]['blob'])


def test_rankings_and_cost_use_one_verified_blob(tmp_path):
    from finmy.search.eval import provider_rankings
    from finmy.workbench.task_cost import search_cost

    response = dict(results=[dict(url='https://example.org/archive', text='Saved body.')],
                    costDollars={'total': 0.007})
    tools = setup_tools(tmp_path, lambda *_: response)
    tools.search('archive')
    run, data = tools.state.run_dir, tools.state.data
    assert provider_rankings(tools.state) == [dict(request_id='1', provider='exa', query='archive',
                                                  source_ids=list(data['sources']))]
    assert search_cost(run, data)['totals']['reported']['USD']['low'] == '0.007'
    event, body = captures(tools)[0]
    assert body['response'] == response
    raw_log.blob_path(run, event['blob']).write_bytes(b'broken')
    with pytest.raises(raw_log.RawLogError, match='damaged'):
        provider_rankings(tools.state)
    cost = search_cost(run, data)
    assert cost['status'] == 'unknown' and cost['unpriced'] == 1


def test_transport_and_access_errors_do_not_log_secrets(tmp_path):
    def transport(*_):
        raise TimeoutError('private-error')

    tools = setup_tools(tmp_path, transport, 'bocha')
    tools.search('q')
    tools.transport = lambda *_: {'code': 401, 'message': 'private-error'}
    with pytest.raises(SearchConfigurationError):
        tools.search('q')
    records = captures(tools)
    assert records[0][1]['error_type'] == 'TimeoutError'
    assert records[1][1]['error_code'] == 401
    assert 'private-error' not in json.dumps(records)


def test_raw_write_error_is_not_provider_failure(tmp_path, monkeypatch):
    tools = setup_tools(tmp_path, lambda *_: {'results': []})

    def fail(*args, **kwargs):
        raise raw_log.RawLogError('disk full')

    monkeypatch.setattr(raw_log, 'record', fail)
    with pytest.raises(raw_log.RawLogError):
        tools.search('q')
    assert not tools.state.data.get('provider_health')
    assert not tools.state.data['cache']
