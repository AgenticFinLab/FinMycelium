"""Exercise the two-round plan review, without starting a search."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

from dataset_fixture import add_goal_targets, add_targets, fixture_dataset
from finmy.dataset import (goal_routes, select_target, target_digest,
                           validate_target_confirmation)
from finmy.search.scope import requirements_for
from test_research_goals import behavior, bind, goal
from test_research_targets import preview, proposal

SKILL = Path(__file__).resolve().parents[1]/'skills/plan-person-research'
SCRIPT = SKILL/'scripts/review_decisions.py'
spec = importlib.util.spec_from_file_location('review_decisions', SCRIPT)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def test_goal_questions_are_selected_before_confirmation_and_never_leak(tmp_path):
    root = fixture_dataset(tmp_path)
    extra = {'question': 'What rules constrained the offer?',
             'target': {'url': 'https://example.org/appointment', 'page': 2}}
    t = behavior(observation_sources={'action': ['SRC01']},
                 questions_by_goal={'join': [extra], 'why': ['Why this offer?']})
    path = add_goal_targets(root, [goal(), goal('why', required=['rationale', 'action'])], [t])
    raw = preview(root)
    first, second = bind(raw, 'join'), bind(raw, 'why')
    assert raw['research_targets'] == [t]
    assert first['core_questions'] == t['core_questions'] + [extra]
    assert len([q for q in requirements_for(first) if q['required']]) == 4
    assert second['core_questions'] == t['core_questions'] + ['Why this offer?']
    assert 'Why this offer?' not in json.dumps(first)
    assert extra['question'] not in json.dumps(second)
    assert 'questions_by_goal' not in json.dumps(first)
    validate_target_confirmation(first)
    original = path.read_text(encoding='utf-8')
    path.write_text(original.replace('Why this offer?', 'Which reason?'), encoding='utf-8')
    assert target_digest(bind(preview(root), 'join')) == target_digest(first)
    assert target_digest(bind(preview(root), 'why')) != target_digest(second)
    path.write_text(original.replace('What rules', 'Which rules'), encoding='utf-8')
    assert target_digest(bind(preview(root), 'join')) != target_digest(first)
    for item in [first, second]:
        altered = deepcopy(item)
        altered['catalog']['research_target']['observation_sources']['information'] = ['SRC01']
        with pytest.raises(ValueError, match='确认'):
            validate_target_confirmation(altered)
        altered = deepcopy(item)
        altered['core_questions'].pop()
        with pytest.raises(ValueError, match='确认'):
            validate_target_confirmation(altered)


@pytest.mark.parametrize('bad', [
    {}, [], None, {'action': []}, {'action': 'SRC01'}, {'action': [{}]},
    {'action': ['SRC01', 'SRC01']}, {'action': ['SRC02']},
    {'rationale': ['SRC01']}, {'unknown': ['SRC01']},
])
def test_field_links_cannot_represent_unknowns_or_unread_leads(tmp_path, bad):
    root = fixture_dataset(tmp_path)
    target = behavior(leads=[{'source_id': 'SRC02', 'purpose': 'Check role.'}], observation_sources=bad)
    add_goal_targets(root, [goal()], [target])
    with pytest.raises(ValueError, match='observation_sources'):
        preview(root)


@pytest.mark.parametrize('bad', [
    {}, [], None, {'not-here': ['Who?']}, {'writing': ['Who?']}, {'join': 'Who?'},
    {'join': []}, {'join': ['  ']}, {'join': ['who accepted THE appointment in 1995?']},
    {'join': [{'question': 'Which record?', 'target': {'url': 'https://example.org/other'}}]},
])
def test_invalid_supplement_is_rejected_even_before_goal_selection(tmp_path, bad):
    root = fixture_dataset(tmp_path)
    add_goal_targets(root, [goal(), goal('writing', behavior_types=['letter'])],
                     [behavior(questions_by_goal=bad)])
    with pytest.raises(ValueError):
        preview(root)


def test_optional_fields_do_not_bypass_existing_rules(tmp_path):
    root = fixture_dataset(tmp_path)
    add_targets(root, [proposal(observation_sources={'action': ['SRC01']})])
    with pytest.raises(ValueError, match='未知字段'):
        preview(root)
    root = fixture_dataset(tmp_path)
    add_goal_targets(root, [goal()], [behavior(priority='background', questions_by_goal={'join': ['Who?']})])
    with pytest.raises(ValueError, match='questions_by_goal'):
        preview(root)


def test_review_never_stitches_partial_cases_into_a_comparison(tmp_path):
    root = fixture_dataset(tmp_path)
    obs = dict(behavior()['observation'], alternatives='Other offer', constraints='Offer deadline')
    base = dict(action=['SRC01'], information=['SRC01'])
    a = behavior(observation=obs, observation_sources=dict(base, alternatives=['SRC01']))
    b = behavior('reply', observation=obs, observation_sources=dict(base, constraints=['SRC01']))
    goals = [goal(), goal('why', required=['action', 'rationale'])]
    path = add_goal_targets(root, goals, [a, b, behavior('pending', priority='verify'),
                                       behavior('tip', behavior_type='advice'),
                                       behavior('title', priority='background')])
    report = audit.review(path)
    assert report['assessed_targets'] == 5 and report['candidates'] == 2
    assert [t['target_id'] for t in report['unmatched']] == ['tip']
    join, why = report['goals']
    assert join['candidate_situations'] == ['offer-a'] and not join['verify_situations']
    assert join['filled_comparison_situations'] == ['offer-a']
    assert not join['linked_comparison_situations']
    assert why['verify_situations'] == ['offer-a'] and not why['candidate_situations']
    a['observation_sources']['constraints'] = ['SRC01']
    path = add_goal_targets(fixture_dataset(tmp_path), goals, [a, b])
    join, why = audit.review(path)['goals']
    assert join['linked_comparison_situations'] == ['offer-a']
    assert not why['linked_comparison_situations']


def test_audit_without_registry_or_csv_reports_loss_and_wrong_person(tmp_path):
    root = fixture_dataset(tmp_path/'data')
    legacy = root/'person-epg/Example Person/research-plan.md'
    old = tmp_path/'original.md'
    old.write_bytes(legacy.read_bytes())
    report = audit.review(old)
    assert report['unassessed_events'] == ['PERSON-EVENT-TEST'] and not report['targets']
    before = tmp_path/'before.md'
    before.write_bytes(add_goal_targets(root, [goal()], [behavior(), behavior('second')]).read_bytes())
    t = behavior()
    t['observation']['information'] = None
    t['observation']['action'] = 'Asked for a deferral.'
    after = tmp_path/'after.md'
    after.write_bytes(add_goal_targets(fixture_dataset(root), [goal()], [t]).read_bytes())
    run = subprocess.run([sys.executable, '-B', str(SCRIPT), str(after), '--baseline-plan', str(before),
                          '--json'], cwd=tmp_path, capture_output=True, check=True)
    delta = json.loads(run.stdout)['baseline']
    assert delta['missing_targets'][0]['target_id'] == 'second'
    assert delta['observations_to_recheck'][0]['fields'] == ['information']
    assert delta['changed_choices'][0]['current_action'] == 'Asked for a deferral.'
    assert audit.review(after, old)['baseline']['compare_manually'] == ['PERSON-EVENT-TEST']
    old.write_text(old.read_text().replace('PERSON-EVENT-TEST', 'NEW-EVENT'), encoding='utf-8')
    assert audit.review(after, old)['baseline']['missing_events'] == ['NEW-EVENT']
    old.write_text(old.read_text().replace('PERSON-TEST', 'PERSON-OTHER'), encoding='utf-8')
    with pytest.raises(ValueError, match='person_id'):
        audit.review(after, old)


def test_skill_template_selects_a_single_goal(tmp_path):
    template = (SKILL/'assets/research-plan-template.md').read_text(encoding='utf-8')
    def example(name):
        return json.loads(template.split('```' + name + '\n')[1].split('```')[0])
    goals = example('person-goals-v1')['goals']
    targets = example('person-targets-v2')['targets']
    root = fixture_dataset(tmp_path)
    path = add_goal_targets(root, goals, targets)
    path.write_text(path.read_text().replace('SRC01', 'SRC-01').replace('SRC02', 'SRC-02'), encoding='utf-8')
    raw = preview(root)
    for g in goals:
        tid = targets[0]['id']
        selected = select_target(raw, tid, g['id'])
        assert selected['simulation_route'] == goal_routes(raw, g['id'])[0]
        assert selected['research_target']['core_questions'] == (
            targets[0]['core_questions'] + targets[0]['questions_by_goal'].get(g['id'], []))
