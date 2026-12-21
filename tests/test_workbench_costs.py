import json
from decimal import Decimal as D

import pytest

from finmy.workbench import pricing
from finmy.workbench.cost_panel import cost_label
from finmy.workbench.task_cost import build_cost, search_cost


KIMI = 'ark/kimi-k3-1-pro-261024'
FLASH = 'ark/deepseek-v4-1-flash-261017'
USAGE = dict(prompt_tokens=1000, completion_tokens=100, prompt_tokens_details={'cached_tokens': 200},
             completion_tokens_details={'reasoning_tokens': 90})


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value))


def trace(path, events):
    path.mkdir(parents=True, exist_ok=True)
    (path/'trace.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in events))


def bounds(cost, basis='estimated', currency='CNY'):
    values = cost['totals'][basis][currency]
    return D(values['low']), D(values['high'])


@pytest.mark.parametrize('start,end,ark,tencent', [
    ('2026-12-04T00:59:59Z', '2026-12-04T01:00:01Z', 2, 1),
    ('2026-12-04T03:59:59Z', '2026-12-04T04:00:02Z', 1, 2),
    ('2026-12-05T01:00:00Z', '2026-12-05T01:02:00Z', 1, 1),
])
def test_peak_uses_provider_clock_and_weekdays(start, end, ark, tencent):
    for model, multiplier in [(FLASH, ark), ('tokenhub/deepseek/deepseek-flash', tencent)]:
        value = pricing.model_quote(model, USAGE, pricing.timestamp(start), pricing.timestamp(end))
        assert value[1] == value[2] == D('0.001204') * multiplier


def test_search_mixed_receipts_retry_cache_and_resumed_config(tmp_path):
    run = tmp_path/'run'
    early, late = '2026-12-04T01:01:00Z', '2026-12-04T04:30:00Z'
    events = [
        dict(action='model_started', model_call=1, time=early),
        dict(action='model_attempt', model_call=1, time=early, attempt_usage=None),
        dict(action='model_started', model_call=2, time=early),
        dict(action='model_attempt', model_call=2, time=early, attempt_usage=USAGE),
        dict(action='model_response', model_call=2, time=early, usage=USAGE),
        dict(action='model_response', model_call=3, time=late, usage=USAGE),  # legacy
        dict(action='embedding_batch', provider='ark', model=pricing.ARK_TEXT_EMBEDDING, input_tokens=1000),
        dict(action='embedding_session', provider='local_qwen'),
    ]
    for provider, status in [('exa', 'success'), ('bocha', 'no_results'), ('baidu', 'failed')]:
        events.extend([dict(action='provider_started', provider=provider),
                       dict(action='provider_result', provider=provider, status=status)])
    trace(run, events)
    save(run/'responses/1.json', dict(provider='exa', response={'costDollars': {'total': 0.007},
                                                               'text': 'PRIVATE TEXT'}))
    cfg = dict(status='finished', usage=dict(model=3, search=3), config={'lm_name': KIMI},
               config_history=[dict(time='2026-12-04T04:00:00Z', config={'lm_name': FLASH})])
    cost = search_cost(run, cfg)
    assert bounds(cost) == (D('0.056568'),) * 2
    assert bounds(cost, 'reported', 'USD') == (D('0.007'),) * 2
    assert cost['unpriced'] == 2 and cost['status'] == 'partial'
    assert 'PRIVATE' not in json.dumps(cost)
    assert '已计价（含估算）' in cost_label(cost)
    model_line = next(r for r in cost['lines'] if r['service'] == KIMI)
    assert [model_line[k] for k in ('input_tokens', 'cached_tokens', 'output_tokens')] == [1000, 200, 100]
    assert cost == search_cost(run, cfg)
    # A late receipt updates the result; an explicit reported zero is a priced call.
    save(run/'responses/1.json', {'provider': 'exa', 'response': {'costDollars': {'total': 0}}})
    assert bounds(search_cost(run, cfg), 'reported', 'USD') == (D(0), D(0))


def test_person_build_owns_supplement_once_and_excludes_initial_search(tmp_path):
    sub = tmp_path/'supplement/public-search/runs/initial'
    save(sub/'run.json', dict(status='finished', config={'lm_name': KIMI}, usage={'model': 0, 'search': 1}))
    trace(sub, [dict(action='provider_started', provider='bocha'),
                dict(action='provider_result', provider='bocha', status='success')])
    calls = [dict(call_id='A', usage=USAGE), dict(call_id='B', usage=None)]
    state = dict(calls=calls, supplement={'search': {'search': 1}})
    data = dict(id='PBUILD-test', status='partial', body=dict(kind='person_event', person_config={'lm_name': KIMI},
        artifact_directory=str(tmp_path), run_state=state, usage=calls, provenance={'search_task_id': 'previous'}))
    cost = build_cost(tmp_path, data)
    assert bounds(cost) == (D('0.05346'),) * 2
    assert cost['unpriced'] == 1 and {line['stage'] for line in cost['lines']} == {'构建', '构建补搜'}
    (sub/'run.json').unlink()
    assert build_cost(tmp_path, data)['unpriced'] == 2


def test_ordinary_build_tiers_by_request_and_missing_cache_bounds(tmp_path):
    ledger = [dict(prompt_tokens=32_000, completion_tokens=1000, cached_tokens=0),
              dict(prompt_tokens=32_001, completion_tokens=2000, cached_tokens=None)]
    save(tmp_path/'output/build_output_test/CallLedger.json', ledger)
    row = dict(id='BUILD-test', status='failed', body=dict(artifact_directory=str(tmp_path),
               config={'lm_name': pricing.SEED_PRO}))
    c = build_cost(tmp_path, row)
    assert bounds(c) == (D('0.19712096'), D('0.3200048'))
    assert '–' in cost_label(c)
    row['body']['config']['lm_name'] = 'openai/custom-id'
    unpriced = build_cost(tmp_path, row)
    assert unpriced['status'] == 'unknown' and unpriced['unpriced'] == 2 and '¥' not in cost_label(unpriced)


def test_unknown_archive_and_cached_tokens_are_distinct_from_zero(tmp_path):
    cost = search_cost(tmp_path, {'config': {}, 'usage': {'search': 2, 'model': 1}, 'status': 'finished'})
    assert cost['status'] == 'unknown' and cost['unpriced'] >= 3
    ready = build_cost(tmp_path, dict(id='BUILD-new', status='ready', body={'config': {}}))
    assert ready['status'] == 'no_calls'
    assert cost_label(search_cost(tmp_path, {}, active=True)) == '运行后统计'
    flat = pricing.model_quote(KIMI, dict(prompt_tokens=100, prompt_cache_hit_tokens=100, completion_tokens=0))
    assert flat[1] == flat[2] == D('0.00013')
    assert not pricing.model_quote(KIMI, dict(prompt_tokens=100, cached_tokens=120, completion_tokens=0))


def test_direct_deepseek_and_exa_combine_in_usd(tmp_path):
    model = 'deepseek/deepseek-flash'
    day = '2026-11-25T01:30:00Z'
    trace(tmp_path, [dict(action='model_started', model_call=1, time=day),
                     dict(action='model_response', model_call=1, usage=USAGE, time=day),
                     dict(action='provider_started', provider='exa'),
                     dict(action='provider_result', provider='exa', status='success')])
    save(tmp_path/'responses/1.json', dict(provider='exa', response={'costDollars': {'total': 0.007}}))
    cost = search_cost(tmp_path, dict(status='finished', config={'lm_name': model}, usage={'model': 1, 'search': 1}))
    assert bounds(cost, 'combined', 'USD') == (D('0.0073612'),) * 2
    holiday = pricing.timestamp('2026-10-06T01:30:00Z')
    assert pricing.model_quote(model, USAGE, holiday, holiday)[1] == D('0.0001806')
    assert cost['status'] == 'complete' and '合计（含估算）' in cost_label(cost)
