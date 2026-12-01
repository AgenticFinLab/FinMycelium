"""Read located source rows using complete identifier values from master keywords."""

import csv
from io import StringIO
import re
from urllib.parse import urlsplit

from finmy.search.sources import SourceStore, canonical_url

IDENTIFIER_COLUMNS = {'id', 'eventid', 'eventnumber', 'incidentid', 'incidentnumber', 'recordid'}


def source_rows(raw, keywords, encoding=None):
    identifiers = {word.casefold() for word in keywords
                   if re.fullmatch(r'(?=.*\d)[A-Za-z0-9_-]{3,48}', word)}
    for charset in dict.fromkeys([encoding or 'utf-8-sig', 'utf-8-sig', 'cp1252']):
        try:
            text = raw.decode(charset).lstrip('\ufeff')
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ValueError('Unsupported CSV encoding')
    rows = csv.DictReader(StringIO(text, newline=''))
    columns = [k for k in (rows.fieldnames or []) if re.sub(r'[^a-z0-9]', '', k.casefold()) in IDENTIFIER_COLUMNS]
    matches = {}
    for record_no, row in enumerate(rows, 1):
        for column in columns:
            value = (row.get(column) or '').strip()
            key = value.casefold().rsplit('/', 1)[-1]
            if key in identifiers:
                matches.setdefault((column, key), []).append((record_no, row))
    # Repeated rows for one key are useful history. Competing keys are ambiguous.
    if len(matches) != 1:
        return [], 'identifier_absent' if not matches else 'ambiguous_identifier'
    (column, _), selected = next(iter(matches.items()))
    blocks = []
    for record_no, row in selected:
        if None in row:
            return [], 'malformed_row'
        values = '\n'.join(f'{name}: {value}' for name, value in row.items() if value and value.strip())
        blocks.append({'paragraph': record_no, 'text': f'CSV data record {record_no} ({column} = {row[column]})\n{values}'})
    return blocks, 'matched'


class CsvSeedStore(SourceStore):
    def __init__(self, state, fetcher):
        super().__init__(state, fetcher)
        self.csv_seeds = {canonical_url(url) for url in state.data['task']['seed_urls']
                          if urlsplit(url).path.lower().endswith('.csv')}

    def save_raw(self, sid, raw, kind, encoding=None, partial=False, *, fetch_metadata=None, parsed=None):
        if self.state.data['sources'][sid]['url'] in self.csv_seeds:
            if partial:
                # Whole-table previews do not establish the selected event row.
                return None
            if kind in {'html', 'pdf'}:
                blocks, reason = [], 'unexpected_content_type'
            else:
                blocks, reason = source_rows(raw, self.state.data['task']['key_words'], encoding)
            kind = 'csv'
            parsed = {'blocks': blocks, 'status': 'success' if blocks else 'empty',
                      'parser_version': 'skill-csv-identifier-v1', 'csv_match': reason}
        return super().save_raw(sid, raw, kind, encoding, partial,
                                fetch_metadata=fetch_metadata, parsed=parsed)
