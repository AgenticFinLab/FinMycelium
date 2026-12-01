"""Extract only the PDF pages or worksheet rows specified by a master seed."""

from datetime import date, datetime
from functools import lru_cache
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from csv_seed import CsvSeedStore
from finmy.search.sources import FetchedDocument, canonical_url, fetch_public, pdf_blocks
from finmy.search.state import digest


def seed_locators(hints):
    result = {}
    url = None
    for item in hints:
        if item.startswith(('http://', 'https://')):
            url = canonical_url(item)
            parts = urlsplit(item)
            fragment = re.fullmatch(r'page=([1-9]\d*)', parts.fragment)
            if fragment and parts.path.lower().endswith('.pdf'):
                result.setdefault(url, {'kind': 'pdf', 'numbers': []})['numbers'].append(int(fragment[1]))
        elif url and urlsplit(url).path.lower().endswith('.xls'):
            row = re.search(r'\bAnnual worksheet row ([1-9]\d*)\b', item, flags=re.IGNORECASE)
            if row:
                result.setdefault(url, {'kind': 'xls', 'numbers': []})['numbers'].append(int(row[1]))
    return {url: {**loc, 'numbers': sorted(set(loc['numbers']))} for url, loc in result.items()}


def customer_counts(task):
    return {int(match[1].replace(',', '')) for keyword in task['key_words']
            if (match := re.fullmatch(r'([\d,]+) customers', keyword, re.IGNORECASE))}


def pdf_pages(raw, numbers, task):
    try:
        from pypdf import PdfReader
    except ImportError:
        from PyPDF2 import PdfReader
    reader = PdfReader(BytesIO(raw))
    if reader.is_encrypted:
        return [], 'encrypted_pdf'
    if any(page > len(reader.pages) for page in numbers):
        return [], 'page_out_of_range'
    blocks = []
    for page in numbers:
        text = reader.pages[page - 1].extract_text() or ''
        if not text.strip():
            return [], 'page_text_missing'
        page_blocks = pdf_blocks(text, page)
        page_blocks[0]['text'] = f'PDF physical page {page}\n' + page_blocks[0]['text']
        blocks.extend(page_blocks)
    anchors = customer_counts(task)
    observed = {int(value.replace(',', '')) for block in blocks
                for value in re.findall(r'(?<!\d)\d+(?:,\d{3})*(?!\d)', block['text'])}
    return blocks, 'anchor_unconfirmed' if anchors and not anchors & observed else 'matched'


def normalized(value):
    return ' '.join(re.findall(r'\w+', str(value).casefold()))


def cell_day(value):
    if isinstance(value, date):
        return value.isoformat()[:10]
    for fmt in ('%m/%d/%Y', '%m/%d/%y', '%Y-%m-%d', '%m/%d/%Y %H:%M:%S'):
        try:
            return datetime.strptime(str(value).strip(), fmt).date().isoformat()
        except ValueError:
            continue
    return ''


def workbook_rows(raw, numbers, task):
    try:
        import xlrd
    except ImportError:
        return [], 'xlrd_missing'
    workbook = xlrd.open_workbook(file_contents=raw, logfile=StringIO())
    matches = []
    reasons = []
    for sheet in workbook.sheets():
        blocks, reason = worksheet_blocks(sheet, workbook.datemode, numbers, task, xlrd)
        reasons.append(reason)
        if blocks:
            matches.append(blocks)
    if len(matches) == 1:
        return matches[0], 'matched'
    if matches:
        return [], 'worksheet_ambiguous'
    return [], next((reason for reason in reasons if reason != 'unsupported_worksheet_schema'),
                    'unsupported_worksheet_schema')


def worksheet_blocks(sheet, datemode, numbers, task, xlrd):
    headers = None
    for ind in range(min(12, sheet.nrows)):
        row = sheet.row_values(ind)
        if {'date event began', 'area affected'} <= {normalized(v) for v in row}:
            headers = row
            break
    if headers is None:
        return [], 'unsupported_worksheet_schema'
    header_index = {normalized(v): i for i, v in enumerate(headers) if str(v).strip()}
    day_column = header_index['date event began']
    area_column = header_index['area affected']
    count_column = header_index.get('number of customers affected')
    keywords = task['key_words']
    keyword_areas = {normalized(value) for value in keywords}
    customer_anchors = customer_counts(task)
    anchor_day = task.get('coverage_start', '')
    blocks = []
    for row_number in numbers:
        if row_number > sheet.nrows:
            return [], 'worksheet_row_out_of_range'
        cells = sheet.row(row_number - 1)
        values = [xlrd.xldate_as_datetime(c.value, datemode) if c.ctype == xlrd.XL_CELL_DATE else c.value
                  for c in cells]
        count = values[count_column] if count_column is not None else None
        count_text = str(count).replace(',', '').removesuffix('.0').strip()
        count_matches = count_text.isdecimal() and int(count_text) in customer_anchors
        count_conflict = bool(customer_anchors) and count_text.isdecimal() and not count_matches
        if cell_day(values[day_column]) != anchor_day or count_conflict or not (
                normalized(values[area_column]) in keyword_areas or count_matches):
            return [], 'worksheet_row_event_mismatch'
        fields = []
        for header, value in zip(headers, values):
            if not str(header).strip() or not str(value).strip():
                continue
            if isinstance(value, datetime):
                if normalized(header).startswith('time '):
                    value = value.time().isoformat()
                elif normalized(header).startswith('date '):
                    value = value.date().isoformat()
            fields.append(f'{header}: {value}')
        blocks.append({'paragraph': row_number, 'text': '\n'.join([f'Worksheet {sheet.name}, row {row_number}', *fields])})
    return blocks, 'matched'


@lru_cache(maxsize=2)
def archive_entries(root, ledger_sha):
    ledger = root / 'drive-energy.jsonl'
    if digest(ledger.read_bytes()) != ledger_sha:
        raise ValueError('The workbook archive receipt changed during the search')
    verified = {}
    for line in ledger.read_text(encoding='utf-8-sig').splitlines():
        row = json.loads(line)
        if not isinstance(row, list) or len(row) != 3:
            continue
        url, size, filename = row
        if isinstance(size, int) and filename == digest(url.encode()) + '.xls':
            verified[canonical_url(url)] = (size, filename)
    return verified


class LocatedSeedStore(CsvSeedStore):
    def __init__(self, state, fetcher):
        super().__init__(state, fetcher)
        self.locators = state.data['task'].get('seed_locators', {})
        if fetcher is None and state.config.allow_network:
            self.fetcher = lambda url: self.fetch_seed(url, lambda: fetch_public(url, state.config))
            self.partial_fetcher = lambda url: self.fetch_seed(
                url, lambda: fetch_public(url, state.config, timeout=min(20, state.config.timeout)))

    def fetch_seed(self, url, fetch):
        cache = os.environ.get('FINMY_WORKBOOK_ARCHIVE')
        locator = self.locators.get(url, {})
        if cache and locator.get('kind') == 'xls':
            root = Path(cache)
            receipt = root / 'drive-energy.jsonl'
            ledger_hash = digest(receipt.read_bytes())
            entry = archive_entries(root, ledger_hash).get(url)
            if entry:
                size, filename = entry
                path = root / filename
                if path.is_file() and 0 < size <= self.state.config.max_download_bytes and path.stat().st_size == size:
                    raw = path.read_bytes()
                    if raw.startswith(bytes.fromhex('d0cf11e0a1b11ae1')):
                        return FetchedDocument(raw, 'unsupported', None, {
                            'requested_url': url, 'final_url': url, 'origin': 'curation_workbook_archive',
                            'archive_receipt_sha256': ledger_hash, 'archive_file': filename,
                        })
        return fetch()

    def save_raw(self, sid, raw, kind, encoding=None, partial=False, *, fetch_metadata=None, parsed=None):
        locator = self.locators.get(self.state.data['sources'][sid]['url'])
        if locator:
            if partial:
                return None  # A provider excerpt has no verified physical location.
            try:
                if locator['kind'] == 'pdf' and kind == 'pdf':
                    blocks, reason = pdf_pages(raw, locator['numbers'], self.state.data['task'])
                elif locator['kind'] == 'xls' and raw.startswith(bytes.fromhex('d0cf11e0a1b11ae1')):
                    blocks, reason = workbook_rows(raw, locator['numbers'], self.state.data['task'])
                else:
                    blocks, reason = [], 'unexpected_content_type'
            except Exception as exc:
                blocks, reason = [], f'locator_parse_error:{type(exc).__name__}'
            metadata = {'seed_locator': locator, 'seed_locator_status': reason,
                        'source_origin': (fetch_metadata or {}).get('origin', 'direct')}
            parsed = {'blocks': blocks, 'status': 'success' if blocks else 'empty',
                      'parser_version': 'skill-seed-locator-v1', 'metadata': metadata}
            kind = locator['kind']
        return super().save_raw(sid, raw, kind, encoding, partial,
                                fetch_metadata=fetch_metadata, parsed=parsed)
