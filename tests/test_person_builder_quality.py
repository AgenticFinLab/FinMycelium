"""Offline regression cases for scoped consolidation and read recovery."""
from copy import deepcopy

import pytest

from test_person_event_contract import graph, payload
from test_person_event_consolidation import duplicate
from test_person_event_runtime import Model, valid
from finmy.person_epg.building.completion_errors import IncompleteCompletionError
from finmy.person_epg.event.build import Construction
from finmy.person_epg.event.consolidation_review import grouped_receipts, review_before_organization
from finmy.person_epg.event.feedback import extraction_guidance
from finmy.person_epg.event.proposals import Receiver, reference
from finmy.person_epg.event.records import IdMap, json_bytes, seed_facts
from finmy.person_epg.event.runtime import Corpus, EventBuildConfig, Execution, LimitReached
from finmy.workbench.task_cost import build_cost


def receive(facts, payload, decision):
    assigned = {(r['collection'], r['object_id']) for r in decision['input_refs']}
    return Receiver(facts, payload, IdMap(), 'check').consolidate(
        dict(decisions=[decision], evidence=[], pending=[]), assigned)


@pytest.mark.parametrize('combine', [False, True])
@pytest.mark.parametrize('cited', [False, True])
def test_changed_description_requires_decision_evidence(graph, payload, combine, cited):
    facts, decision = duplicate(graph, payload)
    target = decision['outputs'][0]['record']
    if combine:
        target['support'] = [s for s in target['support'] if s['target'] != '/description']
        target['support'].append(dict(target='/description', mode='A', evidence_ids=['EV-3','EV-1']))
    target['description'] = 'A different assertion.'
    if cited:
        decision['evidence_ids'] = ['EV-3']
    after, report = receive(facts, payload, decision)
    assert bool(report['accepted']) == cited
    if not cited:
        assert after['actions'] == facts['actions']
        assert 'explicit decision citation' in report['rejected'][0]['reason']


def test_compact_field_selection_preserves_support_reason_and_attribution(graph, payload):
    facts, decision = duplicate(graph, payload)
    other = facts['actions'][-1]
    other['description'] = 'Another account of the restriction.'
    inferred = dict(target='/time', mode='I', evidence_ids=['EV-1'], reason='Bound from the original account.')
    other['support'].append(inferred)
    origin = other['action_id']
    target = {'action_id': 'ACTION-1'}
    decision['outputs'][0]['record'] = target
    decision.update(inherit_fields={'time':origin, 'description':origin},
                    support_refs=[['ACTION-1',0]], evidence_ids=['EV-3','EV-1'])
    snapshot = deepcopy(facts)
    after, report = receive(facts, payload, decision)
    assert not report['rejected'], report
    selected = next(r for r in after['actions'] if r['action_id'] == 'ACTION-1')
    assert inferred in selected['support'] and selected['description'] == other['description']
    assert facts == snapshot and target == {'action_id':'ACTION-1'}
    assert report['retained_bindings'][0]['records'][0]['inherit_fields'] == decision['inherit_fields']
    for updates in [dict(inherit_fields={'time':'unknown'}), dict(support_refs=[[origin,True]]),
                    dict(inherit_fields={'support':origin}), dict(support_refs=[['ACTION-1',100]]),
                    dict(inherit_unchanged=True), dict(support_refs=[]), dict(evidence_ids=[])]:
        assert receive(facts,payload,dict(decision,**updates))[1]['rejected']
    other['actor']['capacity'] = 'delegated'
    assert receive(facts,payload,decision)[1]['rejected']


def test_guidance_keeps_quote_offsets_within_body(payload):
    facts = seed_facts(payload)
    sample = payload['samples'][0]
    sample['content'] = 'one two one two one'
    facts['evidence'] = [dict(evidence_id='EV', sample_id=sample['sample_id'], quote='one')]
    hint = extraction_guidance([dict(issues=[dict(code='SUPPORT_UNLOCATED', evidence_ids=['EV'])])],
        facts, payload, dict(sample_id=sample['sample_id'], start=4, end=15, text=sample['content'][4:15]))
    loc, = hint['quote_hints'][0]['locations']
    assert loc == dict(start=8, end=11, before='two ', after=' two', exact=True)


def difficult(tmp_path, graph, payload, model, *, cap=40, resume=False):
    build = Construction(Execution(tmp_path, payload, EventBuildConfig(max_calls=cap), model, resume=resume))
    facts, _ = duplicate(graph, payload)
    facts['actions'] = [dict(deepcopy(facts['actions'][0]), action_id='ACT-'+str(i)) for i in range(4)]
    facts['relation_candidates'] = []
    build.facts = facts
    for j in range(2):
        refs = [reference('actions', 'ACT-'+str(i)) for i in (2*j,2*j+1)]
        failed = [dict(item='decision:0', refs=refs, proposal=dict(operation='merge'),
                       evidence_ids=[], reason='Missing original time support')]
        failed.extend(dict(item='unhandled_candidate', refs=[r], reason='Unhandled', evidence_ids=[]) for r in refs)
        pending = [{k:r[k] for k in ('refs','reason','evidence_ids')} for r in failed]
        facts['pending'].extend(pending)
        for suffix in ('','.correct.1'):
            build.reports.append(dict(task_id=f'consolidate.{j}'+suffix, role='consolidation',
                report=dict(rejected=deepcopy(failed), pending=deepcopy(pending), accepted=[], accepted_items=[])))
    return build


def keeps(*numbers):
    return dict(decisions=[dict(operation='keep', input_refs=[reference('actions','ACT-'+str(i))],
                outputs=[], evidence_ids=['EV-3'], reason='Separate documented occurrence.') for i in numbers],
                pending=[], evidence=[])


def test_extra_pass_is_atomic_per_group_and_replayable(tmp_path, graph, payload):
    model = Model([keeps(0,1,2)])
    build = difficult(tmp_path, graph, payload, model)
    snapshot = deepcopy(build.reports)
    assert len(grouped_receipts(build.reports)) == 2
    review_before_organization(build)
    assert len(model.calls) == 1
    assert build.run.state['consolidation_review']['status'] == 'applied'
    assert len(build.facts['pending']) == 3
    assert not build.outstanding(build.reports[0])['rejected']
    assert build.outstanding(build.reports[2])['rejected']
    assert [x['report'] for x in build.reports[:4]] == [x['report'] for x in snapshot]
    again = difficult(tmp_path,graph,payload,Model([]),resume=True)
    review_before_organization(again)
    assert again.facts == build.facts and len(again.run.state['calls']) == 1
    assert not again.run.model.calls


def test_valid_merge_changes_only_its_group_even_if_a_neighbor_borrows_support(tmp_path, graph, payload):
    response = keeps(0, 1, 2, 3)
    first, second, third, fourth = response['decisions']
    first['input_refs'].extend(second['input_refs'])
    first.update(operation='merge', inherit_fields={'description':'ACT-0'}, reason='Same occurrence and actors.',
                 outputs=[dict(collection='actions', record=dict(action_id='ACT-0'))])
    third['evidence_ids'] = ['EV-OTHER']
    response['decisions'] = [first, third, fourth]
    build = difficult(tmp_path, graph, payload, Model([response]))
    review_before_organization(build)
    receipt = build.run.state['consolidation_review']
    assert [r['status'] for r in receipt['outcomes']] == ['accepted','rejected'], receipt
    assert {a['action_id'] for a in build.facts['actions']} == {'ACT-0','ACT-2','ACT-3'}
    assert build.outstanding(build.reports[2])['rejected']


@pytest.mark.parametrize('kind',['single','budget','invalid','cross','no_reads','truncated','borrowed','foreign_patch'])
def test_optional_review_never_forces_a_decision(tmp_path,graph,payload,kind):
    raw = keeps(0,1)
    if kind == 'truncated':
        raw = IncompleteCompletionError('builder', finish_reason='length')
    if kind == 'borrowed':
        raw['decisions'][0]['evidence_ids'] = ['EV-OTHER']
    if kind == 'foreign_patch':
        raw['decisions'][0].update(operation='merge', outputs=[dict(record=dict(
            support=[dict(target='/description', evidence_ids=['EV-OTHER'])]))])
    if kind == 'invalid':
        raw = 'invalid'
    if kind == 'no_reads':
        raw = dict(read_requests=[dict(tool='search',query='one')])
    if kind == 'cross':
        raw['decisions'][0]['input_refs'].append(reference('actions','ACT-2'))
        raw['decisions'][0]['operation'] = 'merge'
    build = difficult(tmp_path,graph,payload,Model([raw]),cap=4 if kind=='budget' else 40)
    if kind in ('borrowed', 'foreign_patch'):
        build.facts['evidence'].append(dict(build.facts['evidence'][0], evidence_id='EV-OTHER'))
        build.facts['actions'][-1]['support'].append(dict(
            target='/description',mode='A',evidence_ids=['EV-OTHER']))
    if kind == 'single':
        build.reports = build.reports[:2]
    original = deepcopy(build.facts)
    review_before_organization(build)
    assert original == build.facts
    assert len(build.run.model.calls) == (0 if kind in ('single','budget') else 1)
    if kind not in ('single','budget'):
        assert build.run.state['consolidation_review']['status'] == 'deferred'
        review_before_organization(build)
        assert len(build.run.model.calls) == 1 and original == build.facts


def test_paged_relation_reads_keep_bounds_and_cumulative_limits(tmp_path,payload):
    facts = seed_facts(payload)
    facts['contexts'] = [dict(context_id='C', items=['a'*120,'b'*120])]
    req = dict(tool='read_records', refs=[dict(reference('contexts','C'),field='/items')])
    sample = payload['samples'][0]
    sample['content']='x'*601
    text = dict(tool='read_sample',sample_id=sample['sample_id'],start=100,end=900)
    cfg = EventBuildConfig(read_chars=300, max_read_calls=2)
    corpus = Corpus(payload, facts, cfg)
    pages = corpus.relation_pages(req)
    assert [v['value'] for _, page in pages for v in page] == facts['contexts'][0]['items']
    assert all(len(json_bytes(result).decode()) <= 300 for _,result in pages)
    assert [(r['start'],r['end']) for r,_ in corpus.relation_pages(text)] == [(100,400),(400,601)]
    with pytest.raises(ValueError):
        corpus.relation_pages(dict(text,start=601))
    run = Execution(tmp_path,payload,cfg,Model([dict(read_requests=[req,text])]))
    with pytest.raises(LimitReached, match='read_calls'):
        run.infer('relate.0','test',dict(role='relations'),facts,valid)
    assert len(run.state['reads']) == 2
    assert all(r['original_request']==req for r in run.state['reads'])


def test_stage_costs_use_the_original_ledger_once(tmp_path):
    calls = [dict(task_id=k,usage=None) for k in ('extract.1','consolidate.0.correct.1','consolidate.review','relate.0')]
    bill = build_cost(tmp_path,dict(id='x',status='partial',body=dict(kind='person_event',run_state=dict(calls=calls))))
    assert bill['unpriced'] == 4
    assert {r['stage'] for r in bill['lines']} == {'正文抽取','归并纠错','组织前复核','关系发现'}
