"""Offline CLI previews and confirmations for goal-specific person targets."""
import json

import pytest

from dataset_fixture import add_goal_targets
from search_review_fixture import review_appointment
from test_event_collection import offline, setup
from test_person_supervisor_targets import cli
from test_research_targets import proposal
from finmy.person_epg.supervisor import Supervisor, scope_for
from finmy.workbench.catalog_actions import confirm_search
from finmy.workbench.search_bridge import create_catalog_search


def author(root):
    goal = dict(id='career', choice='Which offer did the person accept?', unit='One offer',
                behavior_types=['acceptance'], required=['action'])
    observed = dict(information='An offer was made.', action='The notice records acceptance.',
                    alternatives=None, constraints=None, rationale=None)
    first = proposal(priority='priority', behavior_type='acceptance', situation_id='offer', observation=observed)
    # Two IDs even with identical wording must not share confirmation.
    goals = [goal, dict(goal, id='second'), dict(goal, id='motive', required=['action', 'rationale'])]
    return add_goal_targets(root, goals, [
        first, dict(first, id='duplicate'), dict(first, id='report', behavior_type='communication'),
        dict(first, id='title', priority='background')])


def selected(root, goal):
    return Supervisor(root, 'PERSON-TEST', 'PERSON-EVENT-TEST', goal_id=goal, target_id='accept')


def finish_search(controller, supervisor):
    selection = supervisor.selection
    tid = create_catalog_search(None, controller, selection, {'providers': ['bocha']}, 'simple',
                                **scope_for(selection), confirmed=True, seeds=[])
    controller.start(tid)
    controller.threads[tid].join(10)
    return tid


def test_preview_precedes_goal_and_target_confirmation(setup, capsys):
    root, _, controller, calls = setup
    author(root)

    def plan(*args):
        assert cli(root, *args, 'plan') == 0
        return json.loads(capsys.readouterr().out)

    choices = plan()
    assert [g['id'] for g in choices['simulation_goals']] == ['career', 'second', 'motive']
    assert 'scope_sha256' not in choices
    options = plan('--goal-id', 'career')
    assert [r['route'] for r in options['goal_routes']] == ['candidate', 'candidate', 'other', 'background']
    assert options['goal_coverage']['candidate_situations'] == ['offer']
    assert 'scope_sha256' not in options
    for args in [('--target-id', 'accept'), ('--goal-id', 'missing'),
                 ('--goal-id', 'career', '--target-id', 'general'),
                 ('--goal-id', 'career', '--target-id', 'report'),
                 ('--goal-id', 'career', '--target-id', 'title')]:
        with pytest.raises(SystemExit):
            plan(*args)
    general = plan('--target-id', 'general')
    bound = plan('--goal-id', 'motive', '--target-id', 'accept')
    assert bound['simulation_goal']['required'] == ['action', 'rationale']
    assert bound['research_target']['observation']['rationale'] is None
    assert bound['simulation_route']['route'] == 'verify'
    assert bound['simulation_route']['missing'] == ['rationale']
    with pytest.raises(ValueError, match='指纹'):
        selected(root, 'motive').prepare_search(general['scope_sha256'])
    assert not controller.tasks() and not calls

    assert cli(root, '--goal-id', 'motive', '--target-id', 'accept', 'prepare-search',
               '--scope-sha256', bound['scope_sha256']) == 0
    result = json.loads(capsys.readouterr().out)
    saved = controller.inspect(result['search_id'])['task']
    assert saved['catalog']['goal_id'] == result['goal_id'] == 'motive'
    assert saved['scope_confirmation']['target_sha256'] == bound['target_sha256']
    assert 'simulation_goals' not in saved['catalog'] and 'goal_coverage' not in saved['catalog']
    assert not calls


def test_goal_changes_invalidate_saved_preview(setup):
    root, _, controller, _ = setup
    path = author(root)
    previous = selected(root, 'career')
    preview = previous.plan()
    path.write_text(path.read_text(encoding='utf-8').replace('One offer', 'One negotiation'), encoding='utf-8')
    with pytest.raises(ValueError, match='重新预览'):
        previous.prepare_search(preview['scope_sha256'])
    assert not controller.tasks()


def test_goal_switch_requires_changed_scope_and_isolates_successor(setup):
    root, _, controller, calls = setup
    path = author(root)
    old, new = selected(root, 'career'), selected(root, 'second')
    before, after = old.plan(), new.plan()
    assert before['scope'] == after['scope'] and before['core_questions'] == after['core_questions']
    assert before['target_sha256'] != after['target_sha256'] and before['scope_sha256'] != after['scope_sha256']
    tid = finish_search(controller, old)
    view = new.materials(tid)
    assert view['scope_changed'] and view['goal_id'] == 'career' and view['proposed']['goal_id'] == 'second'
    args = tid, view['parent_sha256'], after['scope_sha256'], 'Assess a different purpose.'
    with pytest.raises(ValueError, match='范围'):
        new.recover(*args)
    child = new.recover(*args, changed_scope=True)
    assert child['target_sha256'] == after['target_sha256'] and not child['scope_changed']
    assert controller.inspect(tid)['sources'] and not controller.inspect(child['search_id'])['sources']
    path.write_text(path.read_text(encoding='utf-8').replace('One offer', 'One negotiation'), encoding='utf-8')
    with pytest.raises(ValueError, match='重新预览'):
        new.recover(*args, changed_scope=True)
    assert calls == ['search']


def test_collection_keeps_original_purpose(setup):
    root, _, controller, _ = setup
    author(root)
    old, new = selected(root, 'career'), selected(root, 'second')
    tid = finish_search(controller, old)
    review_appointment(controller, tid)
    confirm_search(controller, tid, expected_revision=controller.inspect(tid)['handoff_revision'],
                   reviewer='Reviewer', confirmed=True)
    collected = new.plan()['collected']
    assert collected['goal_id'] == 'career'
    with pytest.raises(ValueError):
        new.use_collected(collected['manifest_sha256'], 'Checked original')
    saved = old.use_collected(collected['manifest_sha256'], 'Checked original')
    assert saved['goal_id'] == 'career'
