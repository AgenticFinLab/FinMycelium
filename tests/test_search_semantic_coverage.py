"""Selection regressions: reviewed equivalence is not an LLM accuracy test."""
from copy import deepcopy
from types import SimpleNamespace

import pytest
from finmy.search.coverage import choose_semantic as choose, substantive_ranges


def fixture(texts, marks=None):
    refs = {sid: dict(source_id=sid, version='v', block=0, start=0, end=len(text))
            for sid, text in texts.items()}
    entries = {sid: (dict(version='v'), [dict(mark=dict(ref, **(marks or {}).get(sid, {})))])
               for sid, ref in refs.items()}
    def original(ref):
        sid, version, block, start, end = ref
        if sid not in texts or version != 'v' or block != 0 or not 0 <= start < end <= len(texts[sid]):
            return None
        return texts[sid][start:end]
    def render(sid, picked):
        return (texts[sid], [dict(block=0, start=0, end=len(texts[sid]))]) if picked else ('', [])
    def run(budget=10000, **kwargs):
        picked = {sid:set() for sid in entries}
        sizes = {sid:0 for sid in entries}
        remaining, decisions = choose(entries, render, picked, sizes, budget,
            deduplicate=True, original_text=original, **kwargs)
        assert remaining >= 0 and sum(sizes.values()) + remaining == budget
        return {sid for sid in picked if picked[sid]}, {d['passage']['source_id']:d for d in decisions}
    return refs, entries, run


def link(refs, *, source='b', target='a', whole=True, match='reviewed_equivalence'):
    out = dict(gain_id='G-1', source=refs[source].copy(), representative=refs[target].copy(),
               review_id='SR-1', match=match)
    if whole:
        out['whole_span_redundant'] = True
    return out


def test_context_same_labels_does_not_discard_unique_details():
    marks = {sid:dict(fact_ids=['financing'], claim_id='financing', evidence_role='context')
             for sid in 'ab'}
    refs, entries, run = fixture({'a':'A public offering took place.', 'b':'It included 6,097,561 option shares.'}, marks)
    picked, decisions = run()
    assert picked == {'a', 'b'}
    assert all(d['status']=='retained' for d in decisions.values())
    assert all('marginal_gain' not in d for d in decisions.values())


def test_unclassified_and_pending_are_retained_without_inferred_equivalence():
    refs, entries, run = fixture({'a':'Delivery is scheduled.', 'b':'Delivery was completed.', 'c':'Delivery is scheduled.'})
    assert run()[0] == {'a','b','c'}


def test_whole_span_semantic_review_suppresses_only_after_representative_delivery():
    refs, entries, run = fixture({'a':'The share purchase closed.', 'b':'The purchase of shares was completed.'})
    picked, decisions = run(additional_sources=[link(refs)])
    assert picked == {'a'}
    assert decisions['b']['status']=='redundant'
    assert decisions['b']['representative']==refs['a']
    assert decisions['b']['duplicate_of']=='G-1'


def test_proposition_link_without_whole_span_review_retains_mixed_passage():
    refs, entries, run = fixture({'a':'Delivery was scheduled.', 'b':'Delivery was scheduled. The strike price was $115.'})
    assert run(additional_sources=[link(refs, whole=False)])[0] == {'a','b'}


def test_whole_span_review_for_subspan_cannot_remove_wider_mark():
    refs, entries, run = fixture({'a':'Delivery was scheduled.', 'b':'Delivery was scheduled. The strike price was $115.'})
    relation = link(refs)
    relation['source']['end'] = len('Delivery was scheduled.')
    assert run(additional_sources=[relation])[0] == {'a','b'}


def test_representative_over_budget_preserves_fallback():
    refs, entries, run = fixture({'a':'The purchase closed and the source also describes additional background.', 'b':'The purchase closed.'})
    picked, decisions = run(budget=refs['b']['end'], additional_sources=[link(refs)])
    assert picked == {'b'}
    assert decisions['a']['status']=='material_limit' and decisions['b']['status']=='retained'


@pytest.mark.parametrize('mode', ['citation','gain','corroboration','contradiction','table'])
def test_semantic_omission_never_overrides_protected_evidence(mode):
    fields = {'corroboration':dict(evidence_role='corroboration',independence_key='independent-origin'),
              'contradiction':dict(evidence_role='contradiction')}.get(mode,{})
    refs, entries, run = fixture({'a':'The purchase closed.', 'b':'The share purchase closed.'}, {'b':fields})
    kwargs = {}
    if mode=='citation': kwargs['support']=[refs['b']]
    if mode=='gain': kwargs['substantive_gains']=[refs['b']]
    if mode=='table': entries['b'][1][0]['ranges']=[dict(block=0,start=0,end=refs['b']['end'])]
    assert run(additional_sources=[link(refs)], **kwargs)[0] == {'a','b'}


def test_exact_original_link_rechecked_against_immutable_text():
    refs, entries, run = fixture({'a':'Actual delivery.', 'b':'Actual delivery.', 'c':'Scheduled delivery.'})
    assert run(additional_sources=[link(refs, match='exact_original',whole=False),
                                   link(refs,source='c',match='exact_original',whole=False)])[0] == {'a','c'}


@pytest.mark.parametrize('field,value', [('version','old'),('end',999)])
def test_invalid_representative_never_suppresses_candidate(field,value):
    refs, entries, run = fixture({'a':'Purchase closed.', 'b':'Share purchase closed.'})
    relation = link(refs); relation['representative'][field]=value
    assert run(additional_sources=[relation])[0] == {'a','b'}


def test_budget_order_citations_then_substantive_gains():
    refs, entries, run = fixture({'a':'unclassified','b':'substantive','c':'direct cite'})
    picked, decisions = run(budget=22, support=[refs['c']], substantive_gains=[refs['b']])
    assert picked == {'b','c'}
    assert decisions['c']['priority']=='citation' and decisions['b']['priority']=='substantive_gain'
    assert decisions['a']['status']=='material_limit'


def test_frozen_positive_gain_ranges_contain_no_scores_or_summaries():
    refs, entries, run = fixture({'a':'accepted','b':'context'})
    state = SimpleNamespace(data={'substantive_progress':{'history':[{'accepted':[
        dict(refs['a'],kind='new',detail='generated summary'),dict(refs['b'],kind='context')]}]}})
    before = deepcopy(state.data)
    assert substantive_ranges(state)==[refs['a']]
    assert state.data==before


def test_supported_subrange_is_not_cut_by_legacy_table_trimmer():
    # Exercise actual rendering of the ranges, not a whole-text-only test stub.
    text = 'Orion 50\nOther 60'
    ref = dict(source_id='a', version='v', block=0, start=0, end=len(text))
    entry = dict(version='v')
    item = dict(mark=ref, ranges=[dict(block=0, start=0, end=8)])
    entries = {'a': (entry, [item])}
    def render(sid, picked):
        if not picked:
            return '', []
        ranges = item['ranges']
        start, end = min(r['start'] for r in ranges), max(r['end'] for r in ranges)
        return text[start:end], [dict(block=0, start=start, end=end)]
    picked, sizes = {'a': set()}, {'a': 0}
    remaining, decisions = choose(entries, render, picked, sizes, 1000,
                                  support=[dict(ref, start=9)])
    assert sizes['a'] == len(text) and remaining == 1000 - len(text)
    assert decisions[0]['status'] == 'retained' and decisions[0]['priority'] == 'citation'


def test_frozen_policy_and_context_expansion_respect_reviewed_span(tmp_path):
    """Production integration: the same source also has an independent core."""
    from finmy.search.state import digest
    from finmy.search.sources import SourceStore
    from finmy.search.evidence import record_passages
    from finmy.search.handoff import prepare_complete_sources, derive_input
    from test_search_handoff_context import create

    duplicate = 'Ada Park agreed to join the North Hall residency.'
    independent = 'Ada Park arranged mentorship during the North Hall residency.'
    representative = 'Ada Park accepted the North Hall residency.'
    state, b, bdoc = create(tmp_path, [duplicate, independent], marks=(0, 1))
    store = SourceStore(state)
    a = store.register('https://example.org/announcement')
    adoc = store.save_raw(a, representative.encode(), 'txt')
    store.read(a)
    ar = dict(source_id=a, version=adoc['version'], block=0, start=0, end=len(representative))
    br = dict(source_id=b, version=bdoc['version'], block=0, start=0, end=len(duplicate))
    assert record_passages(state, [ar])['accepted'] == 1
    assert record_passages(state, [dict(br, evidence_role='context', fact_ids=['residency'])])['accepted'] == 1
    # Freeze an already validated review result rather than invoking a real model.
    state.data['substantive_progress'] = dict(history=[dict(accepted=[dict(ar, kind='new')])],
        additional_sources=[dict(gain_id='G-000001-001', source=br, representative=ar,
            match='reviewed_equivalence', review_id='SR-1', detail='Accepted residency.',
            reason='The representative covers the complete candidate span.', whole_span_redundant=True)])
    _, complete = prepare_complete_sources(state, [a, b])
    assert complete['coverage_policy'] == 'semantic_coverage_v1'
    assert complete['context_selection']['revision'] == 'source_context_v2'
    frozen = deepcopy(complete)
    before = deepcopy(state.data)
    payload, selection = derive_input(state, complete)
    texts = {s['raw_data_id']: s['content'] for s in payload['samples']}
    assert representative in texts[a] and independent in texts[b]
    assert duplicate not in texts[b]
    assert selection['allocation']['selection_policy'] == 'semantic_coverage_v1'
    assert any(d['status'] == 'redundant' and d.get('representative') == ar
               for d in selection['allocation']['priority_decisions'])
    assert selection['additional_sources'][0]['representative_delivered']
    assert not selection['additional_sources'][0]['source_delivered']
    assert state.data == before and complete == frozen
    assert derive_input(state, complete) == (payload, selection)
    # No whole-span flag means a proposition-level link is insufficient.
    unreviewed = deepcopy(complete)
    unreviewed['additional_sources'][0].pop('whole_span_redundant')
    unreviewed.pop('complete_id')
    unreviewed['complete_id'] = digest(unreviewed)
    assert duplicate in next(s['content'] for s in derive_input(state, unreviewed)[0]['samples']
                             if s['raw_data_id'] == b)
    # Removing the new policy marker recreates the historical allocator contract.
    old = {k: v for k, v in complete.items() if k not in ('complete_id', 'coverage_policy', 'substantive_gains')}
    old['complete_id'] = digest(old)
    assert derive_input(state, old)[1]['allocation']['selection_policy'] == 'marginal_evidence_v1'
