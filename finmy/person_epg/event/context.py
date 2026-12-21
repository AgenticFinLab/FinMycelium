"""Role-scoped views of immutable facts; full records stay in the local corpus."""
from collections import deque
from copy import deepcopy
from itertools import zip_longest

from .context_links import review_candidates
from .event_memory import extraction_leads, memory_directory
from .proposals import ID_FIELDS, LIST_REFS
from .records import index_records, prompt_json
from .role_evidence import add_role_evidence
from .schema import COLLECTION_IDS


def navigation(package, preview=160, role=None, supplied=None, relation_actions=()):
    result = {}
    for collection in ('entities', 'actions', 'contexts', 'stages', 'phases', 'relation_candidates'):
        key = COLLECTION_IDS[collection]
        result[collection] = []
        for record in package.get(collection, []):
            if (collection, record[key]) in (supplied or set()):
                result[collection].append({k: record[k] for k in (key, 'name', 'phase_id', 'stage_id') if k in record})
                continue
            compact_context = collection == 'contexts' and role in ('extraction', 'consolidation')
            fields = (key, 'name', 'aliases', 'actor', 'type', 'category', 'perspective', 'entity_refs',
                      'phase_id', 'stage_id', 'from_action_id', 'to_action_id')
            item = {k: deepcopy(record[k]) for k in fields if k in record}
            if 'object' in record:
                obj = record['object']
                item['object'] = dict(entity_refs=deepcopy(obj.get('entity_refs', [])))
                if preview and obj.get('description'):
                    item['object'].update(description_preview=obj['description'][:preview],
                        description_truncated=len(obj['description']) > preview)
            if 'time' in record:
                item['time'] = {k: v for k, v in record['time'].items()
                                if k in ('start', 'end', 'kind', 'intraday', 'utc_offset', 'anchor_source_id') or (not compact_context and k != 'text')}
                if preview and record['time'].get('text') and collection in ('actions', 'stages', 'phases'):
                    item['time']['text_preview'] = record['time']['text'][:preview]
                    item['time']['text_truncated'] = len(record['time']['text']) > preview
            if collection in ('actions', 'relation_candidates'):
                item['evidence_ids'] = sorted({eid for s in record.get('support', []) for eid in s['evidence_ids']})
            if preview and 'description' in record:
                width = min(preview, 80) if compact_context else preview
                item['description_preview'] = record['description'][:width]
                item['description_truncated'] = len(record['description']) > width
            result[collection].append(item)
    # Provenance hashes, parser metadata and copied locator bodies are not navigation.
    result['evidence_index'] = [{k: e[k] for k in ('evidence_id', 'sample_id', 'source_id', 'start', 'end')}
                               for e in package.get('evidence', [])]
    if role in ('consolidation', 'organization', 'relations'):
        result['sources'] = [{k: s.get(k) for k in ('source_id', 'title', 'published_at')}
                             for s in package.get('sources', [])]
    if role == 'relations' and relation_actions:
        fields = ('relation_id', 'from_action_id', 'to_action_id', 'type', 'basis')
        result['relations'] = [{k: r[k] for k in fields} for r in package.get('relations', [])
                               if r['from_action_id'] in relation_actions or r['to_action_id'] in relation_actions]
    return result


def references(value):
    if isinstance(value, list):
        for item in value:
            yield from references(item)
    elif isinstance(value, dict):
        for key, item in value.items():
            collection = value.get('collection') if key == 'object_id' else ID_FIELDS.get(key)
            if collection and isinstance(item, str):
                yield collection, item
            if key in LIST_REFS and isinstance(item, list):
                yield from ((LIST_REFS[key], oid) for oid in item if isinstance(oid, str))
            yield from references(item)


def _relation_passages(indexes, fields):
    """Choose located passages for the assigned acts and the links the sources describe."""
    evidence = indexes['evidence']

    def cited(record, targets):
        return [eid for support in record.get('support', []) if support.get('target') in targets
                for eid in support['evidence_ids'] if evidence.get(eid, {}).get('location_status') == 'matched']

    candidates = fields.get('relation_candidates', [])
    link_groups = [cited(c, ('/type', '')) or cited(c, ('/description',)) for c in candidates]
    action_groups = []
    endpoint_ids = [c.get(key) for c in candidates for key in ('from_action_id', 'to_action_id')]
    for aid in dict.fromkeys([*fields.get('assigned_action_ids', []), *endpoint_ids]):
        action = indexes['actions'].get(aid, {})
        quotes = cited(action, ('/description', ''))
        if not quotes:
            quotes = cited(action, ('/object', '/object/description', '/actor', '/actor/entity_id'))
        action_groups.append(quotes)
    # Cover each action and each candidate before taking extra citations for a link.
    selected = {}
    for groups in zip_longest(action_groups, link_groups, fillvalue=()):
        for quotes in groups:
            if quotes and selected.keys().isdisjoint(quotes):
                eid = min(quotes, key=lambda eid: len(evidence[eid]['quote']))
                selected[eid] = None
    for candidate in candidates:
        selected.update(dict.fromkeys(cited(candidate, ('/type', '/description', ''))))
    return selected


def task_records(role, package, fields, *, indexes=None):
    if indexes is None:
        indexes = index_records(package)
    roots, supplied = [], set()
    if role == 'extraction':
        leads, overlap = extraction_leads(indexes, fields.get('body', {}),
                                          fields.get('read_limits', {}).get('retrieval_top_k', 4))
        roots = [('evidence', eid) for eid in overlap]
        for collection, oid in leads:
            roots.append((collection, oid))
            roots.extend(ref for ref in references(indexes[collection][oid]) if ref[0] == 'evidence')
    elif role == 'consolidation':
        roots = [(r['collection'], r['object_id']) for r in fields.get('assigned', [])]
        supplied = set(roots)  # Full candidate records are already in the task.
        source_groups = []
        for c, oid in roots:
            by_source = {}
            for kind, eid in references(indexes.get(c, {}).get(oid, {})):
                if kind == 'evidence' and eid in indexes['evidence']:
                    by_source.setdefault(indexes['evidence'][eid]['source_id'], {})[eid] = None
            source_groups.extend(by_source.values())
        roots = [('evidence', eid) for turn in zip_longest(*source_groups) for eid in turn if eid] + roots
        roots.extend(ref for ref in references(fields.get('correction', {})) if ref[0] == 'evidence')
    elif role == 'organization':
        repair = fields.get('correction', {}).get('hierarchy_support')
        if repair:
            roots = [('evidence', eid) for objects in repair.values() for entry in objects.values()
                     for s in entry['record']['support'] if s['target'] in entry['targets']
                     for eid in s['evidence_ids']]
        else:
            roots = [('actions', a['action_id']) for a in package['actions']]
    elif role == 'relations':
        roots = [('actions', aid) for aid in fields.get('assigned_action_ids', [])]
        roots += [('phases', pid) for pid in fields.get('assigned_phase_ids', [])]
        supplied = set(roots) if fields.get('assigned_records') else set()
        roots += list(references(fields.get('relation_candidates', [])))
    queue, visited, records = deque(roots), set(), []
    while queue:
        ref = queue.popleft()
        if ref in visited:
            continue
        visited.add(ref)
        collection, oid = ref
        record = indexes.get(collection, {}).get(oid)
        if not record:
            continue
        if role != 'extraction':
            queue.extend(references(record))
        if collection == 'entities' or ref in supplied or (
                role in ('extraction', 'consolidation') and collection == 'sources'):
            continue
        view = deepcopy(record)
        if collection == 'evidence':
            view = {k: record[k] for k in ('evidence_id', 'sample_id', 'source_id', 'start', 'end', 'quote')}
        records.append(dict(collection=collection, record=view))
    # Deliver the evidence for the candidate links and assigned acts before bulky
    # Context dependencies can exhaust the optional allocation. Keep the entire
    # navigation index and local tools for independent cross-source discovery.
    if role in ('organization', 'relations'):
        records.sort(key=lambda item: {'actions': 0, 'evidence': 1, 'stages': 2,
                                      'phases': 2, 'contexts': 3}.get(item['collection'], 2))
    elif role == 'consolidation':
        records.sort(key=lambda item: item['collection'] != 'evidence')
    return records


def sized_request(base, package, max_chars, reserve, *, payload=None):
    """Compress navigation first; never truncate the body or assigned operations."""
    request = deepcopy(base)
    limit = max(0, max_chars - reserve)
    supplied = {(collection, record[COLLECTION_IDS[collection]])
                for collection, records in base.get('assigned_records', {}).items() for record in records}
    indexes = index_records(package)
    records = task_records(base['role'], package, base, indexes=indexes)
    allowance = max_chars // 4
    local_memory = base['role'] in ('extraction', 'consolidation')
    if local_memory:
        refs = set(references([base.get('assigned', []), base.get('candidates', []), base.get('correction', {}), records]))
        refs.update(references(base.get('body', {})))
    if base['role'] == 'extraction':
        allowance = min(allowance, 2 * base.get('read_limits', {}).get('read_chars', 8000))
    quote_room = (min(allowance, sum(len(prompt_json(r)) + 1 for r in records if r['collection'] == 'evidence'))
                  if base['role'] == 'consolidation' else 0)
    relation_actions = set(base.get('assigned_action_ids', []))
    leads = []
    if base['role'] == 'relations' and relation_actions and base.get('relation_discovery') and not base.get('correction'):
        top_k = base.get('read_limits', {}).get('retrieval_top_k', 4)
        leads = list(review_candidates(indexes, base['assigned_action_ids'], top_k))
    best = None
    widths = (80, 40, 0) if local_memory else (160, 80, 40, 0)
    for preview in widths:
        if local_memory:
            request['facts_index'] = memory_directory(package, refs, role=base['role'], correction=bool(base.get('correction')),
                                                      preview=preview)
        else:
            request['facts_index'] = navigation(package, preview, base['role'], supplied, relation_actions)
        request['related_records'] = []
        request['context_selection'] = dict(navigation_preview_chars=preview, related_available=len(records),
            related_included=0, complete_records='read_records; exact source ranges through read_sample')
        if local_memory and not base.get('correction') and len(prompt_json(dict(task=request, read_results=[]))) + quote_room > limit:
            local = memory_directory(package, refs, role=base['role'], correction=True, preview=preview)
            if quote_room or len(prompt_json(dict(task={**request, 'facts_index':local}, read_results=[]))) <= limit:
                request['facts_index'] = local
        if base['role'] == 'relations':
            request.pop('role_evidence', None)
            result = balanced_relation_request(request, indexes, records, limit, allowance, payload, leads)
            selection = result['context_selection']
            omitted = (len(selection['uncovered_action_ids']), len(selection['omitted_relation_evidence_ids']),
                       *context_lead_shortfall(selection))
            if len(prompt_json(dict(task=result, read_results=[]))) <= limit:
                if not any(omitted):
                    return result
                if best is None or omitted < best[0]:
                    best = (omitted, deepcopy(result))
            if preview == 0:
                return best[1] if best is not None else result
        elif len(prompt_json(dict(task=request, read_results=[]))) + quote_room <= limit:
            break
    used = 0
    for record in records:
        size = len(prompt_json(record))
        if used + size > allowance:
            continue
        request['related_records'].append(record)
        request['context_selection']['related_included'] += 1
        if len(prompt_json(dict(task=request, read_results=[]))) > limit:
            request['related_records'].pop()
            request['context_selection']['related_included'] -= 1
        else:
            used += size
    return request


def context_lead_shortfall(selection):
    delivered = selection.get('context_leads', ())
    return (selection.get('shared_context_pairs_available', 0) - sum(l['cue'] == 'shared_passage' for l in delivered),
            selection.get('context_actions_available', 0) - len({l['action_id'] for l in delivered}))


def add_context_leads(request, indexes, views, selected, limit, allowance, leads):
    """Deliver an Action/Context lead and both verbatim citations atomically, sharing quote records."""
    if not leads:
        return 0
    initial = len(prompt_json(dict(task=request, read_results=[])))
    selection = request['context_selection']
    # Allow a small margin for the counters refreshed by the caller.
    remaining = min(limit - initial - 64, allowance)
    header = dict(context_leads=[])
    remaining -= len(prompt_json(header))
    if remaining < 0:
        return 0
    selection.update(header)
    for lead in leads:
        missing = {}
        for eid in (lead['action_evidence_id'], *lead['evidence_ids']):
            ref = ('evidence', eid)
            if ref not in selected and ref not in missing:
                e = indexes['evidence'][eid]
                missing[ref] = dict(collection='evidence', record={
                    k: e[k] for k in ('evidence_id', 'sample_id', 'source_id', 'start', 'end', 'quote')})
        size = len(prompt_json(lead)) + 1 + sum(len(prompt_json(view)) + 1 for view in missing.values())
        if size > remaining:
            continue
        selection['context_leads'].append(lead)
        request['related_records'].extend(missing.values())
        views.update(missing)
        selected.update(missing)
        remaining -= size
    selection['related_available'] = len(views)
    return len(prompt_json(dict(task=request, read_results=[]))) - initial


def balanced_relation_request(request, indexes, records, limit, allowance, payload, leads):
    """Give every owned Action a quote before optional dependencies use the budget.

    Full quotes and offsets remain immutable. A minimum quote per Action may use
    more than the optional quarter-budget; the caller shrinks the owned scope if
    that minimum cannot fit. A single oversized quote stays explicitly omitted
    and available through local reads. Extra Action and Phase evidence rotates
    after the passages supporting candidate links.
    """
    views = {(item['collection'], item['record'][COLLECTION_IDS[item['collection']]]): item
             for item in records}
    owners = []
    for collection, field in (('actions', 'assigned_action_ids'), ('phases', 'assigned_phase_ids')):
        for oid in request.get(field, []):
            record = indexes[collection][oid]
            # Direct evidence includes qualifications/conflicts, but does not walk
            # through linked Contexts or the pre-existing relation candidates.
            evidence = sorted({eid for c, eid in references([
                record.get('support', []), record.get('conflicts', [])]) if c == 'evidence'})
            for eid in evidence:
                if eid in indexes['evidence'] and ('evidence', eid) not in views:
                    e = indexes['evidence'][eid]
                    views['evidence', eid] = dict(collection='evidence', record={
                        k: e[k] for k in ('evidence_id', 'sample_id', 'source_id', 'start', 'end', 'quote')})
            # Prefer evidence for the action itself, then the smallest complete record.
            preferred = {eid for support in record.get('support', [])
                         if support.get('target') in ('', '/description') for eid in support['evidence_ids']}
            sizes = {eid: len(prompt_json(views['evidence', eid])) for eid in evidence if ('evidence', eid) in views}
            evidence.sort(key=lambda eid: (eid not in preferred, sizes.get(eid, float('inf')), eid))
            owners.append((collection, oid, evidence))
    selected, used = set(), 0
    selection = request['context_selection']
    selection['policy'] = 'action-and-relation-evidence-v2'
    selection['related_available'] = len(views)
    if leads:
        selection.update(context_pairs_available=len(leads),
                         context_actions_available=len({l['action_id'] for l in leads}),
                         shared_context_pairs_available=sum(l['cue'] == 'shared_passage' for l in leads))
    link_quotes = {eid for c in request.get('relation_candidates', []) for s in c.get('support', [])
                   if s.get('target') in ('', '/type', '/description') for eid in s['evidence_ids']
                   if indexes['evidence'].get(eid, {}).get('location_status') == 'matched'}
    selection['relation_evidence_available'] = len(link_quotes)

    def refresh():
        delivered = {oid for c, oid in selected if c == 'evidence'}
        selection['omitted_relation_evidence_ids'] = sorted(link_quotes - delivered)
        selection['related_included'] = len(selected)
        selection['evidence_by_owner'] = [dict(collection=c, object_id=oid,
            available=len(eids), included=len(delivered.intersection(eids)),
            omitted_evidence_ids=[eid for eid in eids if eid not in delivered])
            for c, oid, eids in owners]
        selection['uncovered_action_ids'] = [oid for c, oid, eids in owners
            if c == 'actions' and eids and not delivered.intersection(eids)]
        selection['actions_without_evidence'] = [oid for c, oid, eids in owners
            if c == 'actions' and not eids]

    def add(ref, *, minimum=False):
        nonlocal used
        if ref in selected or ref not in views:
            return False
        item = views[ref]
        size = len(prompt_json(item))
        if not minimum and used + size > allowance:
            return False
        selected.add(ref)
        request['related_records'].append(item)
        refresh()
        if len(prompt_json(dict(task=request, read_results=[]))) > limit:
            selected.remove(ref)
            request['related_records'].pop()
            refresh()
            return False
        used += size
        return True

    refresh()
    # Minimum coverage is independent of candidate membership and graph order.
    for collection, oid, evidence in owners:
        if collection != 'actions' or any(('evidence', eid) in selected for eid in evidence):
            continue
        for eid in evidence:
            if add(('evidence', eid), minimum=True):
                break
    # Keep passages supporting the link itself even when both endpoints already have quotes.
    for eid in _relation_passages(indexes, request):
        add(('evidence', eid), minimum=True)
    # Allocate the endpoint index and exact connecting text before optional
    # citations and dependencies can consume the initial request. Local-read
    # headroom is already excluded from limit.
    review_context = request.get('assigned_action_ids') and request.get('relation_discovery') and not request.get('correction')
    before = len(prompt_json(dict(task=request, read_results=[])))
    context_room = min(allowance // 2, max(0, limit - before) // 2) if leads else 0
    if payload is not None and not request.get('correction'):
        add_role_evidence(request, indexes, limit - context_room, payload)
        used += len(prompt_json(dict(task=request, read_results=[]))) - before
    if review_context:
        used += add_context_leads(request, indexes, views, selected, limit, allowance // 2, leads)
        refresh()
        records = sorted(records, key=lambda item: item['collection'] == 'sources')
    # Equal turns stop an evidence-rich early Action from consuming every slot.
    for collection in ('actions', 'phases'):
        queues = [deque(eids) for c, _, eids in owners if c == collection]
        while any(queues):
            for queue in queues:
                while queue:
                    if add(('evidence', queue.popleft())):
                        break
    for item in records:
        collection = item['collection']
        oid = item['record'][COLLECTION_IDS[collection]]
        add((collection, oid))
    refresh()
    return request
