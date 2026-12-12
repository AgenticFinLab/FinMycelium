"""Continue actual saved partial parses without rerecognizing completed pages."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import pytest

from finmy.search import pdf_ocr, research_path
from finmy.search.evidence import record_passages, validate_passage
from finmy.search.sources import pdf_blocks
from finmy.search.state import SearchState, digest
from finmy.search.tools import SearchTools
from test_search_pdf_ocr import RAW, commands, page_text, reader


def cached_partial(tmp_path, *, statuses=('success', 'document_timeout'), options=None):
    state = SearchState(tmp_path, 'case', task=dict(target_type='event', target_name='Orion',
        query_text='Find the Orion fee commitment.'), config=dict(pdf_ocr=options or {}))
    def forbidden(url):
        pytest.fail('OCR continuation must use cached raw bytes')
    tools = SearchTools(state, fetcher=forbidden)
    sid = tools.sources.register('https://example.org/annual-report.pdf')
    blocks = []
    for page, status in enumerate(statuses, 1):
        blocks.extend(pdf_blocks('Original fee commitment.\n\nOld qualification.' if status == 'success' else '', page))
    old = tools.sources.save_raw(sid, RAW, 'pdf', parsed=dict(
        status='partial', parser_version='search-pdf-v4-ocr', encoding=None, blocks=blocks,
        ocr=dict(engine='tesseract', options=pdf_ocr.normalize_options(options), attempted=True,
                 missing_tools=[], pages=[dict(page=n, status=s) for n, s in enumerate(statuses, 1)])))
    return state, tools, sid, old


def clocked_commands(monkeypatch, texts):
    calls = commands(monkeypatch, texts)
    clock = [0.0]
    monkeypatch.setattr(pdf_ocr, 'monotonic', lambda: clock[0])
    run = subprocess.run
    def timed(argv, **kwargs):
        result = run(argv, **kwargs)
        clock[0] += .4 if Path(argv[0]).name == 'pdftoppm' else .6
        return result
    monkeypatch.setattr(subprocess, 'run', timed)
    return calls


def recognized_pages(calls):
    return [page for tool, page, _ in calls if tool == 'tesseract']


def test_v4_tail_continues_across_time_slices_and_fresh_states(tmp_path, monkeypatch):
    reader(monkeypatch, ['', '', '', ''])
    calls = clocked_commands(monkeypatch, {2: 'Second page.', 3: 'Third page.', 4: 'Fee appendix.'})
    state, tools, sid, old = cached_partial(tmp_path,
        statuses=('success', 'document_timeout', 'document_timeout', 'document_timeout'), options=dict(timeout=1))
    original = (state.root/'sources'/sid/old['version']/'parsed.json').read_bytes()
    for expected in ([2], [2, 3], [2, 3, 4]):
        state = SearchState(tmp_path, 'case')
        tools = SearchTools(state)
        tools.read_source(sid, query='fee appendix')
        assert recognized_pages(calls) == expected
    current = tools.sources.document(sid)
    assert current['status'] == 'success'
    assert current['blocks'][:2] == old['blocks'][:2]
    assert page_text(current, 4) == 'Fee appendix.'
    assert (state.root/'sources'/sid/old['version']/'parsed.json').read_bytes() == original
    assert tools.sources.document(sid, old['version']) == old
    assert tools.sources.save_raw(sid, RAW, 'pdf')['version'] == current['version']
    tools.read_source(sid)
    assert recognized_pages(calls) == [2, 3, 4]
    assert state.data['usage'] == {'model': 0, 'search': 0}


def test_first_acquisition_uses_only_one_ocr_slice(tmp_path, monkeypatch):
    reader(monkeypatch, ['', '', ''])
    calls = clocked_commands(monkeypatch, {1: 'First page.', 2: 'Second page.', 3: 'Fee appendix.'})
    state = SearchState(tmp_path, 'case', task=dict(target_type='event', target_name='Orion',
        query_text='Orion fees'), config=dict(pdf_ocr=dict(timeout=1)))
    downloads = []
    def fetch(url):
        downloads.append(url)
        return RAW, 'pdf', None
    tools = SearchTools(state, fetcher=fetch)
    sid = tools.sources.register('https://example.org/new.pdf')
    result = tools.read_source(sid)
    assert result['status'] == 'partial' and recognized_pages(calls) == [1]
    assert result['pdf_ocr']['pending_pages'] == [2, 3]
    for _ in range(3):
        tools.read_source(sid)
    assert recognized_pages(calls) == [1, 2, 3] and len(downloads) == 1
    assert tools.sources.document(sid)['status'] == 'success'


@pytest.mark.parametrize('use_cursor', [False, True])
def test_unchanged_evidence_migrates_but_new_text_requires_inspection(tmp_path, monkeypatch, use_cursor):
    reader(monkeypatch, ['', ''])
    calls = commands(monkeypatch, {2: 'The new fee appendix identifies the payment.'})
    state, tools, sid, old = cached_partial(tmp_path)
    old_range = dict(version=old['version'], block=0, start=0, end=len(old['blocks'][0]['text']))
    state.data['sources'][sid]['read_ranges'] = [old_range]
    record_passages(state, [dict(source_id=sid, **old_range)])
    marks = deepcopy(state.data['priority_passages'])
    before = (state.root/'sources'/sid/old['version']/'parsed.json').read_bytes()
    kwargs = dict(location=dict(block=1, offset=3)) if use_cursor else dict(query='fee appendix')
    changed = tools.read_source(sid, **kwargs)
    assert changed['kind'] == 'source_version_changed' and changed['operation_deferred']
    assert not changed['spans'] and changed['progress']['new_chars'] == 0
    assert state.data['priority_passages'] == [dict(marks[0], version=changed['version'])]
    assert state.data['sources'][sid]['read_ranges'] == [old_range, dict(old_range, version=changed['version'])]
    assert validate_passage(state, marks[0], versions={sid: old['version']}) == marks[0]
    assert (state.root/'sources'/sid/old['version']/'parsed.json').read_bytes() == before
    read = tools.read_source(sid, query='fee appendix')
    assert 'new fee appendix' in ''.join(span['text'] for span in read['spans'])
    assert read['version'] != old['version'] and recognized_pages(calls) == [2]
    for span in read['spans']:
        assert tools.sources.document(sid)['blocks'][span['block']]['text'][span['start']:span['end']] == span['text']


def test_timeout_budget_survives_versions_and_resets_only_for_new_options(tmp_path, monkeypatch):
    reader(monkeypatch, ['', '', ''])
    calls = commands(monkeypatch, {3: 'Last page.'}, fail_page=2, fail_stage='tesseract')
    state, tools, sid, _ = cached_partial(tmp_path, statuses=('success', 'timeout', 'document_timeout'))
    for _ in range(6):
        state = SearchState(tmp_path, 'case')
        tools = SearchTools(state)
        tools.read_source(sid)
    # V4 already attempted page 2 once. It gets two more attempts, page 3 one.
    assert recognized_pages(calls) == [2, 3, 2]
    assert not tools.sources.can_resume_pdf(sid)
    state.config.pdf_ocr['page_timeout'] = 15
    recovered = commands(monkeypatch, {2: 'Recovered middle page.'})
    assert tools.sources.can_resume_pdf(sid)
    tools.read_source(sid)
    assert recognized_pages(recovered) == [2]
    assert tools.sources.document(sid)['status'] == 'success'


@pytest.mark.parametrize('status', ['failed', 'empty'])
def test_non_timeout_failures_do_not_loop_on_every_read(tmp_path, monkeypatch, status):
    reader(monkeypatch, ['', ''])
    calls = commands(monkeypatch, {2: 'After settings change.'})
    state, tools, sid, _ = cached_partial(tmp_path, statuses=('success', status))
    for _ in range(3):
        tools.read_source(sid)
    assert not calls and not tools.sources.can_resume_pdf(sid)
    state.config.pdf_ocr['dpi'] = 144
    tools.read_source(sid)
    assert recognized_pages(calls) == [2] and tools.sources.document(sid)['status'] == 'success'


def test_interruption_keeps_completed_pages_and_unspent_tail(tmp_path, monkeypatch):
    reader(monkeypatch, ['', '', ''])
    state, tools, sid, old = cached_partial(tmp_path, statuses=('success', 'document_timeout', 'document_timeout'))
    calls = commands(monkeypatch, {2: 'Second page.', 3: 'Third page.'})
    run = subprocess.run
    def interrupted(argv, **kwargs):
        if Path(argv[0]).name == 'pdftoppm' and argv[argv.index('-f') + 1] == '3':
            raise KeyboardInterrupt()
        return run(argv, **kwargs)
    monkeypatch.setattr(subprocess, 'run', interrupted)
    with pytest.raises(KeyboardInterrupt):
        tools.read_source(sid)
    assert recognized_pages(calls) == [2]
    assert tools.sources.document(sid) == old
    resumed_calls = commands(monkeypatch, {3: 'Third page.'})
    state = SearchState(tmp_path, 'case')
    tools = SearchTools(state)
    tools.read_source(sid)
    assert recognized_pages(resumed_calls) == [3]
    current = tools.sources.document(sid)
    assert current['status'] == 'success' and page_text(current, 2) == 'Second page.'


def test_checkpoint_is_bound_to_original_bytes_and_options(tmp_path, monkeypatch):
    reader(monkeypatch, ['', ''])
    commands(monkeypatch, {}, fail_page=2, fail_stage='tesseract')
    state, tools, sid, old = cached_partial(tmp_path, statuses=('success', 'timeout'))
    tools.read_source(sid)
    _, path = tools.sources._pdf_checkpoint(sid, old['version'], state.config.pdf_ocr)
    record = json.loads(path.read_text())
    record['raw_sha256'] = digest(b'a different document')
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match='checkpoint integrity'):
        tools.read_source(sid)
    assert tools.sources.document(sid) == old


def test_disabled_ocr_can_be_enabled_without_replacing_saved_text(tmp_path, monkeypatch):
    reader(monkeypatch, ['', ''])
    calls = commands(monkeypatch, {2: 'Later OCR result.'})
    state, tools, sid, old = cached_partial(tmp_path, statuses=('success', 'disabled'), options=dict(enabled=False))
    assert not tools.sources.can_resume_pdf(sid)
    tools.read_source(sid)
    assert not calls
    state.config.pdf_ocr['enabled'] = True
    tools.read_source(sid)
    assert recognized_pages(calls) == [2]
    assert tools.sources.document(sid)['blocks'][:2] == old['blocks'][:2]


def test_pending_ocr_is_admitted_through_existing_read_guards(tmp_path, monkeypatch):
    from finmy.search.progress import query_read_feedback
    reader(monkeypatch, ['', ''])
    calls = commands(monkeypatch, {2: 'The fee appendix.'})
    state, tools, sid, old = cached_partial(tmp_path)
    text = old['blocks'][0]['text']
    span = dict(block=0, start=0, end=len(text))
    state.data['sources'][sid]['read_ranges'] = [dict(version=old['version'], **span)]
    state.data['sources'][sid]['query_read_attempts'] = [
        dict(query='fee appendix', version=old['version'], ranges=[span], marks=[]) for _ in range(2)]
    assert query_read_feedback(state, sid, 'fee appendix')
    state.data['research_directions'] = {'R1': dict(attempts=[
        dict(call=i, operation='read_source', source_id=sid, version=old['version'],
             query='fee appendix', outcome='no_gain', ranges=[]) for i in range(1, 5)])}
    state.config.research_direction['enabled'] = True
    assert research_path.guard(state, dict(action='read_source', source=sid, query='fee appendix')) is None
    result = tools.read_source(sid, query='fee appendix', agent_feedback=True)
    assert result['kind'] == 'source_version_changed' and recognized_pages(calls) == [2]


def test_installing_tools_resumes_a_partial_pdf(tmp_path, monkeypatch):
    reader(monkeypatch, ['', ''])
    calls = commands(monkeypatch, {}, missing={'tesseract'})
    state, tools, sid, _ = cached_partial(tmp_path, statuses=('success', 'missing_dependencies'))
    tools.read_source(sid)
    assert not calls
    calls = commands(monkeypatch, {2: 'The tail is now readable.'})
    tools.read_source(sid)
    assert recognized_pages(calls) == [2] and tools.sources.document(sid)['status'] == 'success'
