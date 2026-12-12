"""Exercise recovery with synthetic original texts and no paid interfaces."""
from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from test_event_collection import setup, offline, finish
from test_person_supervisor import supervisor
from search_review_fixture import APPOINTMENT
from finmy.person_epg.supervisor import scope_for, main
from finmy.search.receipt import verify_receipt
from finmy.search.sources import SourceStore
from finmy.search.state import SearchState, digest
from finmy.workbench.search_bridge import create_catalog_search
from finmy.workbench.catalog_actions import search_collection
from finmy.workbench.build_tasks import BuildController


def insufficient(setup):
    root, _, controller, calls = setup
    sup = supervisor(root)
    tid = create_catalog_search(None, controller, sup.selection, {'providers':['bocha']},
                                'simple', **scope_for(sup.selection), confirmed=True, seeds=[])
    controller.start(tid)
    controller.threads[tid].join(10)
    view = sup.materials(tid)
    assert not view['ready'] and view['status'] == 'insufficient' and Path(view['input_path']).is_file()
    assert '核心范围' in view['blocker']
    ref = json.loads(Path(view['selection_path']).read_text())['selected'][0]
    st = SearchState(controller.root, tid)
    block = SourceStore(st).document(ref['source_id'], ref['version'])['blocks'][ref['block']]
    start = block['text'].index(APPOINTMENT)
    cite = {k:ref[k] for k in ('source_id','version','block')}
    cite.update(start=start, end=start + len(APPOINTMENT), quote=APPOINTMENT)
    checks = {q['requirement_id']:dict(detail='Reviewed '+q['basis'], evidence=[dict(cite)])
              for q in view['requirements'] if q['required']}
    assert len(checks) == 2 and calls == ['search']
    return sup, tid, view, dict(parent_sha256=view['parent_sha256'], assessments=checks,
                                gaps=['No end date for the appointment.'])


def test_recheck_pins_parent_and_transports_evidence(setup):
    root, store, controller, calls = setup
    sup, tid, view, checks = insufficient(setup)
    old = (controller.root/tid/'runs/initial/run.json').read_bytes()
    args = tid, view['parent_sha256'], sup.plan()['scope_sha256'], 'Reviewed the appointment notice'
    with pytest.raises(ValueError, match='指纹'):
        sup.recover(tid, 'wrong', args[2], args[3], review=checks)
    for key in ('quote','version','block','end'):
        bad = deepcopy(checks)
        next(iter(bad['assessments'].values()))['evidence'][0][key] = 'wrong'
        with pytest.raises(ValueError):
            sup.recover(*args, review=bad)
    bad = deepcopy(checks)
    bad['assessments'].popitem()
    with pytest.raises(ValueError,match='每个核心'):
        sup.recover(*args, review=bad)
    assert controller.tasks() == [tid]
    with patch.object(controller, 'start', side_effect=AssertionError('offline')):
        child = sup.recover(*args, review=checks)
    assert child['ready'] and child['search_id'] != tid and child['parents'][0]['task'] == tid
    assert (controller.root/tid/'runs/initial/run.json').read_bytes() == old
    assert child['usage']['search'] == 0 and child['cumulative_usage']['search'] == 1
    assert calls == ['search'] and not BuildController(store).tasks()
    with pytest.raises(ValueError, match='已有后继'):
        sup.recover(*args, review=checks)
    sup.freeze(child['search_id'], child['revision'], child['material_sha256'], 'Verified the two core claims.')
    record = search_collection(sup.selection)
    manifest, files = record['manifest'], record['files']
    review = manifest['search_handoffs'][0]['core_review']
    assert manifest['confirmation']['note'] == 'Verified the two core claims.'
    assert len(review['core']) == 2 and review['cumulative_usage'] == child['cumulative_usage']
    assert child['presentation'] == review['presentation'] and 'unpresented' in review['presentation']
    assert b'Reading and classification at handoff' in files['search-summary.md']
    assert all(row.keys() == {'count', 'characters'} for row in review['presentation'].values())
    assert review['parents'][0]['revision'] == view['revision']
    assert b'PRIVATE ORIGINAL' not in files['manifest.json']
    assert 'quote' not in review['core'][0]['evidence'][0]
    for defect in ('range', 'source', 'hash', 'parent', 'questions', 'status', 'counter', 'text'):
        broken = deepcopy(manifest)
        report = broken['search_handoffs'][0]['core_review']
        loc = report['core'][0]['evidence'][0]
        if defect == 'range':
            loc['sample_start'] += 1
        if defect == 'source':
            loc['version'] = 'mismatch'
        if defect == 'hash':
            loc['quote_sha256'] = 'mismatch'
        if defect == 'status':
            loc['status'] = 'mismatch'
        if defect == 'parent':
            report['parents'][0]['usage']['search'] += 1
        if defect == 'questions':
            report['core'].pop()
        if defect == 'counter':
            report['presentation']['unpresented']['count'] = -1
        if defect == 'text':
            report['presentation']['unpresented']['text'] = 'PRIVATE ORIGINAL'
        broken['core_review_sha256'] = digest(report)
        with pytest.raises(ValueError,match='核心证据'):
            verify_receipt(broken, files)


def test_follow_up_is_inert_with_cumulative_limits_and_new_scope_consent(setup):
    _, _, controller, calls = setup
    sup, tid, view, _ = insufficient(setup)
    args = tid, view['parent_sha256'], sup.plan()['scope_sha256'], 'Find a direct quotation'
    with pytest.raises(ValueError,match='范围'):
        sup.recover(*args, changed_scope=True)
    with pytest.raises(ValueError,match='额度'):
        sup.recover(*args, search_ceiling=1)
    child = sup.recover(*args, model_ceiling=9, search_ceiling=5)
    data = controller.inspect(child['search_id'])
    assert not data['config']['allow_network'] and child['status']=='ready' and not child['ready']
    assert data['config']['max_model_calls']==9 and data['config']['max_search_requests']==4
    from finmy.search.agent import context_for
    sent = context_for(SearchState(controller.root, child['search_id']))['task']
    assert sent['query_text'].endswith(args[3])
    assert not {'supersedes_search', 'search_ancestors', 'recovery', 'lineage_limits'} & sent.keys()
    assert data['task']['query_text'].endswith(args[3]) and data['sources']==controller.inspect(tid)['sources']
    assert calls == ['search']
    with pytest.raises(ValueError, match='allow-network'):
        sup.search(child['search_id'])


def test_reassembly_keeps_original_revision_and_usage(setup):
    root, _, controller, calls = setup
    tid, _ = finish(setup)
    sup = supervisor(root)
    previous = sup.materials(tid)
    content = Path(previous['input_path']).read_bytes()
    current = sup.reassemble(tid, previous['parent_sha256'], 1)
    assert not current['ready'] and current['revision'] != previous['revision']
    with pytest.raises(ValueError,match='指纹'):
        sup.reassemble(tid, previous['parent_sha256'], 90000)
    restored = sup.reassemble(tid, current['parent_sha256'], 90000)
    assert restored['ready'] and restored['usage'] == previous['usage']
    assert Path(previous['input_path']).read_bytes() == content == Path(restored['input_path']).read_bytes()
    assert calls == ['search']

def test_changed_scope_requires_explicit_confirmation_and_isolates_evidence(setup):
    root, _, controller, calls = setup
    sup = supervisor(root)
    scope = dict(scope_for(sup.selection), include='an older narrow scope')
    tid = create_catalog_search(None, controller, sup.selection, {'providers':['bocha']},
                                'simple', **scope, confirmed=True, seeds=[])
    controller.start(tid)
    controller.threads[tid].join(10)
    view = sup.materials(tid)
    assert view['scope_changed'] and not view['ready']
    args = tid, view['parent_sha256'], sup.plan()['scope_sha256'], 'Confirmed scope update'
    with pytest.raises(ValueError,match='范围'):
        sup.recover(*args)
    newer = sup.recover(*args, changed_scope=True)
    prepared = controller.inspect(newer['search_id'])
    assert not newer['scope_changed'] and not prepared['sources']
    assert not prepared['config']['allow_network'] and calls == ['search']
    assert prepared['config']['max_search_requests'] == 23
    assert prepared['task']['recovery']['scope_changed']


def test_recheck_cli_and_follow_up_use_parent_totals_once(setup, tmp_path, capsys):
    root, _, controller, calls = setup
    sup, tid, view, review = insufficient(setup)
    path = tmp_path/'review.json'
    path.write_text(json.dumps(review))
    assert main(['--dataset', str(root), '--person', 'PERSON-TEST', '--event', 'PERSON-EVENT-TEST',
                 'recheck', tid, '--parent-sha256', view['parent_sha256'],
                 '--scope-sha256', sup.plan()['scope_sha256'], '--note', 'Checked transcript',
                 '--review-json', str(path)]) == 0
    child = json.loads(capsys.readouterr().out)
    assert child['ready']
    extra = sup.recover(child['search_id'], child['parent_sha256'], sup.plan()['scope_sha256'],
                        'Look for an end date', search_ceiling=4, model_ceiling=8)
    assert extra['config']['max_search_requests'] == 3
    assert extra['cumulative_usage'] == {'model':0,'search':1} and len(extra['parents']) == 2
    assert calls == ['search'] and not extra['config']['allow_network']


def test_supplement_resumes_after_reviewing_inherited_passages(setup):
    from finmy.workbench.search_defaults import save_preferences
    from search_review_fixture import review_sources

    _, _, controller, calls = setup
    save_preferences(controller.root/'profile.json', {'providers': ['bocha']}, embedding_enabled=False)
    sup, tid, view, _ = insufficient(setup)
    path = controller.root/tid/'runs/initial/run.json'
    before = path.read_bytes()
    child = sup.recover(tid, view['parent_sha256'], sup.plan()['scope_sha256'],
                        'Verify appointment', model_ceiling=10, search_ceiling=5)
    asked = []

    def model(context):
        asked.append(context['task']['query_text'])
        choices = review_sources(context, controller.inspect(tid)['sources']) if len(asked) > 1 else {}
        return dict(action='search', query='appointment date notice',
                    gap='Confirm the end date of the appointment.', **choices)

    sup.searches.dependencies = dict(controller.dependencies, model=model)
    start = sup.searches.start
    key = child['search_id']
    with patch.object(sup.searches, 'start', side_effect=lambda k, **opts: start(k, steps=1, **opts)):
        first = sup.search(key, allow_network=True)
        assert first['status'] == 'paused' and first['usage'] == {'model': 1, 'search': 0}
        assert controller.inspect(key)['feedback']['kind'] == 'pending_evidence'
        assert calls == ['search']
        second = sup.search(key, allow_network=True)
    assert second['status'] == 'paused' and second['usage'] == {'model': 2, 'search': 1}
    assert second['cumulative_usage'] == {'model': 2, 'search': 2}
    assert len(asked) == 2 and all(q.endswith('Verify appointment') for q in asked)
    assert calls == ['search', 'search'] and path.read_bytes() == before
