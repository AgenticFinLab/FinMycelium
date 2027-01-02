"""Compaction frees prompt space without changing research or delivered evidence."""
from collections import Counter
from copy import deepcopy
import json

from finmy.search.agent import context_for, prepare_context, model_context, run_agent, SYSTEM_PROMPT
from finmy.search.inspection import accept_presentation, context_passages, pending_passages
from finmy.search.state import SearchState
from finmy.search.working_context import compact_context, context_sizes
from test_search_candidate_review import setup, saved, finish, offline


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def expand_groups(source):
    marks = []
    for group in source.get('saved_passage_groups', []):
        annotation = {k: v for k, v in group.items() if k != 'locations'}
        for location in group['locations']:
            marks.append(dict(source_id=source['source_id'], version=source['version'],
                              **location) | annotation)
    return Counter(encoded(mark) for mark in marks)


def test_annotations_round_trip_and_all_research_directions_survive():
    marks = [dict(source_id='s', version='v', block=i, start=0, end=80,
                  reason='Conditional commitment, not completed payment. ' * 12,
                  fact_ids=['conditions'], claim_id='commitment', evidence_role='condition')
             for i in range(10)]
    marks += [dict(marks[0], version='old', evidence_role='contradiction'),
              dict(marks[0], claim_id='actual-payment', evidence_role='outcome')]
    source = dict(source_id='s', version='v', url='https://example.org', title='Record',
        priority_passages=marks, read_progress=dict(ranking={'ids':['diagnostic']*1000},
            version='v', query='conditions', next_location={'block':12, 'offset':0},
            candidate_locations=[{'block':13, 'offset':0}], match_status='matched'),
        navigation={'observed_links':[{'url':'https://example.org/new-lead'}]},
        leads=[dict(provider='exa',query='conditions',snippet='New direction',summary='Different clue')])
    checks = [dict(question=status, status=status, detail='All dates and qualifications. '*30,
                   source_ids=['s']) for status in ('supported','missing','planned','conflicting')]
    context = dict(task={'query_text':'Research all aspects'}, sources=[source], fact_checks=checks)
    original = deepcopy(context)
    result = compact_context(context, model_context, system_chars=100, max_chars=10000)
    assert result is not context and context == original
    assert result['task'] == context['task'] and result['fact_checks'] == checks
    compact = result['sources'][0]
    assert expand_groups(compact) == Counter(encoded(m) for m in marks)
    assert compact['navigation'] == source['navigation']
    assert compact['leads'] == source['leads']
    assert compact['read_progress']['candidate_locations'] == source['read_progress']['candidate_locations']
    assert compact['read_progress']['next_location'] == source['read_progress']['next_location']
    report = result['context_compaction']
    assert report['after_chars'] == 100 + len(model_context(result))
    assert report['before_chars'] - report['after_chars'] == report['saved_chars'] > 0
    logged = context_sizes(result, model_context)
    assert logged['compaction']['saved_chars'] == report['saved_chars']
    assert 'note' not in logged['compaction']
    assert compact_context(result, model_context, system_chars=100, max_chars=10000) is result


def test_small_context_is_unchanged_and_unhelpful_compaction_is_rejected():
    context = {'task': {'query_text':'Research'}, 'sources': []}
    assert compact_context(context, model_context, system_chars=100, max_chars=10000) is context
    assert compact_context(context, model_context, system_chars=100, max_chars=100) is context


def test_compact_before_pending_review_and_resume_without_mutating_state(tmp_path, monkeypatch):
    state, tools = setup(tmp_path, memory_mode='legacy', max_model_context_chars=30000)
    kept, _ = saved(tools, 'kept', 'Ada Vale approved Orion subject to consent.', read=True)
    fresh, doc = saved(tools, 'fresh', 'Ada Vale later declined Orion because consent was absent.')
    tools.read_source(fresh, location={'block':0})
    accept_presentation(state, context_for(state))
    assert pending_passages(state)
    state.data['sources'][kept]['read_progress']['ranking'] = {'ids':['old-ranking']*4000}
    state.save()
    before = deepcopy(state.data)
    from finmy.search import agent
    with monkeypatch.context() as patch:
        patch.setattr(agent, 'compact_context', lambda context, *a, **kw: context)
        old = prepare_context(state, tools)
        assert old['phase'] == 'finalize' and old['finalization_reason'] == 'context_limit'
    compact = prepare_context(state, tools)
    assert compact['phase'] == 'research' and compact['allowed_actions'] == ['search','read_source','finish']
    assert len(SYSTEM_PROMPT) + len(model_context(compact)) <= state.config.max_model_context_chars
    assert state.data == before
    assert {s['source_id'] for s in compact['sources']} == {kept, fresh}
    rows = list(context_passages(compact))
    assert any(r['source_id'] == fresh and r['text'] == doc['blocks'][0]['text'] for r in rows)
    assert set(compact['evidence_review']['required_passage_ids']) == {r['passage_id'] for r in rows}
    assert pending_passages(state)  # Compaction cannot approve, exclude or consume a passage.
    resumed = SearchState(tmp_path, 'case')
    assert resumed.data == before
    assert context_for(resumed) == context_for(state)


def test_no_extra_model_call_and_identical_delivered_original(tmp_path):
    state, tools = setup(tmp_path, memory_mode='legacy', max_model_context_chars=30000)
    text = 'Ada Vale approved Orion only after local consent.'
    sid, _ = saved(tools, 'approval', text, read=True)
    original_marks = deepcopy(state.data['priority_passages'])
    state.data['sources'][sid]['read_progress']['ranking'] = {'ids':['diagnostic']*4000}
    calls = []
    def decide(context):
        calls.append(context)
        assert context['phase'] == 'research' and 'context_compaction' in context
        assert expand_groups(context['sources'][0]) == Counter(encoded(m) for m in original_marks)
        return finish([sid])
    run_agent(state, tools, decide)
    assert len(calls) == state.data['usage']['model'] == 1
    assert state.data['status'] == 'finished'
    assert state.data['priority_passages'] == original_marks
    payload = json.loads((state.run_dir/'builder_input.json').read_text())
    assert text in encoded(payload)


def test_compaction_includes_reserve_at_exact_threshold_without_mutating_source():
    source = dict(source_id='s', version='v', read_progress=dict(version='v', ranking=['x' * 2000]))
    original = dict(sources=[source])
    before = deepcopy(original)
    size = 13 + len(encoded(original))
    limit = 4 * size
    reserve = 2 * size
    below = compact_context(original, encoded, system_chars=13, max_chars=limit, reserve_chars=reserve - 1)
    assert below is original
    compact = compact_context(original, encoded, system_chars=13, max_chars=limit, reserve_chars=reserve)
    assert original == before
    assert compact['sources'][0]['read_progress'] == {}
    report = compact['context_compaction']
    assert report['before_chars'] == size
    assert report['after_chars'] == 13 + len(encoded(compact))
    assert report['saved_chars'] == size - report['after_chars']


def test_uncertain_match_keeps_local_coverage_but_not_reviewed_label(tmp_path, monkeypatch):
    from finmy.search import working_context

    state, tools = setup(tmp_path)
    sid, doc = saved(tools, 'source', 'Orion requires an independent review.', read=True)
    monkeypatch.setattr(working_context.SourceStore, 'target_match', lambda self, key: 'uncertain')
    sources, documents = working_context._source_catalog(state, {}, [], False, True)
    source, = sources
    assert not source['reviewed'] and source['body_available']
    assert source['read_chars'] == source['saved_chars'] > 0
    assert source['version'] == doc['version'] == documents[sid]['version']
    assert source['priority_passages'] and 'read_progress' not in source
