"""A successful download need not be the requested original."""
import pytest

from finmy.search import evidence, handoff, reading, review, scope
from finmy.search.retrieval import cached_candidates
from finmy.search.sources import FetchedDocument, document_match
from finmy.search.state import SearchState, digest
from finmy.search.tools import SearchTools
from test_search_candidate_review import offline, setup


SEED = 'https://archive.example/records/42/document'
PORTAL = 'https://catalog.example/search/all'
CDN = 'https://cdn.example/assets/record-42?signature=abc'


def acquire(tmp_path, final_url, title, text):
    state, tools = setup(tmp_path)
    state.data['task']['seed_urls'] = [SEED]
    sid = tools.sources.register(SEED)
    raw = f'<html><head><title>{title}</title></head><body><p>{text}</p></body></html>'.encode()
    tools.sources.fetcher = lambda url: FetchedDocument(raw, 'html', 'utf-8',
        dict(requested_url=url, final_url=final_url, http_status=200))
    return state, tools, sid, tools.read_source(sid)


def test_wrong_page_kept_for_audit_but_never_counted_or_reoffered(tmp_path):
    state, tools, sid, result = acquire(tmp_path, PORTAL, 'Search results', 'Search all Orion records.')
    assert result['status'] == 'success' and result['target_match'] == 'mismatch'
    assert not result['spans'] and result['progress']['new_chars'] == 0
    assert not state.data['sources'][sid].get('read_ranges')
    assert tools.sources.document(sid)['fetch_metadata']['final_url'] == PORTAL
    assert review.lead_reviews(state)[0]['status'] == 'unavailable'
    review.prepare_source_recovery(state)
    assert review.recovery_steps(state)[0]['remedy'] == 'search'
    assert not cached_candidates(state, dict(question='Orion records'))


def test_in_place_login_wall_and_deliberately_requested_index():
    doc = dict(kind='html', status='success', metadata={'title':'Sign in'},
               blocks=[dict(text='Sign in to see the full article.')])
    assert document_match('https://example.org/story', doc) == 'mismatch'
    doc.update(metadata={'title':'Search'}, blocks=[dict(text='Search all records')])
    assert document_match(PORTAL, doc) == 'matched'


def test_old_checkpoint_cannot_promote_wrong_page_via_cached_or_saved_ranges(tmp_path):
    state, tools, sid, result = acquire(tmp_path, PORTAL, 'Search', 'Search results for Orion.')
    version = result['version']
    text = tools.sources.document(sid)['blocks'][0]['text']
    span = dict(block=0, start=0, end=len(text))
    entry = state.data['sources'][sid]
    entry.pop('target_match')
    entry['read_ranges'] = [dict(span, version=version)]
    state.save()
    state = SearchState(tmp_path, 'case')
    assert review.lead_reviews(state)[0]['target_match'] == 'mismatch'
    assert evidence.source_pool(state, [])[0] == []
    ref = dict(source_id=sid, version=version, **span)
    with pytest.raises(ValueError, match='does not match'):
        reading.record_presented(state, [dict(source_id=sid, version=version, spans=[dict(span, text=text)])])
    with pytest.raises(ValueError, match='does not match'):
        evidence.validate_passage(state, ref)
    with pytest.raises(ValueError, match='does not match'):
        handoff.prepare_complete_sources(state, [sid])
    with pytest.raises(ValueError, match='does not match'):
        handoff.assemble(state, [ref])


def test_uncertain_identity_allows_review_but_not_pinned_document_support(tmp_path):
    state, tools, sid, result = acquire(tmp_path, PORTAL, 'Orion index', 'The board met in April.')
    assert result['target_match'] == 'uncertain' and result['spans'] and result['target_hint']
    assert review.lead_reviews(state)[0]['status'] != 'read'
    ref = dict(source_id=sid, block=0, start=0, end=result['spans'][0]['end'])
    assert evidence.record_passages(state, [ref])['accepted'] == 1
    task = state.data['task']
    row = dict(question='When did the board meet?', target=dict(url=SEED), required=True)
    state.data['scope_contract'] = dict(version=1, scope_sha256=digest(task['research_scope']), requirements=[row])
    checks = [dict(question=row['question'], status='supported', evidence=[ref], source_ids=[sid], detail='April')]
    assert not scope.coverage(state, checks=checks)['ready']
    row.pop('target')
    assert scope.coverage(state, checks=checks)['ready']


def test_new_version_on_cdn_recovers_without_reclassifying_old_bytes(tmp_path):
    state, tools, sid, result = acquire(tmp_path, PORTAL, 'Search', 'Search all records.')
    old = result['version']
    review.prepare_source_recovery(state)
    tools.sources.save_raw(sid, b'<html><body><p>Approved board minutes.</p></body></html>', 'html',
                           fetch_metadata=dict(requested_url=SEED, final_url=CDN))
    assert tools.sources.target_match(sid) == 'matched'
    assert tools.sources.target_match(sid, old) == 'mismatch'
    assert review.lead_reviews(state)[0]['status'] != 'read'
    assert review.source_recovery_gaps(state)
    read = tools.read_source(sid)
    assert read['target_match'] == 'matched' and read['spans']
    assert review.lead_reviews(state)[0]['status'] == 'read'
    assert not review.source_recovery_gaps(state)


GUIDE = 'https://www.gov.uk:443/government/organisations/companies-house/about/about-our-services'


def test_filing_redirect_to_service_guide_is_not_a_filing(tmp_path):
    state, tools, sid, result = acquire(tmp_path, GUIDE, 'About our services - Companies House - GOV.UK',
                                        'We charge a statutory filing fee for some documents.')
    assert result['target_match'] == 'mismatch' and result['kind'] == 'target_mismatch'
    assert result['status'] == 'success' and result['next_location'] is None
    assert not result['spans'] and result['progress']['new_chars'] == 0
    assert not state.data['sources'][sid].get('read_ranges')
    assert not cached_candidates(state, dict(question='statutory filing fee'))
    assert review.lead_reviews(state)[0]['status'] == 'unavailable'

    # The old matcher persisted matched on 200. Resume must not trust that verdict.
    entry = state.data['sources'][sid]
    entry.pop('target_match_revision')
    entry.update(target_match='matched', read_ranges=[dict(version=entry['version'], block=0, start=0, end=10)])
    state.save()
    restored = SearchState(tmp_path, 'case')
    assert evidence.source_pool(restored, [])[0] == []
    assert review.lead_reviews(restored)[0]['target_match'] == 'mismatch'
    assert restored.data['sources'][sid] == entry
    resumed = SearchTools(restored)
    for kwargs in ({'query': 'filing fee'}, {'location': {'block': 0, 'offset': 1}}):
        retry = resumed.read_source(sid, **kwargs)
        assert retry['kind'] == 'target_mismatch' and retry['spans'] == []
        assert retry['progress']['new_chars'] == retry['progress']['returned_chars'] == 0
    assert restored.data['sources'][sid]['read_ranges'] == entry['read_ranges']
    with pytest.raises(ValueError, match='does not match'):
        handoff.prepare_complete_sources(restored, [sid])


def test_guide_match_requires_file_redirect_and_heading():
    doc = dict(kind='html', status='success', fetch_metadata=dict(final_url=GUIDE),
               metadata={}, blocks=[dict(text='Companies House'), dict(text='About our services')])
    assert document_match(SEED + '?format=pdf&download=0', doc) == 'mismatch'
    assert document_match(GUIDE, doc) == 'matched'
    assert document_match('https://archive.example/about-us', doc) == 'matched'
    assert document_match(SEED, dict(doc, kind='pdf')) == 'matched'
    assert document_match(SEED, dict(doc, fetch_metadata={'final_url': CDN})) == 'matched'
    doc.update(blocks=[dict(text='The filing discloses an investment fee.')])
    assert document_match(SEED, doc) == 'uncertain'
    doc['fetch_metadata']['final_url'] = CDN
    assert document_match(SEED, doc) == 'matched'
