"""Versioned raw sources and stable paragraph/page locations."""
from dataclasses import dataclass, field
from pathlib import Path
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
import time
from urllib.parse import urlsplit, urlunsplit
import ipaddress
import json
import re
import socket

from .state import digest, now, write_json
from .html import extract_html, navigation_hints


def canonical_url(url):
    p = urlsplit(url)
    if p.scheme not in {'http', 'https'} or not p.hostname or p.username or p.password:
        raise ValueError('Expected public HTTP(S) source URL')
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path or '/', p.query, ''))


def pdf_blocks(text, page, max_chars=1600):
    """Located slices of extracted page text, not claimed PDF layout paragraphs.

    Prefer blank lines and sentence-ending line breaks. For long uninterrupted
    passages use sentence/line boundaries; never split a word or table row merely
    to meet the soft size target. Offsets preserve every extracted character.
    """
    boundaries = {0, len(text)}
    boundaries.update(m.end() for m in re.finditer(r'\n[ \t]*\n|[.!?。！？][\"”’)]?[ \t]*\n', text))
    blocks = []
    points = sorted(boundaries)
    for start, end in zip(points, points[1:]):
        while end - start > max_chars:
            passage = text[start:end]
            # Prefer complete extracted lines, including rows with dotted leaders.
            pattern = r'\n' if '\n' in passage else r'[.!?。！？][\"”’)]?\s+'
            candidates = [start + m.end() for m in re.finditer(pattern, passage)]
            before = [p for p in candidates if p <= start + max_chars]
            cut = max(before) if before else next(iter(candidates), end)
            if cut == end:
                break
            blocks.append(dict(page=page, paragraph=len(blocks)+1,
                               start=start, end=cut, text=text[start:cut]))
            start = cut
        blocks.append(dict(page=page, paragraph=len(blocks)+1,
                           start=start, end=end, text=text[start:end]))
    return blocks or [dict(page=page, paragraph=1, start=0, end=0, text='')]


@dataclass
class FetchedDocument:
    raw: bytes
    kind: str
    encoding: str | None = None
    metadata: dict = field(default_factory=dict)

    def __iter__(self):
        # Preserve the public three-item fetcher contract used by offline callers.
        return iter((self.raw, self.kind, self.encoding))


def parse_source(raw, kind, encoding=None, *, url='', pdf_ocr=None):
    if kind == 'html':
        return extract_html(raw, encoding, url=url)
    if kind == 'pdf':
        from .pdf_ocr import parse_pdf
        return parse_pdf(raw, encoding, ocr=pdf_ocr)
    elif kind == 'txt':
        text = raw.decode(encoding or 'utf-8')
        blocks = [dict(paragraph=i+1, text=p) for i, p in
                  enumerate(x for x in text.split('\n\n') if x.strip())]
    else:
        return dict(blocks=[], status='unsupported', parser_version='search-v3', encoding=encoding)
    return dict(blocks=blocks, status='success' if any(b['text'].strip() for b in blocks) else 'empty',
                parser_version='search-v3', encoding=encoding)


def parse_document(raw, kind, encoding=None):
    """Compatibility helper; persisted documents also retain parsing diagnostics."""
    return parse_source(raw, kind, encoding)['blocks']


def fetch_public(url, config, *, timeout=None):
    """Bounded ordinary HTML/PDF download; redirects are validated individually."""
    if not config.allow_network:
        raise PermissionError('Network execution is disabled')
    import requests
    from urllib.parse import urljoin
    requested_url = url
    deadline = time.monotonic() + (timeout if timeout is not None else config.timeout)
    for _ in range(6):
        url = canonical_url(url)
        p = urlsplit(url)
        addresses = socket.getaddrinfo(p.hostname, p.port or (443 if p.scheme == 'https' else 80))
        if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
            raise ValueError('Non-public source address')
        remaining = config.timeout if deadline is None else deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError('Document download deadline exceeded')
        with requests.get(url, timeout=min(config.timeout, remaining), stream=True, allow_redirects=False) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers['Location'])
                continue
            response.raise_for_status()
            chunks, size = [], 0
            for chunk in response.iter_content(65536):
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError('Document download deadline exceeded')
                size += len(chunk)
                if size > config.max_download_bytes:
                    raise ValueError('Document exceeds download limit')
                chunks.append(chunk)
            raw = b''.join(chunks)
            mime = response.headers.get('Content-Type', '').lower()
            kind = ('pdf' if raw.startswith(b'%PDF') else 'html' if 'html' in mime or
                    re.match(br'\s*(?:<!doctype\s+html|<html|<head|<body)\b', raw[:200], re.I)
                    else 'txt' if 'text/plain' in mime else 'unsupported')
            charset = re.search(r'charset\s*=\s*[\"\']?([^\s;\"\']+)', mime)
            encoding = charset.group(1) if charset else None
            return FetchedDocument(raw, kind, encoding, dict(requested_url=requested_url,
                final_url=url, content_type=mime, http_status=response.status_code))
    raise ValueError('Too many redirects')


def extends_saved_body(previous, candidate):
    """Require recognizable original text and additional body, not a longer error page.

    This is an acquisition guard, not a semantic completeness verdict.
    """
    def normalized(text):
        return ' '.join(re.findall(r'\w+', text.casefold()))
    old = normalized(' '.join(b['text'] for b in previous))
    new = normalized(' '.join(b['text'] for b in candidate))
    if len(new) < len(old) + max(100, len(old) // 10):
        return False
    # Skip short headings: a shared title alone does not establish body continuity.
    anchors = [normalized(b['text'])[:160] for b in previous
               if len(normalized(b['text'])) >= 160]
    if not anchors:
        return len(old) >= 40 and old in new
    return sum(anchor in new for anchor in anchors) >= (len(anchors) + 1) // 2


def fetch_failure(exc):
    """Safe acquisition diagnostics, without exception strings or response bodies."""
    response = getattr(exc, 'response', None)
    code = getattr(response, 'status_code', None)
    code = code if isinstance(code, int) else None
    if code in {401, 403, 451} or isinstance(exc, PermissionError):
        category, retryable = 'access_denied', False
    elif code in {404, 410}:
        category, retryable = 'not_found', False
    elif code == 429:
        category, retryable = 'rate_limited', True
    elif code == 408 or (code is not None and code >= 500):
        category, retryable = 'server_error', True
    elif code is None and (isinstance(exc, OSError) or type(exc).__name__ in {'Timeout', 'ReadTimeout', 'ConnectTimeout', 'ConnectionError'}):
        category, retryable = 'network_error', True
    else:
        category, retryable = 'request_error', False
    retry_after = 30 if code == 429 else 0
    value = (getattr(response, 'headers', {}) or {}).get('Retry-After', '')
    if value:
        try:
            retry_after = max(0, int(value))
        except (ValueError, TypeError):
            try:
                deadline = parsedate_to_datetime(value)
                if deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=timezone.utc)
                retry_after = max(0, int((deadline-datetime.now(timezone.utc)).total_seconds()))
            except (ValueError, TypeError, OverflowError):
                pass
    return dict(error_type=type(exc).__name__, http_status=code, category=category,
                retryable=retryable, retry_after_seconds=retry_after,
                hint='Trace an accessible original by its title, author, quote or an observed link. '
                     'A failed fetch does not establish irrelevance; snippets are not source bodies.')


def document_match(url, document):
    """Check the delivered page, independently of transport status and factual support."""
    if document.get('status') not in {'success', 'partial'}:
        return None
    if document.get('kind') != 'html':
        return 'matched'
    final = document.get('fetch_metadata', {}).get('final_url') or url
    origin, dest = urlsplit(url), urlsplit(final)
    path = dest.path.rstrip('/').lower()
    moved = (origin.hostname, origin.path.rstrip('/').lower()) != (dest.hostname, path)
    wants_file = re.search(r'(?:\.pdf|/document|/download)/?$', origin.path, re.I)
    # A CDN, a signed link or a different host alone says nothing about identity.
    portal = re.search(r'/(?:search|results|login|sign-in|signin|auth)(?:/|$)', path)
    title = (document.get('metadata', {}).get('title') or '').strip()
    opening = ' '.join(b['text'][:128] for b in document['blocks'][:3]).strip()
    label = re.compile(r'^(?:search(?: results)?|log in|sign in|login|access denied|搜索结果|登录)(?:$|\s*[-–—:|·])', re.I)
    shell = re.search(r'^(?:search all\b|search results\b|sign in\b|log in\b|access denied\b|搜索结果|请登录)', opening, re.I)
    if not moved and not wants_file:
        # A deliberately requested index is valid. An in-place access wall can also return 200.
        if portal:
            return 'matched'
        if re.match(r'^(?:sign in|log in|login|access denied|登录)\b', title, re.I) and shell:
            return 'mismatch'
        return 'matched'
    if (portal and (label.search(title) or shell)) or (label.search(title) and shell):
        return 'mismatch'
    if portal or label.search(title) or shell or (moved and not path) or origin.path.lower().endswith('.pdf'):
        return 'uncertain'
    return 'matched'


class SourceStore:
    def __init__(self, state, fetcher=None):
        self.state = state
        self.fetcher = fetcher or (lambda url: fetch_public(url, state.config))
        self.partial_fetcher = fetcher or (lambda url: fetch_public(url, state.config, timeout=min(20, state.config.timeout)))
        self.can_complete_partial = fetcher is not None or state.config.allow_network

    def register(self, url, *, title='', discovery=None):
        url = canonical_url(url)
        sid = digest(url)[:24]
        entry = self.state.data['sources'].setdefault(sid, dict(
            source_id=sid, url=url, title=title, status='unread', discoveries=[], versions=[]))
        if not entry.get('title') and title:
            entry['title'] = title
        if discovery is not None:
            entry['discoveries'].append(discovery)
        self.state.save()
        return sid

    def import_file(self, path):
        path = Path(path).resolve()
        raw = path.read_bytes()
        if len(raw) > self.state.config.max_download_bytes:
            raise ValueError('File exceeds size limit')
        sid = digest(str(path))[:24]
        self.state.data['sources'].setdefault(sid, dict(source_id=sid, url=path.as_uri(),
            title=path.name, status='unread', discoveries=[], versions=[]))
        self.save_raw(sid, raw, {'.pdf': 'pdf', '.html': 'html', '.htm': 'html', '.txt': 'txt'}.get(path.suffix.lower(), 'unsupported'))
        return sid

    def save_raw(self, sid, raw, kind, encoding=None, partial=False, *, fetch_metadata=None, parsed=None):
        entry = self.state.data['sources'][sid]
        if len(raw) > self.state.config.max_download_bytes:
            raise ValueError('Document exceeds download limit')
        version = digest(raw)
        folder = self.state.root / 'sources' / sid / version
        recovered = entry.get('ocr_versions', {}).get(version)
        if entry.get('version') and entry['version'] != version:
            current = self.document(sid)
            if current.get('raw_sha256') == version:
                recovered = current['version']
        if recovered in entry['versions']:
            document = self.document(sid, recovered)
            self._activate(entry, document)
            self.state.save()
            return document
        if version in entry['versions']:
            # Reusing raw bytes must also reuse their saved parser and locations.
            document = self.document(sid, version)
            self._activate(entry, document)
            self.state.save()
            return document
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'raw').write_bytes(raw)
        try:
            parsed = parsed or (self._parse_pdf(sid, raw, encoding) if kind == 'pdf' else
                parse_source(raw, kind, encoding,
                    url=(fetch_metadata or {}).get('final_url', entry['url'])))
        except Exception as exc:
            parsed = dict(blocks=[], status='parser_failed', error_type=type(exc).__name__,
                          parser_version='search-html-v4' if kind == 'html' else 'search-v3', encoding=encoding)
        if partial and parsed['status'] == 'success':
            parsed = dict(parsed, status='partial')
        document = dict(parsed, version=version, kind=kind, retrieved_at=now(),
                        fetch_metadata=fetch_metadata or {})
        if not (folder / 'parsed.json').exists():
            write_json(folder / 'parsed.json', document)
        else:
            document = json.loads((folder / 'parsed.json').read_text())
        if version not in entry['versions']:
            entry['versions'].append(version)
        entry.setdefault('parsed_hashes', {})[version] = digest((folder / 'parsed.json').read_bytes())
        self._activate(entry, document)
        self.state.save()
        return document

    @staticmethod
    def _activate(entry, document):
        entry.update(version=document['version'], status=document['status'])
        entry['target_match'] = document_match(entry['url'], document)
        metadata = document.get('metadata', {})
        entry['document_metadata'] = metadata
        if not entry.get('title') and metadata.get('title'):
            entry['title'] = metadata['title']
        if document.get('error_type'):
            entry['error_type'] = document['error_type']
        else:
            entry.pop('error_type', None)

    def register_link(self, url):
        """Associate an explicitly followed observed link, without crawling it."""
        url = canonical_url(url)
        parents = []
        for sid, entry in list(self.state.data['sources'].items()):
            observations = [(entry.get('document_metadata', {}).get('links', []),
                             dict(source_version=entry.get('version')))]
            for attempt in entry.get('acquisition_attempts', {}).values():
                if attempt.get('artifact'):
                    observations.append((attempt.get('navigation', {}).get('observed_links', []),
                        dict(source_version=attempt['raw_sha256'], source_artifact=attempt['artifact'])))
            for links, origin in observations:
                for link in links:
                    if link['url'] == url and entry['url'] != url:
                        parents.append(dict(provider='source_link', source_id=sid, **origin,
                                            relation=link['relation'], text=link['text']))
        sid = self.register(url)
        for parent in parents:
            if parent not in self.state.data['sources'][sid]['discoveries']:
                self.register(url, discovery=parent)
        return sid

    def target_match(self, sid, version=None):
        """Older checkpoints can rebuild this annotation without rewriting raw files."""
        entry = self.state.data['sources'][sid]
        version = version or entry.get('version')
        if not version:
            return None
        if version == entry.get('version') and 'target_match' in entry:
            return entry['target_match']
        # Projection must not update a saved task just because its checkpoint predates this field.
        if not hasattr(self.state, '_target_matches'):
            self.state._target_matches = {}
        cache = self.state._target_matches
        if (sid, version) not in cache:
            cache[sid, version] = document_match(entry['url'], self.document(sid, version))
        return cache[sid, version]

    def document(self, sid, version=None, *, for_evidence=False):
        import json
        entry = self.state.data['sources'][sid]
        version = version or entry.get('version')
        if version not in entry['versions']:
            raise ValueError('Unknown source version')
        folder = self.state.root / 'sources' / sid / version
        parsed = (folder / 'parsed.json').read_bytes()
        if digest(parsed) != entry['parsed_hashes'][version]:
            raise ValueError('Parsed source integrity mismatch')
        document = json.loads(parsed)
        raw_version = document.get('raw_sha256') if document.get('parent_version') else version
        if digest((folder / 'raw').read_bytes()) != raw_version:
            raise ValueError('Original source integrity mismatch')
        if for_evidence and document_match(entry['url'], document) == 'mismatch':
            raise ValueError('Page does not match the requested document. Locate another original.')
        return document

    def _pdf_checkpoint(self, sid, version, options):
        from .pdf_ocr import PARSER_VERSION
        key = digest(dict(version=version, parser_version=PARSER_VERSION, options=options))
        return key, self.state.root / 'ocr' / sid / (key + '.json')

    @staticmethod
    def _load_pdf_checkpoint(path, raw_sha256, options):
        from .pdf_ocr import PARSER_VERSION
        if not path.exists():
            return None
        record = json.loads(path.read_bytes())
        if (record.get('raw_sha256') != raw_sha256 or record.get('options') != options
                or record.get('parser_version') != PARSER_VERSION
                or digest(record.get('parsed')) != record.get('parsed_sha256')):
            raise ValueError('PDF OCR checkpoint integrity mismatch')
        return record['parsed']

    def _parse_pdf(self, sid, raw, encoding, *, previous=None):
        from .pdf_ocr import PARSER_VERSION, normalize_options, parse_pdf
        options = normalize_options(getattr(self.state.config, 'pdf_ocr', None))
        raw_sha256 = digest(raw)
        version = (previous or {}).get('version', raw_sha256)
        _, path = self._pdf_checkpoint(sid, version, options)
        cached = self._load_pdf_checkpoint(path, raw_sha256, options)

        def save_page(parsed):
            write_json(path, dict(raw_sha256=raw_sha256, parser_version=PARSER_VERSION,
                options=options, parsed=parsed, parsed_sha256=digest(parsed)))

        parsed = parse_pdf(raw, encoding, ocr=options, previous=cached or previous, on_page=save_page)
        save_page(parsed)
        return parsed

    def _pdf_resume_plan(self, sid):
        entry = self.state.data['sources'][sid]
        version = entry.get('version')
        if not version or entry.get('status') not in {'empty', 'partial'}:
            return
        old = self.document(sid, version)
        if old.get('kind') != 'pdf' or (old['status'] == 'partial' and not old.get('ocr')):
            return
        from .pdf_ocr import available, normalize_options, pending_pages
        options = normalize_options(getattr(self.state.config, 'pdf_ocr', None))
        if not available(options):
            return
        key, path = self._pdf_checkpoint(sid, version, options)
        previous = entry.get('ocr_attempts', {}).get(key, {})
        if previous.get('status') == 'failed' and not previous.get('ocr'):
            return
        cached = self._load_pdf_checkpoint(path, old.get('raw_sha256', version), options)
        candidate = cached or old
        # Migrate V4 failure diagnostics even when its empty parse was not adopted.
        if not cached and not candidate.get('ocr'):
            for attempt in entry.get('ocr_attempts', {}).values():
                if (attempt.get('parent_version') == version and attempt.get('options') == options
                        and attempt.get('ocr')):
                    candidate = dict(old, ocr=attempt['ocr'])
        if (not candidate.get('ocr') or pending_pages(candidate, options)
                or (cached and any(b['text'].strip() for b in cached['blocks'])
                    and (cached['blocks'] != old['blocks'] or cached['status'] != old['status']))):
            return old, dict(candidate, version=version), options, key

    def can_resume_pdf(self, sid):
        """A local parse continuation is not a replay of exhausted text."""
        return self._pdf_resume_plan(sid) is not None

    def synchronize_ocr_references(self, sid):
        """Upgrade live references in older checkpoints; never rewrite handoffs."""
        entry = self.state.data['sources'][sid]
        if not entry.get('version'):
            return
        document = self.document(sid)
        chain, seen = [], {document['version']}
        while document.get('kind') == 'pdf' and document.get('parent_version'):
            parent = document['parent_version']
            if parent in seen:
                raise ValueError('Cyclic OCR source ancestry')
            seen.add(parent)
            old = self.document(sid, parent)
            chain.append((old, document))
            document = old
        from .ocr_references import migrate
        changed = False
        for old, new in reversed(chain):
            changed = migrate(self.state, sid, old, new) or changed
        if changed:
            self.state.save()
            self.state.trace(dict(action='ocr_references_synchronized', source_id=sid,
                                  version=entry['version']))

    def recover_empty_pdf(self, sid):
        """Compatibility entry point; resume empty and OCR-partial saved PDFs."""
        plan = self._pdf_resume_plan(sid)
        if plan is None:
            return
        from .pdf_ocr import PARSER_VERSION
        old, previous, options, key = plan
        entry = self.state.data['sources'][sid]
        version = old['version']
        attempts = entry.setdefault('ocr_attempts', {})
        attempt = dict(status='started', parent_version=version,
                       parser_version=PARSER_VERSION, options=options, started_at=now())
        attempts[key] = attempt
        self.state.save()
        self.state.trace(dict(action='source_ocr_started', source=sid, **attempt))
        started = time.monotonic()
        try:
            raw = (self.state.root / 'sources' / sid / version / 'raw').read_bytes()
            parsed = self._parse_pdf(sid, raw, old.get('encoding'), previous=previous)
            attempt.update(status=parsed['status'], ocr=parsed.get('ocr', {}))
            if (parsed['status'] in {'success', 'partial'} and any(b['text'].strip() for b in parsed['blocks'])
                    and (parsed['blocks'] != old['blocks'] or parsed['status'] != old['status'])):
                raw_sha256 = digest(raw)
                recovered = digest(dict(raw_sha256=raw_sha256,
                    parser_version=parsed['parser_version'], status=parsed['status'],
                    blocks=parsed['blocks'], encoding=parsed.get('encoding'), options=options))
                folder = self.state.root / 'sources' / sid / recovered
                folder.mkdir(parents=True, exist_ok=True)
                document = dict(parsed, version=recovered, raw_sha256=raw_sha256,
                    parent_version=version, kind='pdf', retrieved_at=old.get('retrieved_at', now()),
                    fetch_metadata=old.get('fetch_metadata', {}), ocr_options=options)
                if not (folder / 'raw').exists():
                    (folder / 'raw').write_bytes(raw)
                if not (folder / 'parsed.json').exists():
                    write_json(folder / 'parsed.json', document)
                # An interrupted attempt may have left a complete immutable parse.
                document = json.loads((folder / 'parsed.json').read_bytes())
                identity = digest(dict(raw_sha256=raw_sha256, parser_version=document['parser_version'],
                    status=document['status'], blocks=document['blocks'],
                    encoding=document.get('encoding'), options=document['ocr_options']))
                if (document.get('version') != recovered or identity != recovered
                        or digest((folder / 'raw').read_bytes()) != raw_sha256):
                    raise ValueError('Recovered source integrity mismatch')
                if recovered not in entry['versions']:
                    entry['versions'].append(recovered)
                entry.setdefault('parsed_hashes', {})[recovered] = digest((folder / 'parsed.json').read_bytes())
                from .ocr_references import migrate
                migrate(self.state, sid, old, document)
                entry.setdefault('ocr_versions', {})[raw_sha256] = recovered
                self._activate(entry, document)
                attempt.update(status='recovered', version=recovered,
                               saved_chars=sum(len(b['text']) for b in document['blocks']))
        except Exception as exc:
            attempt.update(status='failed', error_type=type(exc).__name__)
        attempt['duration_seconds'] = round(time.monotonic() - started, 3)
        self.state.save()
        self.state.trace(dict(action='source_ocr_result', source=sid, **attempt))

    def needs_partial_completion(self, sid):
        """An unread partial version may be expanded once before its offsets freeze."""
        entry = self.state.data['sources'][sid]
        version = entry.get('version')
        eligible = bool(self.can_complete_partial and entry.get('status') == 'partial'
            and version and urlsplit(entry['url']).scheme in {'http', 'https'}
            and not any(r['version'] == version and r['end'] > r['start']
                        for r in entry.get('read_ranges', []))
            and version not in entry.get('acquisition_attempts', {}))
        if not eligible:
            return False
        document = self.document(sid, version)
        # Failed local recognition is not an incomplete network download.
        # Native PDFs explicitly saved as partial retain normal expansion.
        ocr_incomplete = any(page.get('status') != 'success'
                             for page in document.get('ocr', {}).get('pages', []))
        return not (document.get('kind') == 'pdf' and
                    (document.get('parent_version') or ocr_incomplete))

    def complete_partial(self, sid):
        """Try the original URL once before its partial body is first inspected.

        Keep cached originals on failure; never rebase already-read locations or
        priority annotations onto a different document version.
        """
        entry = self.state.data['sources'][sid]
        version = entry.get('version')
        if not self.needs_partial_completion(sid):
            return
        old = self.document(sid, version)
        attempt = dict(status='started', previous_version=version, started_at=now())
        entry.setdefault('acquisition_attempts', {})[version] = attempt
        self.state.save()
        self.state.trace(dict(action='source_acquisition_started', source=sid, **attempt))
        started = time.monotonic()
        try:
            fetched = self.partial_fetcher(entry['url'])
            raw, kind, encoding = fetched
            fetch_metadata = getattr(fetched, 'metadata', {})
            if len(raw) > self.state.config.max_download_bytes:
                raise ValueError('Document exceeds download limit')
            known = entry.get('ocr_versions', {}).get(digest(raw), digest(raw))
            if known in entry['versions']:
                # A known download keeps its original parse/status too. Do not
                # assess new text then accidentally activate an older bad parse.
                parsed = self.document(sid, known)
            else:
                try:
                    parsed = parse_source(raw, kind, encoding,
                        url=fetch_metadata.get('final_url', entry['url']),
                        pdf_ocr=getattr(self.state.config, 'pdf_ocr', None))
                except Exception as exc:
                    parsed = dict(blocks=[], status='parser_failed', error_type=type(exc).__name__)
            usable = (parsed['status'] == 'success' or
                      (kind == 'pdf' and parsed['status'] == 'partial' and parsed.get('ocr')))
            if (usable and document_match(entry['url'], dict(parsed, kind=kind, fetch_metadata=fetch_metadata)) == 'matched'
                    and extends_saved_body(old['blocks'], parsed['blocks'])):
                document = self.save_raw(sid, raw, kind, encoding, fetch_metadata=fetch_metadata, parsed=parsed)
                attempt.update(status='expanded', version=document['version'],
                               saved_chars=sum(len(b['text']) for b in document['blocks']))
            else:
                # Preserve rejected downloads outside adopted source versions. An
                # error/shell is never evidence, and old read locations do not move.
                collection = 'sources' if digest(raw) in entry['versions'] else 'acquisitions'
                folder = self.state.root / collection / sid / digest(raw)
                folder.mkdir(parents=True, exist_ok=True)
                if not (folder / 'raw').exists():
                    (folder / 'raw').write_bytes(raw)
                    write_json(folder / 'parsed.json', dict(parsed, fetch_metadata=fetch_metadata))
                attempt.update(status='kept_cached', reason='No recognizable usable body expansion',
                    downloaded_status=parsed['status'], raw_sha256=digest(raw),
                    artifact=str(folder.relative_to(self.state.root)),
                    navigation=navigation_hints(parsed.get('metadata', {})))
        except Exception as exc:
            attempt.update(status='kept_cached', **fetch_failure(exc))
        attempt['duration_seconds'] = round(time.monotonic() - started, 3)
        self.state.save()
        self.state.trace(dict(action='source_acquisition_result', source=sid, **attempt))

    def acquire(self, sid, *, fetcher=None):
        """Cache a URL body without spending a read or marking text inspected."""
        entry = self.state.data['sources'][sid]
        if not entry.get('version'):
            attempts = entry.setdefault('fetch_attempts', [])
            if attempts:
                last = attempts[-1]
                error = last.get('error', dict(retryable=True, category='interrupted'))
                elapsed = (datetime.now(timezone.utc)-datetime.fromisoformat(last['time'])).total_seconds()
                wait = max(0, error.get('retry_after_seconds', 0)-elapsed)
                if not error.get('retryable', False) or len(attempts) >= 2 or wait > 0:
                    return dict(source_id=sid, status='fetch_failed', error_type=entry.get('error_type'),
                                fetch_error=error, retry_skipped=True, retry_in_seconds=round(wait, 1),
                                attempts=len(attempts))
            attempt = dict(time=now(), status='started')
            attempts.append(attempt)
            self.state.save()
            try:
                fetched = (fetcher or self.fetcher)(entry['url'])
                raw, kind, encoding = fetched
                self.save_raw(sid, raw, kind, encoding, fetch_metadata=getattr(fetched, 'metadata', {}))
                attempt['status'] = entry['status']
                entry.pop('fetch_error', None)
                self.state.save()
            except Exception as exc:
                error = fetch_failure(exc)
                attempt.update(status='fetch_failed', error=error)
                entry.update(status='fetch_failed', error_type=type(exc).__name__, fetch_error=error)
                self.state.save()
                return dict(source_id=sid, status='fetch_failed', error_type=type(exc).__name__,
                            fetch_error=error, attempts=len(attempts))

    def read(self, sid, block=0, offset=0, *, query=None, reading_mode='focused'):
        if type(block) is not int or type(offset) is not int or block < 0 or offset < 0:
            raise ValueError('Invalid source location')
        if query is not None and (not isinstance(query, str) or not query.strip()):
            raise ValueError('Reading query must be nonempty text')
        if query is not None and (block or offset):
            raise ValueError('Choose a reading query or an explicit location, not both')
        entry = self.state.data['sources'][sid]
        self.synchronize_ocr_references(sid)
        self.state.reading(sid)
        cached_version = entry.get('version')
        error = self.acquire(sid)
        if error:
            return error
        previous_version = entry.get('version')
        if cached_version == previous_version:
            # One OCR time slice per read; a new download already used its slice.
            self.recover_empty_pdf(sid)
        self.complete_partial(sid)
        doc = self.document(sid)
        if self.target_match(sid) == 'mismatch':
            return dict(source_id=sid, version=doc['version'], status=doc['status'], spans=[],
                        target_match='mismatch', kind='target_mismatch', next_location=None,
                        progress=dict(hint='A generic page was returned instead of the requested original. '
                            'Use a different link or search for the document. Do not retry this saved page.'))
        ocr_feedback = {}
        if doc.get('ocr'):
            from .pdf_ocr import pending_pages
            diagnostic = doc['ocr']
            for attempt in entry.get('ocr_attempts', {}).values():
                if (attempt.get('parent_version') == doc['version'] and attempt.get('ocr')
                        and attempt.get('options') == self.state.config.pdf_ocr):
                    diagnostic = attempt['ocr']
            pending = pending_pages(dict(blocks=doc['blocks'], ocr=diagnostic), self.state.config.pdf_ocr)
            if any(p.get('status') != 'success' for p in diagnostic.get('pages', [])):
                ocr_feedback['pdf_ocr'] = dict(pending_pages=pending,
                    hint=('Read this source again to resume only unfinished OCR pages from the cached PDF.'
                          if pending else 'OCR has unresolved pages; inspect diagnostics or adjust OCR settings before retrying.'))
        inspected = any(r.get('version') == previous_version and r.get('end', 0) > r.get('start', 0)
                        for r in entry.get('read_ranges', []))
        if (block or offset or inspected) and doc['version'] != previous_version:
            # Completion may change both block boundaries and offsets. Return a
            # fresh cursor without treating the old location as inspected text.
            return dict(source_id=sid, version=doc['version'], status=doc['status'], spans=[],
                kind='source_version_changed', operation_deferred=True,
                previous_version=previous_version, requested_location=dict(block=block, offset=offset),
                next_location=dict(block=0, offset=0),
                **ocr_feedback, progress=dict(source_version_changed=True,
                    hint='The saved body was expanded into a new version. Unchanged inspected originals '
                         'were synchronized by exact page/text matching; ambiguous or changed references '
                         'need rechecking. Old cursors are not reusable. Read new text using query or next_location.'))
        blocks = doc['blocks']
        if doc['status'] not in {'success', 'partial'}:
            acquisition_error = dict(stage='parse', category=doc['status'], retryable=False,
                hint='No usable body acquired. Trace the title, author, quoted lead or an observed '
                     'link to an accessible original; changing reading keywords cannot fix this.')
            if doc.get('kind') == 'pdf':
                from .pdf_ocr import PARSER_VERSION, normalize_options
                diagnostics = doc.get('ocr')
                options = normalize_options(getattr(self.state.config, 'pdf_ocr', None))
                for attempt in entry.get('ocr_attempts', {}).values():
                    if (attempt.get('parent_version') == doc['version'] and attempt.get('ocr')
                            and attempt.get('parser_version') == PARSER_VERSION
                            and attempt.get('options') == options):
                        diagnostics = attempt['ocr']
                if diagnostics:
                    acquisition_error['ocr'] = diagnostics
                if doc['status'] == 'empty':
                    acquisition_error['hint'] = (
                        'No usable PDF text was extracted. For scanned pages, install local Poppler '
                        'and Tesseract tools if missing, then read this saved source again. '
                        'After an OCR failure, review its diagnostics and change OCR settings before retrying; '
                        'changing reading keywords cannot fix extraction.')
            return dict(source_id=sid, version=doc['version'], status=doc['status'], spans=[], **ocr_feedback,
                acquisition_error=acquisition_error,
                navigation=navigation_hints(doc.get('metadata', {})))
        from .adaptive_reading import select_mode
        mode = select_mode(self.state.config, doc, reading_mode, query=query,
                           location=dict(block=block,offset=offset),ranges=entry.get('read_ranges',[]))
        original_query = query
        if mode == 'full':
            query = None  # Use the existing versioned sequential reader.
        if query is not None:
            from .reading import targeted_spans, read_coverage
            if self.state.config.retrieval.get('mode', 'topic') != 'topic':
                from .retrieval import RetrievalSession, read_retrieved
                from .metadata import source_metadata
                if not hasattr(self, '_retrieval_session'):
                    self._retrieval_session = RetrievalSession(self.state)
                spans, reading = read_retrieved(self._retrieval_session, doc, query,
                    self.state.config.max_read_chars, entry.get('read_ranges', []),
                    source_id=sid, metadata=source_metadata(entry, doc))
            else:
                spans, reading = targeted_spans(doc, query, self.state.config.max_read_chars,
                                                entry.get('read_ranges', []), topic_plan=self.state.data.get('retrieval_plan'))
            if self.state.config.adaptive_reading.get('enabled',False):
                from .adaptive_reading import section_spans, auto_section
                if mode == 'section' or (reading_mode == 'auto' and auto_section(doc,spans)):
                    spans = section_spans(doc,spans,self.state.config.max_read_chars,entry.get('read_ranges',[]))
                    mode = 'section'
                reading['adaptive_mode'] = mode
            ranges = entry.setdefault('read_ranges', [])
            for span in spans:
                record = dict(version=doc['version'], **{k:span[k] for k in ('block','start','end')})
                if record not in ranges:
                    ranges.append(record)
            saved_chars, read_chars = read_coverage(doc, ranges)
            at_end = bool(saved_chars) and read_chars == saved_chars
            previous = entry.get('read_progress', {})
            if ('preview_location' not in reading and previous.get('version') == doc['version']
                    and previous.get('preview_location')):
                reading['preview_location'] = previous['preview_location']
            # Query windows can be disjoint; they do not have a sequential next cursor.
            entry['read_progress'] = dict(version=doc['version'], next_location=None,
                                          at_end_of_saved_text=at_end, **reading)
            self.state.save()
            for span in spans:
                span['read_location'] = dict(block=span['block'],offset=span['start'])
            return dict(source_id=sid, version=doc['version'], status=doc['status'], spans=spans, **ocr_feedback,
                        next_location=None, at_end_of_saved_text=at_end, reading=reading)
        if block > len(blocks) or (block == len(blocks) and offset):
            raise ValueError('Unknown block')
        if blocks and (block == len(blocks) or
                       (block == len(blocks)-1 and offset == len(blocks[-1]['text']))):
            raise ValueError('End of saved text: choose an earlier location to reread, another source, or finish')
        requested_location = dict(block=block, offset=offset)
        remaining, spans = self.state.config.max_read_chars, []
        while block < len(blocks) and remaining:
            text = blocks[block]['text']
            if offset > len(text):
                raise ValueError('Offset exceeds block')
            end = min(len(text), offset + remaining)
            spans.append(dict(block=block, start=offset, end=end,
                              text=text[offset:end], locator={k:v for k,v in blocks[block].items() if k != 'text'}))
            remaining -= end - offset
            if end == len(text):
                block, offset = block + 1, 0
            else:
                offset = end
        result = dict(source_id=sid, version=doc['version'], status=doc['status'], spans=spans, **ocr_feedback,
                      next_location=dict(block=block, offset=offset) if block < len(blocks) else None)
        ranges = entry.setdefault('read_ranges', [])
        for span in spans:
            record = dict(version=doc['version'], block=span['block'], start=span['start'], end=span['end'])
            if span['end'] > span['start'] and record not in ranges:
                ranges.append(record)
        entry['read_progress'] = dict(version=doc['version'], last_location=requested_location,
                                     next_location=result['next_location'],
                                     at_end_of_saved_text=result['next_location'] is None)
        result['at_end_of_saved_text'] = result['next_location'] is None
        if mode == 'full':
            result['reading'] = dict(adaptive_mode='full',query=original_query,
                note='Sequential saved-body read. Acquisition status is unchanged; partial is not a complete original.')
            entry['read_progress']['adaptive_mode'] = 'full'
        for span in spans:
            span['read_location'] = dict(block=span['block'],offset=span['start'])
        self.state.save()
        return result
