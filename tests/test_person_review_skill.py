"""Exercise both review entry points, the owner decision and pre-upgrade packages offline."""
from io import BytesIO
import json
from pathlib import Path
import re
import subprocess
import sys
from zipfile import ZipFile

import pytest
import streamlit as st

from test_catalog_actions import draft
from test_event_collection import setup
from test_person_data_page import open_people
from test_person_event_closure import partial, decision
from test_person_event_contract import payload
from test_person_event_pipeline import SyntheticEventModel
from finmy.person_epg.event.build import run_event
from finmy.person_epg.event.closure import close_pending, load_review
from finmy.search.state import digest
from finmy.workbench import review_selection
from finmy.workbench import person_decision
from finmy.workbench.graph_collection import collect_package, graph_collection, reviewed_artifacts
from finmy.workbench.person_review_page import _zip
from finmy.workbench.review_package import make_package, read_package, verify_package, version_directory
from finmy.workbench.review_record import check_recommendation, owner_decision, parse_review, template_for_binding
from finmy.workbench.review_revision import prepare_for_owner, revised_package, saved_recommendation


CLI = Path(__file__).resolve().parents[1] / 'skills/review-person-epg/scripts/review_event.py'


def run_cli(source, *args):
    return subprocess.run([sys.executable, str(CLI), str(source), *map(str, args)],
                          capture_output=True, text=True)


def filled(binding, advice='accept'):
    form = template_for_binding(binding).replace("reviewer: ''", 'reviewer: Codex').replace(
        "reviewed_at: ''", "reviewed_at: 2026-12-05T12:00:00+00:00").replace(
        'recommendation: pending', 'recommendation: ' + advice)
    findings = iter(['One event, reviewed against the attached input.',
                     'EV-3 supports the receipt by the person in her personal capacity.',
                     'The samples identify the office as the issuer. Who drafted the order is unknown.',
                     'The named recipient and the issuer have distinct evidence.',
                     'Reopened EV-1 and EV-3 and verified both actors against the frozen input.'])
    return re.sub(r'<!--.*?-->', lambda _: next(findings), form, flags=re.S).encode()


@pytest.mark.parametrize('outcome', ['accepted', 'needs_revision'])
def test_supervisor_records_the_specified_shared_decision_once(draft, outcome):
    root, builds, task, catalog = draft
    artifacts = reviewed_artifacts(builds.inspect(task))
    item, = review_selection.nominate_batch(builds, [(catalog, artifacts['binding'], digest(None))])
    advice = filled(item['binding'], 'needs_revision')
    item = prepare_for_owner(root, read_package(catalog, item), advice)
    args = (catalog, outcome, item['package_version'], digest(advice), 'Owner', 'Owner decision for this test version')
    with pytest.raises(ValueError, match='指纹'):
        person_decision.decide(*args[:3], '0'*64, *args[4:])
    assert review_selection.selected_review(catalog) == item
    record = person_decision.decide(*args)
    assert person_decision.decide(*args) == record
    assert record['decided_by'] == 'Owner' and record['executed_by'] == 'supervisor-codex'
    assert record['recommendation'] == 'needs_revision' and record['decision'] == outcome
    assert person_decision.status(catalog, item['package_version'])['official'] == record
    assert person_decision.status(catalog)['official'] == record
    assert person_decision.status(catalog, 'f'*64)['official'] is None
    assert review_selection.selected_review(catalog) is None
    assert saved_recommendation(catalog, item) == advice
    assert len(record['collection_receipts']) == (1 if outcome == 'accepted' else 0)
    with pytest.raises(ValueError, match='已有其他正式决定'):
        person_decision.decide(*args[:-1], 'Different instruction')


def test_independent_archive_replays_parent_and_preserves_selection(draft):
    root, builds, task, catalog = draft
    artifacts = reviewed_artifacts(builds.inspect(task))
    binding = artifacts['binding']
    item = dict(binding=binding, handoff_revision=None, material_sha256=digest(json.loads(artifacts['input'])))
    _, parent = make_package(dict(catalog, event_dir=None), item, artifacts)
    change = dict(collection='actions', object_id='ACTION-1', field='/description',
                  before='Lee received and acknowledged the disclosure restriction.',
                  after='Lee acknowledged the restriction in her personal capacity.',
                  reason='The record identifies Lee in her personal capacity.', evidence_ids=['EV-3'])
    _, final = revised_package(parent, dict(parent_binding=binding, editor='Codex', changes=[change]))
    advice = filled(verify_package(final)['binding'])
    with pytest.raises(ValueError, match='送审版本'):
        prepare_for_owner(root, final, advice)
    with pytest.raises(ValueError):
        prepare_for_owner(root, final, advice, archive_parent=final)
    assert review_selection.selected_review(catalog) is None
    prepared = prepare_for_owner(root, final, advice, archive_parent=parent)
    assert prepare_for_owner(root, final, advice, archive_parent=parent) == prepared
    assert not graph_collection(catalog)
    submitted = read_package(catalog, prepared)
    assert all(submitted[k] == final[k] for k in ('epg.json', 'gantt.html', 'input.json'))
    folder = version_directory(catalog, prepared['package_version'])
    origin = json.loads((folder.parent/'imports'/(folder.name+'.json')).read_bytes())
    assert origin['source_version'] == digest(final['manifest.json'])
    assert origin['source_parent_version'] == digest(parent['manifest.json'])
    assert version_directory(catalog, origin['parent_version']).is_dir()
    with pytest.raises(ValueError, match='已有其他待审版本'):
        prepare_for_owner(root, parent, filled(binding), archive_parent=parent)
    assert review_selection.selected_review(catalog) == prepared
    from finmy.workbench.build_page import build_status
    from finmy.workbench.graph_collection import withdraw_graph
    person_decision.decide(catalog, 'accepted', prepared['package_version'], digest(advice), 'Owner', 'Test approval')
    row = builds.inspect(task)
    assert build_status(row) == ('accepted', '修订后已收录')
    assert build_status(dict(row, id='PBUILD-other'))[0] == 'completed'
    revision = folder/'revision.json'
    raw = revision.read_bytes()
    revision.write_bytes(raw + b' ')
    assert build_status(row)[0] == 'completed'
    revision.write_bytes(raw)
    withdraw_graph(catalog, expected_review=graph_collection(catalog)['review_sha256'], reviewer='Owner', reason='Test')
    assert build_status(row)[0] == 'completed'


def test_partial_continues_to_bound_draft_recommendation(partial, tmp_path):
    report = tmp_path/'review.md'
    result = run_cli(partial, '--template', report)
    assert result.returncode and not report.exists()
    info = json.loads(run_cli(partial).stdout)
    assert info['open_tasks'] and info['actionable'][0]['context_ids'] and info['actionable'][0]['evidence_ids']
    assert set(info['coverage']['body_status']) == {'processed'}
    assert info['coverage']['proposal_status']['unresolved'] == 1
    review = load_review(partial)
    close_pending(partial, [decision(review)], expected_state_sha256=info['state_sha256'], reviewer='Codex')
    complete = run_cli(partial, '--template', report)
    assert complete.returncode == 0, complete.stderr
    binding = json.loads(complete.stdout)['binding']
    assert report.read_text() == template_for_binding(binding)
    assert run_cli(partial, '--template', report).returncode
    report.write_bytes(filled(binding))
    checked = run_cli(partial, '--check-review', report)
    assert checked.returncode == 0 and json.loads(checked.stdout)['decision'] == 'pending'
    with pytest.raises(ValueError, match='另一'):
        check_recommendation(report.read_bytes(), dict(binding, graph_sha256='b'*64))
    with pytest.raises(ValueError, match='时区'):
        check_recommendation(report.read_bytes().replace(b'12:00:00+00:00', b'12:00:00'), binding)
    unfinished = report.read_bytes().split(b'## Review of this report')[0]
    with pytest.raises(ValueError, match='章节'):
        owner_decision(unfinished, binding, 'accepted')


@pytest.mark.parametrize(('max_calls', 'pause', 'expected_status'), [(1, False, 'limit'), (10, True, 'paused')])
def test_checkpoint_resume_then_review_same_run(payload, tmp_path, max_calls, pause, expected_status):
    run = tmp_path/'build'
    model = SyntheticEventModel()
    state = run_event(payload, run, {'max_calls': max_calls}, model=model, stop_after_organization=pause)
    before = (run/'state.json').read_bytes()
    inspection = json.loads(run_cli(run).stdout)
    assert inspection['execution_status'] == expected_status and inspection['result_status'] == 'partial'
    assert inspection['reason'] == state['reason'] and inspection['state_sha256'] == digest(before)
    assert inspection['facts'] == state['facts'] and inspection['offline_revision_count'] == 0
    assert 'binding' not in inspection
    report = tmp_path/'review.md'
    assert run_cli(run, '--template', report).returncode and not report.exists()
    assert (run/'state.json').read_bytes() == before

    continued = run_event(payload, run, {'max_calls': 10}, model=model, resume=True)
    assert continued['result_status'] == 'draft' and model.calls.count('extract.0') == 1
    inspected = run_cli(run, '--template', report)
    assert inspected.returncode == 0, inspected.stderr
    binding = json.loads(inspected.stdout)['binding']
    assert binding['build_task_id'] == state['run_id'] and binding['graph_sha256'] == continued['graph_sha256']


def test_finished_partial_with_facts_only_is_inspectable(payload, tmp_path):
    model = SyntheticEventModel()
    model.graph['actions'].clear()
    run = tmp_path/'build'
    state = run_event(payload, run, model=model)
    assert state['execution_status'] == 'finished' and state['result_status'] == 'partial' and not state['output']
    result = run_cli(run)
    assert result.returncode == 0, result.stderr
    info = json.loads(result.stdout)
    assert info['reason'] == state['reason'] and info['graph'] is None and 'binding' not in info
    assert (run/info['facts']).is_file() and (run/info['checks']).is_file()
    assert run_cli(run, '--template', tmp_path/'review.md').returncode


def test_historic_retry_and_return_cannot_be_bypassed_by_template_upgrade(draft, monkeypatch, tmp_path):
    _, builds, task, catalog = draft
    artifacts = reviewed_artifacts(builds.inspect(task))
    binding = artifacts['binding']
    choose = lambda: review_selection.nominate_batch(builds, [(catalog, binding, digest(None))])[0]
    with monkeypatch.context() as patch:
        patch.setattr(review_selection, 'make_package', lambda *args: make_package(*args, format_version=1))
        item = choose()
    files = read_package(catalog, item)
    assert json.loads(files['manifest.json'])['format_version'] == 1
    assert choose() == item
    archive = tmp_path/'download.zip'
    with ZipFile(archive, 'w') as zip_file:
        for name, raw in files.items():
            zip_file.writestr(name, raw)
    working = tmp_path/'review.md'
    generated = run_cli(archive, '--template', working)
    assert generated.returncode == 0, generated.stderr
    assert working.read_text() == template_for_binding(binding)
    advice = filled(binding)
    with pytest.raises(ValueError, match='尚未通过'):
        collect_package(catalog, item, advice, confirmed=True)
    with pytest.raises(ValueError, match='负责人'):
        collect_package(catalog, item, advice.replace(b'decision: pending', b'decision: accepted'), confirmed=True)
    returned = owner_decision(advice, binding, 'needs_revision')
    review_selection.return_for_revision(catalog, item, returned, confirmed=True)
    with pytest.raises(ValueError, match='已退回'):
        choose()
    assert read_package(catalog, item)['review.md'] == files['review.md']
    with pytest.raises(ValueError):
        verify_package(dict(files, **{'input.json': files['input.json']+b' '}))


def test_current_workbench_zip_leads_directly_to_content_review(draft, tmp_path):
    _, builds, task, catalog = draft
    binding = reviewed_artifacts(builds.inspect(task))['binding']
    item, = review_selection.nominate_batch(builds, [(catalog, binding, digest(None))])
    files = read_package(catalog, item)
    archive = tmp_path / 'member-export.zip'
    archive.write_bytes(_zip(files))
    assert json.loads(files['manifest.json'])['format_version'] == 2
    working = tmp_path / 'review.md'
    result = run_cli(archive, '--template', working)
    assert result.returncode == 0, result.stderr
    assert working.read_bytes() == files['review.md']
    working.write_bytes(filled(binding, 'needs_revision'))
    checked = run_cli(archive, '--check-review', working)
    assert checked.returncode == 0 and json.loads(checked.stdout)['recommendation'] == 'needs_revision'
    del files['manifest.json']
    archive.write_bytes(_zip(files))
    assert run_cli(archive, '--check-review', working).returncode != 0


def test_owner_can_overrule_recommendation_in_workbench(draft, monkeypatch):
    root, builds, task, catalog = draft
    binding = reviewed_artifacts(builds.inspect(task))['binding']
    item, = review_selection.nominate_batch(builds, [(catalog, binding, digest(None))])
    original = (version_directory(catalog, item['package_version'])/'review.md').read_bytes()
    advice = filled(binding, 'needs_revision')
    original_uploader = st.file_uploader
    def uploaded(label, *args, **kwargs):
        if label == '上传已填写的 review.md':
            return BytesIO(advice)
        return original_uploader(label, *args, **kwargs)
    monkeypatch.setattr(st, 'file_uploader', uploaded)
    app = open_people(builds.store, monkeypatch)
    next(btn for btn in app.button if btn.label == '查看待处理').click().run()
    choice = next(radio for radio in app.radio if radio.label == '负责人决定')
    assert choice.value is None and not graph_collection(catalog)
    choice.set_value('accepted').run()
    assert not graph_collection(catalog)
    next(b for b in app.button if b.label == '正式收录').click().run()
    assert not app.exception and not app.error
    meta = parse_review(graph_collection(catalog)['files']['review.md'])
    assert (meta['decision'], meta['recommendation'], meta['reviewer'], meta['decided_by']) == (
        'accepted', 'needs_revision', 'Codex', 'workbench-owner')
    assert (version_directory(catalog, item['package_version'])/'review.md').read_bytes() == original


@pytest.mark.parametrize('returned', [False, True])
def test_apply_feedback_reaudit_and_stage_only_for_owner(draft, monkeypatch, tmp_path, returned):
    root, builds, task, catalog = draft
    base = reviewed_artifacts(builds.inspect(task))['binding']
    item, = review_selection.nominate_batch(builds, [(catalog, base, digest(None))])
    parent = read_package(catalog, item)
    parent_dir = version_directory(catalog, item['package_version'])
    change = dict(collection='actions', object_id='ACTION-1', field='/description',
                  before='Lee received and acknowledged the disclosure restriction.',
                  after='In her personal capacity, Lee received and acknowledged the restriction.',
                  reason='The record explicitly attributes the acknowledgement to Lee in her personal capacity.',
                  evidence_ids=['EV-3'])
    plan = dict(parent_binding=base, editor='Codex', changes=[change])
    if returned:
        review_selection.return_for_revision(catalog, item, owner_decision(filled(base), base, 'needs_revision'), confirmed=True)
    plan_file = tmp_path/'corrections.json'
    plan_file.write_text(json.dumps(plan))
    applied = run_cli(parent_dir, '--apply-repairs', plan_file, '--output', tmp_path/'versions')
    assert applied.returncode == 0, applied.stderr
    result = json.loads(applied.stdout)
    successor, binding = Path(result['successor']), result['binding']
    assert binding['input_sha256'] == base['input_sha256'] and binding['graph_sha256'] != base['graph_sha256']
    assert binding['gantt_sha256'] != base['gantt_sha256'] and (parent_dir/'epg.json').read_bytes() == parent['epg.json']
    ledger = json.loads((successor/'revision.json').read_bytes())
    assert ledger['parent_version'] == item['package_version'] and ledger['changes'] == [change]
    report = tmp_path/'review.md'
    report.write_bytes(filled(base))
    assert run_cli(successor, '--check-review', report, '--prepare-for-owner', root).returncode
    report.write_bytes(filled(binding))
    prepared = run_cli(successor, '--check-review', report, '--prepare-for-owner', root)
    assert prepared.returncode == 0, prepared.stderr
    selected = review_selection.selected_review(catalog)
    assert selected['binding'] == binding and not graph_collection(catalog)
    assert saved_recommendation(catalog, selected) == filled(binding)
    files = read_package(catalog, selected)
    assert prepare_for_owner(root, files, filled(binding)) == selected
    if not returned:
        native_catalog = dict(catalog, event_dir=None)
        _, native_parent = make_package(native_catalog, item, reviewed_artifacts(builds.inspect(task)))
        native_successor = revised_package(native_parent, plan)[1]
        assert prepare_for_owner(root, native_successor, filled(binding)) == selected
    with pytest.raises(ValueError, match='变化'):
        other = revised_package(parent, dict(plan, changes=[dict(change, after='Lee acknowledged receipt.')]))[1]
        prepare_for_owner(root, other, filled(verify_package(other)['binding']))
    with pytest.raises(ValueError, match='located evidence'):
        revised_package(parent, dict(plan, changes=[dict(change, evidence_ids=['not-located'])]))
    app = open_people(builds.store, monkeypatch)
    next(btn for btn in app.button if btn.label == '查看待处理').click().run()
    choice = next(r for r in app.radio if r.label == '负责人决定')
    assert choice.value is None
    choice.set_value('accepted').run()
    next(b for b in app.button if b.label == '正式收录').click().run()
    collected = graph_collection(catalog)
    assert not app.exception and collected['files']['epg.json'] == files['epg.json']
    assert collected['review']['decision'] == 'accepted' and collected['review']['recommendation'] == 'accept'


def test_supplement_input_replays_through_owner_queue(draft, tmp_path):
    from copy import deepcopy
    from finmy.workbench.review_material import material_delta
    root, builds, task, catalog = draft
    artifacts = reviewed_artifacts(builds.inspect(task))
    item, = review_selection.nominate_batch(builds, [(catalog, artifacts['binding'], digest(None))])
    parent = read_package(catalog, item)
    original = json.loads(parent['input.json'])
    extended = deepcopy(original)
    sample = dict(extended['samples'][0], sample_id='additional-sample', content='Lee confirmed receipt in a later interview.')
    extended['samples'].append(sample)
    note = {sample['sample_id']: 'The additional interview corroborates receipt. Personal capacity remains grounded in EV-3.'}
    change = dict(collection='actions', object_id='ACTION-1', field='/description',
                  before='Lee received and acknowledged the disclosure restriction.',
                  after='Lee acknowledged the restriction in her personal capacity.',
                  reason='The original record identifies the recipient.', evidence_ids=['EV-3'])
    from finmy.person_epg.event.records import ground_quote, evidence_samples
    quote = ground_quote(dict(sample_id=sample['sample_id'], quote=sample['content']),
                         evidence_samples(extended), 'EV-additional')
    add_quote = dict(collection='evidence', object_id=quote['evidence_id'], field='', before=None, after=quote,
                     evidence_ids=[quote['evidence_id']], reason='The new interview directly confirms receipt.')
    support = json.loads(parent['epg.json'])['actions'][0]['support']
    link = dict(collection='actions', object_id='ACTION-1', field='/support', before=support,
                after=support + [dict(target='/description', mode='A', evidence_ids=['EV-additional'])],
                evidence_ids=['EV-additional'], reason='Add the corroborating source for receipt.')
    session = dict(profile='gpt6.2-sol-high', model='gpt-6.2-sol', reasoning_effort='high', session_id='test-thread')
    plan = dict(parent_binding=item['binding'], editor='Reviewer', revision_session=session,
                changes=[change, add_quote, link], sample_reviews=note)
    path = version_directory(catalog, item['package_version'])
    extra = tmp_path/'input.json'
    extra.write_text(json.dumps(extended))
    ledger = tmp_path/'ledger.json'
    ledger.write_text(json.dumps(plan))
    out = tmp_path/'versions'
    for _ in range(2):
        call = run_cli(path, '--supplement-input', extra, '--apply-repairs', ledger, '--output', out)
        assert call.returncode == 0, call.stderr
    candidate, = (p for p in out.iterdir() if p.is_dir())
    files = {p.name: p.read_bytes() for p in candidate.iterdir()}
    manifest = verify_package(files, version=candidate.name)
    assert files['base-input.json'] == parent['input.json'] and json.loads(files['input.json']) == extended
    receipt = json.loads(files['revision.json'])
    assert receipt['revision_session'] == session
    with pytest.raises(ValueError, match='窗口记录'):
        revised_package(parent, dict(receipt, revision_session={'profile': 'gpt6.2-sol-high'}))
    assert revised_package(parent, receipt) == (candidate.name, files)
    followup = deepcopy(extended)
    followup['samples'].append(dict(sample, sample_id='followup', content='The exact date remains unknown.'))
    next_change = dict(change, before=change['after'], after='Lee personally acknowledged the disclosure restriction.')
    again = dict(parent_binding=manifest['binding'], editor='Reviewer', changes=[next_change],
                 material_extension=material_delta(extended, followup, {'followup': 'No date can be assigned.'}))
    _, later = revised_package(files, again)
    verify_package(later)
    assert later['base-input.json'] == parent['input.json'] and json.loads(later['input.json']) == followup
    with pytest.raises(ValueError):
        revised_package(files, receipt)
    wrong_quote = deepcopy(receipt)
    wrong_quote['changes'][1]['after']['quote'] = 'Unsupported wording.'
    with pytest.raises(ValueError):
        revised_package(parent, wrong_quote)
    broken = deepcopy(receipt)
    broken['material_extension']['parent_input_digest'] = '0'*64
    with pytest.raises(ValueError):
        revised_package(parent, broken)
    report = filled(manifest['binding'])
    prepared = prepare_for_owner(root, files, report)
    assert read_package(catalog, prepared) == files
    person_decision.decide(catalog, 'accepted', prepared['package_version'], digest(report), 'Owner', 'Fixture only')
    from finmy.workbench.build_page import build_status
    assert build_status(builds.inspect(task))[0] == 'accepted'
    assert read_package(catalog, item) == parent
    for mutate in ('rewrite', 'query', 'duplicate', 'omit review', 'replace registry'):
        bad = deepcopy(extended)
        if mutate == 'rewrite':
            bad['samples'][0]['content'] += 'Changed'
        elif mutate == 'query':
            bad['user_query']['query_text'] += 'Different scope'
        elif mutate == 'duplicate':
            bad['samples'][-1]['sample_id'] = bad['samples'][0]['sample_id']
        elif mutate == 'replace registry':
            bad['user_query']['extras']['source_registry'][sample['raw_data_id']]['title'] = 'Changed'
        with pytest.raises(ValueError):
            material_delta(original, bad, {} if mutate == 'omit review' else note)
