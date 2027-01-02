"""Pure offline tests of the local-memory projection and recovery contract."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from finmy.search.memory import (WORKING_TARGET, evidence_memory_id, fact_memory_id, project_memory,
                                 recall_memory)


def serialize(context):
    fixed = {k: context[k] for k in ('task', 'retrieval_plan', 'tool_constraints') if k in context}
    if 'memory_view' in context:
        return json.dumps(dict(**fixed, **{k:v for k,v in context.items() if k not in fixed}),
                          ensure_ascii=False, separators=(',', ':'))
    fixed['source_catalog'] = [{k:s[k] for k in ('source_id','url','title')} for s in context.get('sources',[])]
    current = {k:v for k,v in context.items() if k not in fixed}
    if 'sources' in context:
        current['sources'] = [{k:v for k,v in s.items() if k not in {'url','title'}} for s in context['sources']]
    return json.dumps(dict(**fixed, **current), ensure_ascii=False)


def make_state(n=68, m=51):
    sources, checks, marks = {}, [], []
    for i in range(n):
        sid = f's-{i:04d}'
        version = 'a'*64
        sources[sid] = dict(source_id=sid, title=f'Orion source {i}', url=f'https://example.org/{i}',
            version=version, status='success', discoveries=[dict(query=f'launch {i}',
                snippet=f'Original discovery clue {i} ' * 50)],
            read_ranges=[dict(version=version, block=0, start=0, end=80)],
            read_progress=dict(candidate_locations=[dict(block=j, offset=j*10) for j in range(180)]),
            acquisition=dict(notes='details ' * 250))
        marks.append(dict(source_id=sid,version=version,block=0,start=0,end=80,
                          fact_ids=[f'f-{i}'],reason='An independently relevant fact.'))
    for i in range(m):
        sid = f's-{i%n:04d}'
        checks.append(dict(question=f'What is Orion fact number {i}?',
            status='missing' if i%3==0 else 'supported', source_ids=[sid],
            detail=f'Detailed assertion with dates {i}. ' * 40,
            evidence=[marks[i%n]]))
    data = dict(sources=sources, fact_checks=checks, priority_passages=marks,
        actions=[dict(action='search',question='What is Orion fact number 4?',query='Orion launch')],
        usage=dict(model=48,search=24), read_sources=list(sources), feedback=None)
    return SimpleNamespace(data=data, config=SimpleNamespace(max_model_context_chars=180000))


def make_context(state, *, phase='research'):
    rows = [dict(s, reviewed=True, body_available=True, saved_chars=1000,read_chars=80,
                 priority_passages=[p for p in state.data['priority_passages'] if p['source_id']==sid],
                 leads=s['discoveries']) for sid,s in state.data['sources'].items()]
    return dict(task=dict(query_text='Research this Orion event; do not expand its scope.'),
        sources=rows, fact_checks=state.data['fact_checks'], phase=phase,
        allowed_actions=['finish'] if phase=='finalize' else ['search','read_source','finish'],
        remaining=dict(search=0,read_sources=5,model=30),
        feedback=state.data.get('feedback'), source_leads=[], retrieval_plan=dict(policy='fixture'))


def project(state, context=None, **options):
    args=dict(system_chars=14000,max_chars=180000,reserve_chars=18048,queued=[])
    args.update(options)
    return project_memory(make_context(state) if context is None else context,state,serialize,**args)


def test_large_state_keeps_indices_and_full_authoritative_records():
    state = make_state()
    context = make_context(state)
    before, old_context = deepcopy(state.data), deepcopy(context)
    hot = project(state, context)
    report = hot['memory_view']
    assert report['base_before_chars'] > 180000
    assert report['base_after_chars'] == len(serialize(hot)) + 14000
    assert report['base_after_chars'] <= WORKING_TARGET - report['reserved_chars']
    assert report['reserved_chars'] == 18048
    assert report['source_visible'] == report['source_total'] == 68
    assert report['fact_visible'] == report['fact_total'] == 51
    assert hot['task'] == context['task']
    assert set(r['source_id'] for r in hot['sources']) == set(before['sources'])
    assert set(r['memory_id'] for r in hot['fact_checks']) == {fact_memory_id(c['question']) for c in before['fact_checks']}
    assert 'recall' in hot['allowed_actions']
    assert state.data == before and context == old_context
    assert project(state, context) == hot


def test_small_state_preserves_existing_projection():
    state = make_state(1,1)
    c = make_context(state)
    assert project(state, c) == c


def test_hybrid_projection_only_scores_the_lexical_fact_index():
    from unittest.mock import patch
    from finmy.search import memory, structural_memory

    state = make_state(10, 8)
    state.config.research_direction = dict(version='v2', enabled=True)
    ranked_fact = fact_memory_id(state.data['fact_checks'][7]['question'])
    with patch.object(structural_memory, 'rank', side_effect=[[ranked_fact], ['s-0009']]), \
            patch.object(memory, '_score', wraps=memory._score) as score:
        # Keep the fixture large enough to require ranking under a fixed window.
        hot = project(state, max_chars=126_000)
    assert [s['source_id'] for s in hot['sources'][:2]] == ['s-0007', 's-0009']
    assert [call.args[1] for call in score.call_args_list] == [c['question'] for c in state.data['fact_checks']]


def test_oversized_indices_are_explicit_and_queue_is_first(monkeypatch):
    # Force paging independently of the production soft target.
    monkeypatch.setattr('finmy.search.memory.WORKING_TARGET', 80_000)
    state = make_state(300,300)
    queued = [dict(source_id='s-0299')]
    hot = project(state, queued=queued)
    report = hot['memory_view']
    assert report['base_after_chars'] <= report['base_limit_chars']
    assert report['source_visible'] < report['source_total'] or report['fact_visible'] < report['fact_total']
    assert hot['sources'][0]['source_id'] == 's-0299'
    assert hot['sources'][0]['version'] == 'a'*64
    assert report['unpresented_ranges'] == 1
    # Omitted sources are still exactly retrievable by runtime ID.
    missing = set(state.data['sources']) - {r['source_id'] for r in hot['sources']}
    if missing:
        mid = sorted(missing)[0]
        assert recall_memory(state, dict(type='source',ids=[mid]))['records'][0]['memory_id'] == mid


def test_finalize_can_page_but_does_not_offer_recall():
    state = make_state()
    hot = project(state, make_context(state,phase='finalize'))
    assert hot['allowed_actions'] == ['finish']
    assert hot['memory_view']['fact_status_counts']['missing'] == 17


def test_recall_exact_fact_evidence_and_history_no_state_mutation():
    state = make_state()
    fact = state.data['fact_checks'][4]
    mark = state.data['priority_passages'][4]
    snapshot = deepcopy(state.data)
    rows = recall_memory(state, dict(type='fact',ids=[fact_memory_id(fact['question'])]))['records']
    assert rows[0]['record'] == fact
    assert recall_memory(state,dict(type='evidence',ids=[evidence_memory_id(mark)]))['records'][0]['record']['marks'] == [mark]
    assert recall_memory(state,dict(type='history',query='Orion launch'))['records'][0]['record'] == state.data['actions'][0]
    assert state.data == snapshot


def test_recall_renamed_fact_resolves_old_identifier():
    state = make_state(2,2)
    old = state.data['fact_checks'][0]['question']
    state.data['fact_checks'][0].update(question='New exact question',replaces=[old])
    row = recall_memory(state, dict(type='fact',ids=[fact_memory_id(old)]))['records'][0]
    assert row['record']['question'] == 'New exact question'
    assert row['memory_id'] == fact_memory_id('New exact question')


def test_oversized_source_can_be_recovered_losslessly_in_pages():
    state = make_state(1,1)
    entry = state.data['sources']['s-0000']
    entry['more'] = ('Quote: "你好" \\ 雪\n' * 2500)
    action = dict(type='source',ids=['s-0000'])
    fragments, cursor, pos = [], None, 0
    before = deepcopy(state.data)
    for _ in range(50):
        if cursor:
            action['cursor'] = cursor
        page = recall_memory(state,action)
        assert len(json.dumps(page,ensure_ascii=False,separators=(',',':'),sort_keys=True)) <= 8000
        row = page['records'][0]
        assert row['start'] == pos
        fragments.append(row['json_fragment'])
        pos = row['end']
        cursor = page['next_cursor']
        if cursor is None:
            break
    assert cursor is None
    assert json.loads(''.join(fragments)) == entry
    assert state.data == before


def test_history_pagination_does_not_include_recall_actions():
    state = make_state(1,1)
    state.data['actions'] += [dict(action='search',query=f'old {i}',gap='x'*4000) for i in range(4)]
    request = dict(type='history')
    page = recall_memory(state,request)
    assert page['next_cursor']
    state.data['actions'].append(dict(action='recall',type='history'))
    assert recall_memory(state,dict(request,cursor=page['next_cursor']))['records']
    # Real state changes invalidate cursors instead of shifting page boundaries.
    state.data['actions'].append(dict(action='search',query='changed'))
    with pytest.raises(ValueError,match='records changed'):
        recall_memory(state,dict(request,cursor=page['next_cursor']))


@pytest.mark.parametrize('recall_request',[dict(type='bad'),dict(type='fact',ids=['unknown']),
    dict(type='source',ids=['s-0000'],query='Orion'),dict(type='fact',cursor='bad'),
    dict(type='history',query='')])
def test_invalid_recall_is_rejected(recall_request):
    with pytest.raises(ValueError):
        recall_memory(make_state(1,1),recall_request)


def test_alias_recall_pages_keep_order_and_validate_the_entire_result_set():
    state = make_state(2, 2)
    first, second = state.data['fact_checks']
    first.update(replaces=['old'], detail='报价 "A"\n' * 240)
    state.config.max_model_context_chars = 6144
    before = deepcopy(state.data)
    ids = [fact_memory_id(q) for q in ('old', first['question'], second['question'])]
    request = dict(type='fact', ids=ids)
    page = recall_memory(state, request)
    assert page['total'] == 2
    fragments = {}
    cursor = page['next_cursor']
    seen = set()
    while True:
        assert page['next_cursor'] not in seen
        seen.add(page['next_cursor'])
        assert len(json.dumps(page, ensure_ascii=False, separators=(',', ':'))) <= 512
        for row in page['records']:
            mid = row['memory_id']
            prefix = fragments.get(mid, '')
            assert row['start'] == len(prefix)
            fragments[mid] = prefix + row['json_fragment']
            assert row['end'] == len(fragments[mid])
        if page['next_cursor'] is None:
            break
        page = recall_memory(state, dict(request, cursor=page['next_cursor']))
    assert list(fragments) == ids[1:]
    assert list(map(json.loads, fragments.values())) == [first, second]
    assert state.data == before
    second['detail'] += 'Changed after the first page'
    with pytest.raises(ValueError, match='records changed'):
        recall_memory(state, dict(request, cursor=cursor))
