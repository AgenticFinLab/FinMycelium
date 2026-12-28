from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import Mock

from finmy.search import memory, semantic_memory, structural_memory


def test_auto_trace_preserves_exact_priority_and_rrf_ties(monkeypatch):
    state = SimpleNamespace(data=dict(active_research_direction='r', research_directions={
        'r': dict(attempts=[dict(source_id='z')])}))
    query = 'aurora delta'
    rows = {'b': dict(title='delta aurora'), 'a': dict(title='delta aurora'),
            'g': dict(title=query), 'z': dict(title='unrelated')}
    session = Mock()
    session.rank_many.return_value = [[SimpleNamespace(id=i, score=0.9) for i in 'ab']]
    monkeypatch.setattr(semantic_memory, 'enabled', lambda *_: True)
    monkeypatch.setattr(semantic_memory, 'measured', lambda state, kind, fn: fn(session))
    expected = structural_memory.rank(state, 'source', rows, query)
    assert not hasattr(state, '_rank_trace')
    state._rank_trace = []
    assert structural_memory.rank(state, 'source', rows, query) == expected == list('gzab')
    assert session.rank_many.call_count == 2  # One per call, including the untraced baseline.
    entry, = state._rank_trace
    assert entry['mode'] == 'auto' and entry['kind'] == 'source'
    assert query not in str(entry) and entry['query_sha256'] == sha256(query.encode()).hexdigest()
    assert entry['channels'] == {
        name: [dict(id=key, rank=i) for i, key in enumerate(ids, 1)]
        for name, ids in dict(direct='z', grep='g', bm25='bag', dense='ab').items()}
    assert [(h['id'], h['rank'], h['rrf']) for h in entry['fused']] == [
        ('g', 1, 1/61 + 1/63), ('z', 2, 1/61), ('a', 3, 1/61 + 1/62), ('b', 4, 1/62 + 1/61)]


def test_explicit_trace_limit_does_not_truncate_recall(monkeypatch):
    config = SimpleNamespace(max_model_context_chars=96000,
                             research_direction=dict(enabled=True, version='v2'))
    rows = {str(i): dict(title='aurora') for i in range(15)}
    state = SimpleNamespace(data=dict(sources=rows), config=config)
    monkeypatch.setattr(semantic_memory, 'enabled', lambda *_: False)
    action = dict(type='source', query='aurora')
    expected = memory.recall_memory(state, action)
    state._rank_trace = []
    assert memory.recall_memory(state, action) == expected
    assert expected['total'] == 15
    entry, = state._rank_trace
    assert entry['mode'] == 'explicit'
    assert entry['channels']['dense'] is None and entry['channels']['direct'] == []
    for hits in (entry['channels']['bm25'], entry['channels']['grep'], entry['fused']):
        assert [(h['id'], h['rank']) for h in hits] == [(str(i), i+1) for i in range(10)]
