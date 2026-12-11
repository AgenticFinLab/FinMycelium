"""Source recovery uses ordinary actions, receipts and the existing budgets."""
from copy import deepcopy

import pytest

from finmy.search.agent import context_for, execute_action, prepare_context, run_agent
from finmy.search.evidence import record_passages
from finmy.search.review import recovery_steps, source_recovery_gaps
from finmy.search.state import SearchState
from finmy.search.tools import SearchTools
from test_search_candidate_review import setup, saved, finish, offline


SEED = 'https://example.org/annual-report'


def failed_case(tmp_path, **options):
    options.setdefault('providers', ['exa'])
    state, tools = setup(tmp_path, **options)
    kept, _ = saved(tools, 'kept', 'Ada Vale approved the Orion program.', read=True)
    state.data['task']['seed_urls'] = [SEED]
    sid = tools.sources.register(SEED, title='Orion annual report 2020')
    def denied(url):
        raise PermissionError('Synthetic denial')
    tools = SearchTools(state, fetcher=denied)
    assert tools.read_source(sid)['status'] == 'fetch_failed'
    return state, tools, kept, sid


def action_for(step):
    action = dict(action=step['remedy'])
    for key in ('source', 'location', 'question', 'gap'):
        if key in step:
            action[key] = step[key]
    if action['action'] == 'search':
        action['query'] = 'Orion annual report 2020 original'
    return action


def test_unavailable_requires_alternative_attempt_and_survives_resume(tmp_path):
    state, tools, kept, failed = failed_case(tmp_path)
    # An earlier search does not settle recovery from a subsequent failed URL.
    state.data['actions'] = [dict(action='search', query='Orion annual report', gap='Find annual report')]
    before = deepcopy(state.data['usage'])
    feedback = execute_action(state, tools, finish([kept]))
    assert feedback['kind'] == 'source_recovery_pending'
    assert feedback['next_steps'][0]['remedy'] == 'search'
    assert state.data['usage'] == before
    assert state.data['sources'][failed]['status'] == 'fetch_failed'
    assert not (state.run_dir/'builder_input.json').exists()
    state.save()
    resumed = SearchState(tmp_path, 'case')
    assert recovery_steps(resumed) == feedback['next_steps']
    ledger = deepcopy(resumed.data['source_recovery'])
    context_for(resumed)
    context_for(resumed)
    assert resumed.data['source_recovery'] == ledger


def test_no_results_settles_attempt_without_claiming_support(tmp_path):
    state, _, kept, failed = failed_case(tmp_path)
    calls = []
    def search(*args):
        calls.append(args)
        return {'results': []}
    tools = SearchTools(state, transport=search)
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    execute_action(state, tools, action_for(step))
    assert not recovery_steps(state) and len(calls) == 1
    assert source_recovery_gaps(state)
    execute_action(state, tools, finish([kept]))
    assert state.data['status'] == 'finished' and state.data['stop_reason'] == 'low_gain'
    assert state.data['sources'][failed]['status'] == 'fetch_failed'
    assert not any(c['status'] == 'supported' for c in state.data.get('fact_checks', []))


def test_search_result_must_be_read_and_reviewed(tmp_path):
    state, _, kept, failed = failed_case(tmp_path)
    tools = SearchTools(state, transport=lambda *a: {'results': [dict(
        url='https://example.org/mirror', title='Orion annual report 2020',
        text='Ada Vale chairs the Orion investment committee.')]})
    tools.sources.can_complete_partial = False
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    result = execute_action(state, tools, action_for(step))
    candidate = result['source_ids'][0]
    pending = execute_action(state, tools, finish([kept]))
    assert pending['kind'] == 'source_recovery_pending'
    step = pending['next_steps'][0]
    assert step['remedy'] == 'read_source' and step['source'] == candidate
    read = execute_action(state, tools, action_for(step))
    assert read['spans'] and not recovery_steps(state)
    assert source_recovery_gaps(state)
    assert state.data['source_recovery']['cases'][0]['status'] == 'inspected'
    assert {m['source_id'] for m in state.data['priority_passages']} == {kept}
    # Ordinary original selection remains a separate, explicit operation.
    record_passages(state, [dict(source_id=candidate, **{k:s[k] for k in ('block','start','end')})
                            for s in read['spans']])
    execute_action(state, tools, finish([kept, candidate]))
    assert state.data['sources'][failed]['status'] == 'fetch_failed'
    assert state.data['stop_reason'] == 'low_gain'


@pytest.mark.parametrize('status', ['missing', 'planned', 'conflicting'])
def test_cached_gap_continues_at_full_source_and_search_budgets(tmp_path, status):
    head = 'The Orion program began.'
    state, tools = setup(tmp_path, max_read_sources=1, max_read_chars=100, max_search_requests=1)
    sid = tools.sources.register('https://example.org/committee')
    blocks = [dict(text=head), dict(text='Ada Vale chairs the Orion investment committee.')]
    doc = tools.sources.save_raw(sid, b'committee', 'txt', parsed=dict(status='success', blocks=blocks))
    state.reading(sid)
    state.data['sources'][sid]['read_ranges'] = [dict(version=doc['version'], block=0, start=0, end=len(head))]
    record_passages(state, [dict(source_id=sid, block=0, start=0, end=len(head))])
    state.data['usage']['search'] = state.config.max_search_requests
    state.data['fact_checks'] = [dict(question='Orion investment committee', status=status, source_ids=[], detail='Roster unread.')]
    # The source is already reserved, so a full source budget permits its tail.
    feedback = execute_action(state, tools, finish([sid]))
    assert feedback['kind'] == 'source_recovery_pending'
    step = feedback['next_steps'][0]
    assert step['remedy'] == 'read_source' and step['source'] == sid
    assert step['version'] == doc['version']
    state.config.max_read_chars = 20
    result = execute_action(state, tools, action_for(step))
    assert result['progress']['new_chars'] > 0
    assert recovery_steps(state)  # A budget-clipped prefix has not covered the target.
    for _ in range(2):
        execute_action(state, tools, action_for(recovery_steps(state)[0]))
    assert not recovery_steps(state)
    assert source_recovery_gaps(state)
    assert state.data['usage']['search'] == 1
    assert not any(c['status'] == 'supported' for c in state.data['fact_checks'])


@pytest.mark.parametrize('trigger', ['substantive_stall', 'research_path_stall', 'no_reading_progress'])
def test_saved_soft_stop_can_use_same_recovery_once(tmp_path, trigger):
    state, tools, _, _ = failed_case(tmp_path)
    state.data['finalization_trigger'] = trigger
    context = prepare_context(state, tools)
    assert context['phase'] == 'research' and context['source_recovery']['next_steps']
    assert not state.data.get('finalization_trigger')
    ledger = deepcopy(state.data['source_recovery'])
    state.save()
    resumed = SearchState(tmp_path, 'case')
    prepare_context(resumed, tools)
    assert resumed.data['source_recovery'] == ledger


@pytest.mark.parametrize('limit', ['model', 'context', 'pause'])
def test_hard_limits_never_start_recovery(tmp_path, limit):
    state, tools, kept, _ = failed_case(tmp_path)
    if limit == 'model':
        state.data['usage']['model'] = state.config.max_model_calls-1
    elif limit == 'context':
        state.data['finalization_trigger'] = 'context_limit'
    else:
        (state.root/'pause_requested').touch()
    execute_action(state, tools, finish([kept]))
    assert not state.data.get('source_recovery')


def test_explicit_source_skip_uses_existing_contract(tmp_path):
    state, tools, kept, failed = failed_case(tmp_path)
    execute_action(state, tools, finish([kept], source_lead_decisions={failed: 'Equivalent original already reviewed.'}))
    assert state.data['status'] == 'finished' and not recovery_steps(state)


def test_ignored_recovery_cannot_extend_model_budget_forever(tmp_path):
    state, tools, kept, _ = failed_case(tmp_path, max_model_calls=20)
    run_agent(state, tools, lambda context: finish([kept]))
    assert state.data['status'] == 'finished'
    assert state.data['usage']['model'] <= 8
    assert state.data['stop_reason'] == 'low_gain'
    assert 'source_recovery' in state.data


def test_inspected_candidate_requires_reading_replacement_version(tmp_path):
    state, _, kept, _ = failed_case(tmp_path)
    tools = SearchTools(state, transport=lambda *a: {'results': [dict(
        url='https://example.org/mirror', title='Orion annual report 2020',
        text='Ada Vale chairs the Orion investment committee.')]})
    tools.sources.can_complete_partial = False
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    execute_action(state, tools, action_for(step))
    step = recovery_steps(state)[0]
    read = execute_action(state, tools, action_for(step))
    assert read['spans'] and not recovery_steps(state)
    recovery = state.data['source_recovery']
    case = recovery['cases'][0]
    started_call = recovery['started_call']
    assert len(case['read_attempts']) == 1

    sid = step['source']
    replacement = tools.sources.save_raw(sid, b'revised annual report', 'txt', parsed=dict(
        status='success', blocks=[dict(text='Ada Vale chairs the revised Orion investment committee.')]))
    assert replacement['version'] != read['version']
    assert not any(r['version'] == replacement['version']
                   for r in state.data['sources'][sid].get('read_ranges', []))
    steps = recovery_steps(state)
    assert len(steps) == 1
    assert steps[0]['source'] == sid and steps[0]['version'] == replacement['version']
    assert recovery['started_call'] == started_call and len(case['read_attempts']) == 1
    reread = execute_action(state, tools, action_for(steps[0]))
    assert reread['version'] == replacement['version'] and reread['spans']
    assert len(case['read_attempts']) == 2
    assert not recovery_steps(state) and source_recovery_gaps(state)
    assert case['status'] == 'inspected'


def test_recovery_receipt_matches_relocated_current_version(tmp_path):
    state, tools = setup(tmp_path)
    kept, _ = saved(tools, 'kept', 'The Orion program launched in 2020.', read=True)
    sid = tools.sources.register('https://example.org/committee')
    tools.sources.save_raw(sid, b'old committee roster', 'txt', parsed=dict(status='success', blocks=[
        dict(text='Unrelated introduction.'),
        dict(text='Ada Vale chairs the Orion investment committee.')]))
    state.data['fact_checks'] = [dict(question='Orion investment committee', status='missing',
        source_ids=[], detail='Roster unread.')]
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    assert step['location'] == dict(block=1, offset=0)

    replacement = tools.sources.save_raw(sid, b'new committee roster', 'txt', parsed=dict(
        status='success', blocks=[dict(text='Ada Vale chairs the Orion investment committee, revised roster.')]))
    step = recovery_steps(state)[0]
    assert step['version'] == replacement['version']
    assert step['location'] == dict(block=0, offset=0)
    result = execute_action(state, tools, action_for(step))
    assert result['spans'] and result['version'] == replacement['version']
    case = state.data['source_recovery']['cases'][0]
    assert len(case['read_attempts']) == 1
    assert case['read_attempts'][0]['version'] == replacement['version']
    assert recovery_steps(state)[0]['remedy'] == 'search' and source_recovery_gaps(state)
    assert case['status'] == 'inspected'


@pytest.mark.parametrize('remedy', ['search', 'read_source'])
def test_pending_evidence_does_not_spend_recovery_attempt(tmp_path, remedy):
    from finmy.search.inspection import accept_presentation
    from finmy.search.topic import POLICY

    state, _, kept, _ = failed_case(tmp_path)
    tools = SearchTools(state, transport=lambda *a: {'results': [dict(
        url='https://example.org/mirror', title='Orion annual report 2020',
        text='Ada Vale chairs the Orion investment committee.')]})
    tools.sources.can_complete_partial = False
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    if remedy == 'read_source':
        execute_action(state, tools, action_for(step))
        step = recovery_steps(state)[0]
    assert step['remedy'] == remedy

    # Presentation can require a review before the proposed research action.
    # This deferral must not spend the acquisition allowance or discard leads.
    sid, doc = saved(tools, 'unrelated', 'An unrelated original requiring evidence review.')
    state.data['retrieval_plan'] = dict(policy=POLICY)
    text = doc['blocks'][0]['text']
    accept_presentation(state, dict(cached_evidence=[dict(source_id=sid,
        version=doc['version'], spans=[dict(block=0, start=0, end=len(text), text=text)])]))
    ledger = deepcopy(state.data['source_recovery'])
    usage = deepcopy(state.data['usage'])
    result = execute_action(state, tools, action_for(step))
    assert result['kind'] == 'pending_evidence' and result['operation_deferred']
    assert state.data['usage'] == usage
    assert state.data['source_recovery'] == ledger
    assert recovery_steps(state)[0] == step


@pytest.mark.parametrize('blocked', ['metadata', 'excluded'])
def test_alternative_search_preserves_cached_scope_and_exclusions(tmp_path, blocked):
    state, _, kept, _ = failed_case(tmp_path)
    tools = SearchTools(state, transport=lambda *a: {'results': [dict(
        url='https://example.org/other-original', title='Orion annual report 2020')]})
    sid, doc = saved(tools, 'other-original', 'Unrelated original content.',
                     scope={'entity_id': 'OTHER'} if blocked == 'metadata' else None)
    if blocked == 'metadata':
        state.data['task']['retrieval_constraints'] = {'entity_id': 'FOCAL'}
    else:
        state.data['passage_reviews'] = {'excluded': dict(source_id=sid,
            version=doc['version'], block=0, start=0, end=len(doc['blocks'][0]['text']),
            excluded_reason='Previously reviewed as outside the task.')}
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    result = execute_action(state, tools, action_for(step))
    assert result['source_ids'] == [sid]
    assert not recovery_steps(state)
    assert not state.data['sources'][sid].get('read_ranges')
    assert source_recovery_gaps(state)


@pytest.mark.parametrize('old_block', [0, 1])
def test_partial_expansion_relocates_before_counting_target_as_read(tmp_path, old_block):
    state, _, kept, failed = failed_case(tmp_path)
    question = 'Orion investment committee'
    state.data['fact_checks'] = [dict(question=question, status='missing', source_ids=[], detail='Roster unread.')]
    state.data['actions'] = [dict(action='read_source', source=failed, question=question)]
    original = 'Ada Vale chairs the Orion investment committee.'
    full = 'Introduction.\n\n' + original + '\n\n' + 'Additional annual report disclosures. ' * 8
    tools = SearchTools(state, transport=lambda *a: {'results': [dict(
        url='https://example.org/mirror', title='Orion annual report 2020',
        text=('Introduction.\n\n' if old_block else '') + original)]},
        fetcher=lambda _: (full.encode(), 'txt', 'utf-8'))
    step = execute_action(state, tools, finish([kept]))['next_steps'][0]
    execute_action(state, tools, action_for(step))
    step = recovery_steps(state)[0]
    assert step['location']['block'] == old_block
    result = execute_action(state, tools, action_for(step))
    assert result['version'] != step['version']
    if old_block:
        assert result['kind'] == 'source_version_changed' and not result['spans']
        step = recovery_steps(state)[0]
        assert step['version'] == result['version'] and step['location']['block'] == 1
        result = execute_action(state, tools, action_for(step))
    assert result['spans']
    if old_block:
        # The relocated target is inspected; another unread section can still
        # be offered within the original reading allowance.
        step = recovery_steps(state)[0]
        assert step['remedy'] == 'read_source'
        execute_action(state, tools, action_for(step))
    assert not recovery_steps(state) and source_recovery_gaps(state)
    case = state.data['source_recovery']['cases'][0]
    assert case['status'] == ('failed' if old_block else 'inspected')
    assert len(case['read_attempts']) == 1 + 2 * bool(old_block)
