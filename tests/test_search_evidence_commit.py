"""Selected originals must not disappear when a fact update is malformed."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from finmy.search.agent import execute_action
from finmy.search.handoff import prepare_complete_sources, derive_input
from finmy.search.inspection import accept_presentation, commit_evidence, pending_passages
from finmy.search.state import SearchState
from finmy.search.tools import SearchTools
from test_search_candidate_review import setup, saved, finish, offline


def shown(tools, text, name='original'):
    sid, doc = saved(tools, name, text, read=True)
    state = tools.state
    state.data['priority_passages'] = [m for m in state.data['priority_passages'] if m['source_id'] != sid]
    accept_presentation(state, dict(sources=[dict(source_id=sid, version=doc['version'],
        read_evidence=[dict(block=0, start=0, end=len(text), text=text)])]))
    key = next(k for k, r in state.data['passage_reviews'].items() if r['source_id'] == sid)
    ref = dict(source_id=sid, block=0, start=0, end=len(text))
    return sid, doc, key, ref


def check(sid, ref, **extra):
    return dict(question='What did Ada require for Orion?', status='supported',
                source_ids=[sid], detail='Ada required local consent.', evidence=[ref], **extra)


@pytest.mark.parametrize('located', [True, False])
def test_fact_check_can_keep_a_subquote_by_its_shown_passage_id(tmp_path, located):
    from finmy.search.evidence import validate_passage
    from finmy.search.inspection import passage_id
    state, tools = setup(tmp_path)
    if not located:
        state.data.pop('retrieval_plan', None)
    text = 'Ada required local consent. Funding followed.'
    sid, doc = saved(tools, 'notice', text)
    split = text.index('Funding')
    spans = [dict(block=0, start=a, end=b, text=text[a:b]) for a, b in ((0, split), (split, len(text)))]
    version = doc['version']
    for i, span in enumerate(spans):
        accept_presentation(state, dict(cached_evidence=[dict(source_id=sid, version=version, spans=[span])]))
        if i == 0 and not located:
            state.data['sources'][sid].pop('shown_passages')  # A pre-ID checkpoint before the second read.
    assert len(state.data['sources'][sid]['presented_ranges']) == 1
    state.save()
    state = SearchState(tmp_path, 'case')
    ref = dict(source_id=sid, version=version, block=0, start=4, end=split-2,
               fact_id='consent', passage_id=passage_id(sid, version, spans[0]))
    with pytest.raises(ValueError, match='passage_id'):
        validate_passage(state, dict(ref, passage_id=passage_id(sid, version, spans[1])))
    combined_id = passage_id(sid, version, dict(block=0, start=0, end=len(text)))
    with pytest.raises(ValueError, match='passage_id'):
        validate_passage(state, dict(ref, passage_id=combined_id))
    commit_evidence(state, dict(fact_checks=[check(sid, ref)]))
    assert state.data['evidence_feedback']['support_passages'] == {'accepted': 1, 'rejected': []}
    assert state.data['priority_passages'][0]['fact_ids'] == ['consent']
    if not located:
        assert not pending_passages(state)
    _, complete = prepare_complete_sources(state, [sid])
    payload, selection = derive_input(state, complete)
    assert text[ref['start']:ref['end']] in payload['samples'][0]['content']
    assert selection['fact_checks'][0]['citation_status'] == 'delivered'


def test_wrong_passage_id_cannot_confirm_even_a_delivered_interval(tmp_path):
    from finmy.search.evidence import validate_passage
    from finmy.search.review import delivered_checks
    state, tools = setup(tmp_path)
    sid, doc, key, ref = shown(tools, 'Ada required local consent before funding Orion.')
    _, _, foreign, _ = shown(tools, 'Other interview with a similar fact.', 'other')
    ref.update(passage_id=foreign)
    with pytest.raises(ValueError, match='passage_id'):
        validate_passage(state, ref)
    entry = dict(source_id=sid, version=doc['version'], ranges=[ref])
    checks, issues = delivered_checks([check(sid, ref)], [entry], state=state)
    assert checks[0]['citation_status'] == 'not_delivered' and len(issues) == 1
    ref.update(passage_id=key, version='stale')
    with pytest.raises(ValueError, match='version'):
        validate_passage(state, ref)


@pytest.mark.parametrize('annotations', [
    dict(claim_id='orion-consent', evidence_role='personal'),
    dict(fact_ids=['consent']),
    dict(fact_ids=['consent'], claim_id='orion-consent', evidence_role='context'),
])
def test_misplaced_annotations_survive_selection_exclusion_and_resume(tmp_path, annotations):
    state, tools = setup(tmp_path)
    text = 'Ada required local consent before funding Orion.'
    sid, doc, key, ref = shown(tools, text)
    action = dict(fact_checks=[check(sid, ref, **annotations)],
                  passage_exclusions={key: 'Fully kept as evidence.'})
    original = deepcopy(action)
    commit_evidence(state, action)
    assert action == original  # Normalization must not mutate response history.
    assert not state.data['evidence_feedback']['fact_checks']['rejected']
    assert len(state.data['priority_passages']) == 1
    for k, v in annotations.items():
        assert state.data['priority_passages'][0][k] == v
        assert k not in state.data['fact_checks'][0]
    restored = SearchState(tmp_path, 'case')
    assert not pending_passages(restored)
    execute_action(restored, SearchTools(restored), finish([sid]))
    payload = json.loads((restored.run_dir/'builder_input.json').read_text())
    assert text in payload['samples'][0]['content']
    assert restored.data['fact_checks'][0]['citation_status'] == 'delivered'
    assert restored.data['usage'] == {'model': 0, 'search': 0}


@pytest.mark.parametrize('bad', [dict(replaces=['What did Ada require for Orion?']),
                                  dict(status='invented'), dict(unexpected=True)])
def test_valid_original_survives_its_own_rejected_fact_update(tmp_path, bad):
    state, tools = setup(tmp_path)
    text = 'Ada required local consent before funding Orion.'
    sid, doc, key, ref = shown(tools, text)
    item = check(sid, ref)
    item.update(bad)
    commit_evidence(state, dict(fact_checks=[item], passage_exclusions={key: 'Kept above.'}))
    assert not state.data['fact_checks']
    assert state.data['evidence_feedback']['fact_checks']['rejected']
    if 'unexpected' in bad:
        assert 'unexpected' in state.data['evidence_feedback']['fact_checks']['rejected'][0]['reason']
    assert len(state.data['priority_passages']) == 1
    assert not pending_passages(state)
    _, complete = prepare_complete_sources(state, [sid])
    payload, selection = derive_input(state, complete)
    assert text in payload['samples'][0]['content']
    assert not state.data['fact_checks']


@pytest.mark.parametrize('route', ['fact_checks', 'priority_passages'])
@pytest.mark.parametrize('bad', [dict(version='obsolete'), dict(end=100000),
                                  dict(evidence_role='invented'), dict(end='50')])
def test_failed_selection_stays_pending_but_unrelated_exclusion_commits(tmp_path, route, bad):
    state, tools = setup(tmp_path)
    text = 'Ada required local consent before funding Orion.'
    sid, doc, key, ref = shown(tools, text)
    _, _, other_key, _ = shown(tools, 'Newsletter subscription instructions.', 'boilerplate')
    broken = dict(ref, **bad)
    action = dict(passage_exclusions={key: 'Selected above.', other_key: 'Unrelated newsletter.'})
    action[route] = [check(sid, broken)] if route == 'fact_checks' else [broken]
    commit_evidence(state, action)
    assert not state.data['priority_passages']
    assert 'excluded_reason' not in state.data['passage_reviews'][key]
    assert state.data['passage_reviews'][other_key]['excluded_reason'] == 'Unrelated newsletter.'
    assert [p['source_id'] for p in pending_passages(state)] == [sid]
    assert state.data['evidence_feedback']['passage_exclusions']['rejected'][0]['passage_id'] == key
    restored = SearchState(tmp_path, 'case')
    assert pending_passages(restored)
    commit_evidence(restored, dict(priority_passages=[ref], passage_exclusions={}))
    assert not pending_passages(restored)
    assert restored.data['usage'] == {'model': 0, 'search': 0}


def test_partially_saved_selection_does_not_hide_its_failed_tail(tmp_path):
    state, tools = setup(tmp_path)
    first = 'Ada accepted Orion.'
    tail = ' Local consent was required.'
    sid, doc, key, ref = shown(tools, first+tail)
    commit_evidence(state, dict(priority_passages=[dict(ref, end=len(first)),
        dict(ref, start=len(first), evidence_role='invented')],
        passage_exclusions={key: 'Both parts kept.'}))
    pending = pending_passages(state)
    assert len(pending) == 1 and pending[0]['start'] == len(first)
    assert state.data['priority_passages'][0]['end'] == len(first)
    assert 'excluded_reason' not in state.data['passage_reviews'][key]
    # A later explicit decision can exclude the tail, without retrying a failed mark.
    commit_evidence(state, dict(passage_exclusions={key: 'Tail is outside this task.'}))
    assert not pending_passages(state)


def test_unread_tail_is_not_saved_by_annotation_normalization(tmp_path):
    state, tools = setup(tmp_path)
    first = 'Ada accepted Orion.'
    text = first+' Work required local consent.'
    sid, doc, key, ref = shown(tools, text)
    state.data['sources'][sid]['read_ranges'] = [
        dict(version=doc['version'], block=0, start=0, end=len(first))]
    state.data['passage_reviews'][key]['end'] = len(first)
    commit_evidence(state, dict(fact_checks=[check(sid, ref, evidence_role='personal')],
                               passage_exclusions={key: 'Kept above.'}))
    assert not state.data['priority_passages']
    assert pending_passages(state)
    assert 'not inspected' in state.data['evidence_feedback']['support_passages']['rejected'][0]['reason']


def test_specific_annotation_wins_over_check_default(tmp_path):
    state, tools = setup(tmp_path)
    sid, doc, key, ref = shown(tools, 'Ada required consent before funding Orion.')
    ref.update(evidence_role='condition', fact_ids=['consent'])
    commit_evidence(state, dict(fact_checks=[check(sid, ref, evidence_role='context', fact_ids=['general'])]))
    mark, = state.data['priority_passages']
    assert mark['evidence_role'] == 'condition' and mark['fact_ids'] == ['consent']


@pytest.mark.parametrize('case', json.loads(
    (Path(__file__).parent/'fixtures/search-evidence-commit.json').read_text())['cases'],
    ids=lambda case: 'actual-response-'+str(case['model_call']))
def test_actual_rejected_selections_reach_delivery(tmp_path, case):
    state, tools = setup(tmp_path)
    sid, doc, key, ref = shown(tools, case['text'])
    original = case['check']
    item = deepcopy(original)
    item['source_ids'] = [sid]
    # Only remap source/block identities into an isolated offline store. Keep
    # the original response's offsets, annotations, question and status intact.
    for evidence in item['evidence']:
        evidence.update(source_id=sid, block=0)
    action = dict(fact_checks=[item], passage_exclusions={key:case['exclusion']} if case['exclusion'] else {})
    commit_evidence(state, action)
    assert not state.data['evidence_feedback']['fact_checks']['rejected']
    assert not state.data['evidence_feedback']['support_passages']['rejected']
    wanted = case['text'][original['evidence'][0]['start']:original['evidence'][0]['end']]
    _, complete = prepare_complete_sources(state, [sid])
    payload, selection = derive_input(state, complete)
    assert wanted in payload['samples'][0]['content']
    assert selection['fact_checks'][0]['citation_status'] == 'delivered'
    assert state.data['usage'] == {'model':0, 'search':0}
