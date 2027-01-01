"""Provider-specific requests and response normalization. No run state or scheduling."""

import os

from .errors import SearchConfigurationError

ENDPOINTS = {
    'baidu': ('https://qianfan.baidubce.com/v2/ai_search/web_search', 'BAIDUSEARCH_API_KEY'),
    'bocha': ('https://api.bocha.cn/v1/web-search', 'BOCHA_API_KEY'),
    'exa': ('https://api.exa.ai/search', 'EXA_API_KEY'),
}


BAIDU_QUERY_UNITS = 72


def query_units(query):
    return sum(2 if '\u4e00' <= c <= '\u9fff' else 1 for c in query)


def search_constraints(config):
    """Expose the same limits used by payload validation to the decision model."""
    from .tool_contract import search_example

    template = search_example(config)
    limits = {}
    if 'baidu' in config.providers:
        limits = dict(
            provider_query_max_units={'baidu': BAIDU_QUERY_UNITS},
            query_unit_rule='U+4E00..U+9FFF counts 2; each other character counts 1',
            provider_queries='Include provider_queries.baidu within its limit or Baidu may be skipped.',
        )
    return dict(
        providers=config.providers,
        requests_per_new_query=len(config.providers),
        follow_up_requires_gap=True,
        source_reading=dict(
            query_or_location=True,
            max_chars=config.max_read_chars,
            query_uses_saved_body=True,
            consumes_search_requests=False,
            partial_body_original_fetch_once=True,
        ),
        max_results_per_provider=config.max_results,
        query_max_units=None,
        search_template=template,
        **limits,
        strategy='Search the same question across providers. Variants for other providers are optional.',
    )


def request_payload(provider, query, config):
    if not isinstance(query, str) or not query.strip():
        raise ValueError('Query must be nonempty')
    start, end = config.publication_start, config.publication_end
    if provider == 'baidu':
        units = query_units(query)
        if units > BAIDU_QUERY_UNITS:
            raise ValueError(
                f'Query has {units} units; Baidu limit is {BAIDU_QUERY_UNITS} '
                f'(CJK characters count 2, others 1). Shorten or split this rejected query: {query[:120]!r}'
            )
        if bool(start) != bool(end):
            raise SearchConfigurationError(
                'Baidu requires both publication bounds; correct the task configuration before retrying.'
            )
        payload = dict(
            messages=[{'role': 'user', 'content': query}],
            edition='standard',
            search_source='baidu_search_v2',
            query_policy={'enable_rewrite': config.baidu_rewrite},
            resource_type_filter=[{'type': 'web', 'top_k': config.results_for(provider)}],
        )
        if config.include_domains:
            payload['search_filter'] = {'match': {'site': config.include_domains}}
        if config.exclude_domains:
            payload['block_websites'] = config.exclude_domains
        if start:
            payload.setdefault('search_filter', {})['range'] = {'page_time': {'gte': start, 'lte': end}}
        return payload
    if provider == 'bocha':
        if config.include_domains or config.exclude_domains:
            raise SearchConfigurationError(
                'Bocha domain filter mapping is not yet verified; correct the task configuration before retrying.'
            )
        if bool(start) != bool(end):
            raise SearchConfigurationError(
                'Bocha requires both publication bounds; correct the task configuration before retrying.'
            )
        payload = dict(query=query, summary=True, count=config.results_for(provider))
        if start:
            payload['freshness'] = start + '..' + end
        return payload
    if provider == 'exa':
        payload = dict(
            query=query, type='auto', numResults=config.results_for(provider), contents={'text': True}
        )
        if start:
            payload['startPublishedDate'] = start + 'T00:00:00.000Z'
        if end:
            payload['endPublishedDate'] = end + 'T23:59:59.999Z'
        if config.include_domains:
            payload['includeDomains'] = config.include_domains
        if config.exclude_domains:
            payload['excludeDomains'] = config.exclude_domains
        return payload
    raise ValueError('Unknown provider')


def http_transport(provider, payload, config):
    if not config.allow_network:
        raise SearchConfigurationError('Network execution is disabled; enable external calls before retrying.')
    import requests

    url, key_name = ENDPOINTS[provider]
    key = os.environ.get(key_name)
    if not key:
        raise SearchConfigurationError('Set ' + key_name + ' before retrying this task.')
    headers = {'Content-Type': 'application/json'}
    headers['x-api-key' if provider == 'exa' else 'Authorization'] = (
        key if provider == 'exa' else 'Bearer ' + key
    )
    response = requests.post(url, json=payload, headers=headers, timeout=config.search_timeout)
    response.raise_for_status()
    return response.json()


def _provider_snapshot(payload, response):
    # Error envelopes can echo credentials. Retain the code, never their free text.
    if isinstance(response, dict):
        code = response.get('error_code', response.get('code'))
        if response.get('error') or code not in (None, 0, 200):
            return dict(request=payload, error_code=code if type(code) is int else None)
    return dict(request=payload, response=response)


def normalize(provider, response):
    if not isinstance(response, dict):
        raise ValueError('Malformed provider response')
    if provider == 'bocha':
        if response.get('code') in (401, 403):
            raise SearchConfigurationError(
                'Bocha rejected access; check BOCHA_API_KEY and permissions before retrying this task.'
            )
        if response.get('code', 200) != 200:
            raise ValueError('Bocha reported failure')
        items = response['data']['webPages']['value']
    elif provider == 'baidu':
        items = response['references']
    else:
        items = response['results']
    if not isinstance(items, list):
        raise ValueError('Malformed result list')
    results = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get('url'), str):
            raise ValueError('Malformed result item')
        # Only documented original-text fields can become partial source bodies.
        # Bocha summary and generic snippets remain discovery leads.
        field = {'baidu': 'content', 'exa': 'text'}.get(provider)
        body = item.get(field) if field else None
        results.append(
            dict(
                url=item['url'],
                title=item.get('title', item.get('name', '')),
                snippet=item.get('snippet') or (body if provider == 'baidu' and isinstance(body, str) else ''),
                summary=item.get('summary', ''),
                published_at=item.get('publishedDate', item.get('datePublished', item.get('date'))),
                text=body,
                text_field=field,
            )
        )
    return results
