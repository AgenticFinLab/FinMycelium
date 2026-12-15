"""Goal-aware planning through the same catalog, scope ledger and immutable packages."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from dataset_fixture import add_goal_targets, add_targets, fixture_dataset, csv_file, PROGRESS_FIELDS
from search_review_fixture import review_appointment
from test_event_collection import offline, setup
from test_research_targets import preview, proposal, scope
from finmy.dataset import (DatasetCatalog, confirm_scope, goal_routes, search_task, select_target,
                           target_digest, validate_target_confirmation)
from finmy.search.scope import requirements_for
from finmy.workbench.build_tasks import BuildController
from finmy.workbench.catalog_actions import confirm_search, search_collection
from finmy.workbench.search_bridge import create_catalog_search


def goal(name='join', **overrides):
    value = dict(id=name, choice='How does the person respond to an offer?', unit='One appointment offer',
                 behavior_types=['acceptance'], required=['information', 'action'])
    return {**value, **overrides}


def behavior(name='accept', **overrides):
    target = proposal(id=name, priority='priority', behavior_type='acceptance', situation_id='offer-a',
                      observation=dict(information='An appointment was offered.', alternatives=None,
                                       constraints=None, action='The person accepted.', rationale=None))
    return {**target, **overrides}


def bind(record, gid):
    selected = select_target(record, 'accept', gid)
    task = search_task(selected, **scope(selected))
    confirm_scope(task, basis='Offline review')
    return task


def test_goal_fit_never_rewrites_evidence_and_there_is_no_implicit_goal(tmp_path):
    root = fixture_dataset(tmp_path)
    goals = [goal(), goal('why', choice='Why take the role?', required=['action', 'rationale'])]
    targets = [behavior(), behavior('speech', behavior_type='explanation', behavior='A private alternative',
                                    core_questions=['An unrelated communication?']),
               behavior('appointment', priority='verify'), behavior('title', priority='background')]
    add_goal_targets(root, goals, targets)
    original = preview(root)
    assert [r['route'] for r in goal_routes(original, 'join')] == ['candidate', 'other', 'verify', 'background']
    why = goal_routes(original, 'why')[0]
    assert why['route'] == 'verify' and why['missing'] == ['rationale']
    for tid, gid in [('accept', None), ('accept', 'absent'), ('general', 'join'),
                     ('speech', 'join'), ('title', 'join'), (None, 'join')]:
        with pytest.raises(ValueError):
            select_target(original, tid, gid)
    for gid in ('join', 'why'):
        task = bind(original, gid)
        validate_target_confirmation(task)
        assert task['catalog']['research_target']['priority'] == 'priority'
        assert 'A private alternative' not in json.dumps(task)
        assert 'simulation_goals' not in task['catalog']
        assert task['core_questions'] == targets[0]['core_questions']
        assert len([r for r in requirements_for(task) if r['required']]) == 3
    assert 'rationale' in bind(original, 'why')['catalog']['simulation_route']['missing']
    assert 'Why take the role?' not in json.dumps(bind(original, 'join'))
    general = select_target(original, 'general')
    task = search_task(general, **scope(general))
    assert target_digest(task) is None and 'simulation_goal' not in json.dumps(task)
    assert 'Why take the role?' not in json.dumps(task)
    assert original['research_targets'] == targets


@pytest.mark.parametrize('bad', [
    dict(id='general'), dict(unit=''), dict(behavior_types=[]), dict(behavior_types=['bad id']),
    dict(required=['information']), dict(required=['action', 'action']), dict(required=['action', 'inference']),
    dict(required='action'), dict(choice='  '), dict(score=1)
])
def test_invalid_goal_is_not_a_legacy_plan(tmp_path, bad):
    root = fixture_dataset(tmp_path)
    add_goal_targets(root, [goal(**bad)], [behavior()])
    with pytest.raises(ValueError, match='person-goals-v1'):
        preview(root)


@pytest.mark.parametrize('error', ['person', 'duplicate', 'location', 'version', 'unknown', 'empty', 'extra',
                                   'missing', 'type', 'situation', 'downgrade', 'no-goal-block'])
def test_schema_is_explicit(tmp_path, error):
    root = fixture_dataset(tmp_path)
    t = behavior()
    if error == 'unknown': t['observation']['action'] = False
    if error == 'empty': t['observation']['action'] = '  '
    if error == 'extra': t['observation']['confidence'] = 1
    if error == 'missing': del t['observation']['information']
    if error == 'type': t['behavior_type'] = 'Bad'
    if error == 'situation': t['situation_id'] = ''
    path = add_goal_targets(root, [goal()] * (2 if error == 'duplicate' else 1), [t])
    edits = {'person': ('"person_id": "PERSON-TEST"', '"person_id": "PERSON-OTHER"'),
             'location': ('```person-goals-v1', '## Other\n```person-goals-v1'),
             'version': ('person-goals-v1', 'person-goals-v8'),
             'downgrade': ('person-targets-v2', 'person-targets-v1'),
             'no-goal-block': ('person-goals-v1', 'json')}
    if error in edits:
        path.write_text(path.read_text().replace(*edits[error]))
    with pytest.raises(ValueError):
        preview(root)


def test_same_choice_is_counted_once_even_across_storylines(tmp_path):
    root = fixture_dataset(tmp_path)
    path = add_goal_targets(root, [goal()], [behavior(), behavior('confirmation', priority='verify')])
    cat = DatasetCatalog(root)
    first, = cat.events('PERSON-TEST')
    events = [first]
    text = path.read_text()
    heading = '### PERSON-EVENT-TEST'
    template = heading + text.split(heading)[1].split('## 5.')[0]
    for i, situation in enumerate(['offer-a', 'offer-b', None], 2):
        eid = f'PERSON-EVENT-{i}'
        events.append(dict(first, event_id=eid, event_name=f'Event {i}',
                           storyline_id=f'STORY-{i}', storyline_name=f'Story {i}'))
        block = template.replace('PERSON-EVENT-TEST', eid).replace('STORY-TEST', f'STORY-{i}')
        if situation is None:
            block = block.split('```person-targets-v2')[0]
        else:
            block = block.replace('offer-a', situation).replace('"priority": "priority"', '"priority": "verify"')
        text = text.replace('## 5.', block + '\n## 5.')
    path.write_text(text)
    csv_file(path.with_name('events.csv'), PROGRESS_FIELDS, events)
    coverage = cat.goal_coverage('PERSON-TEST', 'join')
    assert coverage['candidate_situations'] == ['offer-a']
    assert coverage['verify_situations'] == ['offer-b']
    assert len(coverage['routes']) == 6
    assert coverage['unassessed_events'] == ['PERSON-EVENT-4']
    with pytest.raises(ValueError):
        cat.goal_coverage('PERSON-TEST', 'unknown')


def test_goal_binding_and_live_recheck(setup):
    root, store, controller, _ = setup
    path = add_goal_targets(root, [goal(), goal('other', unit='Other unit')], [behavior()])
    record = preview(root)
    left, right = (bind(record, gid) for gid in ('join', 'other'))
    assert left['scope_confirmation']['scope_sha256'] == right['scope_confirmation']['scope_sha256']
    assert target_digest(left) != target_digest(right)
    for field in ('simulation_route', 'goal_id', 'simulation_goal'):
        altered = deepcopy(left)
        del altered['catalog'][field]
        with pytest.raises(ValueError):
            validate_target_confirmation(altered)
    picked = select_target(record, 'accept', 'join')
    path.write_text(path.read_text().replace('Other unit', 'Unrelated change'))
    assert target_digest(bind(preview(root), 'join')) == target_digest(left)
    path.write_text(path.read_text().replace('One appointment offer', 'One calendar year'))
    with pytest.raises(ValueError, match='重新预览'):
        create_catalog_search(store, controller, picked, {}, 'simple', **scope(picked), confirmed=True)
    assert not controller.tasks()


def test_goal_cannot_be_reassigned_to_an_existing_package(setup):
    root, store, controller, _ = setup
    add_goal_targets(root, [goal(), goal('different')], [behavior()])
    record = preview(root)
    approved = select_target(record, 'accept', 'join')
    tid = create_catalog_search(store, controller, approved, {'providers': ['bocha']}, 'simple',
                                **scope(approved), confirmed=True, seeds=[])
    controller.start(tid)
    controller.threads[tid].join(10)
    review_appointment(controller, tid)
    confirm_search(controller, tid, expected_revision=controller.inspect(tid)['handoff_revision'],
                   reviewer='Reviewer', confirmed=True)
    package = search_collection(record)
    assert package['manifest']['catalog']['goal_id'] == 'join'
    builds = BuildController(store)
    options = dict(confirmed=True, expected_manifest=package['sha256'])
    with pytest.raises(ValueError, match='个人目标'):
        builds.create_person_from_collection(select_target(record, 'accept', 'different'), **options)
    assert builds.create_person_from_collection(approved, **options)


def test_no_goal_inference_from_v1(tmp_path):
    root = fixture_dataset(tmp_path)
    add_targets(root, [proposal()])
    record = preview(root)
    with pytest.raises(ValueError):
        select_target(record, 'accept', 'join')
    assert 'simulation_goal' not in select_target(record, 'accept')


def test_published_marks_example_routes_the_same_evidence_by_purpose(tmp_path):
    docs = Path(__file__).parents[1] / 'docs/person-epg/workflow/research-target-cases.md'
    example = docs.read_text(encoding='utf-8')
    goals = json.loads(example.split('```person-goals-v1\n')[1].split('```')[0])
    block = json.loads(example.split('```person-targets-v2\n')[1].split('```')[0])
    root = fixture_dataset(tmp_path)
    path = add_goal_targets(root, goals['goals'], block['targets'])
    path.write_text(path.read_text().replace('SRC01', 'SRC-10'))
    record = preview(root)
    for gid, tid, expected in [('trade', 'pace', 'verify'), ('report', 'explain', 'candidate'),
                               ('report-why', 'explain', 'verify')]:
        picked = select_target(record, tid, gid)
        assert picked['simulation_route']['route'] == expected
        if gid == 'report-why':
            assert picked['simulation_route']['missing'] == ['rationale']
        task = search_task(picked, **scope(picked))
        confirm_scope(task, basis='Example only')
        assert len([r for r in requirements_for(task) if r['required']]) == 4
    with pytest.raises(ValueError, match='不匹配'):
        select_target(record, 'explain', 'trade')
