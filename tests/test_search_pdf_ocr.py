"""Local OCR supplements empty PDF pages without replacing native originals."""
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from finmy.search import pdf_ocr
from finmy.search.sources import parse_source
from finmy.search.state import SearchConfig, SearchState, digest
from finmy.search.tools import SearchTools
from test_search_candidate_review import offline


RAW = b'%PDF-1.4 synthetic PDF interpreted by the injected reader'


def reader(monkeypatch, pages):
    try:
        import pypdf as pdf
    except ImportError:
        import PyPDF2 as pdf

    class Page:
        def __init__(self, text):
            self.text = text

        def extract_text(self, *args, **kwargs):
            if isinstance(self.text, Exception):
                raise self.text
            return self.text

    monkeypatch.setattr(pdf, 'PdfReader', lambda *args, **kwargs: SimpleNamespace(
        pages=[Page(text) for text in pages], is_encrypted=False, metadata={}))


def commands(monkeypatch, texts, *, missing=(), fail_page=None, fail_stage=None, error='timeout'):
    """Emulate the two local binaries, retaining real temporary-file behavior."""
    calls, images = [], {}
    monkeypatch.setattr('shutil.which', lambda name: None if name in missing else '/fake/bin/' + name)

    def run(argv, **kwargs):
        assert isinstance(argv, (list, tuple)) and not kwargs.get('shell', False)
        assert 0 < kwargs['timeout'] <= 30
        executable = Path(argv[0]).name
        if executable == 'pdftoppm':
            page = int(argv[argv.index('-f') + 1])
            assert int(argv[argv.index('-l') + 1]) == page
            image = Path(str(argv[-1]) + '.png')
            images[str(image)] = page
        else:
            assert executable == 'tesseract'
            page = images[str(Path(argv[1]))]
            assert argv[2] == 'stdout'
        calls.append((executable, page, list(argv)))
        if page == fail_page and executable == fail_stage:
            if error == 'timeout':
                raise subprocess.TimeoutExpired(argv, kwargs['timeout'])
            raise subprocess.CalledProcessError(2, argv, stderr='Synthetic local OCR failure')
        output = ''
        if executable == 'pdftoppm':
            image.write_bytes(b'fake PNG passed only to the injected recognizer')
        else:
            output = texts.get(page, '')
        if not kwargs.get('text') and not kwargs.get('encoding'):
            output = output.encode()
        return subprocess.CompletedProcess(argv, 0, stdout=output, stderr='')

    monkeypatch.setattr(subprocess, 'run', run)
    return calls


def page_text(result, number):
    return ''.join(block['text'] for block in result['blocks'] if block['page'] == number)


def test_options_and_availability_are_local_and_explicit(monkeypatch):
    options = pdf_ocr.normalize_options()
    assert {key: options[key] for key in ('enabled', 'language', 'dpi', 'page_timeout', 'timeout')} == dict(
        enabled=True, language='eng', dpi=200, page_timeout=30, timeout=120)
    assert pdf_ocr.PARSER_VERSION == 'search-pdf-v5-ocr-resume'
    monkeypatch.setattr('shutil.which', lambda name: '/fake/' + name)
    assert pdf_ocr.available()
    assert not pdf_ocr.available(dict(enabled=False))
    monkeypatch.setattr('shutil.which', lambda name: None if name == 'tesseract' else '/fake/' + name)
    assert not pdf_ocr.available()


@pytest.mark.parametrize('options', [dict(enabled='yes'), dict(dpi=0), dict(dpi=True),
    dict(page_timeout=0), dict(timeout=0), dict(language=''), dict(dpi=601),
    dict(timeout=float('nan')), dict(page_timeout=float('inf')), dict(extra=True)])
def test_invalid_options_are_rejected(options):
    with pytest.raises(ValueError):
        pdf_ocr.normalize_options(options)


def test_native_pdf_never_invokes_ocr_and_preserves_page_locations(monkeypatch):
    texts = ['Native first paragraph.\n\nNative second paragraph.', 'Native second page.']
    reader(monkeypatch, texts)
    calls = commands(monkeypatch, {})
    result = pdf_ocr.parse_pdf(RAW)
    assert result['status'] == 'success' and not calls
    for number, original in enumerate(texts, 1):
        assert page_text(result, number) == original
        assert all(block['text'] == original[block['start']:block['end']]
                   for block in result['blocks'] if block['page'] == number)


def test_mixed_pdf_ocr_only_empty_page_and_keeps_original_page_numbers(monkeypatch):
    reader(monkeypatch, ['Native first page.', ' \n\t ', 'Native third page.'])
    calls = commands(monkeypatch, {2: 'Scanned approval statement.\n\nScanned qualification.'})
    result = parse_source(RAW, 'pdf', pdf_ocr=dict(language='eng+chi_sim', dpi=144))
    assert result['status'] == 'success'
    assert [(tool, page) for tool, page, _ in calls] == [('pdftoppm', 2), ('tesseract', 2)]
    assert {block['page'] for block in result['blocks']} == {1, 2, 3}
    assert page_text(result, 1) == 'Native first page.'
    assert 'Scanned approval statement.' in page_text(result, 2)
    assert page_text(result, 3) == 'Native third page.'
    assert isinstance(result['ocr'], dict)
    assert result['parser_version'] == pdf_ocr.PARSER_VERSION
    render, recognition = [argv for _, _, argv in calls]
    assert render[render.index('-r') + 1] == '144'
    assert recognition[recognition.index('-l') + 1] == 'eng+chi_sim'


@pytest.mark.parametrize('missing', ['pdftoppm', 'tesseract'])
@pytest.mark.parametrize('native', [False, True])
def test_missing_dependency_keeps_native_pages_and_reports_unreadable_scan(monkeypatch, missing, native):
    reader(monkeypatch, ['Native content.' if native else '', ''])
    calls = commands(monkeypatch, {}, missing={missing})
    result = pdf_ocr.parse_pdf(RAW)
    assert not calls
    assert result['status'] in {'success', 'partial'} if native else result['status'] == 'empty'
    assert page_text(result, 1) == ('Native content.' if native else '')
    diagnostic = json.dumps(result['ocr']).lower()
    assert missing in diagnostic


@pytest.mark.parametrize('stage', ['pdftoppm', 'tesseract'])
@pytest.mark.parametrize('error', ['timeout', 'failed'])
def test_one_page_failure_does_not_discard_other_native_or_ocr_pages(monkeypatch, stage, error):
    reader(monkeypatch, ['Native first page.', '', ''])
    calls = commands(monkeypatch, {3: 'Recovered third page.'},
                     fail_page=2, fail_stage=stage, error=error)
    result = pdf_ocr.parse_pdf(RAW)
    assert result['status'] in {'success', 'partial'}
    assert page_text(result, 1) == 'Native first page.'
    assert page_text(result, 3).strip() == 'Recovered third page.'
    assert not page_text(result, 2).strip()
    assert sum(tool == stage and page == 2 for tool, page, _ in calls) == 1
    diagnostic = json.dumps(result['ocr']).lower()
    assert ('timeout' in diagnostic or 'timed' in diagnostic) if error == 'timeout' else (
        'fail' in diagnostic or 'error' in diagnostic)
    assert all(not Path(argv[-1]).parent.exists() for tool, _, argv in calls if tool == 'pdftoppm')


def test_blank_ocr_output_does_not_claim_a_usable_document(monkeypatch):
    reader(monkeypatch, ['', ''])
    calls = commands(monkeypatch, {1: ' \n ', 2: ''})
    result = pdf_ocr.parse_pdf(RAW)
    assert result['status'] == 'empty'
    assert not any(block['text'].strip() for block in result['blocks'])
    assert len([row for row in calls if row[0] == 'tesseract']) == 2


def test_native_page_extraction_failure_can_fall_back_without_losing_later_page(monkeypatch):
    reader(monkeypatch, ['Native first page.', ValueError('Synthetic extraction failure'), 'Native last page.'])
    calls = commands(monkeypatch, {2: 'OCR recovered middle page.'})
    result = pdf_ocr.parse_pdf(RAW)
    assert result['status'] in {'success', 'partial'}
    assert page_text(result, 1) == 'Native first page.'
    assert page_text(result, 2).strip() == 'OCR recovered middle page.'
    assert page_text(result, 3) == 'Native last page.'
    assert [(tool, page) for tool, page, _ in calls] == [('pdftoppm', 2), ('tesseract', 2)]


def test_disabled_ocr_preserves_native_text_without_running_binaries(monkeypatch):
    reader(monkeypatch, ['Native original.', ''])
    calls = commands(monkeypatch, {2: 'Must not be used.'})
    result = pdf_ocr.parse_pdf(RAW, ocr=dict(enabled=False))
    assert not calls
    assert page_text(result, 1) == 'Native original.' and not page_text(result, 2).strip()


def test_truly_blank_pdf_pages_do_not_invoke_ocr(monkeypatch):
    from io import BytesIO
    try:
        from pypdf import PdfWriter
    except ImportError:
        from PyPDF2 import PdfWriter

    document = PdfWriter()
    for _ in range(2):
        document.add_blank_page(width=612, height=792)
    raw = BytesIO()
    document.write(raw)
    calls = commands(monkeypatch, {})
    result = pdf_ocr.parse_pdf(raw.getvalue())
    assert result['status'] == 'empty' and not calls
    assert {block['page'] for block in result['blocks']} == {1, 2}
    assert not result['ocr']['attempted']


def test_document_deadline_stops_later_ocr_but_keeps_native_pages(monkeypatch):
    reader(monkeypatch, ['', '', 'Native page after the deadline.'])
    calls = commands(monkeypatch, {1: 'First scanned page.'})
    clock, timeouts = [0.0], []
    monkeypatch.setattr(pdf_ocr, 'monotonic', lambda: clock[0])
    fake_run = subprocess.run
    def elapsed_run(argv, **kwargs):
        timeouts.append(kwargs['timeout'])
        result = fake_run(argv, **kwargs)
        clock[0] += 0.4 if Path(argv[0]).name == 'pdftoppm' else 0.6
        return result
    monkeypatch.setattr(subprocess, 'run', elapsed_run)
    result = pdf_ocr.parse_pdf(RAW, ocr=dict(timeout=1))
    assert [(tool, page) for tool, page, _ in calls] == [('pdftoppm', 1), ('tesseract', 1)]
    assert timeouts == pytest.approx([1.0, 0.6])
    assert page_text(result, 1) == 'First scanned page.'
    assert page_text(result, 3) == 'Native page after the deadline.'
    assert result['status'] == 'partial'
    assert any(row['page'] == 2 and row['status'] == 'document_timeout' for row in result['ocr']['pages'])


def test_pdf_ocr_configuration_survives_resume_and_controls_parsing(tmp_path, monkeypatch):
    reader(monkeypatch, [''])
    calls = commands(monkeypatch, {1: 'Disabled OCR must not return this.'})
    options = dict(enabled=False, language='eng+chi_sim', dpi=144, page_timeout=10, timeout=45)
    state = SearchState(tmp_path, 'case', task=dict(target_type='event', target_name='Orion',
        query_text='Find the approval.'), config=SearchConfig(pdf_ocr=options))
    tools = SearchTools(state)
    sid = tools.sources.register('https://example.org/disabled-scan.pdf')
    document = tools.sources.save_raw(sid, RAW, 'pdf')
    assert document['status'] == 'empty' and document['ocr']['options'] == options
    resumed = SearchState(tmp_path, 'case')
    assert resumed.config.pdf_ocr == options
    assert SearchTools(resumed).read_source(sid)['status'] == 'empty'
    assert not calls


def empty_cache(tmp_path):
    state = SearchState(tmp_path, 'case', task=dict(target_type='event', target_name='Orion approval',
        query_text='Find the original Orion approval.'))
    def forbidden(url):
        pytest.fail('Cached PDF recovery must not download the original again')
    tools = SearchTools(state, fetcher=forbidden)
    sid = tools.sources.register('https://example.org/scanned-report.pdf')
    old = tools.sources.save_raw(sid, RAW, 'pdf', parsed=dict(status='empty', parser_version='search-v3',
        encoding=None, blocks=[dict(page=1, paragraph=1, start=0, end=0, text='')]))
    return state, tools, sid, old


@pytest.mark.parametrize('cursor', [{}, {'block': 0, 'offset': 4}])
def test_empty_pdf_recovers_locally_into_new_version_and_reuses_it(tmp_path, monkeypatch, cursor):
    reader(monkeypatch, [''])
    calls = commands(monkeypatch, {1: 'OCR recovered the approval.'})
    state, tools, sid, old = empty_cache(tmp_path)
    old_folder = state.root / 'sources' / sid / old['version']
    original_parse = (old_folder / 'parsed.json').read_bytes()
    result = tools.read_source(sid, location=cursor)
    assert result['version'] != old['version']
    if cursor:
        assert result['kind'] == 'source_version_changed' and result['operation_deferred']
        assert not result['spans'] and not state.data['sources'][sid].get('read_ranges')
        assert result['previous_version'] == old['version'] and result['requested_location'] == cursor
        result = tools.read_source(sid, location=result['next_location'])
    assert 'OCR recovered the approval.' in ''.join(span['text'] for span in result['spans'])
    current = tools.sources.document(sid)
    assert current['parent_version'] == old['version']
    assert current['raw_sha256'] == digest(RAW)
    assert tools.sources.document(sid, old['version']) == old
    assert (old_folder / 'parsed.json').read_bytes() == original_parse
    assert (old_folder / 'raw').read_bytes() == RAW
    assert len(calls) == 2
    assert tools.sources.save_raw(sid, RAW, 'pdf')['version'] == current['version']
    resumed = SearchState(tmp_path, 'case')
    SearchTools(resumed).read_source(sid)
    assert len(calls) == 2 and resumed.data['sources'][sid]['version'] == current['version']
    assert all(row['version'] == current['version'] for row in resumed.data['sources'][sid]['read_ranges'])


def test_installing_missing_binary_allows_old_empty_cache_recovery(tmp_path, monkeypatch):
    reader(monkeypatch, [''])
    missing_calls = commands(monkeypatch, {}, missing={'tesseract'})
    state, tools, sid, old = empty_cache(tmp_path)
    assert tools.read_source(sid)['status'] == 'empty'
    assert not missing_calls and state.data['sources'][sid]['version'] == old['version']
    recovered_calls = commands(monkeypatch, {1: 'The approval is now readable.'})
    result = tools.read_source(sid)
    assert result['version'] != old['version'] and result['spans']
    assert len(recovered_calls) == 2


def test_cached_ocr_timeout_retries_are_bounded_across_resume(tmp_path, monkeypatch):
    reader(monkeypatch, [''])
    calls = commands(monkeypatch, {}, fail_page=1, fail_stage='tesseract')
    state, tools, sid, old = empty_cache(tmp_path)
    assert tools.read_source(sid)['status'] == 'empty'
    assert len(calls) == 2
    for _ in range(5):
        resumed = SearchState(tmp_path, 'case')
        result = SearchTools(resumed).read_source(sid)
        assert result['status'] == 'empty' and result['version'] == old['version']
    assert len(calls) == 6 and not resumed.data['sources'][sid].get('read_ranges')
    assert resumed.data['sources'][sid].get('ocr_attempts')


def test_new_download_ocr_failure_is_not_retried_by_same_read(tmp_path, monkeypatch):
    reader(monkeypatch, [''])
    calls = commands(monkeypatch, {}, fail_page=1, fail_stage='tesseract')
    state = SearchState(tmp_path, 'case', task=dict(target_type='event', target_name='Orion',
        query_text='Find the approval.'))
    fetched = []
    def fetch(url):
        fetched.append(url)
        return RAW, 'pdf', None
    tools = SearchTools(state, fetcher=fetch)
    sid = tools.sources.register('https://example.org/new-scan.pdf')
    assert tools.read_source(sid)['status'] == 'empty'
    assert len(calls) == 2 and len(fetched) == 1
    assert tools.read_source(sid)['status'] == 'empty'
    assert len(calls) == 4 and len(fetched) == 1


def test_successful_native_cached_parse_is_frozen(tmp_path, monkeypatch):
    state, tools, sid, _ = empty_cache(tmp_path)
    text = 'Previously extracted native original.'
    native = tools.sources.save_raw(sid, RAW + b' native revision', 'pdf', parsed=dict(
        status='success', parser_version='search-v3', encoding=None,
        blocks=[dict(page=1, paragraph=1, start=0, end=len(text), text=text)]))
    monkeypatch.setattr(pdf_ocr, 'parse_pdf', lambda *args, **kwargs: pytest.fail('Successful locations are frozen'))
    result = tools.read_source(sid)
    assert result['version'] == native['version']
    assert ''.join(span['text'] for span in result['spans']) == text
    assert tools.sources.document(sid) == native


def test_interrupted_ocr_attempt_can_resume_from_saved_empty_original(tmp_path, monkeypatch):
    reader(monkeypatch, [''])
    calls = commands(monkeypatch, {1: 'Recovered after interruption.'})
    state, _, sid, old = empty_cache(tmp_path)
    options = pdf_ocr.normalize_options(state.config.pdf_ocr)
    key = digest(dict(version=old['version'], parser_version=pdf_ocr.PARSER_VERSION, options=options))
    state.data['sources'][sid]['ocr_attempts'] = {key: dict(status='started',
        parent_version=old['version'], parser_version=pdf_ocr.PARSER_VERSION, options=options)}
    state.save()
    resumed = SearchState(tmp_path, 'case')
    result = SearchTools(resumed).read_source(sid)
    assert result['version'] != old['version'] and result['spans']
    assert resumed.data['sources'][sid]['ocr_attempts'][key]['status'] == 'recovered'
    assert len(calls) == 2


def test_old_empty_pdf_read_returns_ocr_failure_diagnostics(tmp_path, monkeypatch):
    reader(monkeypatch, [''])
    commands(monkeypatch, {}, fail_page=1, fail_stage='tesseract')
    state, tools, sid, old = empty_cache(tmp_path)
    result = tools.read_source(sid)
    assert result['status'] == 'empty' and result['version'] == old['version']
    diagnostic = result['acquisition_error']['ocr']
    assert diagnostic['attempted'] and diagnostic['pages'][0]['status'] == 'timeout'
    assert diagnostic['pages'][0]['page'] == 1
    assert 'timed out' in diagnostic['pages'][0]['error'].lower()
    assert tools.sources.document(sid, old['version']) == old
    retry = tools.read_source(sid)['acquisition_error']['ocr']
    assert retry['pages'][0]['status'] == 'timeout' and retry['pages'][0]['attempts'] == 2


def test_new_mixed_pdf_ocr_failure_does_not_trigger_another_download(tmp_path, monkeypatch):
    reader(monkeypatch, ['Native page remains usable.', ''])
    calls = commands(monkeypatch, {}, fail_page=2, fail_stage='tesseract')
    state = SearchState(tmp_path, 'case', task=dict(target_type='event', target_name='Orion',
        query_text='Find the approval.'))
    downloads = []
    def fetch(url):
        downloads.append(url)
        return RAW, 'pdf', None
    tools = SearchTools(state, fetcher=fetch)
    sid = tools.sources.register('https://example.org/mixed.pdf')
    result = tools.read_source(sid)
    assert result['status'] == 'partial' and len(downloads) == 1
    assert 'Native page remains usable.' in ''.join(span['text'] for span in result['spans'])
    tools.read_source(sid)
    assert len(downloads) == 1 and len(calls) == 4


def test_already_read_partial_pdf_keeps_its_original_locations(tmp_path, monkeypatch):
    calls = commands(monkeypatch, {})
    state, tools, sid, _ = empty_cache(tmp_path)
    text = 'Previously read partial original.'
    partial = tools.sources.save_raw(sid, RAW + b' partial revision', 'pdf', parsed=dict(
        status='partial', parser_version='search-v3', encoding=None,
        blocks=[dict(page=1, paragraph=1, start=0, end=len(text), text=text)]))
    tools.sources.can_complete_partial = False
    tools.read_source(sid)
    monkeypatch.setattr(pdf_ocr, 'parse_pdf', lambda *args, **kwargs: pytest.fail('Read locations must stay frozen'))
    resumed = SearchState(tmp_path, 'case')
    def forbidden(url):
        pytest.fail('An already-read partial must not download again')
    result = SearchTools(resumed, fetcher=forbidden).read_source(sid, location=dict(block=0, offset=5))
    assert result['version'] == partial['version'] and result['spans'][0]['start'] == 5
    assert result['spans'][0]['text'] == text[5:] and not calls


def test_partial_search_body_adopts_larger_pdf_despite_one_ocr_failure(tmp_path, monkeypatch):
    intro = 'The original confirms the Orion approval and its conditions.'
    native = intro + ' The directors approved the transfer.' * 20
    reader(monkeypatch, [native, '', ''])
    calls = commands(monkeypatch, {3: 'OCR confirms that the transfer was completed.'},
                     fail_page=2, fail_stage='tesseract')
    state = SearchState(tmp_path, 'case', task=dict(target_type='event', target_name='Orion',
        query_text='Orion approval and completion.'))
    downloads = []
    def fetch(url):
        downloads.append(url)
        return RAW, 'pdf', None
    tools = SearchTools(state, fetcher=fetch)
    sid = tools.sources.register('https://example.org/full-mixed.pdf')
    old = tools.sources.save_raw(sid, intro.encode(), 'txt', partial=True)
    result = tools.read_source(sid)
    assert result['version'] != old['version'] and result['status'] == 'partial'
    body = ''.join(span['text'] for span in result['spans'])
    assert native in body and 'OCR confirms that the transfer was completed.' in body
    current = tools.sources.document(sid)
    assert {row['page']: row['status'] for row in current['ocr']['pages']} == {2: 'timeout', 3: 'success'}
    assert state.data['sources'][sid]['acquisition_attempts'][old['version']]['status'] == 'expanded'
    assert tools.sources.document(sid, old['version']) == old
    tools.read_source(sid)
    assert len(downloads) == 1 and len(calls) == 6
