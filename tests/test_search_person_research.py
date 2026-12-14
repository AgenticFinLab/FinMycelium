"""Person-event questions and lexical cues on saved originals only."""
from copy import deepcopy

import pytest

from finmy.search.agent import context_for
from finmy.search.retrieval import cached_candidates
from finmy.search.scope import coverage
from finmy.search.sources import SourceStore
from finmy.search.state import SearchConfig, SearchState, digest


def make_state(root, *, kind='person_event', extra=()):
    scope = dict(period='2002', include='Capital allocation', exclude='Other funds')
    catalog = dict(kind=kind, event_name='Cedar fund')
    if kind == 'person_event':
        catalog['person_name'] = 'Ada Example'
    task = dict(target_type='event', target_name='Cedar fund', query_text='Research Cedar fund',
                key_words=['Cedar'], research_scope=scope, catalog=catalog,
                scope_confirmation={'scope_sha256': digest(scope)}, core_questions=list(extra))
    config = SearchConfig(allow_network=False, retrieval={'mode': 'bm25'})
    return SearchState(root, 'test', task=task, config=config)


def test_person_questions_guide_research_without_rewriting_frozen_requirements(tmp_path):
    target = dict(question='Who authorized deployment?',
                  target=dict(url='https://example.org/minutes', page=3))
    state = make_state(tmp_path, extra=[target])
    contract = deepcopy(state.data['scope_contract'])
    checks = deepcopy(state.data['fact_checks'])
    required = [r for r in contract['requirements'] if r['required']]
    assert [r['question'] for r in required] == [
        'What original evidence establishes the central event or decision in Cedar fund?',
        'What actions or statements by Ada Example are evidenced in Cedar fund?',
        target['question'],
    ]
    assert required[-1]['target'] == target['target']
    view = context_for(state)
    questions = view['person_research']['questions']
    assert 'Ada Example' in questions[0]
    assert 'known' in questions[1]
    assert 'hindsight' in questions[2]
    assert 'query_guidance' in view['person_research']
    assert 'keep the choice unresolved' in view['core_scope']['instruction']
    assert state.data['fact_checks'] == checks
    assert not coverage(state)['ready']
    state.save()
    resumed = SearchState(tmp_path, 'test')
    final = context_for(resumed, finalize=True)
    assert final['person_research'] == {'questions': questions}
    assert resumed.data['scope_contract'] == contract
    assert resumed.data['usage'] == {'model': 0, 'search': 0}


@pytest.mark.parametrize('question,text', [
    ('Which decision?', 'Ada chose a private placement.'),
    ('Who dissented?', 'Ada opposed the motion.'),
    ('What was the rationale?', 'Ada explained her reasoning.'),
    ('谁投票？', '委员会表决记录。'),
])
def test_person_cues_find_originals_without_asserting_support(tmp_path, question, text):
    state = make_state(tmp_path)
    store = SourceStore(state)
    sid = store.register('https://example.org/report')
    store.save_raw(sid, text.encode(), 'txt')
    matches = cached_candidates(state, {'question': question})
    assert matches[0]['query'] == question
    assert matches[0]['spans'][0]['text'] == text
    assert all(c['status'] == 'missing' for c in state.data['fact_checks'])
    assert not state.data.get('priority_passages')
    assert not state.data['read_sources']


def test_vote_rules_cannot_displace_a_direct_match(tmp_path):
    state = make_state(tmp_path)
    store = SourceStore(state)
    vote = store.register('https://example.org/minutes')
    rules = store.register('https://example.org/rules')
    store.save_raw(vote, b'Ada voted against the extension.', 'txt')
    store.save_raw(rules, b'Voting rules require a ballot for every vote.', 'txt')
    candidates = cached_candidates(state, {'question': 'Who voted on the extension?'})
    assert [c['source_id'] for c in candidates] == [vote]


def test_explicit_choice_requires_separate_support_from_a_later_report(tmp_path):
    from test_search_scope_contract import handoff, original, scoped, support

    choice = 'Who chose the deployment pace in 2002?'
    event = dict(person_name='Ada Example', event_name='Cedar fund', event_id='test',
                 person_id='person', storyline_id='story', storyline_name='Investing',
                 scope=dict(period='2002', include='Deployment and later reporting', exclude=''))
    state, tools = scoped(tmp_path, event, core_questions=[choice])
    central, personal, _ = [r['question'] for r in state.data['scope_contract']['requirements']
                            if r['required']]
    report, recap = original(tools, 'https://example.org/letter',
                            'In 2006 Ada reported that Cedar had bought bonds in 2002.')
    support(state, central, recap)
    support(state, personal, recap)
    _, selection = handoff(state, [report])
    assert selection['reason'] == 'insufficient'
    assert not selection['scope_coverage']['ready']

    minutes, decision = original(tools, 'https://example.org/minutes',
                                 'In 2002 Ada and Bo jointly chose to accelerate purchases.')
    support(state, choice, decision)
    _, selection = handoff(state, [report, minutes])
    assert selection['scope_coverage']['ready']


def test_no_person_cues_for_other_catalogs(tmp_path):
    state = make_state(tmp_path, kind='event')
    store = SourceStore(state)
    sid = store.register('https://example.org/report')
    store.save_raw(sid, b'Ada chose a private placement.', 'txt')
    assert 'person_research' not in context_for(state)
    assert not cached_candidates(state, {'question': 'Which decision?'})
