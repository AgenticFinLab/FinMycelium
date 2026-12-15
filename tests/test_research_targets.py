"""Follow authored proposals from Markdown through confirmation and package reuse."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from dataset_fixture import add_targets, fixture_dataset
from search_review_fixture import review_appointment
from test_event_collection import offline, setup
from finmy.dataset import (DatasetCatalog, confirm_scope, search_task, select_target,
                           target_digest, validate_target_confirmation)
from finmy.search.scope import requirements_for
from finmy.search.state import digest
from finmy.workbench.build_tasks import BuildController
from finmy.workbench.catalog_actions import confirm_search, search_collection
from finmy.workbench.search_bridge import create_catalog_search


def proposal(**overrides):
    base = dict(id='accept', behavior='Accepting the offer', priority='verify', period='1995',
                context='An appointment was offered.', attribution='The offer alone cannot establish acceptance.',
                limits='Look for personal acceptance in the notice.',
                evidence=[dict(source_id='SRC01', locator='Paragraph 1', support='An appointment was offered.')],
                core_questions=['Who accepted the appointment in 1995?'])
    return {**base, **overrides}


def preview(root):
    return DatasetCatalog(root).select('PERSON-EVENT-TEST', 'PERSON-TEST')


def scope(record):
    return dict(period=record['period'], include=record['scope_include'], exclude=record['scope_exclude'])


def test_one_proposal_only_reaches_the_model_and_the_required_ledger(tmp_path):
    root = fixture_dataset(tmp_path)
    url = 'https://example.org/appointment(1995)'
    pinned = dict(question='What does the signed notice record?', target=dict(url=url, page=2))
    other = proposal(id='memo', period='2006', behavior='Later explanation', core_questions=['Why publish?'],
                     evidence=[dict(source_id='SRC02', locator='p. 3', support='Explains results.')])
    chosen = proposal(core_questions=[*proposal()['core_questions'], pinned], exclude='Later statements')
    path = add_targets(root, [chosen, other, proposal(id='job', priority='background', core_questions=[])])
    path.write_text(path.read_text().replace('appointment)', 'appointment(1995))'), newline='\r\n')
    record = preview(root)
    baseline = deepcopy(record)
    with pytest.raises(ValueError):
        search_task(record, **scope(record))
    for invalid in (None, 'missing', 'job'):
        with pytest.raises(ValueError):
            select_target(record, invalid)
    bound = select_target(record, 'accept')
    task = search_task(bound, **scope(bound))
    confirm_scope(task, basis='Reviewed the notice')
    validate_target_confirmation(task)
    assert record == baseline
    assert task['research_scope'] == dict(period='1995', include=chosen['behavior'], exclude='Later statements')
    assert task['seed_urls'] == [url]
    assert task['core_questions'] == chosen['core_questions']
    required = [r for r in requirements_for(task) if r['required']]
    assert len(required) == 4 and required[-1]['target'] == pinned['target']
    assert 'An invented appointment' in task['query_text']
    for hidden in ('When did the term end?', 'SRC02', 'Why publish?', 'example.org/other', 'person-targets-v1'):
        assert hidden not in json.dumps(task)

    general = select_target(record, 'general')
    task = search_task(general, **scope(general))
    confirm_scope(task, basis='General review')
    assert 'When did the term end?' in task['query_text'] and 'Why publish?' not in json.dumps(task)
    assert 'core_questions' not in task and 'target_sha256' not in task['scope_confirmation']
    assert len([r for r in requirements_for(task) if r['required']]) == 2


@pytest.mark.parametrize('bad', [
    dict(id='general'), dict(id='A/B'), dict(period=' '), dict(priority='likely'), dict(extra='guess'),
    dict(context='Unindexed https://example.org/claim'), dict(evidence=[]),
    dict(evidence=[dict(source_id='SRC01', locator='', support='A claim')]),
    dict(leads=[dict(source_id='SRC99', purpose='Unknown')]), dict(core_questions=[]),
    dict(core_questions=[' Question?', 'question?']), dict(core_questions=[{'question':'Why?', 'answer':'Yes'}]),
    dict(core_questions=[dict(question='Who?', target=dict(url='https://example.org/other'))]),
    dict(core_questions=[dict(question='Who?', target=dict(url='https://example.org/appointment', page=True))]),
])
def test_invalid_proposal_cannot_fall_back_to_general(tmp_path, bad):
    root = fixture_dataset(tmp_path)
    add_targets(root, [proposal(**bad)])
    with pytest.raises(ValueError, match='person-targets-v1'):
        preview(root)


@pytest.mark.parametrize('error', ['duplicate', 'event', 'key', 'version', 'opening', 'unterminated', 'location', 'multiple', 'source'])
def test_reject_ambiguous_markdown(tmp_path, error):
    root = fixture_dataset(tmp_path)
    path = add_targets(root, [proposal()] * (2 if error == 'duplicate' else 1))
    text = path.read_text()
    replacement = {
        'event': ('"event_id": "PERSON-EVENT-TEST"', '"event_id": "another"'),
        'key': ('"id": "accept"', '"id": "bad", "id": "accept"'),
        'version': ('person-targets-v1', 'person-targets-v2'),
        'opening': ('```person-targets-v1', 'person-targets-v1'),
        'unterminated': ('\n```\n', '\n'),
        'location': ('#### Further research', '#### Further research\nProse\n#### Another'),
        'multiple': ('## 5.', '```person-targets-v1\n{}\n```\n## 5.'),
        'source': ('| SRC02 |', '| SRC01 |'),
    }
    if error in replacement:
        path.write_text(text.replace(*replacement[error]))
    with pytest.raises(ValueError, match='person-targets-v1'):
        preview(root)


def test_selected_originals_and_confirmed_boundaries_define_target_identity(setup):
    root, store, controller, calls = setup
    lead = dict(source_id='SRC02', purpose='Check the official annex')
    path = add_targets(root, [proposal(leads=[lead]), proposal(id='other', period='2010')])
    original = select_target(preview(root), 'accept')
    task = search_task(original, **scope(original))
    assert task['seed_urls'] == ['https://example.org/appointment', 'https://example.org/other']
    confirm_scope(task, basis='Test')
    fingerprint = target_digest(task)
    path.write_text(path.read_text().replace('2010', '2011'))
    current = select_target(preview(root), 'accept')
    assert current['files'] != original['files']
    assert target_digest(search_task(current, **scope(current))) == fingerprint
    for key in ('person_id', 'storyline_id', 'event_id'):
        stale = deepcopy(task)
        stale['catalog'][key] += '-changed'
        with pytest.raises(ValueError):
            validate_target_confirmation(stale)
    stale = deepcopy(task)
    stale['research_scope']['period'] = '2006'
    stale['scope_confirmation']['scope_sha256'] = digest(stale['research_scope'])
    with pytest.raises(ValueError):
        validate_target_confirmation(stale)
    task['core_questions'][0] = 'Who wrote the explanation?'
    with pytest.raises(ValueError):
        validate_target_confirmation(task)
    path.write_text(path.read_text().replace('example.org/other', 'example.org/annex'))
    with pytest.raises(ValueError, match='重新预览'):
        create_catalog_search(store, controller, original, {}, 'simple', **scope(original), confirmed=True)
    assert not controller.tasks() and not calls


def test_collected_target_only_replays_as_the_same_confirmed_target(setup):
    root, store, controller, _ = setup
    add_targets(root, [proposal(), proposal(id='other')])
    record = preview(root)
    approved = select_target(record, 'accept')
    tid = create_catalog_search(store, controller, approved, {'providers': ['bocha']}, 'simple',
                                **scope(approved), confirmed=True, seeds=[])
    controller.start(tid)
    controller.threads[tid].join(10)
    review_appointment(controller, tid)
    data = controller.inspect(tid)
    confirm_search(controller, tid, expected_revision=data['handoff_revision'], reviewer='Reviewer', confirmed=True)
    collection = search_collection(record)
    saved = collection['manifest']['catalog']
    assert saved['target_sha256'] == data['task']['scope_confirmation']['target_sha256']
    builds = BuildController(store)
    options = dict(expected_manifest=collection['sha256'], confirmed=True)
    with pytest.raises(ValueError, match='个人目标'):
        builds.create_person_from_collection(select_target(record, 'other'), **options)
    bid = builds.create_person_from_collection(approved, **options)
    assert builds.inspect(bid)['body']['catalog']['target_id'] == 'accept'


def test_plan_template_can_be_used_with_the_catalog(tmp_path):
    template = Path(__file__).parents[1]/'skills/plan-person-research/assets/research-plan-template.md'
    sample = json.loads(template.read_text(encoding='utf-8').split('```person-targets-v1\n')[1].split('```')[0])
    root = fixture_dataset(tmp_path)
    path = add_targets(root, sample['targets'])
    path.write_text(path.read_text().replace('SRC01', 'SRC-01').replace('SRC02', 'SRC-02'))
    bound = select_target(preview(root), 'vote')
    task = search_task(bound, **scope(bound))
    confirm_scope(task, basis='Checked the example')
    assert len([q for q in requirements_for(task) if q['required']]) == 3
