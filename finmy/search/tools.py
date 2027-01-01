"""Execute admitted search and read operations, preserving the single writer."""

import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from urllib.parse import urlsplit

from . import raw_log
from .errors import SearchConfigurationError, api_configuration_error

# Keep the original import paths for clients and injected test transports.
from .providers import (
    BAIDU_QUERY_UNITS,
    _provider_snapshot,
    http_transport,
    normalize,
    query_units,
    request_payload,
)
from .providers import ENDPOINTS as ENDPOINTS
from .providers import search_constraints as search_constraints
from .reading import bound_replayed_text, unread_ranges
from .sources import SourceStore
from .state import LimitReached, digest, write_json


def _provider_health(state, provider, result):
    health = state.data.setdefault('provider_health', {}).setdefault(provider, {})
    health['attempts'] = health.get('attempts', 0) + 1
    transient = result.get('error_type') in {
        'ProxyError',
        'ConnectionError',
        'ConnectTimeout',
        'ReadTimeout',
        'Timeout',
    }
    health['consecutive'] = health.get('consecutive', 0) + 1 if transient else 0
    health['last_status'] = result['status']
    health['probe_due'] = False
    if result['status'] == 'failed':
        health['failures'] = health.get('failures', 0) + 1
        health['last_error'] = result['error_type']
    health['retry_at'] = time.time() + 60 if health['consecutive'] >= 3 else 0


def _defer_provider(state, provider, found):
    # Never use an empty alternative as a substitute. Cache hits run first.
    record = state.data.get('provider_health', {}).get(provider)
    if (
        not state.config.provider_backoff
        or not found
        or not record
        or record.get('probe_due')
        or not 0 < record.get('retry_at', 0) - time.time() <= 60
    ):
        return False
    record['probe_due'] = True
    record['deferred'] = record.get('deferred', 0) + 1
    state.trace(dict(action='provider_deferred', provider=provider, reason='transport_backoff'))
    state.save()
    return True


class SearchTools:
    def __init__(self, state, *, transport=None, fetcher=None):
        self.state = state
        self.sources = SourceStore(state, fetcher)
        self.transport = transport or http_transport

    def search(self, query, *, provider_queries=None):
        config = self.state.config
        # Historical runs used the fetch timeout for all providers even if a
        # different value appeared in their profile. Keep their snapshot intact.
        if not self.state.data.get('timeout_policy'):
            config = replace(config, search_timeout=config.timeout)
        if provider_queries is None:
            provider_queries = {}
        queries, payloads, outcomes = self._prepare_requests(config, query, provider_queries)
        found = []
        for provider, payload in payloads.items():
            ids, outcome = self._run_provider(provider, queries[provider], payload, config, found)
            found.extend(ids)
            outcomes.append(outcome)
        ids = list(dict.fromkeys(found))
        self._acquire_missing(ids)
        result = dict(source_ids=ids, providers=outcomes)
        self.state.trace(dict(action='search', query=query, provider_queries=provider_queries, result=result))
        return result

    def _prepare_requests(self, config, query, provider_queries):
        """Validate the entire batch before consuming the first provider budget."""
        if not isinstance(query, str) or not query.strip():
            raise ValueError('Query must be nonempty')
        if (
            not isinstance(provider_queries, dict)
            or set(provider_queries) - set(config.providers)
            or any(not isinstance(q, str) or not q.strip() for q in provider_queries.values())
        ):
            raise ValueError('provider_queries must map selected providers to nonempty query strings')
        # A provider's length limit must not reject the entire search action.
        queries = {p: provider_queries.get(p, query) for p in config.providers}
        payloads, outcomes = {}, []
        for provider, original in queries.items():
            adapted = ' '.join(original.split())
            if provider == 'baidu' and query_units(adapted) > BAIDU_QUERY_UNITS:
                # Do not delete entity tokens, negation, qualifiers or operators
                # to satisfy one provider. Preserve the full question elsewhere.
                self.state.trace(
                    dict(action='query_adapted', provider=provider, original=original, query=adapted)
                )
                if query_units(adapted) > BAIDU_QUERY_UNITS:
                    outcomes.append(
                        dict(
                            provider=provider,
                            query=original,
                            status='skipped_length',
                            hint='Other providers retain the full question. Use a shorter provider_queries variant only if this provider is needed.',
                        )
                    )
                    continue
            queries[provider] = adapted
            payloads[provider] = request_payload(provider, adapted, config)
        return queries, payloads, outcomes

    def _run_provider(self, provider, query, payload, config, found):
        """Cache and backoff do not consume a request. Transport attempts always do."""
        key = digest([provider, payload])
        cached = self.state.data['cache'].get(key)
        if cached is not None:
            return cached, dict(provider=provider, query=query, status='cached')
        if _defer_provider(self.state, provider, found):
            return [], dict(
                provider=provider,
                query=query,
                status='deferred',
                hint='Temporary connection failures. Next uncached request will probe this provider.',
            )
        try:
            self.state.consume('search')
        except LimitReached:
            return [], dict(provider=provider, query=query, status='limit')
        configuration_error = None
        started = time.monotonic()
        self.state.trace(dict(action='provider_started', provider=provider, query=query))
        search_call = self.state.data['usage']['search']
        received = False
        try:
            response = self.transport(provider, payload, config)
            received = True
            snapshot = _provider_snapshot(payload, response)
            event = raw_log.record(
                self.state, 'provider_response', snapshot, provider=provider, search_call=search_call
            )
            items = normalize(provider, response)[: config.results_for(provider)]
            if 'response' not in snapshot:
                raise ValueError('Provider reported failure')
            write_json(
                self.state.run_dir / 'responses' / (str(search_call) + '.json'),
                dict(provider=provider, blob=event['blob']),
            )
            ids = self._register_results(items, provider, query, payload)
            self.state.data['cache'][key] = ids
            outcome = dict(provider=provider, query=query, status='success' if ids else 'no_results')
        except raw_log.RawLogError:
            raise
        except Exception as exc:
            if not received:
                raw_log.record(
                    self.state,
                    'provider_failure',
                    dict(request=payload, error_type=type(exc).__name__),
                    provider=provider,
                    search_call=search_call,
                )
            ids = []
            outcome = dict(provider=provider, query=query, status='failed', error_type=type(exc).__name__)
            configuration_error = (
                exc
                if isinstance(exc, SearchConfigurationError)
                else api_configuration_error(exc, provider + ' search API')
            )
        _provider_health(self.state, provider, outcome)
        self.state.trace(
            dict(
                action='provider_result',
                **outcome,
                result_count=len(ids) if outcome['status'] in {'success', 'no_results'} else None,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        )
        self.state.save()
        if configuration_error:
            raise configuration_error
        return ids, outcome

    def _register_results(self, items, provider, query, payload):
        ids = []
        for item in items:
            sid = self.sources.register(
                item['url'],
                title=item['title'],
                discovery=dict(
                    provider=provider,
                    query=query,
                    options=payload,
                    snippet=item['snippet'],
                    summary=item['summary'],
                    published_at=item['published_at'],
                ),
            )
            ids.append(sid)
            # Search-returned text may be incomplete. Never label it a full document.
            if (
                isinstance(item['text'], str)
                and item['text'].strip()
                and not self.state.data['sources'][sid].get('version')
            ):
                self.sources.save_raw(
                    sid,
                    item['text'].encode(),
                    'txt',
                    partial=True,
                    fetch_metadata=dict(
                        origin='search_response', provider=provider, content_field=item['text_field']
                    ),
                )
        return ids

    def _acquire_missing(self, ids):
        # Finish acquisition for providers that return leads without originals.
        # Reuse cached bodies across providers/queries/resume. Failed discovery
        # downloads are not retried here; explicit reads retain their retry policy.
        missing = [
            sid
            for sid in ids
            if self.sources.can_complete_partial
            and not self.state.data['sources'][sid].get('version')
            and not self.state.data['sources'][sid].get('fetch_attempts')
            and any(
                d.get('provider') in {'baidu', 'bocha'} for d in self.state.data['sources'][sid]['discoveries']
            )
        ]
        if missing:
            # Download concurrently; parse and persist only on this writer thread.
            with ThreadPoolExecutor(max_workers=min(3, len(missing))) as pool:
                downloads = {
                    sid: pool.submit(self.sources.partial_fetcher, self.state.data['sources'][sid]['url'])
                    for sid in missing
                }
                for sid, download in downloads.items():
                    started = time.monotonic()
                    self.sources.acquire(sid, fetcher=lambda url, result=download: result.result())
                    self.state.trace(
                        dict(
                            action='search_body_acquisition',
                            source=sid,
                            status=self.state.data['sources'][sid]['status'],
                            wait_and_save_seconds=round(time.monotonic() - started, 3),
                        )
                    )

    def read_source(
        self, source, location=None, *, query=None, agent_feedback=False, question=None, reading_mode='focused'
    ):
        if question is not None and (not isinstance(question, str) or not question.strip()):
            raise ValueError('Reading question must be nonempty text')
        if location is not None and (
            not isinstance(location, dict)
            or set(location) - {'block', 'offset'}
            or any(type(v) is not int or v < 0 for v in location.values())
        ):
            raise ValueError(
                'Copy read_location into location: {"block": integer, "offset": integer}; '
                'block/start/end identifies evidence, not a reading cursor'
            )
        if query is not None and (not isinstance(query, str) or not query.strip()):
            raise ValueError('Reading query must be nonempty text')
        if query is not None and location:
            raise ValueError('Choose a reading query or an explicit location, not both')
        if source not in self.state.data['sources']:
            if urlsplit(source).scheme not in {'http', 'https'}:
                raise ValueError(
                    'Unknown runtime source ID; copy source_id from sources or use a public '
                    'HTTP(S) URL. Research-plan citations are not runtime IDs; nothing was read.'
                )
            source = self.sources.register_link(source)
        else:
            url = self.state.data['sources'][source]['url']
            if urlsplit(url).scheme in {'http', 'https'}:
                self.sources.register_link(url)
        guarded = agent_feedback and self.state.config.retrieval.get('mode') == 'bm25'
        adaptive = self.state.config.adaptive_reading.get('enabled', False)
        full_candidate = False
        entry = self.state.data['sources'][source]
        if (
            adaptive
            and reading_mode == 'auto'
            and query
            and entry.get('version')
            and entry.get('status') in ('success', 'partial')
        ):
            from .adaptive_reading import select_mode

            full_candidate = (
                select_mode(
                    self.state.config,
                    self.sources.document(source),
                    query=query,
                    ranges=entry.get('read_ranges', []),
                )
                == 'full'
            )
        if guarded:
            # V2 owns the path admission decision across directions and family
            # members. Retain the legacy guard for V1 and direct legacy callers.
            from .decision_policy import v2
            from .progress import query_read_feedback, record_query_read

            feedback = (
                query_read_feedback(self.state, source, query, question=question)
                if (
                    not v2(self.state)
                    and query is not None
                    and not full_candidate
                    and not (adaptive and reading_mode == 'section')
                    and not self.sources.can_resume_pdf(source)
                )
                else None
            )
            if feedback:
                self.state.trace(dict(action='read_deferred', source=source, result=feedback))
                return feedback
        started = time.monotonic()
        previous = list(self.state.data['sources'][source].get('read_ranges', []))
        self.state.trace(dict(action='read_started', source=source, location=location or {}, query=query))
        options = {'reading_mode': reading_mode} if adaptive else {}
        result = self.sources.read(source, **(location or {}), query=query, **options)
        self._describe_read(source, result)
        self._record_read(source, previous, result, agent_feedback)
        if guarded:
            record_query_read(self.state, source, query, result, question=question)
        self.state.save()
        self.state.trace(
            dict(
                action='read_source',
                source=source,
                result=result,
                duration_seconds=round(time.monotonic() - started, 3),
            )
        )
        return result

    def _describe_read(self, source, result):
        """Expose provenance and acquisition failures outside the evidence spans."""
        if result.get('status') in {'success', 'partial'}:
            result['target_match'] = self.sources.target_match(source)
            if result['target_match'] == 'uncertain':
                result['target_hint'] = (
                    'Verify the title and origin or find another copy. The target is still unconfirmed.'
                )
        if result.get('status') == 'partial':
            result['body_origin'] = self.sources.document(source, result['version']).get('fetch_metadata', {})
        if result.get('status') not in {'success', 'partial'} or result.get('target_match') == 'mismatch':
            # Keep leads visible on acquisition failure, outside evidence spans.
            result['search_leads'] = [
                {k: d[k] for k in ('provider', 'snippet', 'summary') if d.get(k)}
                for d in self.state.data['sources'][source]['discoveries'][-2:]
                if d.get('snippet') or d.get('summary')
            ]

    def _record_read(self, source, previous, result, agent_feedback):
        """Measure against the pre-read ranges before any replay truncation."""
        current = [r for r in previous if r['version'] == result.get('version')]
        new_chars = 0
        for span in result.get('spans', []):
            new_chars += sum(
                b - a for a, b in unread_ranges(span['block'], span['start'], span['end'], current)
            )
            current.append(span)
        result['progress'] = dict(
            result.get('progress', {}),
            new_chars=new_chars,
            returned_chars=sum(len(s['text']) for s in result.get('spans', [])),
        )
        entry = self.state.data['sources'][source]
        priority_key = digest(
            sorted(
                (p['block'], p['start'], p['end'])
                for p in self.state.data.get('priority_passages', [])
                if p['source_id'] == source and p['version'] == result.get('version')
            )
        )
        if agent_feedback:
            bound_replayed_text(entry, result, priority_key=priority_key)
        if not new_chars and 'hint' not in result['progress']:
            result['progress']['hint'] = (
                'No new original text. Mark useful already-read passages now; '
                'use an unread location, another source or a targeted search, or finish with gaps. '
                'Changing keywords on a fully read saved body does not acquire missing article parts.'
            )
        self.state.data['sources'][source]['last_read'] = result['progress']
        # Observe rereading without suppressing new questions or valid verification passes.
        stats = self.state.data.setdefault('reading_totals', {})
        if result.get('reading', {}).get('replay_suppressed'):
            category = 'suppressed'
        elif not result.get('spans'):
            category = 'empty'
        elif not new_chars:
            category = 'verification'
        else:
            category = 'new_text'
        stats[category] = stats.get(category, 0) + 1
