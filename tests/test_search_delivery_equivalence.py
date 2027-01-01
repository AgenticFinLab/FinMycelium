"""Deterministic public API contracts for the bd57503 evidence and delivery path."""

import json
from copy import deepcopy

from test_search_candidate_review import offline as offline, saved, setup
from test_search_evidence_routing import check
from test_search_integrated_review import mark

from finmy.search import handoff, raw_log, review, sources
from finmy.search.state import digest


def test_rejected_check_keeps_its_mark_and_replay_preserves_the_rename(tmp_path):
    state, tools = setup(tmp_path)
    text = 'Ada Vale authorized the Orion plan.\n\nThe notice did not record the payment date.'
    sid, doc = saved(tools, 'notice', text, read=True)
    state.data['priority_passages'] = []
    old = check('Who might approve Orion?', status='planned')
    state._trace_decision = 1
    review.record_checks(state, [old])
    raw_log.commit(state)
    first = deepcopy(raw_log.projection(state.data))

    state._trace_decision = 2
    authorization, payment = text.split('\n\n')
    updated = dict(check('Who authorized Orion?', sid, mark(sid, 0, authorization)), replaces=[old['question']])
    rejected = check('When was payment made?', sid, mark(sid, 1, payment), status='unknown')
    review.record_checks(state, [updated, rejected], mark_support=True)
    raw_log.commit(state)

    assert state.data['evidence_feedback']['fact_checks']['accepted'] == 1
    assert state.data['evidence_feedback']['fact_checks']['rejected'][0]['index'] == 1
    assert [ref['block'] for ref in state.data['priority_passages']] == [0, 1]
    (fact,) = state.data['fact_checks']
    assert fact['replaces'] == [old['question']]
    assert fact['evidence'][0]['version'] == doc['version']
    assert raw_log.replay(state.run_dir, 1, verify_blobs=True) == first
    assert raw_log.replay(state.run_dir, 2, verify_blobs=True) == raw_log.projection(state.data)


def test_manifest_is_frozen_before_builder_budget_and_selection_review(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, 'now', lambda: '2020-01-01T00:00:00+00:00')
    state, tools = setup(tmp_path)
    text = 'Ada Vale authorized the Orion education plan.'
    sid, _ = saved(tools, 'original', text, read=True)
    duplicate, _ = saved(tools, 'mirror', text, read=True)
    question = 'Who authorized Orion?'
    review.record_checks(state, [check(question, sid, mark(sid, 0, text))], mark_support=True)
    state.data['person_evidence'] = dict(status='supported', questions=[question])
    state.trace(dict(action='provider_started', query='Ada Vale authorization'))
    package, manifest = handoff.prepare_complete_sources(state, [sid, duplicate, sid], reason='supported')
    frozen = json.dumps(manifest, ensure_ascii=False)
    assert manifest['duplicates'][0]['duplicate_of'] == sid
    assert manifest['retrieval_queries'][-1] == 'Ada Vale authorization'
    assert handoff.materialize_complete(state, manifest) == package
    original, delivered = handoff.derive_input(state, manifest)
    limited, omitted = handoff.derive_input(state, manifest, max_chars=8)
    assert delivered['fact_checks'][0]['citation_status'] == 'delivered'
    assert omitted['fact_checks'][0]['citation_status'] == 'not_delivered'
    assert omitted['person_evidence']['status'] == 'limited'
    assert limited['samples'] == []
    assert json.dumps(manifest, ensure_ascii=False) == frozen

    # Compare exact serialized Builder input, including source ordering and whitespace.
    assert digest(json.dumps(original, ensure_ascii=False, indent=2).encode()) == (
        '30099fce6d01ca24e5bbfbf2524bc74705c951032422a47107d5b33db024ca56'
    )
    assert manifest['complete_id'] == '7d8e7b82c084f1936615eae332af3bd99cc2e01addd3e68bb5fbf89780d0e422'
