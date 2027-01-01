"""Copy located original passages into the unchanged Builder input contract."""

import json
import uuid

from .handoff_manifest import (
    PRESENTATION_GROUPS as PRESENTATION_GROUPS,
    _clean_blocks as _clean_blocks,
    materialize_complete as materialize_complete,
    prepare_complete_sources as prepare_complete_sources,
    presentation_counts as presentation_counts,
    presentation_diagnostics as presentation_diagnostics,
    research_scope_queries as research_scope_queries,
)
from .metadata import source_metadata as source_metadata
from .sources import SourceStore
from .state import digest, now, write_json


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
        if any(type(v) is not int for v in (block, start, end)) or not 0 <= block < len(doc['blocks']):
            raise ValueError('Invalid selection block')
        text = doc['blocks'][block]['text']
        if not 0 <= start < end <= len(text):
            raise ValueError('Invalid selection offsets')
        covered = start
        ranges = sorted(
            (r['start'], r['end'])
            for r in entry.get('read_ranges', [])
            if r['version'] == version and r['block'] == block
        )
        for lo, hi in ranges:
            if lo <= covered:
                covered = max(covered, hi)
        if covered < end:
            raise ValueError('Selected passage was not read')
        key = (sid, version, block, start, end)
        if key in seen:
            continue
        seen.add(key)
        header = f'[source={sid} version={version} block={block} chars={start}:{end}]\n{entry["url"]}\n{entry["title"]}\n'
        content = header + text[start:end]
        if used + len(content) > limit:
            omitted.append(dict(**selection, omission_reason='material_limit'))
            continue  # Never silently cut an evidence passage mid-sentence.
        used += len(content)
        samples.append(dict(sample_id=f'{sid}-{len(samples)}', raw_data_id=sid, content=content))
        adopted.append(selection)
    task = state.data['task']
    payload = dict(
        user_query=dict(query_text=task['query_text'], key_words=task.get('key_words', [])), samples=samples
    )
    record = dict(
        selected=adopted,
        omitted=omitted,
        gaps=gaps or [],
        reason=reason,
        material_chars=used,
        max_material_chars=limit,
        unselected_sources=sorted(set(state.data['sources']) - {s['source_id'] for s in adopted}),
    )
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
    state.data.update(
        handoff_revision=revision.name,
        handoff_updated_at=now(),
        handoff_sha256={key: digest(value) for key, value in files.items()},
    )


def matches_handoff(folder, data, key):
    # In-place edits affect both hard links. Check the independent digest in run.json.
    path = folder / (key + '.json')
    return (
        path.is_file()
        and data['handoff_sha256'].get(key) == digest(data[key])
        and json.loads(path.read_bytes()) == data[key]
    )


def assemble(state, selections, *, gaps=None, reason='', max_chars=None):
    payload, record = prepare_spans(state, selections, gaps=gaps, reason=reason, max_chars=max_chars)
    publish_handoff(state, payload, record)
    state.save()
    return payload


def _assess_delivery(state, record, complete, verified_selection):
    """Only the allocation before context expansion can validate factual claims."""
    if complete.get('evidence_policy') in {'located_delivery_v1', 'located_support_v2', 'question_flow_v3'}:
        from .review import check_gaps, delivered_checks, delivered_person_evidence

        record['fact_checks'], record['delivery_issues'] = delivered_checks(
            complete.get('fact_checks', []), verified_selection, state=state
        )
        if complete.get('evidence_policy') == 'question_flow_v3':
            record['gaps'] = check_gaps(record['fact_checks'], record['gaps'])
        if record['delivery_issues']:
            if complete.get('evidence_policy') != 'question_flow_v3':
                record['gaps'] += [i['question'] + ': ' + i['reason'] for i in record['delivery_issues']]
            if record['reason'] == 'supported':
                record['reason'] = 'low_gain'
        if complete.get('evidence_policy') in {'located_support_v2', 'question_flow_v3'}:
            record['person_evidence'] = delivered_person_evidence(
                complete.get('person_evidence'),
                record['fact_checks'],
                record['delivery_issues'],
                derive=complete.get('evidence_policy') == 'question_flow_v3',
            )
            person = record['person_evidence']
            if (
                person
                and person['status'] == 'limited'
                and complete['person_evidence']['status'] == 'supported'
                and record['reason'] == 'supported'
            ):
                record['reason'] = 'low_gain'
                record['gaps'].append('Personal assessment has unresolved support; see person_evidence.')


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
    selected = [
        dict(
            e,
            source_status=entries[e['source_id']]['source_status'],
            **(
                {'metadata': entries[e['source_id']]['metadata']}
                if 'metadata' in entries[e['source_id']]
                else {}
            ),
        )
        for e in allocation['selected']
    ]
    omitted = list(complete['omitted']) + [
        dict(
            e,
            version=entries[e['source_id']]['version'],
            omission_reason=e.get('omission_reason', 'material_limit'),
            note='Retained in complete material; omitted only from this input',
        )
        for e in allocation['omitted']
    ]
    notes = list(complete['gaps'])
    if policy == 'entity_attribute_windows_v2' and not payload['samples']:
        notes.append(
            'No marked evidence fits this input. Mark inspected support and necessary context; lexical candidates are not delivered automatically.'
        )
    if any(d['status'] == 'material_limit' for d in allocation.get('priority_decisions', [])):
        notes.append(
            'Marked evidence was omitted by the material limit; inspect priority_decisions before relying on coverage.'
        )
    if any(o['omission_reason'] == 'material_limit' for o in omitted):
        notes.append('Some complete paragraphs were omitted by the material limit; review the omission record.')
    if any(o['omission_reason'] == 'relevance_selection' for o in omitted):
        notes.append(
            'Some saved text is outside the selected relevance windows; it remains in complete material for review.'
        )
    record = dict(
        mode='sources',
        budget_policy=policy,
        complete_id=complete['complete_id'],
        complete_material_chars=complete['material_chars'],
        complete_source_count=len(complete['selected']),
        source_ids=complete['source_ids'],
        source_versions=complete['source_versions'],
        selected=selected,
        omitted=omitted,
        cleanup=complete['cleanup'],
        duplicates=complete['duplicates'],
        priority_passages=complete.get('priority_passages', []),
        priority_omissions=complete.get('priority_omissions', []),
        person_evidence=complete.get('person_evidence'),
        gaps=list(dict.fromkeys(notes)),
        reason=complete['reason'],
        material_chars=allocation['material_chars'],
        max_material_chars=limit,
        unselected_sources=complete['unselected_sources'],
        review_required=True,
        retrieval_queries=queries,
        allocation=allocation,
        scope='Budgeted input derived from independently retained complete material',
    )
    if 'presentation' in complete:
        record['presentation'] = complete['presentation']
    if 'source_review' in complete:
        record['source_review'] = complete['source_review']
    if complete.get('additional_sources'):
        from .redundant_sources import source_records

        record['additional_sources'] = source_records(state, complete, selected)
    _assess_delivery(state, record, complete, verified_selection)
    from .scope import annotate

    annotate(state, record, payload)
    return payload, record


def prepare_sources(state, source_ids, *, gaps=None, reason='', max_chars=None, versions=None):
    _, complete = prepare_complete_sources(state, source_ids, gaps=gaps, reason=reason, versions=versions)
    return derive_input(state, complete, max_chars=max_chars)


def assemble_sources(state, source_ids, *, complete_manifest=None, **options):
    limit = options.pop('max_chars', None)
    allocation_policy = options.pop('allocation_policy', None)
    if complete_manifest is None:
        _, complete_manifest = prepare_complete_sources(state, source_ids, **options)
    payload, record = derive_input(
        state, complete_manifest, max_chars=limit, allocation_policy=allocation_policy
    )
    return save_handoff(state, complete_manifest, payload, record)


def save_handoff(state, complete_manifest, payload, record):
    """Persist the exact selection already checked by the finish controller."""
    from pathlib import Path

    record['assembly_code_sha256'] = digest(
        {p.name: digest(p.read_bytes()) for p in Path(__file__).parent.glob('*.py')}
    )
    publish_handoff(state, payload, record, complete_manifest)
    for key in ('fact_checks', 'person_evidence'):
        if key == 'fact_checks' and state.data.get('scope_contract'):
            continue  # Delivery omissions belong to this handoff, not the research ledger.
        if record.get(key) is not None:
            state.data[key] = record[key]
    state.save()
    return payload
