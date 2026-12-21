"""Frozen failure cases plus deterministic tool fixtures; no live research claims."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from finmy.search.agent import context_for, prepare_context, execute_action
from finmy.search.control import SearchController
from finmy.search.evidence import record_passages
from finmy.search.handoff import prepare_complete_sources, derive_input, save_handoff, assemble
from finmy.search.review import record_checks, prepare_source_recovery, recovery_steps, source_recovery_gaps
from finmy.search.scope import coverage, require_ready
from finmy.search.sources import SourceStore
from finmy.search.state import SearchConfig, SearchState, digest
from finmy.search.tools import SearchTools
from finmy.person_epg.input import freeze_search_input
from test_search_candidate_review import offline, finish
from test_search_source_recovery import action_for


CASES = json.loads((Path(__file__).parent / 'fixtures/search_scope_failures.json').read_text())['events']


def scoped(tmp_path, event=None, *, core_questions=None, **options):
    event = deepcopy(event or CASES[-1]['event'])
    task = dict(target_type='event', target_name=event['event_name'], query_text=event['event_name'],
        catalog=dict(event, kind='person_event', event_dir='person-epg/test-event'),
        research_scope=event['scope'], scope_confirmation={'scope_sha256': digest(event['scope'])})
    if core_questions:
        task['core_questions'] = core_questions
    config = dict(retrieval={'mode':'bm25'}, allow_network=False, max_model_calls=30,
                  research_direction={'enabled':False})
    config.update(options)
    state = SearchState(tmp_path, 'case', task=task, config=SearchConfig(**config))
    tools = SearchTools(state, fetcher=lambda _: pytest.fail('Use saved originals'))
    tools.sources.can_complete_partial = False
    return state, tools


def original(tools, url, text, *, page=None, read=True):
    sid = tools.sources.register(url)
    block = dict(text=text, **({'page':page} if page else {}))
    doc = tools.sources.save_raw(sid, text.encode(), 'txt', parsed=dict(status='success', blocks=[block]))
    ref = dict(source_id=sid, version=doc['version'], block=0, start=0, end=len(text))
    if read:
        tools.read_source(sid, location={'block':0})
        record_passages(tools.state, [ref])
    return sid, ref


def support(state, question, ref, *, replaces=None):
    check = dict(question=question, status='supported', source_ids=[ref['source_id']],
                 evidence=[ref], detail='Reviewed support in the supplied original.')
    if replaces:
        check['replaces'] = replaces
    record_checks(state, [check], mark_support=True)
    assert not state.data['evidence_feedback']['fact_checks']['rejected']


def handoff(state, ids, *, budget=None):
    _, complete = prepare_complete_sources(state, ids, reason='supported')
    payload, selection = derive_input(state, complete, max_chars=budget)
    save_handoff(state, complete, payload, selection)
    state.data['status'] = 'finished' if selection['reason'] != 'insufficient' else 'insufficient'
    state.save()
    return payload, selection


@pytest.mark.parametrize('case', CASES, ids=lambda c:c['event']['event_id'])
def test_confirmed_scope_starts_as_questions_not_evidence(tmp_path, case):
    state, _ = scoped(tmp_path, case['event'])
    report = coverage(state)
    assert report and not report['ready']
    assert all(c['status'] == 'missing' and not c['evidence'] for c in state.data['fact_checks'])
    assert state.data['usage'] == {'model':0, 'search':0}
    contract = deepcopy(state.data['scope_contract'])
    state.save()
    resumed = SearchState(tmp_path, 'case')
    assert resumed.data['scope_contract'] == contract
    assert resumed.data['fact_checks'] == state.data['fact_checks']
    assert context_for(resumed)['next_research_steps']


def test_e0026_membership_and_aggregate_giving_do_not_complete_scope(tmp_path):
    case = CASES[-1]
    state, tools = scoped(tmp_path)
    ids, membership = [], None
    for sample in case['samples']:
        # These are the exact saved excerpts, not newly fetched account pages.
        url = sample['content'].splitlines()[1]
        text = sample['content'].split('Retrieved at:', 1)[1].split('\n', 1)[1]
        sid, ref = original(tools, url, text)
        ids.append(sid)
        if sample['raw_data_id'] == '311e3d524b3875d1edb85de6':
            membership = ref
    personal = state.data['scope_contract']['requirements'][-1]['question']
    support(state, personal, membership)
    payload, selection = handoff(state, ids)
    assert selection['reason'] == 'insufficient'
    assert not selection['scope_coverage']['ready']
    assert any('£25,000' in s['content'] for s in payload['samples'])
    assert any('documented payments' in r['question'] and r['status'] == 'missing'
               for r in selection['scope_coverage']['requirements'])
    with pytest.raises(ValueError, match='核心范围证据尚未交付'):
        freeze_search_input(SearchController(tmp_path), 'case', confirmed=True)
    selection['scope_coverage']['ready'] = True
    with pytest.raises(ValueError, match='核心范围证据尚未交付'):
        require_ready(state, selection, payload)  # Recompute; do not trust a saved flag.


def test_independent_obligations_survive_direct_and_transitive_question_merges(tmp_path):
    state, tools = scoped(tmp_path)
    _, ref = original(tools, 'https://example.org/roster', 'Howard Marks is a committee member.')
    event, person = [r['question'] for r in state.data['scope_contract']['requirements'] if r['required']]
    support(state, 'Which membership is documented?', ref, replaces=[person])
    for other in (person, 'Which membership is documented?'):
        row = dict(question='Which role is listed?', status='supported', detail='Membership only.',
                   evidence=[ref], source_ids=[ref['source_id']], replaces=[event, other])
        record_checks(state, [row], mark_support=True)
        assert state.data['evidence_feedback']['fact_checks']['rejected']
        assert not coverage(state)['ready']
    # An ambiguous row saved by an earlier version must also fail the delivery check.
    stale = dict(row, replaces=[event, person])
    assert not coverage(state, checks=[stale])['ready']


def test_legacy_handoff_does_not_change_on_read_or_gain_approval_without_receipt(tmp_path):
    state, tools = scoped(tmp_path)
    _, ref = original(tools, 'https://example.org/roster', 'A school committee existed.')
    state.data.pop('scope_contract')
    state.data.pop('fact_checks')
    assemble(state, [ref], reason='low_gain')
    state.data['status'] = 'finished'
    state.save()
    original_run = (state.run_dir/'run.json').read_bytes()
    ctrl = SearchController(tmp_path)
    with pytest.raises(ValueError, match='旧版交接'):
        freeze_search_input(ctrl, 'case', confirmed=True)
    assert (state.run_dir/'run.json').read_bytes() == original_run


def test_later_fact_checks_cannot_upgrade_a_frozen_selection(tmp_path):
    state, tools = scoped(tmp_path)
    sid, ref = original(tools, 'https://example.org/letter', 'Howard Marks pledged funding.')
    event, person = [r['question'] for r in state.data['scope_contract']['requirements'] if r['required']]
    support(state, event, ref)
    payload, selection = handoff(state, [sid])
    support(state, person, ref)
    assert coverage(state)['ready']
    with pytest.raises(ValueError, match='核心范围证据尚未交付'):
        require_ready(state, selection, payload)
    # Older span selections saved their judgments inside the coverage report.
    selection.pop('fact_checks')
    with pytest.raises(ValueError, match='核心范围证据尚未交付'):
        require_ready(state, selection, payload)


def test_saving_manual_preview_keeps_missing_core_insufficient(tmp_path):
    from finmy.workbench.search_bridge import save_preview
    state, tools = scoped(tmp_path)
    sid, _ = original(tools, 'https://example.org/committee', 'The school formed a committee.')
    _, complete = prepare_complete_sources(state, [sid], reason='manual_preview')
    ctrl = SearchController(tmp_path)
    payload = save_preview(ctrl, 'case', complete, 10000)
    assert payload['samples']
    assert ctrl.inspect('case')['status'] == 'insufficient'
    with pytest.raises(ValueError, match='核心范围证据尚未交付'):
        freeze_search_input(ctrl, 'case', confirmed=True)


def test_e0005_same_archive_title_is_not_document_identity(tmp_path):
    case = CASES[1]
    sample = case['samples'][0]['content']
    wrong_url = sample.splitlines()[1]
    question = 'What does archive 30484412 page 156 establish about Fund IIIb?'
    target = dict(url=wrong_url.replace('30484915', '30484412'), page=156)
    state, tools = scoped(tmp_path, case['event'], core_questions=[dict(question=question, target=target)])
    _, ref = original(tools, wrong_url, sample.split('Retrieved at:',1)[1].split('\n',1)[1], page=1)
    support(state, question, ref)
    row = coverage(state)['requirements'][-1]
    assert row['status'] == 'missing' and 'document/page' in row['detail']
    # Same file but wrong page must also fail. These next sources are synthetic.
    _, ref = original(tools, target['url'], 'Synthetic Fund IIIb target page.', page=155)
    support(state, question, ref)
    assert coverage(state)['requirements'][-1]['status'] == 'missing'
    sid = ref['source_id']
    doc = tools.sources.save_raw(sid, b'synthetic corrected page', 'txt', parsed=dict(status='success',
        blocks=[dict(text='Synthetic Fund IIIb target page.', page=156)]))
    tools.read_source(sid, location={'block':0})
    ref['version'] = doc['version']
    support(state, question, ref)
    assert coverage(state)['requirements'][-1]['status'] == 'supported'


def test_core_evidence_must_survive_budget_and_actual_frozen_input(tmp_path):
    event = deepcopy(CASES[-1]['event'])
    event.update(event_name='Orion approval', person_name='Ada Vale')
    event['scope']['include'] = 'Approval'
    state, tools = scoped(tmp_path, event)
    sid, ref = original(tools, 'https://example.org/original', 'Ada Vale approved the Orion endowment plan.')
    names = [r['question'] for r in state.data['scope_contract']['requirements'] if r['required']]
    support(state, 'What did Ada approve?', ref, replaces=[names[0]])
    support(state, names[1], ref)
    assert coverage(state)['ready']
    _, small = handoff(state, [sid], budget=20)
    assert not small['scope_coverage']['ready'] and small['reason'] == 'insufficient'
    # Delivery failure must not destroy the research ledger used for reassembly.
    assert coverage(state)['ready']
    payload, selection = handoff(state, [sid], budget=10000)
    assert selection['scope_coverage']['ready']
    assert any(g.startswith('Secondary question:') for g in selection['gaps'])
    frozen, provenance = freeze_search_input(SearchController(tmp_path), 'case', confirmed=True)
    assert 'Ada Vale approved' in frozen['samples'][0]['content']
    assert provenance['scope_coverage']['ready']
    corrupt = deepcopy(payload)
    corrupt['samples'][0]['content'] = 'Unrelated source content.'
    with pytest.raises(ValueError, match='核心范围证据尚未交付'):
        require_ready(state, selection, corrupt)
    # Legacy explicit spans use the same scope gate.
    assemble(state, [ref], reason='supported')
    assert json.loads((state.run_dir/'selection.json').read_text())['scope_coverage']['ready']


def test_unread_seed_reopens_saved_soft_stop_and_window_cannot_reset(tmp_path):
    state, tools = scoped(tmp_path)
    url = 'https://example.org/unread-biography'
    sid, _ = original(tools, url, 'Howard Marks serves on the school investment committee.', read=False)
    state.data['task']['seed_urls'] = [url]
    state.data['finalization_trigger'] = 'substantive_stall'
    ctx = prepare_context(state, tools)
    assert ctx['phase'] == 'research' and not state.data.get('finalization_trigger')
    assert any(s.get('source') == sid for s in ctx['source_recovery']['next_steps'])
    started = state.data['source_recovery']['started_call']
    state.data['usage']['model'] = started + 6
    assert not recovery_steps(state)
    state.save()
    resumed = SearchState(tmp_path, 'case')
    prepare_source_recovery(resumed)
    assert resumed.data['source_recovery']['started_call'] == started
    assert not recovery_steps(resumed) and source_recovery_gaps(resumed)


def test_core_gap_without_cache_gets_bounded_targeted_search(tmp_path):
    state, _ = scoped(tmp_path)
    tools = SearchTools(state, transport=lambda *args: {'results':[]})
    state.config.allow_network = True
    prepare_source_recovery(state)
    step = recovery_steps(state)[0]
    assert step['remedy'] == 'search' and step['question'] in state.data['fact_checks'][0]['question']
    execute_action(state, tools, action_for(step))
    case = state.data['source_recovery']['cases'][0]
    assert len(case['search_attempts']) == 1 and source_recovery_gaps(state)
    assert not any(s['case_id'] == step['case_id'] for s in recovery_steps(state))
    assert not coverage(state)['ready']


def test_fully_read_prefix_still_offers_pending_ocr(tmp_path, monkeypatch):
    state, tools = scoped(tmp_path)
    url = 'https://example.org/scanned-accounts.pdf'
    sid, _ = original(tools, url, 'The school has an endowment fund.')
    state.data['task']['seed_urls'] = [url]
    # Actual PDF page continuation is covered by test_search_pdf_ocr_resume;
    # this isolates its admission into question-linked recovery after all text was read.
    monkeypatch.setattr(SourceStore, 'can_resume_pdf', lambda self, found: found == sid)
    prepare_source_recovery(state)
    steps = recovery_steps(state)
    assert steps and steps[0]['source'] == sid and steps[0]['remedy'] == 'read_source'
    assert 'OCR' in steps[0]['reason'] and not steps[0]['ranges']
    assert state.data['usage'] == {'model':0, 'search':0}
    assert source_recovery_gaps(state)


def test_core_citation_is_prioritized_over_other_citations(tmp_path):
    event = deepcopy(CASES[-1]['event'])
    event.update(event_name='Orion approval', person_name='Ada Vale')
    event['scope']['include'] = 'Approval'
    state, tools = scoped(tmp_path, event)
    ids = [original(tools, 'https://example.org/'+name, text) for name, text in [
        ('a', 'The school anniversary was marked by a reception.' * 8),
        ('b', 'Ada Vale approved the Orion endowment plan.')]]
    sid, ref = ids[1]
    names = [r['question'] for r in state.data['scope_contract']['requirements'] if r['required']]
    support(state, 'What did Ada approve?', ref, replaces=[names[0]])
    support(state, names[1], ref)
    support(state, 'How was the anniversary marked?', ids[0][1])
    _, complete = prepare_complete_sources(state, [s for s, _ in ids], reason='supported')
    # Enough for either citation, but not both. Suppress optional reading context
    # here so the test specifically measures marked evidence allocation.
    complete.pop('context_selection', None)
    complete['complete_id'] = digest({k:v for k,v in complete.items() if k != 'complete_id'})
    payload, selection = derive_input(state, complete, max_chars=700)
    assert selection['scope_coverage']['ready']
    assert any(s['raw_data_id'] == sid for s in payload['samples'])
    assert len(selection['selected']) == 1


def test_scoped_dispute_gets_one_review_with_queued_material_and_remains_a_gap(tmp_path):
    from finmy.search.review import review_before_finish
    state, tools = scoped(tmp_path)
    sid, cited = original(tools, 'https://example.org/letter', 'Howard Marks discussed a donation.')
    other, _ = original(tools, 'https://example.org/other', 'A separate appendix.', read=False)
    tools.read_source(other)
    for r in state.data['scope_contract']['requirements']:
        support(state, r['question'], cited)
    question = 'Who made the donation?'
    record_checks(state, [dict(question=question, status='conflicting', source_ids=[sid],
                               detail='The host and the speaker disagree.', evidence=[cited])])
    first = execute_action(state, tools, finish([sid]))
    assert first['kind'] == 'finish_gap_review' and question in first['gaps']
    context = context_for(state)
    assert 'who decided' in context['feedback']['hint']
    assert any(r['source_id'] == sid for r in context['saved_gap_evidence'])
    assert any(s.get('read_evidence') for s in context['sources'] if s['source_id'] == other)
    assert review_before_finish(state, []) is None
    execute_action(state, tools, finish([sid]))
    selection = json.loads((state.run_dir / 'selection.json').read_text())
    assert any(question in gap and 'conflicting' in gap for gap in selection['gaps'])
    assert selection['reason'] == 'low_gain'
    assert state.data['usage'] == {'model': 0, 'search': 0}


def test_scoped_stop_does_not_spend_another_call_for_classification_or_hard_limit(tmp_path):
    from finmy.search.review import review_before_finish
    state, tools = scoped(tmp_path)
    _, cited = original(tools, 'https://example.org/letter', 'Howard Marks discussed a donation.')
    state.data['substantive_progress'] = dict(unclassified_ranges=[cited])
    assert review_before_finish(state, []) is None
    state.data['fact_checks'][0]['status'] = 'conflicting'
    state.data['finalization_trigger'] = 'model_call_budget'
    assert review_before_finish(state, []) is None


def test_unclassified_marks_do_not_reopen_soft_stop_or_reserve(tmp_path):
    options = dict(enabled=True, version='v2', substantive_gain=True, embedding={'enabled':False})
    state, tools = scoped(tmp_path, research_direction=options)
    sid, ref = original(tools, 'https://example.org/unclassified', 'Ada Vale approved the plan.')
    state.data['substantive_progress'] = dict(consecutive_no_gain=6, history=[], pending_rounds=1,
                                            unclassified_ranges=[ref])
    # Classification can ride on the finish call without another research round.
    state.data['source_recovery'] = dict(started_call=-10, cases=[])
    state.data['finalization_trigger'] = 'substantive_stall'
    assert prepare_context(state, tools)['phase'] == 'finalize'
    assert state.data.pop('finalization_trigger') == 'substantive_stall'
    state.data['usage']['model'] = state.config.max_model_calls - 1
    ctx = prepare_context(state, tools)
    assert ctx['phase'] == 'finalize' and ctx['finalization_reason'] == 'model_call_budget'
