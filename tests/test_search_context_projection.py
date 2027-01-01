"""Offline checks for the task and wire projections of search context."""
from copy import deepcopy
import json

import pytest

from dataset_fixture import fixture_dataset
from finmy.dataset import DatasetCatalog, search_task
from finmy.search.agent import _model_task, context_for, model_context
from finmy.search.state import SearchConfig, SearchState


@pytest.fixture
def person_task(tmp_path):
    catalog = DatasetCatalog(fixture_dataset(tmp_path / 'dataset')).select('PERSON-EVENT-TEST', 'PERSON-TEST')
    catalog['description'] += '\n\nA second paragraph.'
    catalog['source_leads'].append(dict(id='SRC02', record='公告 "原文"'))
    return search_task(catalog, period='1995', include='Appointment only', exclude='Later term')


@pytest.mark.parametrize('phase', ['research', 'finalize'])
@pytest.mark.parametrize('mode', ['tiered', 'legacy'])
def test_projection_preserves_frozen_task_and_scope(tmp_path, person_task, phase, mode):
    person_task['query_text'] += '\n\nTargeted follow-up within the confirmed scope. Verify this gap: Who signed?'
    before = deepcopy(person_task)
    state = SearchState(tmp_path, 'run', task=person_task, config=SearchConfig(memory_mode=mode))
    state.data['feedback'] = dict(kind='memory_recall', records=[])  # Request paging even for a small state.
    snapshot = state.run_dir / 'run.json'
    saved = snapshot.read_bytes()
    context = context_for(state, finalize=phase == 'finalize')
    sent = json.loads(model_context(context))
    assert sent['phase'] == phase
    assert ('memory_view' in sent) == (mode == 'tiered')
    expected = deepcopy(before)
    if mode == 'tiered':
        for key in ('description', 'connection', 'further_research', 'source_leads', 'seed_urls'):
            del expected['catalog'][key]
    assert sent['task'] == context['task'] == expected
    assert sent['source_leads'][0]['url'] == before['seed_urls'][0]
    assert state.data['task'] == person_task == before
    assert snapshot.read_bytes() == saved


def test_only_exact_copies_are_omitted(person_task):
    catalog = person_task['catalog']
    # Near matches, partial source lists and a workbench seed override must survive.
    catalog['description'] = catalog['description'][1:]
    catalog['connection'] = catalog['connection'][:-1]
    catalog['source_leads'] = catalog['source_leads'][:1]
    person_task['seed_urls'] = ['https://example.org/edited']
    expected = deepcopy(person_task)
    del expected['catalog']['further_research']
    assert _model_task(person_task) == expected
    person_task['query_text'] = catalog['further_research']  # A custom query without the planning section.
    assert _model_task(person_task) == person_task


def test_other_catalogs_keep_duplicates(person_task):
    person_task['catalog']['kind'] = 'event'
    assert _model_task(person_task) == person_task


def test_tiered_serialization_is_a_pure_reordering():
    context = dict(phase='research', remaining={'model': 7}, feedback={'hint': 'Read the notice'},
                   allowed_actions=['read_source'], evidence_feedback={}, task={'query_text': '公告'},
                   semantic_gain_review={}, evidence_review={}, prior_actions=[{'action': 'search'}],
                   research_workspace={'goal': 'Who signed?'}, tool_constraints={}, retrieval_plan={},
                   cached_evidence=[], memory_view={}, sources=[{'title': '公告'}], fact_checks=[],
                   future_field={'preserve': True}, reading_policy='reading', source_leads=[],
                   core_scope={}, information_gain_guidance='fixed', strategy_notes=[], research_progress={})
    before = deepcopy(context)
    wire = model_context(context)
    assert len(wire) == len(json.dumps(before, ensure_ascii=False, separators=(',', ':')))
    sent = json.loads(wire)
    assert sent == context == before and list(context) == list(before)
    assert list(sent) == ['task', 'retrieval_plan', 'tool_constraints', 'future_field', 'reading_policy',
                          'information_gain_guidance', 'source_leads', 'sources',
                          'fact_checks', 'memory_view', 'prior_actions', 'evidence_review', 'cached_evidence',
                          'semantic_gain_review', 'feedback', 'evidence_feedback', 'core_scope',
                          'strategy_notes', 'research_progress', 'research_workspace',
                          'phase', 'allowed_actions', 'remaining']


def test_legacy_wire_keeps_source_catalog_and_original_order():
    source = dict(source_id='s1', url='https://example.org', title='公告')
    context = dict(feedback={}, task={}, sources=[dict(source, status='unread')], phase='research')
    expected = dict(task={}, source_catalog=[source], feedback={},
                    sources=[dict(source_id='s1', status='unread')], phase='research')
    assert model_context(context) == json.dumps(expected, ensure_ascii=False)
