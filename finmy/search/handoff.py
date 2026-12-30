"""Copy located original passages into the unchanged Builder input contract."""
import json
import uuid

from .state import digest, now, write_json
from .sources import SourceStore
from .metadata import source_metadata


PRESENTATION_GROUPS = ('unpresented', 'undecided', 'unclassified', 'deferred', 'semantic_pending')


def presentation_counts(selection):
    """Project only observed, frozen counters. Absent historical queues stay unknown."""
    snapshot = selection.get('presentation', {})
    return {name: dict(count=len(rows), characters=sum(r['end'] - r['start'] for r in rows))
            for name in PRESENTATION_GROUPS
            if (rows := snapshot.get(name + '_ranges')) is not None}


def presentation_diagnostics(state):
    """Snapshot delivery-independent queue locations, without copying bodies."""
    from .classification import coordinates, queues
    from .inspection import pending_passages, unpresented_passages
    from .research_gain import enabled, pending_reviews
    from .topic import POLICY
    if state.data.get('retrieval_plan', {}).get('policy') != POLICY:
        return {}
    unseen = unpresented_passages(state)
    snapshot = dict(unpresented_ranges=unseen, count=len(unseen),
                    characters=sum(r['end'] - r['start'] for r in unseen),
                    undecided_ranges=pending_passages(state))
    if enabled(state):
        active, deferred = queues(state)
        snapshot.update(unclassified_ranges=[coordinates(r) for r in active],
                        deferred_ranges=[coordinates(r) for r in deferred],
                        semantic_pending_ranges=[coordinates(r['claim']) for r in pending_reviews(state)])
    return dict(presentation=snapshot)


def prepare_spans(state, selections, *, gaps=None, reason='', max_chars=None):
    limit = state.config.max_builder_material_chars if max_chars is None else max_chars
    if type(limit) is not int or limit <= 0:
        raise ValueError('Material character limit must be positive')
    store = SourceStore(state)
    samples, adopted, omitted, seen = [], [], [], set()
    used = 0
    for selection in selections:
        sid, version = selection['source_id'], selection['version']
        entry = state.data['sources'][sid]
        doc = store.document(sid, version, for_evidence=True)
        block, start, end = selection['block'], selection['start'], selection['end']
        if any(type(v) is not int for v in (block,start,end)) or not 0 <= block < len(doc['blocks']):
            raise ValueError('Invalid selection block')
        text = doc['blocks'][block]['text']
        if not 0 <= start < end <= len(text):
            raise ValueError('Invalid selection offsets')
        covered = start
        ranges = sorted((r['start'], r['end']) for r in entry.get('read_ranges', [])
                        if r['version'] == version and r['block'] == block)
        for lo, hi in ranges:
            if lo <= covered:
                covered = max(covered, hi)
        if covered < end:
            raise ValueError('Selected passage was not read')
        key = (sid,version,block,start,end)
        if key in seen:
            continue
        seen.add(key)
        header = f"[source={sid} version={version} block={block} chars={start}:{end}]\n{entry['url']}\n{entry['title']}\n"
        content = header + text[start:end]
        if used + len(content) > limit:
            omitted.append(dict(**selection, omission_reason='material_limit'))
            continue  # Never silently cut an evidence passage mid-sentence.
        used += len(content)
        samples.append(dict(sample_id=f'{sid}-{len(samples)}',raw_data_id=sid,content=content))
        adopted.append(selection)
    task = state.data['task']
    payload = dict(user_query=dict(query_text=task['query_text'],key_words=task.get('key_words',[])), samples=samples)
    record = dict(selected=adopted, omitted=omitted, gaps=gaps or [], reason=reason,
                  material_chars=used, max_material_chars=limit,
                  unselected_sources=sorted(set(state.data['sources']) - {s['source_id'] for s in adopted}))
    record.update(presentation_diagnostics(state))
    from .scope import annotate
    annotate(state, record, payload)
    return payload, record


def publish_handoff(state, payload, record, complete=None):
    """Write once per revision. Replace each latest link without editing older revisions."""
    revision = state.run_dir / 'handoffs' / uuid.uuid4().hex
    files = dict(selection=record, builder_input=payload)
    if complete is not None:
        files['complete_material'] = complete
    for key, value in files.items():
        write_json(revision / (key + '.json'), value)
    for key in files:
        latest = state.run_dir / (key + '.json')
        link = revision / (key + '.link')
        link.hardlink_to(revision / latest.name)
        link.replace(latest)
    if complete is None:
        (state.run_dir / 'complete_material.json').unlink(missing_ok=True)
    state.data.update(handoff_revision=revision.name, handoff_updated_at=now(),
                      handoff_sha256={key: digest(value) for key, value in files.items()})


def matches_handoff(folder, data, key):
    # In-place edits affect both hard links. Check the independent digest in run.json.
    path = folder / (key + '.json')
    return (path.is_file() and data['handoff_sha256'].get(key) == digest(data[key])
            and json.loads(path.read_bytes()) == data[key])


def assemble(state, selections, *, gaps=None, reason='', max_chars=None):
    payload, record = prepare_spans(state, selections, gaps=gaps, reason=reason, max_chars=max_chars)
    publish_handoff(state, payload, record)
    state.save()
    return payload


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
    scope=task.get('research_scope',{})
    catalog=task.get('catalog',{})
    focus=(catalog.get('event_name') or task['target_name'])+'. '+scope.get('include','')
    queries=[focus if scope or catalog.get('event_name') else task['query_text'],
             ' '.join(task.get('key_words',[]))]
    if catalog.get('kind')=='person_event' and catalog.get('person_name'):
        queries.append(catalog['person_name']+'. '+focus)
    return list(dict.fromkeys(q.strip() for q in queries if q.strip()))


def prepare_complete_sources(state, source_ids, *, gaps=None, reason='', versions=None, source_review=None):
    """Build a document package without writes, network requests, or model calls.

    A source must have been inspected, but every packaged paragraph need not have been
    sent to the search model. Inspection is relevance screening, not fact verification.
    """
    if not isinstance(source_ids, list) or any(not isinstance(s, str) for s in source_ids):
        raise ValueError('Finish needs source_ids: a list of inspected source IDs')
    source_ids = list(dict.fromkeys(source_ids))
    store = SourceStore(state)
    documents, cleanup, duplicates, omitted, fingerprints = [], [], [], [], {}
    selected_versions = {}
    for sid in source_ids:
        if sid not in state.data['sources']:
            raise ValueError('Unknown source ID: ' + sid)
        entry = state.data['sources'][sid]
        version = (versions or {}).get(sid) or entry.get('version')
        if not version or not any(r['version'] == version and r['end'] > r['start'] for r in entry.get('read_ranges', [])):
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
        header = f"[source={sid} version={version} status={document['status']}]\n{entry['url']}\n{entry['title']}\n"
        if metadata['published_at']:
            header += f"Publication date (source/provider metadata): {metadata['published_at']}\n"
        elif metadata['publication_candidates']:
            header += f"Publication date: {metadata['publication_status']} (see source metadata)\n"
        if metadata['retrieved_at']:
            header += f"Retrieved at: {metadata['retrieved_at']}\n"
        documents.append(dict(source_id=sid, version=version, blocks=blocks, header=header,
                              metadata=metadata, full_chars=len(header)+len(body), source_status=document['status']))

    selected = [dict(source_id=d['source_id'], version=d['version'],
                     blocks=[i for i, _ in d['blocks']], header=d['header'],
                     metadata=d['metadata'], material_chars=d['full_chars'], source_status=d['source_status']) for d in documents]
    task = state.data['task']
    record = dict(mode='complete_sources', source_ids=source_ids, source_versions=selected_versions,
                  user_query=dict(query_text=task['query_text'], key_words=task.get('key_words', [])),
                  selected=selected, omitted=omitted, cleanup=cleanup, duplicates=duplicates,
                  gaps=list(gaps or []), reason=reason, material_chars=sum(d['full_chars'] for d in documents),
                  unselected_sources=sorted(set(state.data['sources'])-set(source_ids)), review_required=True,
                  scope='All retained saved bodies after cleanup; not a claim of complete source acquisition or fact verification')
    record.update(presentation_diagnostics(state))
    record['scope_queries'] = research_scope_queries(task)
    queries = list(record['scope_queries'])
    retained_versions = {d['source_id']: d['version'] for d in documents}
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
                if (isinstance(query, str) and query.strip() and version is not None
                        and retained_versions.get(sid) == version
                        and any(s['end'] > s['start'] for s in result.get('spans', []))):
                    item = dict(source_id=sid, version=version, query=query)
                    if item not in reading_queries:
                        reading_queries.append(item)
                        queries.append(query)
    record['reading_queries'] = reading_queries
    record['retrieval_queries'] = list(dict.fromkeys(q for q in queries if q.strip()))
    from .evidence import retained_passages
    record['priority_passages'],record['priority_omissions'] = retained_passages(state,retained_versions)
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
    if digest({k:v for k,v in record.items() if k!='complete_id'}) != record['complete_id']:
        raise ValueError('Complete material manifest integrity mismatch')
    store, samples = SourceStore(state), []
    for entry in record['selected']:
        doc = store.document(entry['source_id'], entry['version'])
        content = entry['header'] + '\n\n'.join(doc['blocks'][i]['text'] for i in entry['blocks'])
        if len(content) != entry['material_chars']:
            raise ValueError('Complete material length mismatch')
        samples.append(dict(sample_id=entry['source_id']+'-document',raw_data_id=entry['source_id'],content=content))
    return dict(user_query=record['user_query'], samples=samples)


def derive_input(state, complete, *, max_chars=None, budget_policy='balanced', allocation_policy=None):
    """Derive selected evidence under a hard size ceiling, without a length target."""
    # Keep the caller-label alias; policy replay follows the manifest unless explicitly overridden.
    if budget_policy not in {'balanced', 'c2'}:
        raise ValueError('Unknown input budget policy')
    from .budget import LEGACY_POLICY, shared_input
    limit = state.config.max_builder_material_chars if max_chars is None else max_chars
    query = complete['user_query']
    queries = complete.get('retrieval_queries', [query['query_text'], ' '.join(query.get('key_words', []))])
    policy = allocation_policy or complete.get('budget_policy', LEGACY_POLICY)
    payload, allocation = shared_input(state, complete, limit, queries, policy=policy)
    verified_selection = allocation['selected']
    if policy == 'entity_attribute_windows_v2' and 'context_selection' in complete:
        from .handoff_context import expand
        payload, allocation = expand(state, complete, payload, allocation, limit)
    entries = {e['source_id']: e for e in complete['selected']}
    selected = [dict(e, source_status=entries[e['source_id']]['source_status'],
                     **({'metadata':entries[e['source_id']]['metadata']} if 'metadata' in entries[e['source_id']] else {}))
                for e in allocation['selected']]
    omitted = list(complete['omitted']) + [dict(e, version=entries[e['source_id']]['version'],
        omission_reason=e.get('omission_reason','material_limit'), note='Retained in complete material; omitted only from this input')
        for e in allocation['omitted']]
    notes = list(complete['gaps'])
    if policy == 'entity_attribute_windows_v2' and not payload['samples']:
        notes.append('No marked evidence fits this input. Mark inspected support and necessary context; lexical candidates are not delivered automatically.')
    if any(d['status'] == 'material_limit' for d in allocation.get('priority_decisions', [])):
        notes.append('Marked evidence was omitted by the material limit; inspect priority_decisions before relying on coverage.')
    if any(o['omission_reason'] == 'material_limit' for o in omitted):
        notes.append('Some complete paragraphs were omitted by the material limit; review the omission record.')
    if any(o['omission_reason'] == 'relevance_selection' for o in omitted):
        notes.append('Some saved text is outside the selected relevance windows; it remains in complete material for review.')
    record = dict(mode='sources', budget_policy=policy,
        complete_id=complete['complete_id'], complete_material_chars=complete['material_chars'],
        complete_source_count=len(complete['selected']), source_ids=complete['source_ids'],
        source_versions=complete['source_versions'], selected=selected, omitted=omitted,
        cleanup=complete['cleanup'], duplicates=complete['duplicates'],
        priority_passages=complete.get('priority_passages',[]),
        priority_omissions=complete.get('priority_omissions',[]),
        person_evidence=complete.get('person_evidence'),
        gaps=list(dict.fromkeys(notes)), reason=complete['reason'],
        material_chars=allocation['material_chars'], max_material_chars=limit,
        unselected_sources=complete['unselected_sources'], review_required=True,
        retrieval_queries=queries, allocation=allocation,
        scope='Budgeted input derived from independently retained complete material')
    if 'presentation' in complete:
        record['presentation'] = complete['presentation']
    if 'source_review' in complete:
        record['source_review'] = complete['source_review']
    if complete.get('additional_sources'):
        from .redundant_sources import source_records
        record['additional_sources'] = source_records(state, complete, selected)
    if complete.get('evidence_policy') in {'located_delivery_v1','located_support_v2','question_flow_v3'}:
        from .review import delivered_checks, delivered_person_evidence, check_gaps
        record['fact_checks'],record['delivery_issues'] = delivered_checks(complete.get('fact_checks',[]),verified_selection,state=state)
        if complete.get('evidence_policy') == 'question_flow_v3':
            record['gaps'] = check_gaps(record['fact_checks'],record['gaps'])
        if record['delivery_issues']:
            if complete.get('evidence_policy') != 'question_flow_v3':
                record['gaps'] += [i['question']+': '+i['reason'] for i in record['delivery_issues']]
            if record['reason'] == 'supported':
                record['reason'] = 'low_gain'
        if complete.get('evidence_policy') in {'located_support_v2','question_flow_v3'}:
            record['person_evidence'] = delivered_person_evidence(
                complete.get('person_evidence'),record['fact_checks'],record['delivery_issues'],
                derive=complete.get('evidence_policy')=='question_flow_v3')
            person = record['person_evidence']
            if (person and person['status']=='limited'
                    and complete['person_evidence']['status']=='supported' and record['reason']=='supported'):
                record['reason'] = 'low_gain'
                record['gaps'].append('Personal assessment has unresolved support; see person_evidence.')
    from .scope import annotate
    annotate(state, record, payload)
    return payload, record


def prepare_sources(state, source_ids, *, gaps=None, reason='', max_chars=None, versions=None):
    _, complete = prepare_complete_sources(state,source_ids,gaps=gaps,reason=reason,versions=versions)
    return derive_input(state,complete,max_chars=max_chars)


def assemble_sources(state, source_ids, *, complete_manifest=None, **options):
    limit = options.pop('max_chars',None)
    allocation_policy = options.pop('allocation_policy',None)
    if complete_manifest is None:
        _, complete_manifest = prepare_complete_sources(state,source_ids,**options)
    payload, record = derive_input(state,complete_manifest,max_chars=limit,allocation_policy=allocation_policy)
    return save_handoff(state,complete_manifest,payload,record)


def save_handoff(state, complete_manifest, payload, record):
    """Persist the exact selection already checked by the finish controller."""
    from pathlib import Path
    record['assembly_code_sha256'] = digest({p.name:digest(p.read_bytes()) for p in Path(__file__).parent.glob('*.py')})
    publish_handoff(state, payload, record, complete_manifest)
    for key in ('fact_checks','person_evidence'):
        if key == 'fact_checks' and state.data.get('scope_contract'):
            continue  # Delivery omissions belong to this handoff, not the research ledger.
        if record.get(key) is not None:
            state.data[key] = record[key]
    state.save()
    return payload
