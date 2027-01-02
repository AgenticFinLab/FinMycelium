"""Explicit reads must fit with their decisions and survive partial presentation."""

from copy import deepcopy
import json

import pytest

from finmy.search import agent, inspection, memory, retrieval
from test_search_candidate_review import offline
from test_search_presentation_scheduling import original
from test_search_scope_contract import scoped


def context_task(root, **options):
    event = dict(event_name='Orion education', person_name='Ada Vale', scope={'include': 'the vote'})
    return scoped(root, event, research_direction=dict(
        enabled=True, version='v2', question_driven=True, substantive_gain=True,
        context_reset='reflexion', embedding={'enabled': False}), **options)


def read_notice(root, count=35, **options):
    state, tools = context_task(root, max_read_chars=3200, **options)
    blocks = [dict(text=f'Ada Vale approved the Orion program for district "{i}".') for i in range(count)]
    sid, _ = original(tools, 'Orion decision', blocks)
    state.data['feedback'] = tools.read_source(sid, location={'block': 0})
    return state, tools


def projected(state, *, finalize=True):
    before = deepcopy(state.data)
    wire = agent.model_context(agent.context_for(state, finalize=finalize))
    assert state.data == before
    assert len(agent.SYSTEM_PROMPT) + len(wire) <= min(memory.WORKING_TARGET, state.config.max_model_context_chars)
    sent = json.loads(wire)
    rows = list(inspection.context_passages(sent))
    ids = [inspection.passage_id(r['source_id'], r['version'], r) for r in rows]
    assert len(ids) == len(set(ids))
    assert ids == [r['passage_id'] for r in rows] == sent['evidence_review']['required_passage_ids']
    if ids:
        assert 'passage_exclusions' in sent['evidence_review']['response_schema']['required']
    return sent, rows


@pytest.mark.parametrize('finalize', [False, True])
def test_latest_read_uses_spare_space_without_marking_or_duplicating(tmp_path, finalize):
    state, _ = read_notice(tmp_path)
    sent, rows = projected(state, finalize=finalize)
    assert sent['phase'] == ('finalize' if finalize else 'research')
    assert [r['block'] for r in rows] == list(range(35))
    wire = json.dumps(sent)
    assert all(wire.count(json.dumps(r['text'])) == 1 for r in rows)
    assert len(inspection.unpresented_passages(state)) == len(rows)
    assert not inspection.pending_passages(state)
    inspection.accept_presentation(state, sent)
    assert not inspection.unpresented_passages(state)
    assert len(inspection.pending_passages(state)) == len(rows)
    assert not state.data.get('priority_passages')


@pytest.mark.parametrize('stale', [False, True])
def test_old_reads_use_the_ordinary_allowance(tmp_path, stale):
    state, _ = read_notice(tmp_path)
    feedback = state.data['feedback']
    state.data['feedback'] = dict(feedback, version='obsolete') if stale else {}
    _, rows = projected(state)
    assert 0 < len(rows) < len(feedback['spans'])
    assert all(r['version'] == feedback['version'] for r in rows)


def test_output_budget_pages_decisions_without_skipping_or_repeating_ranges(tmp_path):
    state, _ = read_notice(tmp_path, generation_config={'max_tokens': 1024})
    spans = state.data['feedback']['spans']
    shown = []
    for _ in range(len(spans)):
        page, rows = projected(state)
        # 3/4 of 1,024 output tokens at 128 tokens per decision.
        assert 0 < len(rows) <= 6
        shown.extend((r['block'], r['text']) for r in rows)
        inspection.accept_presentation(state, page)
        inspection.commit_evidence(state, dict(
            passage_exclusions={r['passage_id']: 'Background only.' for r in rows}))
        if not inspection.unpresented_passages(state):
            break
    assert shown == [(s['block'], s['text']) for s in spans]
    assert not inspection.unpresented_passages(state)
    assert not inspection.pending_passages(state)


def test_latest_and_backlog_share_a_single_decision_budget(tmp_path):
    state, tools = read_notice(tmp_path, generation_config={'max_new_tokens': 1024})
    sid, _ = original(tools, 'Latest note', [dict(text='The council approved the amendment.')])
    state.data['feedback'] = tools.read_source(sid, location={'block': 0})
    page, rows = projected(state)
    assert any(r['source_id'] == sid for r in rows)
    assert len(rows) <= 6
    inspection.accept_presentation(state, page)
    assert len(inspection.unpresented_passages(state)) >= 36 - len(rows)


@pytest.mark.parametrize('ceiling', ['soft', 'hard'])
def test_tight_serialized_budget_retains_exact_unshown_suffix(tmp_path, monkeypatch, ceiling):
    state, _ = read_notice(tmp_path, generation_config={'max_completion_tokens': 16384})
    full, rows = projected(state)
    assert len(rows) == 35
    limit = len(agent.SYSTEM_PROMPT) + len(agent.model_context(full)) - 1800
    if ceiling == 'soft':
        monkeypatch.setattr(memory, 'WORKING_TARGET', limit)
    else:
        state.config.max_model_context_chars = limit
    page, part = projected(state)
    assert 0 < len(part) < len(rows)
    inspection.accept_presentation(state, page)
    unseen = inspection.unpresented_passages(state)
    assert unseen
    for span in state.data['feedback']['spans']:
        intervals = [(r['start'], r['end']) for r in part + unseen if r['block'] == span['block']]
        cursor = span['start']
        for start, end in intervals:
            assert start == cursor < end
            cursor = end
        assert cursor == span['end']


def test_cached_prefix_deduplicates_by_location_and_preserves_other_sources(tmp_path, monkeypatch):
    state, tools = read_notice(tmp_path, count=1)
    feedback = state.data['feedback']
    prefix = feedback['spans'][0]
    other, doc = original(tools, 'Other notice', [dict(text=prefix['text'])])
    candidate = dict(source_id=feedback['source_id'], version=feedback['version'],
                     spans=[prefix], reading_status='cached_unread')
    candidates = [candidate, dict(candidate, source_id=other, version=doc['version'])]
    monkeypatch.setattr(retrieval, 'cached_candidates', lambda *a, **k: candidates)
    _, rows = projected(state, finalize=False)
    assert [r['source_id'] for r in rows] == [feedback['source_id'], other]
    assert 'passage_id' not in prefix


def test_cache_omits_contained_prefix_but_keeps_unread_main_span(tmp_path, monkeypatch):
    state, tools = context_task(tmp_path, max_read_chars=180)
    body, tail = 'District vote. ' * 12, 'The amendment passed.'
    sid, doc = original(tools, 'Council notice', [dict(text=body), dict(text=tail)])
    state.data['feedback'] = tools.read_source(sid, location={'block': 0})
    candidate = dict(source_id=sid, version=doc['version'], reading_status='cached_unread', spans=[
        dict(block=0, start=0, end=60, text=body[:60]),
        dict(block=1, start=0, end=len(tail), text=tail),
    ])
    monkeypatch.setattr(retrieval, 'cached_candidates', lambda *a, **k: [candidate])
    page, rows = projected(state, finalize=False)
    assert [(r['block'], r['start'], r['end']) for r in rows] == [(0, 0, 180), (1, 0, len(tail))]
    assert inspection.accept_presentation(state, page) == len(tail)


def test_escaped_text_still_delivers_an_exact_prefix_within_budget(tmp_path):
    state, tools = context_task(tmp_path, max_read_chars=3200)
    body = 'First note' + '"\\' * 600
    sid, doc = original(tools, 'Quoted notice', [dict(text=body)])
    ref = dict(source_id=sid, version=doc['version'], block=0, start=0, end=len(body))
    row, = inspection.pending_preview(state, [ref], 500, grouped=True, read_metadata=True)
    assert 0 < row['end'] < len(body)
    assert row['text'] == body[:row['end']]
    assert row['passage_id'] == inspection.passage_id(sid, doc['version'], row)
