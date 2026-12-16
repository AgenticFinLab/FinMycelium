"""Confirm a single Markdown research target from the supervisor CLI, offline."""
import json

import pytest

from dataset_fixture import add_targets
from test_event_collection import finish, offline, setup
from finmy.person_epg.supervisor import Supervisor, main, scope_for
from finmy.search.scope import requirements_for
from finmy.search.state import digest
from finmy.workbench.catalog_actions import confirm_search
from finmy.workbench.search_bridge import create_catalog_search


def target(identifier, priority='verify'):
    # Identical wording leaves only the target identity to distinguish these scopes.
    return dict(id=identifier, behavior='Acceptance of the appointment', priority=priority, period='1991',
                context='An appointment was offered.', attribution='The agency announced the appointment.',
                limits='The announcement does not identify who signed.',
                evidence=[dict(source_id='SRC01', locator='Paragraph 2', support='The announcement date.')],
                core_questions=['What establishes whether Example Person signed the acceptance?'])


def cli(root, *args):
    return main(['--dataset', str(root), '--person', 'PERSON-TEST', '--event', 'PERSON-EVENT-TEST', *args])


def selected(root, target_id):
    return Supervisor(root, 'PERSON-TEST', 'PERSON-EVENT-TEST', target_id=target_id)


def test_only_explicit_choices_can_confirm_a_target_plan(setup, capsys):
    root, _, controller, calls = setup
    add_targets(root, [target('signature'), target('other'), target('title', 'background')])
    assert cli(root, 'plan') == 0
    options = json.loads(capsys.readouterr().out)
    assert [t['id'] for t in options['research_targets']] == ['signature', 'other', 'title']
    assert 'scope_sha256' not in options
    assert cli(root, '--target-id', 'general', 'plan') == 0
    generic = json.loads(capsys.readouterr().out)
    assert generic['target_id'] == 'general' and not generic['core_questions'] and not generic['target_sha256']
    with pytest.raises(SystemExit):
        cli(root, 'prepare-search', '--scope-sha256', generic['scope_sha256'])
    assert '--target-id' in capsys.readouterr().err
    for invalid in ('title', 'absent'):
        with pytest.raises(ValueError):
            selected(root, invalid).plan()

    assert cli(root, '--target-id', 'signature', 'plan') == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan['research_target']['limits'] == target('signature')['limits']
    assert [s['id'] for s in plan['target_sources']] == ['SRC01']
    assert plan['scope']['period'] == '1991' and plan['scope']['exclude'] == 'Later offices.'
    other = selected(root, 'other')
    assert other.plan()['scope'] == plan['scope']
    assert other.plan()['target_sha256'] != plan['target_sha256']
    with pytest.raises(ValueError, match='指纹'):
        other.prepare_search(plan['scope_sha256'])
    assert not controller.tasks() and not calls

    assert cli(root, '--target-id', 'signature', 'prepare-search', '--scope-sha256', plan['scope_sha256']) == 0
    tid = json.loads(capsys.readouterr().out)['search_id']
    task = controller.inspect(tid)['task']
    assert task['scope_confirmation']['scope_sha256'] == digest(plan['scope'])
    assert task['scope_confirmation']['target_sha256'] == task['catalog']['target_sha256'] == plan['target_sha256']
    assert task['core_questions'] == plan['core_questions'] == target('signature')['core_questions']
    required = [r['question'] for r in requirements_for(task) if r['required']]
    assert len(required) == 3 and required[-1] == task['core_questions'][0]
    with pytest.raises(ValueError, match='已有检索'):
        other.prepare_search(other.plan()['scope_sha256'])
    assert controller.tasks() == [tid] and not calls


def test_recheck_live_target_before_saving(setup):
    root, _, controller, _ = setup
    path = add_targets(root, [target('signature')])
    sup = selected(root, 'signature')
    before = sup.plan()
    path.write_text(path.read_text(encoding='utf-8').replace('1991', '1992'), encoding='utf-8')
    with pytest.raises(ValueError, match='重新预览'):
        sup.prepare_search(before['scope_sha256'])
    assert not controller.tasks()


@pytest.mark.parametrize('changed', [False, True])
def test_successor_confirms_target_and_isolates_evidence_on_switch(setup, changed):
    root, _, controller, calls = setup
    add_targets(root, [target('signature'), target('other')])
    first = selected(root, 'signature')
    tid = create_catalog_search(None, controller, first.selection, {'providers': ['bocha']}, 'simple',
                                **scope_for(first.selection), confirmed=True, seeds=[])
    controller.start(tid)
    controller.threads[tid].join(10)
    parent = controller.inspect(tid)
    assert parent['task']['scope_confirmation']['target_sha256'] == first.plan()['target_sha256']
    assert parent['sources'] and calls == ['search']

    sup = selected(root, 'other') if changed else first
    view = sup.materials(tid)
    assert view['scope_changed'] is changed and view['target_id'] == 'signature'
    if changed:
        assert view['proposed']['target_id'] == 'other' and view['proposed']['scope'] == view['scope']
    plan = sup.plan()
    args = tid, view['parent_sha256'], plan['scope_sha256'], 'Verify who signed.'
    with pytest.raises(ValueError, match='范围'):
        sup.recover(*args, changed_scope=not changed)
    child = sup.recover(*args, changed_scope=changed)
    saved = controller.inspect(child['search_id'])
    assert not child['scope_changed'] and child['target_id'] == plan['target_id']
    assert saved['task']['scope_confirmation']['target_sha256'] == plan['target_sha256']
    assert saved['task']['core_questions'] == plan['core_questions']
    assert saved['sources'] == ({} if changed else parent['sources'])
    assert controller.inspect(tid) == parent and calls == ['search']


def test_original_collection_is_not_relabelled_as_a_personal_target(setup):
    root, _, controller, _ = setup
    tid, choice = finish(setup)
    confirm_search(controller, tid, expected_revision=controller.inspect(tid)['handoff_revision'],
                   reviewer='Reviewer', confirmed=True)
    add_targets(root, [dict(target('signature'), period=choice['period'], include=choice['scope_include'])])
    sup = selected(root, 'signature')
    plan = sup.plan()
    original = plan['collected']
    assert original['scope'] == plan['scope']
    assert original['target_id'] is None and original['target_sha256'] is None
    with pytest.raises(ValueError):
        sup.use_collected(original['manifest_sha256'], 'Checked original')
    assert selected(root, 'general').use_collected(original['manifest_sha256'], 'Checked original')['build_id']
