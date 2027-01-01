"""Offline checks at the soft target and exact hard boundary, including schema."""
from copy import deepcopy

import pytest

from finmy.search import memory_trace, semantic_memory as sm
from finmy.search.agent import SYSTEM_PROMPT, model_context
from finmy.search.inspection import review_context
from finmy.search.memory import WORKING_TARGET
from finmy.search.topic import POLICY
from test_search_memory import make_context, make_state, project


SYSTEM = len(SYSTEM_PROMPT)


def queue(*texts):
    state = make_state()
    state.config.research_direction = dict(enabled=True, version='v2', question_driven=True)
    state.data['retrieval_plan'] = dict(policy=POLICY)
    state._gain_originals = {}
    rows = []
    for i, text in enumerate(texts):
        sid = f's-{i:04d}'
        state._gain_originals[sid, 'v'] = dict(blocks=[dict(text=text)])
        ref = dict(source_id=sid, version='v', block=0, start=0, end=max(1, len(text)))
        rows.append(dict(id=f'SR-{i}', claim=ref, related=[]))
    state.data['substantive_progress'] = dict(semantic_pending=rows)
    state._rank_trace = []
    state._memory_before = memory_trace.snapshot({})
    return state


def at_size(state, size, **extra):
    ctx = dict(memory_view={}, phase='research', allowed_actions=['search'], pad='')
    ctx.update(extra)
    review_context(state, ctx, model_context, SYSTEM)
    ctx['pad'] = 'x' * (size - SYSTEM - len(model_context(ctx)))
    assert SYSTEM + len(model_context(ctx)) == size
    return ctx


@pytest.mark.parametrize('extra', [{}, {'context_reset': {'mode': 'reflexion'}}, {'phase': 'finalize'}])
def test_reserve_matches_the_first_complete_offer_even_above_soft_target(extra):
    text = '带有"引号"的原文。\n' * 100
    state = queue(text)
    before = deepcopy(state.data)
    raw = make_context(state)
    cost = sm.review_reserve(state, raw, model_context, 50_000)
    assert cost > 2048
    size = WORKING_TARGET + 100
    state.config.max_model_context_chars = size + cost
    ctx = at_size(state, size, **extra)
    out = sm.enrich_context(state, ctx, model_context, SYSTEM)
    assert SYSTEM + len(model_context(out)) == size + cost
    assert sm.offered_review_ids(out) == ('SR-0',)
    assert out['semantic_gain_review']['pending'][0]['original_text'] == text
    review = out['evidence_review']
    assert review['required_semantic_review_ids'] == ['SR-0']
    assert 'semantic_reviews' in review['response_schema']['required']
    assert state.data == before

    state.config.max_model_context_chars -= 1
    out = sm.enrich_context(state, at_size(state, size, **extra), model_context, SYSTEM)
    assert not sm.offered_review_ids(out)
    assert 'semantic_reviews' not in out['evidence_review']['response_schema']['properties']
    assert SYSTEM + len(model_context(out)) <= state.config.max_model_context_chars
    assert memory_trace.report(state, out, model_context(out))['review']['deferred'] == {'SR-0': 'context_limit'}
    assert state.data == before


def test_deferred_rows_do_not_block_later_offers_or_consume_original_allowance(monkeypatch):
    state = queue('', 'z' * 180_000, '原文')
    before = deepcopy(state.data)
    raw = make_context(state)
    monkeypatch.setattr(sm, '_rank_gains', lambda *_: pytest.fail('No ranking in reservation'))
    cost = sm.review_reserve(state, raw, model_context, 10_000)
    assert cost > 0
    hot = project(state, raw, system_chars=SYSTEM)
    assert hot['memory_view']['reserved_chars'] == 18_048 + cost
    review_context(state, hot, model_context, SYSTEM)
    hot = sm.enrich_context(state, hot, model_context, SYSTEM)
    report = memory_trace.report(state, hot, model_context(hot))
    assert report['review']['pending'] == ['SR-2']
    assert report['review']['deferred'] == {'SR-0':'original_unavailable', 'SR-1':'context_limit'}
    assert state.data == before
    state.data['substantive_progress']['semantic_pending'].clear()
    assert project(state, raw)['memory_view']['reserved_chars'] == 18_048


def test_small_window_reserves_review_before_optional_catalog_details():
    state = queue('待复核')
    state.config.max_model_context_chars = 40_000
    raw = make_context(state)
    cost = sm.review_reserve(state, raw, model_context, 10_000)
    hot = project(state, raw, max_chars=40_000)
    report = hot['memory_view']
    assert report['reserved_chars'] == 18_048 + cost
    assert report['base_after_chars'] + 18_048 + cost <= 40_000


@pytest.mark.parametrize('length', [5, 50_000])
def test_no_duplicate_verdict_without_complete_prior_original(length):
    state = queue('完整候选原文')
    row = state.data['substantive_progress']['semantic_pending'][0]
    state._gain_originals['old', 'v'] = dict(blocks=[dict(text='a' * length)])
    row['related'] = [dict(gain_id='G-0', evidence=dict(row['claim'], source_id='old', end=50_000))]
    out = sm.enrich_context(state, at_size(state, WORKING_TARGET - 4000), model_context, SYSTEM)
    assert SYSTEM + len(model_context(out)) <= WORKING_TARGET
    assert sm.offered_duplicate_targets(out) == {'SR-0': ()}
    offered = out['semantic_gain_review']['pending'][0]
    assert offered['original_text'] == '完整候选原文'
    if length == 5:
        assert offered['related'][0]['original_unavailable']
    else:
        assert offered['prior_originals_omitted_for_budget']
