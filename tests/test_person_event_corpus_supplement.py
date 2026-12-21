from copy import deepcopy
import json

import pytest

from finmy.person_epg.event.build import run_event
from finmy.person_epg.event.prompts import CONTEXT_DISCOVERY, system_prompt
from finmy.person_epg.event.records import fingerprint
from finmy.person_epg.event.corpus_supplement import TASK_ID
from test_person_event_contract import payload
from test_person_event_pipeline import SyntheticEventModel


def test_both_extraction_modes_receive_the_context_discovery_guidance():
    for role in ('extraction', 'corpus_supplement'):
        assert CONTEXT_DISCOVERY in system_prompt(role)
    assert 'reread the passage' in system_prompt('extraction')
    assert 'same matter across documents' in system_prompt('corpus_supplement')


def test_source_context_and_cross_source_explanation_preserve_actions(tmp_path, payload):
    model = SyntheticEventModel()
    model.bind(payload)

    def respond(system, user, name):
        response = model(system, user, name)
        if name == 'extract.0':
            response['contexts'] = [deepcopy(model.graph['contexts'][0])]
        if name == TASK_ID:
            indexed = json.loads(user)['task']['existing']
            assert len(indexed['actions']) == 3 and len(indexed['contexts']) == 1
            context = deepcopy(model.graph['contexts'][1])
            context['support'][0].update(evidence_ids=['EV-3', 'EV-4'],
                reason='Lee acknowledged receipt and later held an internal briefing on the restriction.')
            response.update(contexts=[context], evidence=[
                {key: e[key] for key in ('evidence_id', 'sample_id', 'quote')}
                for e in model.graph['evidence'] if e['evidence_id'] in ('EV-3', 'EV-4')])
        return response

    state = run_event(payload, tmp_path, model=respond, stop_after_organization=True)
    assert state['corpus_supplement']['status'] == 'processed'
    snapshot = json.loads((tmp_path / state['organization_snapshot']).read_text())['snapshot']
    facts = snapshot['facts']
    assert {a['name'] for a in facts['actions']} == {a['name'] for a in model.graph['actions']}
    assert {c['description'] for c in facts['contexts']} == {c['description'] for c in model.graph['contexts']}
    belief = next(c for c in facts['contexts'] if c['perspective'] == 'belief')
    ids = set(belief['support'][0]['evidence_ids'])
    assert {e['sample_id'] for e in facts['evidence'] if e['evidence_id'] in ids} == {'SAMPLE-1', 'SAMPLE-2'}
    assert model.calls.count(TASK_ID) == 1


class CorpusModel(SyntheticEventModel):
    def __init__(self, invalid=False):
        super().__init__()
        self.supplements = []
        self.invalid = invalid

    def __call__(self, system, user, name):
        if name != TASK_ID:
            return super().__call__(system, user, name)
        task = json.loads(user)['task']
        self.supplements.append(task)
        if self.invalid:
            return {'read_requests': [{'tool': 'search', 'query': 'extra'}]}
        record = task['existing']['actions'][0]
        document = task['documents'][0]
        return dict(entities=[], actions=[], contexts=[], relation_candidates=[], evidence=[], pending=[],
                    support_additions=[dict(collection='actions', object_id=record['action_id'],
                                            target='/description', mode='A', reason='Second reading of the passage.',
                                            sample_id=document['sample_id'], quote=document['text'])])


@pytest.mark.parametrize('invalid', [False, True])
def test_fresh_full_corpus_run_preserves_quotations_and_one_call_on_resume(tmp_path, payload, invalid):
    payload['user_query']['extras']['source_registry']['SRC-1']['published_at'] = '2020-02-01'
    model = CorpusModel(invalid)
    state = run_event(payload, tmp_path, dict(max_calls=30), model=model)
    assert state['execution_status'] == 'finished'
    assert state['corpus_supplement']['status'] == ('invalid_response' if invalid else 'processed')
    assert [d['text'] for d in model.supplements[0]['documents']] == [s['content'] for s in payload['samples']]
    assert model.supplements[0]['documents'][0]['published_at'] == '2020-02-01'
    assert state['coverage'] and all(v['body_status'] == 'processed' for v in state['coverage'])
    call = next(c for c in state['calls'] if c['task_id'] == TASK_ID)
    assert call['reasoning_effort'] == 'high'
    assert all(c['reasoning_effort'] == 'low' for c in state['calls'] if c['task_id'].startswith('extract.'))
    if not invalid:
        assert state['corpus_supplement']['accepted'] == 1
        snapshot = json.loads((tmp_path / state['organization_snapshot']).read_text())['snapshot']
        assert any(c['task_id'] == TASK_ID for c in snapshot['origin']['calls'])
    graph = json.loads((tmp_path / state['output']).read_text())
    resumed = run_event(payload, tmp_path, model=model, resume=True)
    assert len(model.supplements) == 1
    assert len([c for c in resumed['calls'] if c['task_id'] == TASK_ID]) == 1
    assert fingerprint(json.loads((tmp_path / resumed['output']).read_text())) == fingerprint(graph)


def test_opt_out_survives_resume_with_a_legacy_config(tmp_path, payload):
    model = CorpusModel()
    stopped = run_event(payload, tmp_path, dict(full_corpus_supplement=False, max_calls=1), model=model)
    assert stopped['execution_status'] == 'limit'
    # Historical tasks created before the checkbox did not record this key.
    for name in ('config.json', 'state.json'):
        path = tmp_path / name
        saved = json.loads(path.read_text())
        config = saved if name == 'config.json' else saved['config']
        assert config.pop('full_corpus_supplement') is False
        path.write_text(json.dumps(saved))
    resumed = run_event(payload, tmp_path, dict(max_calls=30), model=model, resume=True)
    assert resumed['result_status'] == 'draft'
    assert resumed['config']['full_corpus_supplement'] is False
    assert not model.supplements
