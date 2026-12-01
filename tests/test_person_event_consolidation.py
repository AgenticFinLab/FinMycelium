"""Consolidation protocol compatibility and provenance-based pending cleanup."""
from copy import deepcopy
import json
import socket

import pytest

from test_person_event_contract import graph, payload, facts_from_graph
from finmy.person_epg.event.build import Construction, run_event
from finmy.person_epg.event.feedback import clear_resolved_pending
from finmy.person_epg.event.proposals import Receiver, reference, replace_references
from finmy.person_epg.event.records import IdMap, fingerprint
from finmy.person_epg.event.runtime import EventBuildConfig, Execution


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(socket.socket, 'connect', lambda *a, **k: pytest.fail('Network prohibited'))


def duplicate(graph, payload):
    facts = facts_from_graph(graph, payload)
    first = facts['actions'][0]
    other = deepcopy(first)
    other['action_id'] = 'ACT-second-account'
    other['support'].append(dict(target='/description', mode='A', evidence_ids=[facts['evidence'][0]['evidence_id']]))
    facts['actions'].append(other)
    refs = [reference('actions', a['action_id']) for a in (first, other)]
    merged = deepcopy(first)
    merged['support'] += [s for s in other['support'] if s not in merged['support']]
    decision = dict(operation='merge', input_refs=refs,
        outputs=[dict(collection='actions', record=merged)],
        reason='The two records describe the same supported action.', evidence_ids=[])
    return facts, decision


def test_corrected_merge_clears_only_the_resolved_pending_after_id_remap(tmp_path, graph, payload):
    facts, decision = duplicate(graph, payload)
    original = deepcopy(decision)
    calls = []
    def model(system, user, name):
        calls.append(name)
        d = deepcopy(decision)
        if len(calls) == 1:
            d['outputs'][0]['record']['support'] = deepcopy(facts['actions'][0]['support'])
        else:
            assert json.loads(user)['required_field_support'] == [dict(collection='actions',
                object_id='ACT-second-account', required_support=facts['actions'][-1]['support'][-1])]
            d['decision_id'] = 'decision:0'
        return dict(decisions=[d], evidence=[], pending=[])
    construction = Construction(Execution(tmp_path, payload, EventBuildConfig(), model))
    construction.facts = facts
    assigned = {('actions', r['object_id']) for r in decision['input_refs']}
    result, report = construction.receive('consolidate.0', 'consolidation', facts,
        construction.request('consolidation', facts, assigned=decision['input_refs']), assigned=assigned)
    assert len(calls) == 2
    assert not report['rejected'] and not report['pending'] and not result['pending']
    assert len(result['actions']) == len(facts['actions']) - 1
    assert decision == original
    assert construction.reports[0]['report']['rejected'][0]['refs'] == original['input_refs']
    assert construction.reports[0]['resolutions']
    assert result['lineage'][-1]['input_refs'] == original['input_refs']


def test_exhausted_merge_group_continues_to_phase_review_and_replays(tmp_path, payload, monkeypatch):
    from finmy.person_epg.event import build
    from test_person_event_pipeline import SyntheticEventModel

    monkeypatch.setattr(build, 'ambiguity_groups', lambda facts: [
        [('actions', row['action_id']) for row in facts['actions'][:2]]])
    fixture = SyntheticEventModel()
    requests = []
    def model(system, user, name):
        if name == 'consolidate.0':
            requests.append(json.loads(user))
            return '{"decisions":[]],"evidence":[],"pending":[]}'
        return fixture(system, user, name)

    state = run_event(payload, tmp_path, {'max_json_attempts': 2}, model=model)
    assert state['execution_status'] == 'finished' and state['result_status'] == 'partial'
    assert len(requests) == 2 and 'Previous JSON near the error' in requests[1]['validation_error']
    assert '"decisions":[]]' in requests[1]['validation_error']
    refs = requests[0]['task']['assigned']
    facts = json.loads((tmp_path / state['facts']).read_text())
    assert {r['object_id'] for r in refs} <= {a['action_id'] for a in facts['actions']}
    assert [p['refs'] for p in facts['pending']] == [refs]
    checks = json.loads((tmp_path / state['checks']).read_text())
    group = next(r for r in checks['unresolved_tasks'] if r['task_id'] == 'consolidate.0')
    assert group['report']['rejected'][0]['item'] == 'consolidation_protocol'
    assert group['protocol_call_ids'] == [c['call_id'] for c in state['calls'] if c['task_id'] == 'consolidate.0']
    assert any(c['task_id'].startswith('relate.') for c in state['calls'])
    resumed = run_event(payload, tmp_path, model=lambda *args: pytest.fail('Unexpected new call'), resume=True)
    assert resumed['facts_sha256'] == state['facts_sha256']
    assert resumed['graph_sha256'] == state['graph_sha256'] and resumed['calls'] == state['calls']


@pytest.mark.parametrize('extra', [dict(decision_id=''), dict(decision_id=1), dict(decision_id={'override': True}),
                                  dict(decision_id='label', overwrite_all=True)])
def test_metadata_does_not_relax_contract_or_break_independent_neighbors(graph, payload, extra):
    facts, decision = duplicate(graph, payload)
    decision.update(extra)
    neighbor = reference('actions', facts['actions'][1]['action_id'])
    keep = dict(operation='keep', input_refs=[neighbor], outputs=[], reason='Independent supported act.', evidence_ids=[])
    assigned = {('actions', r['object_id']) for r in [*decision['input_refs'], neighbor]}
    result, report = Receiver(facts, payload, IdMap(), 'contract').consolidate(
        dict(decisions=[decision, keep], evidence=[], pending=[]), assigned)
    assert report['rejected']
    assert any(i['refs'] == [neighbor] for i in report['accepted_items'])
    assert result['actions'] == facts['actions']


def test_label_does_not_bypass_support_or_scope(graph, payload):
    facts, decision = duplicate(graph, payload)
    decision['decision_id'] = 'decision:0'
    decision['outputs'][0]['record']['support'] = deepcopy(facts['actions'][0]['support'])
    assigned = {('actions', r['object_id']) for r in decision['input_refs']}
    _, report = Receiver(facts, payload, IdMap(), 'support').consolidate(
        dict(decisions=[decision], evidence=[], pending=[]), assigned)
    assert any('preserve prior support' in i['reason'] for i in report['rejected'])
    _, report = Receiver(facts, payload, IdMap(), 'scope').consolidate(
        dict(decisions=[decision], evidence=[], pending=[]), set())
    assert any('unassigned' in i['reason'] for i in report['rejected'])


@pytest.mark.parametrize('owner', ['none', 'model', 'unresolved'])
def test_pending_cleanup_follows_merge_chains_and_preserves_live_owners(owner):
    refs = [reference('actions', x) for x in ('A', 'B')]
    pending = dict(refs=refs, reason='Rejected operation', evidence_ids=[])
    issue = dict(item='decision:0', **pending)
    record = dict(task_id='consolidate.0', report=dict(rejected=[issue], pending=[deepcopy(pending)], reported_pending=[]),
                  resolutions=[dict(issue_fingerprint=fingerprint(issue), resolved_by='consolidate.0.correct.1')])
    records = [record]
    lineage = [dict(operation='merge', input_refs=[reference('actions', x) for x in inputs],
                    output_refs=[reference('actions', target)]) for inputs, target in [(('A', 'B'), 'A'), (('A', 'C'), 'C')]]
    mapped = replace_references(pending, {'actions': {'A': 'C', 'B': 'C'}})
    unrelated = dict(refs=[reference('actions', 'D')], reason='Rejected operation', evidence_ids=[])
    if owner != 'none':
        report = dict(pending=[deepcopy(mapped)], rejected=[], reported_pending=[])
        if owner == 'model': report['reported_pending'] = [deepcopy(mapped)]
        else: report['rejected'] = [dict(item='other', **mapped)]
        records.append(dict(task_id='another', report=report))
    original = deepcopy(records)
    package = dict(lineage=lineage, pending=[deepcopy(mapped), unrelated])
    removed = clear_resolved_pending(package, records, Construction.outstanding)
    assert records == original
    assert (removed == [mapped]) == (owner == 'none')
    assert package['pending'] == ([unrelated] if owner == 'none' else [mapped, unrelated])
    assert clear_resolved_pending(package, records, Construction.outstanding) == []


def test_scalar_conflict_pointer_is_normalized_with_provenance(graph, payload):
    facts, decision = duplicate(graph, payload)
    original = deepcopy(decision)
    eid = facts['evidence'][0]['evidence_id']
    conflict = dict(target='/description', reason='The source accounts disagree on the participants.', alternatives=[
        dict(value=text, support=[dict(target='/description', mode='A', evidence_ids=[eid])])
        for text in ('Account one.', 'Account two.')])
    decision['outputs'][0]['record']['conflicts'] = [conflict]
    response = dict(decisions=[decision], evidence=[], pending=[])
    before = deepcopy(response)
    assigned = {('actions', r['object_id']) for r in decision['input_refs']}
    result, report = Receiver(facts, payload, IdMap(), 'conflict').consolidate(response, assigned)
    assert not report['rejected'] and response == before
    retained = next(a for a in result['actions'] if a['action_id'] == original['outputs'][0]['record']['action_id'])
    alternatives = retained['conflicts'][0]['alternatives']
    assert [a['value'] for a in alternatives] == ['Account one.', 'Account two.']
    assert all(a['support'] == [dict(target='/value', mode='A', evidence_ids=[eid])] for a in alternatives)
    assert len(report['normalizations'][0]['changes']) == 2
    assert retained['conflicts'][0]['target'] == '/description'


@pytest.mark.parametrize('target,value,evidence', [('/unrelated', 'Claim', None),
    ('/description', {'nested': 'Claim'}, None), ('/description', 'Claim', 'MISSING')])
def test_normalization_does_not_guess_other_targets_or_accept_missing_evidence(graph, payload, target, value, evidence):
    facts, decision = duplicate(graph, payload)
    decision['outputs'][0]['record']['conflicts'] = [dict(target='/description', reason='Disagreement.', alternatives=[
        dict(value=value, support=[dict(target=target, mode='A', evidence_ids=[evidence or facts['evidence'][0]['evidence_id']])])])]
    assigned = {('actions', r['object_id']) for r in decision['input_refs']}
    _, report = Receiver(facts, payload, IdMap(), 'invalid-conflict').consolidate(
        dict(decisions=[decision], evidence=[], pending=[]), assigned)
    assert report['rejected'] and not report.get('normalizations')


def test_compact_merge_inherits_the_unchanged_claim_and_keeps_its_provenance(graph, payload):
    facts, decision = duplicate(graph, payload)
    expected = decision['outputs'][0]['record']
    key = expected['action_id']
    decision.update(inherit_unchanged=True, outputs=[dict(collection='actions', record={'action_id':key})])
    assigned = {('actions', r['object_id']) for r in decision['input_refs']}
    response = dict(decisions=[decision], evidence=[], pending=[])
    before = deepcopy(response)
    result, report = Receiver(facts, payload, IdMap(), 'compact').consolidate(response, assigned)
    assert not report['rejected'] and response == before
    assert next(a for a in result['actions'] if a['action_id'] == key) == expected
    assert report['retained_bindings'][0]['records'][0] == {'unchanged_survivor':key}
    # A changed assertion needs an explicit binding even when both accounts cite the same passage.
    facts['actions'][-1]['description'] = 'An institution expected to carry out the proposal.'
    _, report = Receiver(facts, payload, IdMap(), 'changed').consolidate(response, assigned)
    assert report['rejected']
    decision['outputs'][0]['record']['description'] = 'A new unsupported claim.'
    _, report = Receiver(facts, payload, IdMap(), 'edit').consolidate(response, assigned)
    assert any('original surviving assertion' in r['reason'] for r in report['rejected'])


def test_rebound_description_only_inherits_identical_fields_in_the_same_frame(graph, payload):
    facts, decision = duplicate(graph, payload)
    other = facts['actions'][-1]
    other['description'] = 'Another account of the same action.'
    actor_support = dict(target='/actor', mode='A', evidence_ids=['EV-1'], reason='Independent identification.')
    other['support'].append(actor_support)
    gap = dict(target='/time', reason='The other account leaves the exact hour open.')
    other['gaps'] = [gap]
    key = facts['actions'][0]['action_id']
    decision.update(inherit_unchanged=True, evidence_ids=['EV-1'], outputs=[dict(collection='actions',
        record=dict(action_id=key, support=[s for s in other['support'] if s['target']=='/description']))])
    assigned = {('actions', r['object_id']) for r in decision['input_refs']}
    response = dict(decisions=[decision], evidence=[], pending=[])
    result, report = Receiver(facts, payload, IdMap(), 'fields').consolidate(response, assigned)
    assert not report['rejected']
    saved = next(a for a in result['actions'] if a['action_id'] == key)
    assert actor_support in saved['support'] and gap in saved['gaps']
    other['actor'] = dict(other['actor'], capacity='delegated')
    _, report = Receiver(facts, payload, IdMap(), 'other-actor').consolidate(response, assigned)
    assert report['rejected']


def test_grouped_direct_citations_keep_field_mode_and_original_reason(graph, payload):
    facts, decision = duplicate(graph, payload)
    extra = facts['actions'][-1]['support'][-1]
    extra['reason'] = 'This speaker independently described the same action.'
    original = deepcopy(extra)
    target = decision['outputs'][0]['record']
    prior = next(s for s in target['support'] if s['target']=='/description' and s['evidence_ids']!=extra['evidence_ids'])
    target['support'] = [s for s in target['support'] if s['target']!='/description']
    combined = dict(target='/description', mode='A', evidence_ids=prior['evidence_ids']+extra['evidence_ids'])
    target['support'].append(combined)
    assigned = {('actions', r['object_id']) for r in decision['input_refs']}
    response = dict(decisions=[decision], evidence=[], pending=[])
    result, report = Receiver(facts, payload, IdMap(), 'grouped').consolidate(response, assigned)
    assert not report['rejected'] and report['retained_bindings']
    result_action = next(a for a in result['actions'] if a['action_id']==target['action_id'])
    assert original in result_action['support'] and prior in result_action['support']
    old_description = target['description']
    target['description'] = 'The speaker actually completed the transaction.'
    _, report = Receiver(facts, payload, IdMap(), 'reworded').consolidate(response, assigned)
    assert any('explicit decision citation' in r['reason'] for r in report['rejected'])
    target['description'] = old_description
    combined['mode'] = 'I'
    combined['reason'] = 'A materially different inference.'
    _, report = Receiver(facts, payload, IdMap(), 'mode').consolidate(response, assigned)
    assert report['rejected']


def test_local_merge_correction_keeps_only_open_group_and_its_source_material(tmp_path, graph, payload):
    facts, decision = duplicate(graph, payload)
    first = facts['actions'][0]
    neighbor = reference('actions', facts['actions'][1]['action_id'])
    refs = decision['input_refs']
    requests = []
    def model(system, user, name):
        import json
        requests.append(json.loads(user)['task'])
        current = deepcopy(decision)
        if len(requests) == 1:
            current['outputs'][0]['record']['support'] = deepcopy(first['support'])
            return dict(decisions=[current, dict(operation='keep', input_refs=[neighbor], outputs=[],
                        reason='Separate action.', evidence_ids=[])], evidence=[], pending=[])
        return dict(decisions=[current], evidence=[], pending=[])
    construction = Construction(Execution(tmp_path, payload, EventBuildConfig(), model))
    construction.facts = facts
    assigned = {('actions', r['object_id']) for r in [*refs, neighbor]}
    _, report = construction.receive('consolidate.0', 'consolidation', facts,
        construction.request('consolidation', facts, assigned=[*refs, neighbor]), assigned=assigned)
    assert len(requests)==2 and not report['pending']
    retry = requests[-1]
    assert retry['assigned'] == sorted(refs, key=lambda r:r['object_id'])
    assert neighbor['object_id'] not in {r['action_id'] for r in retry['facts_index']['actions']}
    [issue] = retry['correction']['issues']
    assert issue['previous_decision']['operation']=='merge' and 'EV-1' in issue['reason']
    assert {'EV-1', 'EV-3'} <= {r['record']['evidence_id'] for r in retry['related_records'] if r['collection']=='evidence'}
    assert construction.reports[0]['report']['rejected'][0]['proposal']['outputs']
