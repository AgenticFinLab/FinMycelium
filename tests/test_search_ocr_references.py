"""OCR version transitions preserve evidence, not new research credit."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from finmy.search.evidence import retained_passages, source_pool, validate_passage
from finmy.search.handoff import prepare_sources
from finmy.search.ocr_references import migrate, ReferenceMap, REVIEW_REASON
from finmy.search.reading import passage_id
from finmy.search.research_gain import gain_coordinates, review_id
from finmy.search.sources import SourceStore
from finmy.search.state import SearchState, digest, write_json
from test_search_pdf_ocr import RAW


def versions(tmp_path, old_blocks, new_blocks):
    state = SearchState(tmp_path, 'case', task=dict(target_type='event', target_name='Drawing School',
        query_text='Find investment oversight and fee-related giving.'), config={})
    store = SourceStore(state)
    sid = store.register('https://example.org/report.pdf')
    old = store.save_raw(sid, RAW, 'pdf', parsed=dict(blocks=old_blocks, status='partial',
        parser_version='test-ocr', encoding=None, ocr={'attempted': True}))
    new = dict(old, blocks=new_blocks, status='success', version=digest(new_blocks),
               parent_version=old['version'], raw_sha256=digest(RAW))
    folder = state.root / 'sources' / sid / new['version']
    folder.mkdir(parents=True)
    (folder / 'raw').write_bytes(RAW)
    write_json(folder / 'parsed.json', new)
    entry = state.data['sources'][sid]
    entry['versions'].append(new['version'])
    entry['parsed_hashes'][new['version']] = digest((folder / 'parsed.json').read_bytes())
    store._activate(entry, new)  # Simulate a saved run made before migration existed.
    return state, store, sid, old, new


def ref(sid, doc, block=0, start=0, end=None):
    return dict(source_id=sid, version=doc['version'], block=block, start=start,
                end=len(doc['blocks'][block]['text']) if end is None else end)


def inspect(state, r):
    entry = state.data['sources'][r['source_id']]
    row = {k: v for k, v in r.items() if k != 'source_id'}
    entry.setdefault('read_ranges', []).append(dict(row))
    entry.setdefault('presented_ranges', []).append(dict(row))
    state.data.setdefault('passage_reviews', {})[passage_id(r['source_id'], r['version'], r)] = dict(r)
    state.data.setdefault('priority_passages', []).append(dict(r))


def test_shifted_block_preserves_decisions_ids_and_credit(tmp_path):
    old_blocks = [dict(page=2, text='Marks committed an annual donation.')]
    new_blocks = [dict(page=1, text='Newly recognized cover.'), *old_blocks]
    state, store, sid, old, new = versions(tmp_path, old_blocks, new_blocks)
    r = ref(sid, old)
    inspect(state, r)
    claim = dict(r, kind='new', detail='Annual personal commitment.')
    rid = review_id(claim)
    pid = passage_id(sid, old['version'], r)
    state.data['fact_checks'] = [dict(question='Personal commitment?', status='supported',
        source_ids=[sid], detail='Annual personal commitment.', evidence=[dict(r, passage_id=pid)])]
    state.data['substantive_progress'] = dict(consecutive_no_gain=3, pending_rounds=2,
        history=[dict(call=4, accepted=[claim], context_only=[])], unclassified_ranges=[r],
        semantic_pending=[], semantic_review_records={rid: dict(id=rid, claim=claim, status='new')})
    state.data['usage'] = dict(search=3, model=7)
    trace = (state.run_dir / 'trace.jsonl').read_bytes() if (state.run_dir / 'trace.jsonl').exists() else b''
    assert migrate(state, sid, old, new)
    migrated = ref(sid, new, 1)
    assert state.data['priority_passages'] == [migrated]
    check = state.data['fact_checks'][0]
    assert check['status'] == 'supported'
    assert check['evidence'] == [dict(migrated, passage_id=passage_id(sid, new['version'], migrated))]
    validate_passage(state, check['evidence'][0])
    assert gain_coordinates(state, {k: v for k, v in migrated.items() if k != 'version'}) == migrated
    ledger = state.data['substantive_progress']
    assert ledger['history'] == [dict(call=4, accepted=[dict(claim, **migrated)], context_only=[])]
    assert ledger['unclassified_ranges'] == []
    assert review_id(migrated) in ledger['semantic_review_records']
    assert ledger['consecutive_no_gain'] == 3 and ledger['pending_rounds'] == 2
    assert state.data['usage'] == dict(search=3, model=7)
    assert not any(x['version'] == new['version'] and x['block'] == 0
                   for x in state.data['sources'][sid]['read_ranges'])
    assert store.document(sid, old['version']) == old
    snapshot = deepcopy(state.data)
    assert not migrate(state, sid, old, new)
    assert state.data == snapshot
    state.save()
    restored = SearchState(tmp_path, 'case')
    SourceStore(restored).synchronize_ocr_references(sid)
    assert restored.data == state.data
    assert ((state.run_dir / 'trace.jsonl').read_bytes() if (state.run_dir / 'trace.jsonl').exists() else b'') == trace


@pytest.mark.parametrize('new_blocks, expected', [
    ([dict(page=1, text='Prefix. Original paragraph. Suffix.')], (0, 8, 27)),
    ([dict(page=1, text='First. '), dict(page=1, text='Original paragraph.')], (1, 0, 19)),
])
def test_offsets_and_paragraph_boundaries(new_blocks, expected):
    old_blocks = ([dict(page=1, text='Original paragraph.')] if expected[0] == 0 else
                  [dict(page=1, text='First. Original paragraph.')])
    old = dict(kind='pdf', version='raw', blocks=old_blocks)
    new = dict(kind='pdf', version='ocr', raw_sha256='raw', parent_version='raw', blocks=new_blocks)
    r = ref('s', old, start=0 if expected[0] == 0 else 7)
    result = ReferenceMap('s', old, new).locate(r)
    assert tuple(result[k] for k in ('block', 'start', 'end')) == expected


@pytest.mark.parametrize('new_blocks', [
    [dict(page=1, text='Marks will not donate.')],
    [dict(page=1, text='It is false that Marks will donate.')],
    [dict(page=1, text='It is false that '), dict(page=1, text='Marks will donate.')],
    [dict(page=1, text='Marks will donate.'), dict(page=1, text='Marks will donate.')],
    [dict(page=2, text='Marks will donate.')],
    [dict(page=1, text='Marks will '), dict(page=1, text='donate.')],
])
def test_changed_ambiguous_cross_page_or_split_reference_requires_review(tmp_path, new_blocks):
    state, store, sid, old, new = versions(tmp_path, [dict(page=1, text='Marks will donate.')], new_blocks)
    r = ref(sid, old)
    inspect(state, r)
    check = dict(question='Donation?', status='supported', source_ids=[sid],
                 detail='Marks will donate.', evidence=[r])
    state.data['fact_checks'] = [deepcopy(check)]
    migrate(state, sid, old, new)
    assert state.data['priority_passages'] == [r]
    current = state.data['fact_checks'][0]
    assert current['status'] == 'planned' and current['citation_status'] == 'needs_review'
    assert current['evidence'] == [r] and REVIEW_REASON in current['detail']
    receipt = state.data['ocr_reference_migrations'][0]
    assert receipt['previous_checks'] == [check]
    accepted, omitted = retained_passages(state, {sid: new['version']})
    assert not accepted and omitted[0]['reason'] == REVIEW_REASON
    assert not any(x['version'] == new['version'] for x in state.data['sources'][sid]['read_ranges'])


@pytest.mark.parametrize('before, after', [
    (['Approved.', 'Approved.'], ['Approved.']),
    (['Not ', 'Approved.'], ['Approved.']),
    (['Approved'], ['Approved only if funded.']),
    (['资助通过。'], ['未予资助通过。']),
])
def test_changed_page_requires_unique_and_unqualified_original_on_both_sides(tmp_path, before, after):
    state, _, sid, old, new = versions(tmp_path, [dict(page=1, text=t) for t in before],
                                      [dict(page=1, text=t) for t in after])
    refs = [ref(sid, old, i) for i, text in enumerate(before) if text != 'Not ']
    for r in refs:
        inspect(state, r)
    state.data['fact_checks'] = [dict(question='Decision?', status='supported', source_ids=[sid],
                                      detail='Approved.', evidence=refs)]
    migrate(state, sid, old, new)
    receipt = state.data['ocr_reference_migrations'][0]
    assert not receipt['mappings'] and len(receipt['unresolved']) == len(refs)
    assert state.data['fact_checks'][0]['citation_status'] == 'needs_review'
    assert state.data['fact_checks'][0]['evidence'] == refs


def test_two_facts_can_still_share_one_unambiguous_original(tmp_path):
    state, _, sid, old, new = versions(tmp_path, [dict(page=1, text='Ada signed.')],
                                      [dict(page=1, text='Terms. Ada signed.')])
    r = ref(sid, old)
    inspect(state, r)
    state.data['fact_checks'] = [dict(question=q, status='supported', evidence=[r])
                                 for q in ('Who?', 'What?')]
    migrate(state, sid, old, new)
    assert len(state.data['ocr_reference_migrations'][0]['mappings']) == 1
    assert all(c['evidence'] == [ref(sid, new, start=7)] for c in state.data['fact_checks'])


def test_changed_raw_pdf_is_never_migrated(tmp_path):
    blocks = [dict(page=1, text='Original.')]
    state, _, sid, old, new = versions(tmp_path, blocks, blocks)
    new['raw_sha256'] = digest(b'another PDF')
    before = deepcopy(state.data)
    with pytest.raises(ValueError, match='same PDF'):
        migrate(state, sid, old, new)
    assert state.data == before


def test_multiple_saved_ocr_versions_migrate_in_parent_order(tmp_path):
    blocks = [dict(page=3, text='Annual personal donation.')]
    state, store, sid, old, middle = versions(tmp_path, blocks,
        [dict(page=2, text='Recovered page two.'), *blocks])
    inspect(state, ref(sid, old))
    newest = dict(middle, parent_version=middle['version'], version=digest('third parse'),
        blocks=[dict(page=1, text='Recovered page one.'), *middle['blocks']])
    folder = state.root / 'sources' / sid / newest['version']
    folder.mkdir()
    (folder / 'raw').write_bytes(RAW)
    write_json(folder / 'parsed.json', newest)
    entry = state.data['sources'][sid]
    entry['versions'].append(newest['version'])
    entry['parsed_hashes'][newest['version']] = digest((folder / 'parsed.json').read_bytes())
    store._activate(entry, newest)
    state.save()
    resumed = SearchState(tmp_path, 'case')
    SourceStore(resumed).synchronize_ocr_references(sid)
    assert resumed.data['priority_passages'] == [ref(sid, newest, 2)]
    assert [(r['from_version'], r['to_version']) for r in resumed.data['ocr_reference_migrations']] == [
        (old['version'], middle['version']), (middle['version'], newest['version'])]
    read = resumed.data['sources'][sid]['read_ranges']
    assert len(read) == 3 and all(r['block'] == i for i, r in enumerate(read))
    assert resumed.data['usage'] == dict(search=0, model=0)


def test_page_context_disambiguates_unchanged_repeated_paragraphs():
    blocks = [dict(page=1, text='First heading.'), dict(page=1, text='Repeated.'),
              dict(page=1, text='Second heading.'), dict(page=1, text='Repeated.')]
    old = dict(kind='pdf', version='raw', blocks=blocks)
    new = dict(kind='pdf', version='ocr', raw_sha256='raw', parent_version='raw',
               blocks=[dict(page=1, text=''.join(b['text'] for b in blocks))])
    r = ref('s', old, 3)
    mapped = ReferenceMap('s', old, new).locate(r)
    assert mapped['start'] == sum(len(b['text']) for b in blocks[:3])
    assert mapped['end'] == len(new['blocks'][0]['text'])


def test_real_run_eight_annotations_and_four_delivery_checks(tmp_path):
    fixture = json.loads((Path(__file__).parent / 'fixtures/search_ocr_reference_migration.json').read_text())
    old_blocks = [p['old'] for p in fixture['paragraphs']]
    # Extra recovered pages can shift every global paragraph number.
    new_blocks = [dict(page=1, text='New cover text.')] + [p['new'] for p in fixture['paragraphs']]
    state, store, sid, old, new = versions(tmp_path, old_blocks, new_blocks)
    indices = {p['original_block']: i for i, p in enumerate(fixture['paragraphs'])}
    def convert(r):
        return dict(r, source_id=sid, version=old['version'], block=indices[r['block']])
    state.data['priority_passages'] = [convert(r) for r in fixture['priority_passages']]
    checks = [dict(c, source_ids=[sid], evidence=[convert(r) for r in c['evidence']])
              for c in fixture['fact_checks']]
    state.data['fact_checks'] = checks
    state.data['sources'][sid]['read_ranges'] = [dict(version=old['version'], block=i, start=0, end=len(b['text']))
                                               for i, b in enumerate(old_blocks)]
    state.data['usage'] = dict(model=38, search=3)
    _, before = prepare_sources(state, [sid], versions={sid: old['version']})
    assert not before['delivery_issues']
    # On the broken current-version path every old annotation is stale.
    state.data['sources'][sid]['read_ranges'] += [dict(version=new['version'], block=i+1, start=0, end=len(b['text']))
                                                for i, b in enumerate(old_blocks)]
    _, broken = prepare_sources(state, [sid])
    assert len(broken['priority_omissions']) == 8 and len(broken['delivery_issues']) == 4
    state.save()
    frozen = state.run_dir / 'frozen-selection.json'
    frozen.write_text(json.dumps(broken))
    original_bytes = frozen.read_bytes()
    source_pool(state, [sid])  # Actual finish path also repairs pre-patch checkpoints.
    payload, repaired = prepare_sources(state, [sid])
    assert not repaired['priority_omissions'] and not repaired['delivery_issues']
    assert all(c['status'] == 'supported' and c['citation_status'] == 'delivered' for c in repaired['fact_checks'])
    assert 'Howard Marks (Chair of the Investment Committee)' in payload['samples'][0]['content']
    assert state.data['usage'] == dict(model=38, search=3)
    assert frozen.read_bytes() == original_bytes
