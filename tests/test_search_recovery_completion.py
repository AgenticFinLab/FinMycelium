"""Inspecting a recovery candidate does not resolve the underlying question."""
from copy import deepcopy
import json

import pytest

from finmy.search.agent import execute_action
from finmy.search.inspection import accept_presentation
from finmy.search.review import record_checks, recovery_steps, source_recovery_gaps
from finmy.search.state import SearchState
from finmy.search.tools import SearchTools
from finmy.search.topic import plan_for
from test_search_candidate_review import finish, offline, saved
from test_search_source_recovery import action_for, failed_case


QUESTION = 'What does the Orion annual report say about committee approval?'
BODY = 'Orion annual report: Ada Vale approved the committee mandate. Other background follows.'


def prepared_case(tmp_path, *, status='missing', count=1):
    state, tools, kept, failed = failed_case(tmp_path)
    tools.sources.can_complete_partial = False
    tools.transport = lambda *args: {'results': []}
    record_checks(state, [dict(question=QUESTION, status=status, source_ids=[],
                              detail='The committee approval remains unresolved.')])
    state.data['actions'] = [dict(action='read_source', source=failed, question=QUESTION)]
    for index in range(count):
        saved(tools, 'candidate-' + str(index), BODY + ' Edition ' + str(index) + '.')
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    assert step['remedy'] == 'read_source'
    return state, tools, kept, failed, step


def supporting_check(sid, read, *, alias=False):
    span = read['spans'][0]
    check = dict(question='Which committee mandate did Ada Vale approve?' if alias else QUESTION,
                 status='supported', source_ids=[sid], detail='The original identifies the approval.',
                 evidence=[dict(source_id=sid, version=read['version'],
                                **{key: span[key] for key in ('block', 'start', 'end')})])
    if alias:
        check['replaces'] = [QUESTION]
    return check


@pytest.mark.parametrize('status', ['missing', 'planned', 'conflicting'])
def test_inspected_candidate_retains_gap_and_advances_without_replay(tmp_path, status):
    state, tools, _, _, step = prepared_case(tmp_path, status=status, count=2)
    first = step['source']
    execute_action(state, tools, action_for(step))
    case = state.data['source_recovery']['cases'][0]
    assert source_recovery_gaps(state)
    assert case['status'] != 'completed'
    next_step, = recovery_steps(state)
    assert next_step['remedy'] == 'read_source' and next_step['source'] != first
    execute_action(state, tools, action_for(next_step))
    search_step, = recovery_steps(state)
    assert search_step['remedy'] == 'search'
    assert len(case['read_attempts']) == 2 and not case['search_attempts']
    execute_action(state, tools, action_for(search_step))
    assert len(case['search_attempts']) == 1
    assert not recovery_steps(state) and source_recovery_gaps(state)
    assert state.data['fact_checks'][0]['status'] == status


@pytest.mark.parametrize('method', ['unassociated_read', 'presentation', 'exclusion'])
def test_shared_candidate_does_not_complete_other_failed_source_cases(tmp_path, method):
    state, tools, kept, _ = failed_case(tmp_path)
    other_url = 'https://example.org/second-annual-report'
    other = tools.sources.register(other_url, title='Orion annual report 2020')
    state.data['task']['seed_urls'].append(other_url)
    assert tools.read_source(other)['status'] == 'fetch_failed'
    tools.sources.can_complete_partial = False
    sid, doc = saved(tools, 'shared-candidate', BODY)
    execute_action(state, tools, finish([kept]))
    cases = state.data['source_recovery']['cases']
    assert len(cases) == 2 and all(c['candidates'][0]['source_id'] == sid for c in cases)

    if method == 'unassociated_read':
        execute_action(state, tools, dict(action='read_source', source=sid,
                                         location=dict(block=0, offset=0)))
    else:
        state.data['retrieval_plan'] = plan_for(state.data['task'])
        text = doc['blocks'][0]['text']
        accept_presentation(state, dict(cached_evidence=[dict(source_id=sid,
            version=doc['version'], spans=[dict(block=0, start=0, end=len(text), text=text)])]))
        if method == 'exclusion':
            decisions = {key: 'Background does not answer either failed original.'
                         for key in state.data['passage_reviews']}
            execute_action(state, tools, finish([kept], passage_exclusions=decisions))
    assert all(not c['read_attempts'] for c in cases)
    assert len(source_recovery_gaps(state)) == 2
    steps = recovery_steps(state)
    assert len(steps) == 2 and all(s['remedy'] == 'search' for s in steps)


@pytest.mark.parametrize('evidence_kind', ['absent', 'empty', 'old_version', 'invalid_range'])
def test_supported_label_without_valid_current_location_does_not_resolve(tmp_path, evidence_kind):
    state, tools, _, _, step = prepared_case(tmp_path)
    read = execute_action(state, tools, action_for(step))
    check = supporting_check(step['source'], read)
    if evidence_kind == 'absent':
        check.pop('evidence')
    elif evidence_kind == 'empty':
        check['evidence'] = []
    elif evidence_kind == 'old_version':
        check['evidence'][0]['version'] = '0' * 64
    else:
        check['evidence'][0]['end'] += 1000
    record_checks(state, [check], mark_support=True)
    assert source_recovery_gaps(state)
    assert recovery_steps(state)[0]['remedy'] == 'search'


@pytest.mark.parametrize('alias', [False, True])
def test_valid_located_support_resolves_linked_question(tmp_path, alias):
    state, tools, _, failed, step = prepared_case(tmp_path)
    read = execute_action(state, tools, action_for(step))
    record_checks(state, [supporting_check(step['source'], read, alias=alias)], mark_support=True)
    assert not recovery_steps(state) and not source_recovery_gaps(state)
    assert state.data['sources'][failed]['status'] == 'fetch_failed'


def test_kept_support_wins_over_container_exclusion(tmp_path):
    state, tools, kept, _, step = prepared_case(tmp_path)
    read = execute_action(state, tools, action_for(step))
    sid = step['source']
    state.data['retrieval_plan'] = plan_for(state.data['task'])
    accept_presentation(state, dict(cached_evidence=[dict(source_id=sid,
        version=read['version'], spans=read['spans'])]))
    check = supporting_check(sid, read)
    check['evidence'][0]['end'] = read['spans'][0]['text'].index('.') + 1
    record_checks(state, [check], mark_support=True)
    exclusions = {key: 'The unkept remainder is background.' for key in state.data['passage_reviews']}
    execute_action(state, tools, finish([kept, sid], passage_exclusions=exclusions))
    assert not source_recovery_gaps(state)
    assert state.data['fact_checks'][0]['status'] == 'supported'


def test_exhausted_legacy_completed_checkpoint_keeps_gap_and_allowances(tmp_path):
    state, _, kept, _ = failed_case(tmp_path)
    tools = SearchTools(state, transport=lambda *args: {'results': [dict(
        url='https://example.org/result-' + str(i), title='Orion annual report 2020',
        text=BODY + ' Edition ' + str(i) + '.') for i in range(3)]})
    tools.sources.can_complete_partial = False
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    execute_action(state, tools, action_for(step))
    recovery = state.data['source_recovery']
    case = recovery['cases'][0]
    assert len(case['candidates']) == 3
    for candidate in list(case['candidates']):
        target = candidate['ranges'][0]
        execute_action(state, tools, dict(action='read_source', source=candidate['source_id'],
            location=dict(block=target['block'], offset=target['start']), gap=case['gap']))
    assert len(case['read_attempts']) == 3 and len(case['search_attempts']) == 1
    case['status'] = 'completed'  # Checkpoints from the former read-equals-complete implementation.
    state.data['usage']['model'] = recovery['started_call'] + 6
    before = deepcopy(recovery)
    state.save()
    resumed = SearchState(tmp_path, 'case')
    assert not recovery_steps(resumed)
    assert source_recovery_gaps(resumed)
    assert resumed.data['source_recovery'] == before
    execute_action(resumed, SearchTools(resumed), finish([kept]))
    selection = json.loads((resumed.run_dir / 'selection.json').read_text())
    assert any(gap.startswith('Source recovery ') for gap in selection['gaps'])
    assert resumed.data['stop_reason'] == 'low_gain'
    assert resumed.data['source_recovery'] == before


@pytest.mark.parametrize('linked_question', [False, True])
def test_original_seed_recovery_only_resolves_unlinked_access_gap(tmp_path, linked_question):
    state, tools, kept, failed = failed_case(tmp_path)
    if linked_question:
        record_checks(state, [dict(question=QUESTION, status='missing', source_ids=[],
                                  detail='The committee approval remains unresolved.')])
        state.data['actions'] = [dict(action='read_source', source=failed, question=QUESTION)]
    execute_action(state, tools, finish([kept]))
    assert source_recovery_gaps(state)
    tools.sources.save_raw(failed, BODY.encode(), 'txt')
    assert tools.read_source(failed)['spans']
    assert bool(source_recovery_gaps(state)) == linked_question
    assert state.data.get('fact_checks', []) == ([] if not linked_question else [
        dict(question=QUESTION, status='missing', source_ids=[],
             detail='The committee approval remains unresolved.')])
