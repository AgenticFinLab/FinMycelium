"""Offline regressions for cross-document navigation, with no evidence credit."""
from copy import deepcopy

from finmy.search import scope
from finmy.search.question_plan import research_steps
from finmy.search.retrieval import cached_candidates
from finmy.search.source_recovery import _recovery_cached
from finmy.search.state import digest
from test_search_candidate_review import offline, setup


def save(tools, key, title, *blocks):
    sid = tools.sources.register('https://example.org/' + key, title=title)
    rows = [dict(text=b) if isinstance(b, str) else b for b in blocks]
    doc = tools.sources.save_raw(sid, '\n'.join(b['text'] for b in rows).encode(), 'txt',
                                 parsed=dict(status='success', blocks=rows))
    return sid, doc


def test_relevance_precedes_recency_and_unread_bonus(tmp_path):
    state, tools = setup(tmp_path)
    text = 'Orion district licenses were renewed on Monday for five regions.'
    best, doc = save(tools, 'renovation', 'Orion register', text)
    state.data['sources'][best]['read_ranges'] = [
        dict(version=doc['version'], block=0, start=0, end=len(text))
    ]
    state.data['read_sources'] = [best]
    state.data['actions'] = [dict(action='read_source', source=best)]
    other, _ = save(tools, 'second', 'Orion register', 'Orion district licenses were issued in April.')
    save(tools, 'noise', 'Unrelated', 'District licenses renewed Monday. ' * 25)
    before = deepcopy(state.data)
    request = dict(question='Orion district licenses renewed Monday')
    assert cached_candidates(state, request)[0]['source_id'] == best
    assert cached_candidates(state, request, unread_only=True)[0]['source_id'] == other
    assert state.data == before


def test_scope_templates_and_entity_only_navigation_do_not_answer_a_gap(tmp_path):
    state, tools = setup(tmp_path)
    task = state.data['task']
    task['research_scope']['include'] = 'factory closure'
    task['scope_confirmation'] = dict(scope_sha256=digest(task['research_scope']))
    scope.initialize(state)
    question = state.data['scope_contract']['requirements'][1]['question']
    save(tools, 'nav', 'Orion', 'Orion program | directory | contact details.')
    save(tools, 'other', 'Elsewhere', 'Original evidence establishes a factory relocation.')
    save(tools, 'report', 'Orion accounts', 'Financial statements for the year ended in May.')
    assert cached_candidates(state, dict(question=question)) == []
    assert _recovery_cached(state, question) == []
    assert any(s['question'] == question and s['remedy'] == 'search' for s in research_steps(state))
    save(tools, 'minutes', 'Orion minutes', 'Ada Vale negotiated the revised timetable.')
    personal = state.data['scope_contract']['requirements'][-1]['question']
    result = cached_candidates(state, dict(question=personal))
    assert [r['spans'][-1]['text'] for r in result] == ['Ada Vale negotiated the revised timetable.']


def test_weak_title_link_is_only_an_exploration_hint(tmp_path):
    state, tools = setup(tmp_path)
    state.data['retrieval_plan']['facets'] = ['shipping route']
    sid, _ = save(tools, 'notice', 'Orion register', 'The shipping office opens at noon.')
    assert not cached_candidates(state, dict(question='shipping route'))
    rows = cached_candidates(state, dict(query='shipping route'))
    assert [(c['source_id'], c['slot']) for c in rows] == [(sid, 'exploration')]


def test_separate_sentences_cannot_jointly_satisfy_a_scope_clause(tmp_path):
    state, tools = setup(tmp_path)
    task = state.data['task']
    task['research_scope']['include'] = 'warehouse lease and renewal'
    state.data['retrieval_plan']['facets'] = ['warehouse lease', 'renewal']
    task['scope_confirmation'] = dict(scope_sha256=digest(task['research_scope']))
    scope.initialize(state)
    question = state.data['scope_contract']['requirements'][1]['question']
    save(tools, 'misc', 'Orion report', 'The warehouse reopened. Our cars are on lease.',
         'Orion announced a change to the passport renewal process.')
    assert not cached_candidates(state, dict(question=question))
    assert not any(c['slot'] == 'task_gap' for c in cached_candidates(state, {}))
    sid, _ = save(tools, 'updated', 'Orion report', 'The warehouse lease was extended in April.')
    assert [c['source_id'] for c in cached_candidates(state, dict(question=question))] == [sid]


def test_headers_help_only_their_own_table_and_do_not_change_coordinates(tmp_path):
    state, tools = setup(tmp_path)
    row = dict(text='| North | 83 |', table=1, cells=[dict(header=False)])
    sid, doc = save(tools, 'ledger', 'Orion register',
                    dict(text='| Region | Freight charges |', table=1, cells=[dict(header=True)]),
                    row, dict(row, table=2, text='| West | 98 |'))
    items = cached_candidates(state, dict(question='freight charges'))
    assert len(items) == 1 and items[0]['source_id'] == sid
    span, = items[0]['spans']
    assert (span['block'], span['start'], span['end']) == (1, 0, len(row['text']))
    assert span['text'] == doc['blocks'][1]['text']
    assert not state.data['read_sources']


def test_old_section_heading_cannot_supply_every_match(tmp_path):
    state, tools = setup(tmp_path)
    sid, _ = save(tools, 'book', 'Orion register',
                  dict(text='Staff departures', heading_level=2),
                  'Seven employees left in June.', 'The cafeteria is open all year.')
    rows = cached_candidates(state, dict(question='staff departures'))
    assert [(c['source_id'], c['spans'][-1]['block']) for c in rows] == [(sid, 1)]


def test_unknown_document_can_match_precise_reference_or_complete_phrase(tmp_path):
    state, tools = setup(tmp_path)
    first, _ = save(tools, 'one', 'Minutes', 'The local permit was extended for 7,321 units.')
    save(tools, 'two', 'Orion', 'The permit was issued for 8,321 units.')
    rows = cached_candidates(state, dict(question='permit 7321'))
    assert [c['source_id'] for c in rows] == [first]
    assert cached_candidates(state, dict(question='local permit extended'))[0]['source_id'] == first


def test_reporting_year_breaks_ties_without_filtering_undated_originals(tmp_path):
    state, tools = setup(tmp_path)
    old, _ = save(tools, 'older', 'Orion report', 'Warehouse leases expired in May.')
    new, _ = save(tools, 'newer', 'Orion 2021 report', 'Warehouse leases expired in June.')
    rows = cached_candidates(state, dict(question='warehouse leases 2021'))
    assert [c['source_id'] for c in rows] == [new, old]


def test_fiscal_period_prefers_matching_cover_with_topical_content(tmp_path):
    state, tools = setup(tmp_path)
    other, _ = save(tools, 'prior', 'Orion 2016 report', 'Warehouse leases and rental charges rose.')
    current, _ = save(tools, 'annual', 'Orion financial statements',
                      'Year ended 30 September 2017', 'Warehouse leases have expired in five regions.')
    save(tools, 'calendar', 'Orion 2017 events', 'The summer festival took place in 2017.')
    for period in ('2016–17', '2016/2017'):
        rows = cached_candidates(state, dict(question=f'{period} warehouse leases and rental charges'))
        assert [c['source_id'] for c in rows] == [current, other]


def test_amount_does_not_hide_a_matching_description_without_numbers(tmp_path):
    state, tools = setup(tmp_path)
    sid, _ = save(tools, 'summary', 'Orion accounts', 'A warehouse lease was signed in March.')
    rows = cached_candidates(state, dict(question='warehouse lease 12,345'))
    assert [c['source_id'] for c in rows] == [sid]


def test_mirror_cannot_hide_better_attribution(tmp_path):
    state, tools = setup(tmp_path)
    body = 'The application was withdrawn by the district.'
    save(tools, 'mirror', 'News', body)
    best, _ = save(tools, 'original', 'Orion council', body)
    rows = cached_candidates(state, dict(question='application withdrawn'))
    assert [c['source_id'] for c in rows] == [best]
