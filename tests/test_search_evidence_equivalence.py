"""Selection, fact merging and delivery contracts from f494503."""

from copy import deepcopy

from test_search_candidate_review import offline as offline, setup
from test_search_evidence_commit import check, shown

from finmy.search import inspection, review


def test_rename_retains_rejected_support_and_blocks_an_unsafe_exclusion(tmp_path):
    state, tools = setup(tmp_path)
    text = 'Ada required local consent. The board agreed.'
    sid, doc, key, ref = shown(tools, text)
    original = check(sid, dict(ref, start=4, end=12))
    inspection.commit_evidence(state, dict(fact_checks=[original]))
    renamed = dict(original, question='New question', replaces=[original['question']])
    renamed.pop('evidence')
    # An explicit invalid version cannot authorize excluding the unsaved sentence.
    bad = dict(ref, start=text.index('The board'), version='old')
    action = dict(fact_checks=[renamed, dict(check(sid, bad), question='Other', status='invalid')],
                  passage_exclusions={key: 'Other text'})
    inspection.commit_evidence(state, action)
    feedback = state.data['evidence_feedback']
    assert feedback['fact_checks']['accepted'] == 1
    assert feedback['fact_checks']['rejected'][0]['index'] == 1
    assert feedback['support_passages']['rejected'][0]['reason'] == 'Passage source version differs'
    assert feedback['passage_exclusions']['rejected'][0]['passage_id'] == key
    assert state.data['fact_checks'][0]['replaces'] == [original['question']]
    assert state.data['fact_checks'][0]['evidence'] == []
    kept, = state.data['priority_passages']
    assert (kept['start'], kept['end'], kept['version']) == (0, text.index('.') + 1, doc['version'])
    pending, = inspection.pending_passages(state)
    assert text[pending['start']:pending['end']].strip() == 'The board agreed.'


def test_delivery_requires_full_union_and_keeps_legacy_source_only_checks(tmp_path):
    state, tools = setup(tmp_path)
    sid, doc, key, ref = shown(tools, 'Ada required local consent.')
    linked = dict(ref, passage_id=key, version=doc['version'])
    stale = dict(linked, version='old')
    legacy = check(sid, ref)
    legacy.pop('evidence')
    checks = [legacy, check(sid, linked), check(sid, stale), dict(check(sid, ref), evidence=[])]
    spans = [dict(block=0, start=10, end=ref['end']), dict(block=0, start=0, end=10)]
    selected = [dict(source_id=sid, version=doc['version'], ranges=spans)]
    before = deepcopy(checks)
    result, issues = review.delivered_checks(checks, selected, state=state)
    assert [c['citation_status'] for c in result] == [
        'source_only', 'delivered', 'not_delivered', 'not_delivered'
    ]
    assert [i['evidence'] for i in issues] == [[stale], []]
    spans[1]['end'] -= 1
    _, issues = review.delivered_checks(checks, selected, state=state)
    assert [i['evidence'] for i in issues] == [[linked], [stale], []]
    assert checks == before
