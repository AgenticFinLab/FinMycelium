"""Page-preserving PDF extraction with optional, local Tesseract fallback."""
from io import BytesIO
import math
import os
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic


PARSER_VERSION = 'search-pdf-v4-ocr'
DEFAULT_OPTIONS = dict(enabled=True, language='eng', dpi=200, page_timeout=30, timeout=120)


def normalize_options(options=None):
    if options is None:
        options = {}
    if not isinstance(options, dict) or set(options) - set(DEFAULT_OPTIONS):
        raise ValueError('Invalid pdf_ocr options')
    options = {**DEFAULT_OPTIONS, **options}
    if type(options['enabled']) is not bool:
        raise ValueError('pdf_ocr.enabled must be boolean')
    if not isinstance(options['language'], str) or not re.fullmatch(
            r'[A-Za-z0-9_]+(?:\+[A-Za-z0-9_]+)*', options['language']):
        raise ValueError('pdf_ocr.language must name Tesseract languages, e.g. eng+chi_sim')
    if type(options['dpi']) is not int or not 72 <= options['dpi'] <= 600:
        raise ValueError('pdf_ocr.dpi must be an integer in 72..600')
    for key in ('page_timeout', 'timeout'):
        value = options[key]
        if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
            raise ValueError('pdf_ocr.' + key + ' must be positive and finite')
    return options


def available(options=None):
    return bool(normalize_options(options)['enabled'] and
                all(shutil.which(tool) for tool in ('pdftoppm', 'tesseract')))


def _blank_page(page):
    """An explicitly empty content stream needs no recognition; unknowns do."""
    try:
        content = page.get_contents()
        return content is None or not content.get_data().strip()
    except (AttributeError, TypeError, ValueError):
        return False


def parse_pdf(raw, encoding=None, *, ocr=None):
    from .sources import pdf_blocks
    try:
        from pypdf import PdfReader
    except ImportError:
        from PyPDF2 import PdfReader

    options = normalize_options(ocr)
    reader = PdfReader(BytesIO(raw))
    if reader.is_encrypted:
        raise ValueError('Encrypted PDF is not supported')
    tools = {name: shutil.which(name) for name in ('pdftoppm', 'tesseract')}
    diagnostic = dict(engine='tesseract', options=options, attempted=False,
                      missing_tools=[name for name, path in tools.items() if not path], pages=[])
    blocks, incomplete = [], False
    work = None
    deadline = None
    env = dict(os.environ)
    env.setdefault('OMP_THREAD_LIMIT', '1')
    try:
        for number, page in enumerate(reader.pages, 1):
            native_error = None
            try:
                text = page.extract_text() or ''
            except Exception as exc:
                text, native_error = '', str(exc)
            if text.strip():
                blocks.extend(pdf_blocks(text, number))
                continue
            if native_error is None and _blank_page(page):
                blocks.extend(pdf_blocks(text, number))
                continue
            report = dict(page=number)
            if native_error:
                report['native_error'] = native_error
            diagnostic['pages'].append(report)
            if not options['enabled']:
                report['status'] = 'disabled'
            elif diagnostic['missing_tools']:
                report['status'] = 'missing_dependencies'
            elif deadline is not None and monotonic() >= deadline:
                report['status'] = 'document_timeout'
            else:
                if deadline is None:
                    deadline = monotonic() + options['timeout']
                page_deadline = min(deadline, monotonic() + options['page_timeout'])

                def remaining():
                    seconds = page_deadline - monotonic()
                    if seconds <= 0:
                        raise subprocess.TimeoutExpired('PDF OCR', options['page_timeout'])
                    return seconds

                try:
                    if work is None:
                        work = TemporaryDirectory(prefix='finmy-pdf-ocr-')
                        (Path(work.name) / 'input.pdf').write_bytes(raw)
                    prefix = Path(work.name) / ('page-' + str(number))
                    diagnostic['attempted'] = True
                    # Bound image dimensions as well as execution time. Ordinary
                    # A4/letter pages are rendered at the configured resolution.
                    subprocess.run([tools['pdftoppm'], '-f', str(number), '-l', str(number),
                                    '-singlefile', '-r', str(options['dpi']),
                                    '-scale-to', str(options['dpi'] * 12), '-png',
                                    str(Path(work.name) / 'input.pdf'), str(prefix)],
                                   check=True, capture_output=True, timeout=remaining(), env=env)
                    result = subprocess.run([tools['tesseract'], str(prefix) + '.png', 'stdout',
                                             '-l', options['language'], '--psm', '3'],
                                            check=True, capture_output=True, text=True,
                                            encoding='utf-8', errors='replace', timeout=remaining(), env=env)
                    text = result.stdout or ''
                    report['status'] = 'success' if text.strip() else 'empty'
                except subprocess.TimeoutExpired:
                    report.update(status='timeout', error='Local PDF OCR timed out')
                except (subprocess.CalledProcessError, OSError) as exc:
                    detail = getattr(exc, 'stderr', None) or str(exc)
                    if isinstance(detail, bytes):
                        detail = detail.decode('utf-8', errors='replace')
                    report.update(status='failed', error=detail[-2000:])
                finally:
                    if work is not None:
                        (Path(work.name) / ('page-' + str(number) + '.png')).unlink(missing_ok=True)
            extracted = pdf_blocks(text, number)
            if report['status'] == 'success':
                for block in extracted:
                    block['extraction'] = 'ocr'
            else:
                incomplete = True
            blocks.extend(extracted)
    finally:
        if work is not None:
            work.cleanup()
    usable = any(block['text'].strip() for block in blocks)
    return dict(blocks=blocks, status=('partial' if incomplete else 'success') if usable else 'empty',
                parser_version=PARSER_VERSION, encoding=encoding, ocr=diagnostic)
