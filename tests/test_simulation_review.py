"""Planning-only screens exercised through saved plans and the offline reviewer."""
from copy import deepcopy

import pytest

from dataset_fixture import add_goal_targets, fixture_dataset
from finmy.dataset import target_digest
from test_decision_review import audit
from test_research_goals import behavior, bind, goal
from test_research_targets import preview


def case(sid='a', episode='first', setting='open', choice='accept', role='applicant'):
    t = behavior('accept' if sid == 'a' else sid, situation_id='offer-' + sid)
    t['observation'].update(alternatives='Accept or decline', constraints='No deferral',
                            action=choice)
    t['observation_sources'] = {k: ['SRC01'] for k, v in t['observation'].items() if v}
    t['factors'] = dict(binding=dict(actor='Applicant', period='Offer week', effect='Cannot defer'),
                        cost=[dict(detail='Moving expense', source_ids=['SRC01'])])
    t['comparison'] = dict(episode=episode, setting=setting, choice=choice, role=role,
                           basis='Separate offer letter with reply deadline.')
    return t


def inspect_plan(tmp_path, *targets, **options):
    plan = add_goal_targets(fixture_dataset(tmp_path), [goal(**options)], list(targets))
    return audit.review(plan, simulation=True)['simulation'][0]


@pytest.mark.parametrize('other,status,kind', [
    (case('b', choice='decline'), 'single_episode', None),
    (case('b', 'second'), 'no_contrast', None),
    (case('b', 'second', choice='decline', role='agent'), 'no_contrast', None),
    (case('b', 'second', 'closed', 'decline'), 'no_contrast', None),
    (case('b', 'second', choice='decline'), 'contrast_for_review', 'different_choice'),
    (case('b', 'second', 'closed'), 'contrast_for_review', 'different_setting'),
])
def test_independence(tmp_path, other, status, kind):
    result = inspect_plan(tmp_path, case(), other)
    assert result['status'] == status
    assert [p['kind'] for p in result['pairs']] == ([kind] if kind else [])


def test_conflicting_codes(tmp_path):
    t = case('b', 'second', choice='decline')
    t['situation_id'] = 'offer-a'
    result = inspect_plan(tmp_path, t, case())
    assert result['screened_situations'] == []
    assert all('conflict:comparison' in row['gaps'] for row in result['cases'])


def test_legacy_and_nonbinding(tmp_path):
    t = case()
    del t['factors']
    assert inspect_plan(tmp_path/'old', t)['cases'][0]['gaps'] == ['unclassified:constraints']
    t['observation']['constraints'] = None
    del t['observation_sources']['constraints']
    t['factors'] = {k: [dict(detail=k, source_ids=['SRC01'])]
                    for k in ('cost', 'preference', 'uncertainty')}
    assert inspect_plan(tmp_path/'strict', t)['status'] == 'evidence_gap'
    assert inspect_plan(tmp_path/'explicit', t, simulation_required=list(t['observation_sources']))[
        'status'] == 'single_episode'


@pytest.mark.parametrize('error', ['source', 'binding', 'link', 'minimum', 'duplicate'])
def test_reject_invalid(tmp_path, error):
    t = case()
    required = list(t['observation_sources'])
    if error == 'source':
        t['factors']['cost'][0]['source_ids'] = ['UNREAD']
    elif error == 'binding':
        del t['factors']['binding']
    elif error == 'link':
        del t['observation_sources']['alternatives']
    elif error == 'minimum':
        required.remove('alternatives')
    else:
        required.append('action')
    with pytest.raises(ValueError):
        inspect_plan(tmp_path, t, simulation_required=required)


def test_planning_fields_do_not_enter_scope(tmp_path):
    root = fixture_dataset(tmp_path)
    t = case()
    add_goal_targets(root, [goal(simulation_required=list(t['observation_sources']))], [t])
    raw = preview(root)
    plain = deepcopy(raw)
    del plain['simulation_goals'][0]['simulation_required']
    for k in ('comparison', 'factors'):
        del plain['research_targets'][0][k]
    task = bind(raw, 'join')
    assert task['catalog']['research_target'] == plain['research_targets'][0]
    assert task['catalog']['simulation_goal'] == goal()
    assert target_digest(task) == target_digest(bind(plain, 'join'))


def test_outside_purpose(tmp_path):
    path = add_goal_targets(fixture_dataset(tmp_path), [goal()], [behavior(behavior_type='writing')])
    report = audit.review(path, simulation=True)
    assert report['simulation'][0]['status'] == 'no_match'
    assert list(report['uncovered_behaviors']) == ['writing']
    assert 'simulation' not in audit.review(path)
