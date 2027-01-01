"""Freeze inspected source versions before any Builder budget is applied."""

import json

from .metadata import source_metadata
from .sources import SourceStore
from .state import digest

PRESENTATION_GROUPS = ('unpresented', 'undecided', 'unclassified', 'deferred', 'semantic_pending')


def presentation_counts(selection):
    """Project only observed, frozen counters. Absent historical queues stay unknown."""
    snapshot = selection.get('presentation', {})
    return {
        name: dict(count=len(rows), characters=sum(r['end'] - r['start'] for r in rows))
        for name in PRESENTATION_GROUPS
        if (rows := snapshot.get(name + '_ranges')) is not None
    }


def presentation_diagnostics(state):
    """Snapshot delivery-independent queue locations, without copying bodies."""
    from .classification import coordinates, queues
    from .inspection import pending_passages, unpresented_passages
    from .research_gain import enabled, pending_reviews
    from .topic import POLICY

    if state.data.get('retrieval_plan', {}).get('policy') != POLICY:
        return {}
    unseen = unpresented_passages(state)
    snapshot = dict(
        unpresented_ranges=unseen,
        count=len(unseen),
        characters=sum(r['end'] - r['start'] for r in unseen),
        undecided_ranges=pending_passages(state),
    )
    if enabled(state):
        active, deferred = queues(state)
        snapshot.update(
            unclassified_ranges=[coordinates(r) for r in active],
            deferred_ranges=[coordinates(r) for r in deferred],
            semantic_pending_ranges=[coordinates(r['claim']) for r in pending_reviews(state)],
        )
    return dict(presentation=snapshot)


def _clean_blocks(document, protected=()):
    """Conservative cleanup only; keep original paragraph text and its block index."""
    chrome = {'首页', '登录', '注册', '返回顶部', 'home', 'sign in', 'log in', 'back to top'}
    kept, removed, seen = [], [], {}
    for index, block in enumerate(document['blocks']):
        text = block['text']
        normalized = ' '.join(text.split())
        why = None
        if not normalized:
            why = 'empty'
        elif document['kind'] == 'html' and normalized.casefold() in chrome:
            why = 'navigation_label'
        elif index not in protected and len(normalized) >= 80 and normalized in seen:
            why = 'exact_repeated_paragraph'
        if why:
            removed.append(dict(block=index, reason=why))
        else:
            kept.append((index, text))
            seen[normalized] = index
    return kept, removed


def research_scope_queries(task):
    """Prefer structured positive scope; preserve unstructured research requests."""
    scope = task.get('research_scope', {})
    catalog = task.get('catalog', {})
    focus = (catalog.get('event_name') or task['target_name']) + '. ' + scope.get('include', '')
    queries = [
        focus if scope or catalog.get('event_name') else task['query_text'],
        ' '.join(task.get('key_words', [])),
    ]
    if catalog.get('kind') == 'person_event' and catalog.get('person_name'):
        queries.append(catalog['person_name'] + '. ' + focus)
    return list(dict.fromkeys(q.strip() for q in queries if q.strip()))


def _record_queries(state, record, task, retained_versions):
    """Freeze queries in trace order and admit reads only for retained versions."""
    record['scope_queries'] = research_scope_queries(task)
    queries = list(record['scope_queries'])
    reading_queries = []
    trace = state.run_dir / 'trace.jsonl'
    if trace.exists():
        for line in trace.read_text(encoding='utf-8').splitlines():
            event = json.loads(line)
            if event.get('action') == 'provider_started' and event.get('query'):
                queries.append(event['query'])
            elif event.get('action') == 'read_source':
                result = event.get('result', {})
                query = result.get('reading', {}).get('query')
                sid, version = event.get('source'), result.get('version')
                if (
                    isinstance(query, str)
                    and query.strip()
                    and version is not None
                    and retained_versions.get(sid) == version
                    and any(s['end'] > s['start'] for s in result.get('spans', []))
                ):
                    item = dict(source_id=sid, version=version, query=query)
                    if item not in reading_queries:
                        reading_queries.append(item)
                        queries.append(query)
    record['reading_queries'] = reading_queries
    record['retrieval_queries'] = list(dict.fromkeys(q for q in queries if q.strip()))


def _collect_documents(state, source_ids, versions):
    """Keep the original order, paragraph positions and first duplicate representative."""
    store = SourceStore(state)
    documents, cleanup, duplicates, omitted, fingerprints = [], [], [], [], {}
    selected_versions = {}
    for sid in source_ids:
        if sid not in state.data['sources']:
            raise ValueError('Unknown source ID: ' + sid)
        entry = state.data['sources'][sid]
        version = (versions or {}).get(sid) or entry.get('version')
        if not version or not any(
            r['version'] == version and r['end'] > r['start'] for r in entry.get('read_ranges', [])
        ):
            raise ValueError('Inspect this source before keeping it: ' + sid)
        document = store.document(sid, version, for_evidence=True)
        selected_versions[sid] = version
        from .evidence import validate_passage

        marks = []
        for mark in state.data.get('priority_passages', []):
            if mark.get('source_id') != sid:
                continue
            try:
                marks.append(validate_passage(state, mark, versions={sid: version}))
            except (ValueError, KeyError, TypeError, IndexError, OSError):
                continue  # retained_passages reports invalid/stale marks below.
        blocks, removed = _clean_blocks(document, {m['block'] for m in marks})
        cleanup.extend(dict(source_id=sid, version=version, **r) for r in removed)
        if not blocks:
            omitted.append(dict(source_id=sid, version=version, omission_reason='no_usable_body'))
            continue
        body = '\n\n'.join(text for _, text in blocks)
        fingerprint = digest(' '.join(body.split()))
        if fingerprint in fingerprints:
            duplicates.append(dict(source_id=sid, version=version, duplicate_of=fingerprints[fingerprint]))
            continue
        fingerprints[fingerprint] = sid
        metadata = source_metadata(entry, document)
        header = (
            f'[source={sid} version={version} status={document["status"]}]\n{entry["url"]}\n{entry["title"]}\n'
        )
        if metadata['published_at']:
            header += f'Publication date (source/provider metadata): {metadata["published_at"]}\n'
        elif metadata['publication_candidates']:
            header += f'Publication date: {metadata["publication_status"]} (see source metadata)\n'
        if metadata['retrieved_at']:
            header += f'Retrieved at: {metadata["retrieved_at"]}\n'
        documents.append(
            dict(
                source_id=sid,
                version=version,
                blocks=blocks,
                header=header,
                metadata=metadata,
                full_chars=len(header) + len(body),
                source_status=document['status'],
            )
        )

    return documents, cleanup, duplicates, omitted, selected_versions


def prepare_complete_sources(state, source_ids, *, gaps=None, reason='', versions=None, source_review=None):
    """Build a document package without writes, network requests, or model calls.

    A source must have been inspected, but every packaged paragraph need not have been
    sent to the search model. Inspection is relevance screening, not fact verification.
    """
    if not isinstance(source_ids, list) or any(not isinstance(s, str) for s in source_ids):
        raise ValueError('Finish needs source_ids: a list of inspected source IDs')
    source_ids = list(dict.fromkeys(source_ids))
    documents, cleanup, duplicates, omitted, selected_versions = _collect_documents(state, source_ids, versions)
    selected = [
        dict(
            source_id=d['source_id'],
            version=d['version'],
            blocks=[i for i, _ in d['blocks']],
            header=d['header'],
            metadata=d['metadata'],
            material_chars=d['full_chars'],
            source_status=d['source_status'],
        )
        for d in documents
    ]
    task = state.data['task']
    record = dict(
        mode='complete_sources',
        source_ids=source_ids,
        source_versions=selected_versions,
        user_query=dict(query_text=task['query_text'], key_words=task.get('key_words', [])),
        selected=selected,
        omitted=omitted,
        cleanup=cleanup,
        duplicates=duplicates,
        gaps=list(gaps or []),
        reason=reason,
        material_chars=sum(d['full_chars'] for d in documents),
        unselected_sources=sorted(set(state.data['sources']) - set(source_ids)),
        review_required=True,
        scope='All retained saved bodies after cleanup; not a claim of complete source acquisition or fact verification',
    )
    record.update(presentation_diagnostics(state))
    retained_versions = {d['source_id']: d['version'] for d in documents}
    _record_queries(state, record, task, retained_versions)
    from .evidence import retained_passages

    record['priority_passages'], record['priority_omissions'] = retained_passages(state, retained_versions)
    record['fact_checks'] = state.data.get('fact_checks', [])
    if state.data.get('scope_contract'):
        record['scope_contract'] = state.data['scope_contract']
    from .redundant_sources import snapshot as source_provenance

    record.update(source_provenance(state))
    record['evidence_policy'] = 'question_flow_v3'
    record['source_lead_review'] = state.data.get('source_lead_review', [])
    if state.data.get('person_evidence'):
        record['person_evidence'] = dict(state.data['person_evidence'])
    if source_review is not None:
        record['source_review'] = source_review
    from .budget import BUDGET_POLICY

    record['budget_policy'] = BUDGET_POLICY
    if state.data.get('retrieval_plan'):
        record['retrieval_plan'] = state.data['retrieval_plan']
        record['budget_policy'] = state.data['retrieval_plan']['policy']
    if record['budget_policy'] == 'entity_attribute_windows_v2':
        from .coverage import SEMANTIC_POLICY, substantive_ranges

        record['coverage_policy'] = SEMANTIC_POLICY
        record['substantive_gains'] = substantive_ranges(state)
    if state.data.get('handoff_context_revision') and record['budget_policy'] == 'entity_attribute_windows_v2':
        from .handoff_context import frozen_settings

        record['context_selection'] = frozen_settings(state, record)
    record['complete_id'] = digest(record)
    return materialize_complete(state, record), record


def materialize_complete(state, record):
    """Reconstruct a fixed complete view from original versions, without recleaning."""
    if digest({k: v for k, v in record.items() if k != 'complete_id'}) != record['complete_id']:
        raise ValueError('Complete material manifest integrity mismatch')
    store, samples = SourceStore(state), []
    for entry in record['selected']:
        doc = store.document(entry['source_id'], entry['version'])
        content = entry['header'] + '\n\n'.join(doc['blocks'][i]['text'] for i in entry['blocks'])
        if len(content) != entry['material_chars']:
            raise ValueError('Complete material length mismatch')
        samples.append(
            dict(sample_id=entry['source_id'] + '-document', raw_data_id=entry['source_id'], content=content)
        )
    return dict(user_query=record['user_query'], samples=samples)
