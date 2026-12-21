"""Small, deterministic scopes for repairing rejected fact operations."""
from copy import deepcopy
import re

from .merge_evidence import missing_support_message
from .proposals import FIELDS, replace_references, validate_envelope
from .records import evidence_samples, fingerprint, index_records
from .schema import COLLECTION_IDS


def reserved_records(issues):
    """Keep IDs of rejected proposals stable when the final repair reuses them."""
    result = {}
    def walk(value):
        if isinstance(value, dict):
            for collection, key in {**COLLECTION_IDS, 'context_refs': 'context_ref_id'}.items():
                if isinstance(value.get(key), str):
                    result.setdefault(collection, set()).add(value[key])
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)
    for issue in issues:
        walk(issue.get('proposal'))
    return {c: sorted(ids) for c, ids in result.items()}


def correction_scope(role, report, package, handled=frozenset()):
    """Correct rejected facts or Context associations without reopening valid neighbors."""
    allowed = {}
    if role == 'extraction':
        for issue in report['rejected']:
            proposal = issue.get('proposal')
            records = proposal if isinstance(proposal, list) else [dict(collection='entities', record=proposal)] \
                if issue['item'].startswith('entities:') and isinstance(proposal, dict) else []
            for item in records:
                collection, record = item.get('collection'), item.get('record')
                if collection in FIELDS[role] and isinstance(record, dict):
                    oid = record.get(COLLECTION_IDS[collection])
                    if isinstance(oid, str) and (collection, oid) not in handled:
                        allowed.setdefault(collection, set()).add(oid)
    elif role == 'consolidation':
        for issue in report['rejected']:
            for ref in issue['refs']:
                if isinstance(ref, dict) and ref.get('collection') in FIELDS['extraction']:
                    collection, oid = ref['collection'], ref.get('object_id')
                    if isinstance(oid, str) and (collection, oid) not in handled and any(r[COLLECTION_IDS[collection]] == oid for r in package[collection]):
                        allowed.setdefault(collection, set()).add(oid)
    elif role == 'relations':
        for issue in report['rejected']:
            if issue['item'] == 'relation_review':
                allowed['relation_review'] = {'required'}
            if issue['item'] == 'missing_context_update' or issue['item'].startswith('context_updates:'):
                for ref in issue['refs']:
                    if ref['collection'] in ('actions', 'phases'):
                        allowed.setdefault(ref['collection'], set()).add(ref['object_id'])
                # Keep rejected Context and ContextRef IDs stable across local retries.
                for collection, ids in reserved_records([issue]).items():
                    if collection in ('contexts', 'context_refs'):
                        allowed.setdefault(collection, set()).update(ids)
    return {c: sorted(ids) for c, ids in allowed.items()}


def correction_issues(issues, allowed):
    """Only the prompt projection is narrowed; the original rejection stays intact."""
    projected = deepcopy(issues)
    for issue in projected:
        if isinstance(issue.get('proposal'), list):
            issue['proposal'] = [item for item in issue['proposal'] if isinstance(item, dict)
                and isinstance(item.get('record'), dict) and item['record'].get(COLLECTION_IDS.get(item.get('collection')))
                in allowed.get(item.get('collection'), [])]
    return projected


def extraction_guidance(issues, facts, payload, body):
    """Return bounded hints from the current readable body, never inferred offsets."""
    if not body:
        return {}
    index = index_records(facts)
    sample = evidence_samples(payload)[body['sample_id']]
    seen, entities, quotes = set(), [], []
    for item in issues:
        if item.get('item', '').startswith('entities:') and isinstance(item.get('proposal'), dict):
            oid = item['proposal'].get('entity_id')
            if isinstance(oid, str) and oid in index['entities'] and oid not in seen and len(entities) < 4:
                entities.append(index['entities'][oid])
                seen.add(oid)
        for problem in item.get('issues', []):
            if problem['code'] != 'SUPPORT_UNLOCATED':
                continue
            for eid in problem['evidence_ids']:
                record = index['evidence'].get(eid)
                if (not record or record['sample_id'] != body['sample_id'] or eid in seen or len(quotes) >= 4):
                    continue
                seen.add(eid)
                quote = record['quote']
                # A short exact prefix can guide a re-read when a long quote is inexact.
                anchor = quote if quote in body['text'] else quote[:32].strip()
                locations = []
                if anchor:
                    for lo, hi in sample['_body_ranges']:
                        lo, hi = max(lo, body['start']), min(hi, body['end'])
                        for match in re.compile(re.escape(anchor)).finditer(sample['content'], lo, hi):
                            start, end = match.span()
                            locations.append(dict(start=start, end=end, exact=anchor == quote,
                                before=sample['content'][max(lo, start-48):start],
                                after=sample['content'][end:min(hi, end+48)]))
                            if len(locations) == 3:
                                break
                        if len(locations) == 3:
                            break
                quotes.append(dict(evidence_id=eid, sample_id=body['sample_id'], locations=locations))
    return dict(original_entities=entities, quote_hints=quotes) if entities or quotes else {}


def merge_correction_issues(issues, allowed, indexes):
    """Give the remaining group its latest failures and proposed differences; the receipt keeps complete proposals."""
    permitted = {(c, oid) for c, ids in allowed.items() for oid in ids}
    result, seen, explained = [], set(), set()
    for issue in reversed(issues):
        scoped = [r for r in issue.get('refs', []) if isinstance(r, dict)
                  and isinstance(r.get('collection'), str) and isinstance(r.get('object_id'), str)
                  and (r['collection'], r['object_id']) in permitted]
        refs = {(r['collection'], r['object_id']) for r in scoped}
        if not refs or issue['item'] == 'unhandled_candidate':
            continue
        key = (frozenset(refs), issue['reason'])
        if key in seen:
            continue
        seen.add(key)
        explained.update(refs)
        entry = {k: deepcopy(v) for k, v in issue.items() if k not in ('proposal', 'refs')}
        entry['refs'] = scoped
        proposal = issue.get('proposal')
        if isinstance(proposal, dict):
            changes = []
            for out in proposal.get('outputs', []) if isinstance(proposal.get('outputs'), list) else []:
                if not isinstance(out, dict) or not isinstance(out.get('record'), dict):
                    continue
                c, record = out.get('collection'), out['record']
                if not isinstance(c, str) or c not in COLLECTION_IDS:
                    continue
                oid = record.get(COLLECTION_IDS[c])
                previous = indexes[c].get(oid, {}) if isinstance(oid, str) else {}
                changes.append(dict(collection=c, object_id=oid, fields={
                    k: v for k, v in record.items() if k not in previous or previous[k] != v}))
            entry['previous_decision'] = dict(operation=proposal.get('operation'), reason=proposal.get('reason'),
                                              evidence_ids=proposal.get('evidence_ids', []), changes=changes)
            for option in ('inherit_fields', 'support_refs', 'inherit_unchanged'):
                if option in proposal:
                    entry['previous_decision'][option] = deepcopy(proposal[option])
            if 'correction' in proposal:
                entry['hint'] = 'Remove correction from the result. Use keep, merge, split, exclude or pending.'
            if proposal.get('operation') in ('keep', 'merge'):
                entry['binding_options'] = [
                    dict(object_id=oid, supports=[[oid, i] for i, s in enumerate(indexes[c][oid].get('support', []))
                        if s['target'] and (s['target'] in issue['reason'] or
                            s['target'].partition('/')[2].partition('/')[0] in {
                                key for diff in changes for key in diff['fields']})])
                    for c, oid in sorted(refs) if oid in indexes[c]]
        result.append(entry)
    result.reverse()
    for c, oid in sorted(permitted - explained):
        result.append(dict(item='unhandled_candidate', refs=[dict(collection=c, object_id=oid, field='')],
                           reason='This candidate still needs a decision.'))
    return result


def missing_merge_support(request):
    """Identify the original field citations named by a rejected merge."""
    issues = request.get('correction', {}).get('issues', [])
    missing = {(ref['collection'], ref['object_id'], issue['reason'])
               for issue in issues for ref in issue['refs']}
    result = []
    for candidate in request.get('candidates', []):
        collection, record = candidate['collection'], candidate['record']
        oid = record[COLLECTION_IDS[collection]]
        for support in record.get('support', []):
            if (collection, oid, missing_support_message(support)) in missing:
                result.append(dict(collection=collection, object_id=oid, required_support=support))
    return result


def validate_correction(role, value, allowed):
    validate_envelope(role, value)
    if role == 'extraction':
        for collection in FIELDS[role]:
            for record in value[collection]:
                if not isinstance(record, dict) or record.get(COLLECTION_IDS[collection]) not in allowed.get(collection, []):
                    raise ValueError('Correction may only return rejected records with their assigned IDs: ' + collection)
    elif role == 'consolidation':
        for decision in value['decisions']:
            if not isinstance(decision, dict) or not isinstance(decision.get('input_refs'), list):
                raise ValueError('Correction needs decisions on the remaining assigned candidates')
            for ref in decision['input_refs']:
                if not isinstance(ref, dict) or ref.get('object_id') not in allowed.get(ref.get('collection'), []):
                    raise ValueError('Correction cannot reconsider an already adopted decision')
    elif role == 'relations':
        if value['relations']:
            raise ValueError('Local Context/review correction cannot add or rewrite relations')
        for field, collection in (('action_context_updates', 'actions'), ('phase_context_updates', 'phases'),
                                  ('contexts', 'contexts')):
            key = COLLECTION_IDS[collection]
            for record in value[field]:
                if not isinstance(record, dict) or record.get(key) not in allowed.get(collection, []):
                    raise ValueError('Correction may only return rejected Context operations: ' + field)
        if 'relation_review' in value and 'relation_review' not in allowed:
            raise ValueError('An already accepted discovery review is read-only')


def unresolved_report(records, outstanding):
    result = dict(accepted=[], accepted_items=[], rejected=[], pending=[], reported_pending=[])
    for record in records:
        report = outstanding(record)
        for key in result:
            for item in report.get(key, []):
                if item not in result[key]:
                    result[key].append(deepcopy(item))
    return result


def clear_resolved_pending(package, records, outstanding):
    """Discharge only resolved refusal records, following accepted merge lineage.

    Rejections retain their original IDs for audit; the live package has already
    redirected them. Compare both in the current ID space, and preserve any
    pending still owned by another rejection or explicitly reported by a model.
    Return the removed records for offline revision manifests.
    """
    def current(item):
        for step in package.get('lineage', []):
            if step['operation'] != 'merge' or len(step['output_refs']) != 1:
                continue
            target = step['output_refs'][0]
            mapping = {ref['object_id']: target['object_id'] for ref in step['input_refs']
                       if ref['collection'] == target['collection']}
            item = replace_references(item, {target['collection']: mapping})
        return fingerprint(item)

    live = {current(p) for record in records for p in outstanding(record)['pending']}
    discharged = set()
    for record in records:
        resolved = {r['issue_fingerprint'] for r in record.get('resolutions', [])}
        for issue in record['report']['rejected']:
            if fingerprint(issue) in resolved:
                discharged.add(current({k: issue[k] for k in ('refs', 'reason', 'evidence_ids')}))
    removed = [p for p in package.get('pending', []) if current(p) in discharged - live]
    if 'pending' in package:
        package['pending'] = [p for p in package['pending'] if p not in removed]
    return deepcopy(removed)
