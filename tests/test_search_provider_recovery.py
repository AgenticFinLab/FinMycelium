"""Scripted public-provider results only. Never open a network connection."""
from unittest.mock import patch

import pytest
import requests

from finmy.search.state import SearchConfig, SearchState
from finmy.search.tools import SearchTools
from finmy.workbench.search_evidence import show_presentation, show_published, split_gaps


def test_workbench_distinguishes_presentation_and_deferred_classification(monkeypatch):
    labels = []
    monkeypatch.setattr('finmy.workbench.search_evidence.st.caption', labels.append)
    counts = dict(unpresented=dict(count=3, characters=1300), deferred=dict(count=2, characters=95))
    show_presentation({})
    assert labels == []
    show_presentation(counts)
    local = list(labels)
    assert '已返回未展示 3 段（1,300 字符）' in local[0] and '已延后分类 2 段' in local[0]
    assert '待语义比对' not in local[0]
    labels.clear()
    show_published(dict(core_review=dict(core=[], cumulative_usage=None, parents=[], presentation=counts)),
                   dict(samples=[]))
    assert labels == local


def simulation(tmp_path, *, enabled=True, other=True):
    config = SearchConfig(providers=['baidu','exa'] if other else ['exa'], provider_backoff=enabled)
    state = SearchState(tmp_path, 'case', task=dict(target_type='event', target_name='Test',
                        query_text='Question'), config=config)
    hits = []
    def transport(provider, payload, config):
        hits.append(provider)
        if provider == 'baidu':
            return dict(references=[] if 'empty' in str(payload) else [dict(url='https://example.org/other')])
        if hits.count('exa') <= 3:
            raise requests.exceptions.ProxyError('fixture')
        return dict(results=[dict(url='https://example.org/recovered')])
    tools = SearchTools(state, transport=transport)
    for i in range(3):
        assert tools.search(str(i))['providers'][-1]['status'] == 'failed'
    return tools, hits, transport


def test_one_deferral_then_resume_probes_without_counting_cache_or_skip(tmp_path):
    with patch('finmy.search.tools.time.time', return_value=1000):
        tools, hits, transport = simulation(tmp_path)
        result = tools.search('follow up')
        assert result['source_ids'] and result['providers'][-1]['status'] == 'deferred'
        assert tools.state.data['usage']['search'] == 7 and hits.count('exa')==3
        tools = SearchTools(SearchState(tmp_path, 'case'), transport=transport)
        result = tools.search('follow up')
        assert [x['status'] for x in result['providers']] == ['cached','success']
        assert tools.state.data['usage']['search'] == 8 and hits.count('exa') == 4
        assert tools.state.data['provider_health']['exa']['consecutive'] == 0
        tools.search('follow up')
        assert tools.state.data['usage']['search'] == 8


@pytest.mark.parametrize('case', ['disabled','empty','sole','expired'])
def test_default_or_no_other_result_never_skips(tmp_path,case):
    with patch('finmy.search.tools.time.time', return_value=1000) as clock:
        tools, hits, _ = simulation(tmp_path, enabled=case!='disabled', other=case!='sole')
        if case=='expired':
            clock.return_value = 1061
        assert tools.search(case)['providers'][-1]['status'] == 'success'
    assert hits.count('exa') == 4


def test_unknown_gaps_remain_visible():
    grouped = split_gaps(['Speaker uncertain','Source recovery unavailable',
                          'Tool-returned original not presented: example','Speaker uncertain'])
    assert grouped['待核事实'] == ['Speaker uncertain']
    assert [len(lines) for lines in grouped.values()] == [1,1,1]
