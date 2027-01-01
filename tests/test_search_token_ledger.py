"""Offline checks against the actual model-facing JSON, including nested originals."""
import json
from copy import deepcopy
from types import SimpleNamespace

import pytest

from finmy.search import agent, token_ledger as ledger
from finmy.search.working_context import context_sizes


@pytest.mark.parametrize('mode', ['legacy', 'context_compaction', 'memory_view'])
def test_partition_is_lossless_and_does_not_duplicate_legacy_titles(mode, monkeypatch):
    monkeypatch.delenv('FINMY_SEARCH_TOKENIZER_JSON', raising=False)
    context = dict(task={'query_text':'核对 "原文"\n'}, feedback={'hint':'read'},
        sources=[dict(source_id='S', url='https://example.org', title='来源',
                      read_evidence=[{'text':'evidence\n原文'}])],
        prior_actions=[{'action':'search'}], fact_checks=[], phase='research',
        evidence_review={'response_schema':{'required':['action']}},
        semantic_gain_review={'neighbors':[{'gain_id':'G'}]}, extra='opaque')
    if mode != 'legacy':
        context[mode] = {}
    before = deepcopy(context)
    wire = agent.model_context(context)
    system = 'private system'
    sizes = context_sizes(context, agent.model_context, system=system)
    p = sizes['token_profile']
    assert sizes['total_chars'] == len(wire)
    assert p['method'] == 'utf8_bytes'
    assert sum(p['chars'].values()) == len(wire) + len(system)
    assert sum(p['weights'].values()) == len(wire.encode()) + len(system.encode())
    assert set(p['chars']) == set(ledger.SECTIONS) | {'other', 'system'}
    assert p['chars']['system'] == len(system)
    assert 'private' not in str(p) and '原文' not in str(p) and 'opaque' not in str(p)
    assert context == before and agent.model_context(context) == wire
    for path, section in [
        (('sources', 0, 'read_evidence', 0, 'text'), 'evidence'),
        (('sources', 0, 'title'), 'sources'),
        (('semantic_gain_review', 'neighbors', 0, 'gain_id'), 'memory'),
        (('evidence_review', 'response_schema', 'required', 0), 'tools')]:
        changed = deepcopy(context)
        v = changed
        for key in path[:-1]:
            v = v[key]
        v[path[-1]] += '复'
        current = context_sizes(changed, agent.model_context, system=system)['token_profile']
        assert current['weights'] == {k:n+3*(k == section) for k,n in p['weights'].items()}


def test_local_tokenizer_counts_whole_messages_once_and_falls_back(monkeypatch):
    calls = []
    def encode(text, *, add_special_tokens):
        assert add_special_tokens is False
        calls.append(text)
        offsets = [(i, min(i+3, len(text))) for i in range(0, len(text), 3)]
        return SimpleNamespace(ids=list(range(len(offsets))), offsets=offsets)
    monkeypatch.setenv('FINMY_SEARCH_TOKENIZER_JSON', 'private/path')
    monkeypatch.setattr(ledger, '_local', lambda path: SimpleNamespace(encode=encode))
    wire = '{"task":"检索","feedback":{"kind":"memory_recall","records":["内容"]}}'
    p = ledger.profile('system', wire, True)
    assert calls == ['system', wire] and p['method'] == 'local_tokens'
    assert sum(p['weights'].values()) == 2 + (len(wire)+2)//3
    assert 'feedback' not in p['chars'] and p['chars']['memory'] > 0
    assert p['weights']['other'] >= 1  # First token starts on the opening brace.
    monkeypatch.setattr(ledger, '_local', lambda path: 1/0)
    fallback = ledger.profile('system', wire, True)
    assert fallback['tokenizer_unavailable'] and fallback['method'] == 'utf8_bytes'
    assert 'private/path' not in str(fallback)


def test_reported_total_is_conserved_and_missing_usage_is_not_zero():
    p = dict(method='utf8_bytes', weights=dict(system=3, task=4, memory=3))
    for total in (0, 1, 9, 100, 20001):
        usage = dict(prompt_tokens=total, prompt_tokens_details=dict(cached_tokens=total),
                     completion_tokens=64, total_tokens=total+64)
        result = ledger.allocate(p, usage)
        assert sum(result['estimated_by_section'].values()) == result['input_tokens'] == total
        assert result == ledger.allocate(p, dict(input_tokens=total))
    assert ledger.allocate(p, dict(prompt_tokens=100))['estimated_by_section'] == dict(system=30, task=40, memory=30)
    for missing in (None, {}, {'total_tokens':4}, {'input_tokens':-1}, {'prompt_tokens':True}):
        assert ledger.allocate(p, missing)['estimated_by_section'] is None
    old = dict(action='model_response', model_call=1, usage=dict(prompt_tokens=100))
    assert ledger.summarize([old], 1) == {}
    event = dict(action='model_attempt', model_call=2, token_ledger=ledger.allocate(p, None))
    assert ledger.summarize([event], 1)['token_ledger']['reported_input_tokens'] is None
    event['token_ledger'] = ledger.allocate(p, dict(prompt_tokens=0))
    summary = ledger.summarize([old, event, event], 2)['token_ledger']
    assert summary['reported_input_tokens'] == 0 and summary['reported_calls'] == 1
    event['token_ledger']['estimated_by_section'] = {'sensitive title': 0}
    assert ledger.summarize([event], 1) == {}
