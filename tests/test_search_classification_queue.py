"""Kept originals share a bounded, optional review with normal agent decisions."""
from copy import deepcopy
import json

import pytest

from finmy.search import classification as queue, research_gain as gain
from finmy.search.agent import context_for, model_context, run_agent
from finmy.search.evidence import record_passages
from finmy.search.finalization import emergency_handoff
from finmy.search.handoff import presentation_counts, presentation_diagnostics
from finmy.search.inspection import accept_presentation, unpresented_passages
from finmy.search.model_transport import ModelIdleTimeout
from finmy.search.state import SearchState
from finmy.search.tools import SearchTools
from test_search_candidate_review import setup, finish, offline
from test_search_presentation_scheduling import original


def marked(tmp_path, n=8, **opts):
    state, tools = setup(tmp_path, research_direction=dict(enabled=True, version='v2',
        substantive_gain=True, embedding={'enabled': False}), **opts)
    blocks = [dict(text=f'Ada approved Orion project number {i}.') for i in range(n)]
    sid, doc = original(tools, 'Orion', blocks)
    refs = [dict(source_id=sid, version=doc['version'], block=i, start=0, end=len(b['text']))
            for i, b in enumerate(blocks)]
    accept_presentation(state, dict(pending_evidence=[dict(r, **b) for r,b in zip(refs, blocks)]))
    assert record_passages(state, refs)['accepted'] == n
    state.save()
    return state, tools, refs


def blocks(items):
    return [r['block'] for r in items]


def test_batch_moves_on_with_normal_calls_and_survives_resume(tmp_path):
    st, tools, refs = marked(tmp_path)
    preview = context_for(st)
    assert blocks(queue.batch(preview)) == [0, 1, 2, 3]
    assert 'substantive_progress' not in st.data
    seen = []

    def model(ctx):
        seen.append(blocks(queue.batch(ctx)))
        assert all(i['original_text'] in model_context(ctx) for i in queue.batch(ctx))
        return dict(action='read_source', source=refs[0]['source_id'], location={'block': 0})

    run_agent(st, tools, model, max_steps=1)
    st = SearchState(tmp_path, 'case')
    record_passages(st, refs)
    run_agent(st, SearchTools(st), model, max_steps=1)
    ledger = st.data['substantive_progress']
    assert seen == [[0, 1, 2, 3], [4, 5, 6, 7]]
    assert st.data['usage']['model'] == 2 and ledger['consecutive_no_gain'] == 2
    assert ledger['pending_rounds'] == 2 and not ledger['unclassified_ranges']
    assert blocks(ledger['deferred_ranges']) == list(range(8))
    assert [d['call'] for d in ledger['deferred_ranges']] == [1]*4 + [2]*4
    assert not queue.batch(context_for(st)) and not gain.gains(st)


def test_valid_invalid_omitted_and_late_explicit_gain(tmp_path):
    st, _, refs = marked(tmp_path, 5)
    st.consume('model')
    offered = queue.batch(context_for(st))
    claims = [dict(refs[0], kind='new', detail='Project zero approved.'),
              dict(refs[1], kind='invalid', detail='Unusable')]
    row = gain.review(st, claims, gain.snapshot(st), classification_offer=offered)
    assert len(row['accepted']) == len(row['rejected']) == 1
    assert blocks(queue.queues(st)[0]) == [4]
    assert blocks(queue.queues(st)[1]) == [1, 2, 3]
    saved = deepcopy(st.data['substantive_progress'])
    st = SearchState(tmp_path, 'case')
    gain.review(st, [], [], classification_offer=offered)
    assert st.data['substantive_progress'] == saved
    st.consume('model')
    gain.review(st, [dict(refs[1], kind='new', detail='Project one approved.')], gain.snapshot(st))
    assert blocks(queue.queues(st)[1]) == [2, 3]
    assert len(st.data['priority_passages']) == 5


def test_only_actual_complete_offers_settle(tmp_path):
    st, _, refs = marked(tmp_path, 5)
    ctx = context_for(st)
    items = queue.batch(ctx)
    one = items[:1]
    items.clear()
    budget = len(json.dumps(one, ensure_ascii=False, separators=(',', ':'))) - 2
    assert queue.offer(st, ctx, model_context, budget - 1) == 0
    assert not items
    assert queue.offer(st, ctx, model_context, budget) == budget
    assert items == one
    st.consume('model')
    gain.review(st, [], [], classification_offer=items)
    assert queue.queues(st)[0] == refs[1:]
    assert blocks(queue.queues(st)[1]) == [0]


def test_transport_uses_existing_retries_and_strips_exhausted_batch(tmp_path):
    st, tools, refs = marked(tmp_path)
    seen = []

    def model(ctx):
        seen.append(blocks(queue.batch(ctx)))
        if len(seen) <= 2:
            raise ModelIdleTimeout('idle')
        return finish([refs[0]['source_id']])

    run_agent(st, tools, model)
    assert seen == [[0, 1, 2, 3], [0, 1, 2, 3], []]
    ledger = st.data['substantive_progress']
    assert st.data['usage']['model'] == 3 and ledger['pending_rounds'] == 0
    assert ledger['consecutive_no_gain'] == 1
    assert ledger['unclassified_ranges'] == refs[4:]
    assert all(d['reason'] == 'call_failed_twice' and d['attempts'] == d['call'] == 2
               and d['failed_calls'] == [1] for d in ledger['deferred_ranges'])
    assert st.data['status'] == 'finished'


def test_transport_failure_then_invalid_response_after_resume(tmp_path):
    st, tools, refs = marked(tmp_path, 1)

    def fail(ctx):
        raise ConnectionError('offline')

    run_agent(st, tools, fail, max_steps=1)
    st = SearchState(tmp_path, 'case')
    assert queue.queues(st)[0] == [dict(refs[0], failed_calls=[1])]
    run_agent(st, SearchTools(st), lambda ctx: 'invalid JSON', max_steps=1)
    active, deferred = queue.queues(SearchState(tmp_path, 'case'))
    assert not active and deferred[0]['attempts'] == 2
    assert deferred[0]['failed_calls'] == [1] and deferred[0]['call'] == 2
    assert st.data['substantive_progress'].get('pending_rounds', 0) == 0


def test_union_partial_coverage_and_versions(tmp_path):
    st, _, (ref,) = marked(tmp_path, 1)
    st.data['substantive_progress'] = dict(consecutive_no_gain=0, history=[],
        unclassified_ranges=[dict(ref, start=3, end=6), ref])
    claims = [dict(ref, end=5), dict(ref, start=5, end=10),
              dict(ref, start=12, end=16), dict(ref, version='old'), dict(ref, source_id='other')]
    assert queue.queues(st, classified=claims)[0] == [dict(ref, start=10, end=12), dict(ref, start=16)]
    st.consume('model')
    queue.settle(st, [ref], classified=claims)
    assert not queue.queues(st, classified=claims)[0]
    assert [(d['start'], d['end']) for d in queue.queues(st, classified=claims)[1]] == [(10,12),(16,ref['end'])]


@pytest.mark.parametrize('emergency', [True, False])
def test_unshown_is_a_diagnostic_and_deferred_stays_deliverable(tmp_path, emergency):
    st, tools, (ref,) = marked(tmp_path, 1)
    sid = ref['source_id']
    other, _ = original(tools, 'Unread', [dict(text='Orion unshown appendix.')])
    tools.read_source(other)
    unseen = unpresented_passages(st)
    assert unseen and other == unseen[0]['source_id']
    st.consume('model')
    gain.review(st, [], [], classification_offer=[ref])
    if emergency:
        emergency_handoff(st, 'model_limit')
    else:
        from finmy.search.agent import execute_action
        execute_action(st, tools, finish([sid], source_exclusions={other: 'Other program.'}))
    record = json.loads((st.run_dir / 'selection.json').read_text())
    frozen = st.run_dir / 'handoffs' / st.data['handoff_revision']
    for name in ('selection.json', 'builder_input.json'):
        assert (st.run_dir / name).samefile(frozen / name)
    assert record['presentation']['unpresented_ranges'] == unseen
    counts = presentation_counts(record)
    assert counts['deferred'] == {'count': 1, 'characters': ref['end']}
    assert counts['unpresented']['count'] == len(unseen)
    assert counts['unclassified']['count'] == counts['undecided']['count'] == 0
    assert not any(other in g or 'deferred' in g for g in record['gaps'])
    assert 'Ada approved' in (st.run_dir / 'builder_input.json').read_text()


def test_snapshot_separates_semantics_and_deferral_without_excerpt_or_recount(tmp_path):
    st, tools, (first, second, third) = marked(tmp_path, 3)
    st.data['substantive_progress'] = dict(history=[], unclassified_ranges=[first, second, third],
        deferred_ranges=[dict(second, attempts=1, reason='no_valid_classification')],
        semantic_pending=[dict(id='Q1', claim=dict(first, detail='private claim'))])
    sid, doc = original(tools, 'Undecided', [dict(text='One more passage.')])
    tools.read_source(sid)
    accept_presentation(st, dict(pending_evidence=[dict(source_id=sid, version=doc['version'],
        block=0, start=0, end=8, text='One more')]))
    before = deepcopy(st.data)
    selection = presentation_diagnostics(st)
    counts = presentation_counts(selection)
    assert counts['undecided'] == {'count': 1, 'characters': 8}
    assert counts['unpresented'] == {'count': 1, 'characters': len(' passage.')}
    for name, item in [('semantic_pending', first), ('deferred', second), ('unclassified', third)]:
        assert selection['presentation'][name + '_ranges'] == [item]
        assert counts[name] == {'count': 1, 'characters': item['end']}
    assert st.data == before
    assert 'private claim' not in json.dumps(selection) and 'One more' not in json.dumps(selection)
    assert presentation_counts({}) == {}
    assert presentation_counts({'presentation': {'unpresented_ranges': [first]}}) == {
        'unpresented': {'count': 1, 'characters': first['end']}}


def test_migrated_duplicate_preserves_retry_and_deferred(tmp_path):
    st, _, (a, b) = marked(tmp_path, 2)
    retry = dict(a, failed_calls=[1])
    deferred = dict(b, status='deferred', attempts=1, call=1, reason='no_valid_classification')
    st.data['substantive_progress'] = dict(history=[], consecutive_no_gain=1,
        unclassified_ranges=[a, b, retry], deferred_ranges=[deferred])
    assert queue.queues(st) == ([retry], [deferred])


def test_live_ocr_migration_when_sync_patch_installed(tmp_path):
    pytest.importorskip('finmy.search.ocr_references')
    from test_search_ocr_references import versions, ref, inspect
    pages = [dict(text='Investment Committee', page=2), dict(text='Annual fees', page=3)]
    st, store, sid, old, new = versions(tmp_path, pages, [dict(text='Cover', page=1)] + pages)
    a, b = ref(sid, old), ref(sid, old, 1)
    for r in (a, b):
        inspect(st, r)
    st.data['priority_passages'] = [a, b, ref(sid, new, 1), ref(sid, new, 2)]
    st.data['substantive_progress'] = dict(history=[], consecutive_no_gain=1,
        unclassified_ranges=[dict(a, failed_calls=[1]), ref(sid, new, 1)],
        deferred_ranges=[dict(b, status='deferred', attempts=1, call=1, reason='no_valid_classification')])
    store.synchronize_ocr_references(sid)
    active, deferred = queue.queues(st)
    assert active == [dict(ref(sid, new, 1), failed_calls=[1])]
    assert deferred == [dict(ref(sid, new, 2), status='deferred', attempts=1, call=1,
                             reason='no_valid_classification')]


def test_clipping_drops_only_unsent_offers(tmp_path):
    from finmy.search.agent import SYSTEM_PROMPT
    from finmy.search.inspection import review_context
    st, _, refs = marked(tmp_path, 5)
    ctx = context_for(st)
    system_size = len(SYSTEM_PROMPT)
    ceiling = system_size + len(model_context(ctx)) - 1
    # Exercise the last context-fitting pass with space for only three.
    ctx = review_context(st, ctx, model_context,
                         system_size + st.config.max_model_context_chars - ceiling)
    assert blocks(queue.batch(ctx)) == [0, 1, 2]
    st.consume('model')
    gain.review(st, [], [], classification_offer=queue.batch(ctx))
    assert queue.queues(st)[0] == refs[3:]


def test_replay_paid_offer_at_budget_without_new_request(tmp_path, monkeypatch):
    from finmy.search import agent
    from finmy.search.errors import EmbeddingUnavailable
    st, tools, refs = marked(tmp_path, 5, max_model_calls=1)

    def interrupt(*args, **kwargs):
        raise EmbeddingUnavailable('offline')

    with monkeypatch.context() as m:
        m.setattr(agent, 'commit_evidence', interrupt)
        run_agent(st, tools, lambda ctx: finish([refs[0]['source_id']]))
    st = SearchState(tmp_path, 'case')
    assert st.data['pending_action']['classification_offer'] == refs[:4]
    assert 'substantive_progress' not in st.data
    run_agent(st, SearchTools(st), lambda ctx: pytest.fail('paid response already saved'))
    assert st.data['usage']['model'] == 1
    assert queue.queues(st)[0] == refs[4:]
    assert [r['attempts'] for r in queue.queues(st)[1]] == [1]*4
    assert st.data['substantive_progress']['pending_rounds'] == 1


def test_access_denied_does_not_consume_an_item_attempt(tmp_path):
    st, tools, refs = marked(tmp_path, 1)

    def denied(ctx):
        raise PermissionError('no access')

    run_agent(st, tools, denied, max_steps=1)
    assert st.data['stop_reason'] == 'configuration_error'
    assert queue.queues(SearchState(tmp_path, 'case')) == (refs, [])


def test_model_limit_wins_over_transport_retry(tmp_path):
    st, tools, _ = marked(tmp_path, 1, max_model_calls=1)

    def idle(ctx):
        raise ModelIdleTimeout('idle')

    run_agent(st, tools, idle)
    assert st.data['usage']['model'] == 1
    assert queue.queues(st)[0][0]['failed_calls'] == [1]
    assert not queue.queues(st)[1]


def test_larger_context_classification_clears_old_small_mark_without_gain(tmp_path):
    st, _, (ref,) = marked(tmp_path, 1)
    st.config.research_direction['question_driven'] = True
    st.data['substantive_progress'] = dict(history=[], consecutive_no_gain=5,
        unclassified_ranges=[dict(ref, start=5, end=10)])
    st.consume('model')
    result = gain.review(st, [dict(ref, kind='context', detail='Background only.')],
                         gain.snapshot(st), classification_offer=queue.batch(context_for(st)))
    assert result['context_only'] and not result['accepted']
    assert result['consecutive_no_gain'] == 6 and gain.stalled(st)
    assert queue.queues(SearchState(tmp_path, 'case')) == ([], [])
