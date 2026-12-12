"""Reconstruct an unchanged survivor and retain exactly the source bindings a merge covers."""
from copy import deepcopy

from .records import pointer


ANNOTATIONS = ('support', 'conflicts', 'gaps')


def field_merge(originals, patch, id_field, sources, references):
    """Resolve explicitly named fields and bindings within one assigned group.

    The survivor supplies the base. Other inputs never supply an assertion by
    position. Indexes refer to the immutable support list on an input ID.
    Returned citations are checked again by the normal decision receiver.
    """
    records = {r[id_field]: r for r in originals}
    base = records[patch[id_field]]
    if not isinstance(sources, dict) or not isinstance(references, list) or not (sources or references):
        raise ValueError('Provide inherit_fields as a field-to-input-ID map or support_refs as [ID,index] pairs')
    if any(not isinstance(patch.get(k, []), list) for k in ANNOTATIONS):
        raise ValueError('Annotations must be lists')
    target = deepcopy(base)
    declared = deepcopy(patch.get('support', []))
    for key, value in patch.items():
        if key not in ANNOTATIONS:
            target[key] = deepcopy(value)

    # A compact choice must not silently transfer a role or a point of view.
    frame = ('actor', 'perspective', 'category', 'action_type', 'entity_refs')
    if any(old.get(key) != target.get(key) for old in originals for key in frame):
        raise ValueError('Different actors, perspectives or matters require a full supported decision')
    if ('object' in target and target['object'] is not None and not isinstance(target['object'], dict)):
        raise ValueError('Expected an object with entity references')
    if any((old.get('object') or {}).get('entity_refs') != (target.get('object') or {}).get('entity_refs')
           for old in originals):
        raise ValueError('Different object entities require a full supported decision')
    for key, oid in sources.items():
        if (not isinstance(oid, str) or oid not in records or key in patch
                or key in ANNOTATIONS or key == id_field or key not in records[oid]):
            raise ValueError('Each inherited field needs exactly one assigned input and no patch: ' + str(key))
        old = records[oid]
        target[key] = deepcopy(old[key])
        path = '/' + key
        declared.extend(deepcopy(s) for s in old.get('support', [])
                        if s['target'] == path or s['target'].startswith(path + '/'))

    selected = set()
    for ref in references:
        if (not isinstance(ref, list) or len(ref) != 2 or not isinstance(ref[0], str)
                or ref[0] not in records or type(ref[1]) is not int
                or not 0 <= ref[1] < len(records[ref[0]].get('support', []))):
            raise ValueError('support_refs must name assigned input IDs and valid zero-based support indexes')
        item = records[ref[0]]['support'][ref[1]]
        selected.add(tuple(ref))
        declared.append(deepcopy(item))
    # Never move an inference to a new claim by reference. Preserve it as
    # prior support, but require explicit evidence for the new field value.
    usable = deepcopy(patch.get('support', []))
    for old in originals:
        for key in ANNOTATIONS:
            for position, item in enumerate(old.get(key, [])):
                field = item['target']
                same = same_field(old, target, field)
                if key == 'support':
                    if same and item in declared:
                        usable.append(item)
                    if (not same and (old[id_field], position) not in selected
                            and item not in patch.get('support', [])):
                        raise ValueError(f"Explicitly retain {old[id_field]} support on {field} with support_refs")
                if item not in target.get(key, []):
                    target.setdefault(key, []).append(deepcopy(item))
    for key in ANNOTATIONS:
        for item in patch.get(key, []):
            if item not in target.get(key, []):
                target.setdefault(key, []).append(deepcopy(item))
    return target, usable


def assertion(record, id_field):
    return {k: v for k, v in record.items() if k != id_field and k not in ANNOTATIONS}


def explicitly_cited(item, supplied):
    if item in supplied:
        return True
    cited = item['evidence_ids']
    return item['mode'] in ('O', 'A') and bool(cited) and any(
        s['target'] == item['target'] and s['mode'] == item['mode']
        and s.get('premise_refs', []) == item.get('premise_refs', [])
        and set(cited).issubset(s['evidence_ids']) for s in supplied)


def same_field(old, new, field):
    try:
        return bool(field) and pointer(old, field) == pointer(new, field)
    except (KeyError, IndexError, TypeError, ValueError):
        return False


def unchanged_survivor(originals, output, id_field, decision_evidence):
    """The abbreviated form chooses an existing assertion; reworded claims use the full contract."""
    survivor = next((r for r in originals if r[id_field] == output[id_field]), None)
    if survivor is None or any(k not in ANNOTATIONS and (k not in survivor or survivor[k] != v)
                               for k, v in output.items()):
        raise ValueError('inherit_unchanged requires the original surviving assertion; submit changed fields with a full supported record')
    result = {k: deepcopy(v) for k, v in survivor.items() if k not in ANNOTATIONS}
    for key in ANNOTATIONS:
        if key in output and not isinstance(output[key], list):
            raise ValueError('Expected an array for ' + key)
        if key in output or key in survivor:
            result[key] = deepcopy(output.get(key, []))
    explicit = output.get('support', [])
    for old in originals:
        same = assertion(old, id_field) == assertion(survivor, id_field)
        claims = [s for s in old.get('support', []) if s['target'] == '/description']
        # Two wordings can describe the same matter. The model must explicitly bind the other
        # description's evidence before exact field values in the same factual frame can carry over.
        frame = ('actor', 'object', 'entity_refs', 'perspective', 'category', 'time', 'type',
                 'from_action_id', 'to_action_id')
        rebound = (bool(claims) and all(old.get(k) == survivor.get(k) for k in frame)
                   and all(explicitly_cited(s, explicit) for s in claims)
                   and any(decision_evidence.intersection(s['evidence_ids']) for s in claims))
        if not same and not old.get('support'):
            raise ValueError('A different assertion without field support needs a full merge decision')
        for key in ANNOTATIONS:
            for item in old.get(key, []):
                field = item['target']
                unchanged = same or (rebound and same_field(old, survivor, field))
                declared = explicitly_cited(item, explicit) if key == 'support' else item in output.get(key, [])
                if not (unchanged or declared):
                    raise ValueError(f'Explicitly retain the other account: {old[id_field]} {key} on {field or "(record)"}')
                if item not in result.get(key, []):
                    result.setdefault(key, []).append(deepcopy(item))
    return result


def missing_support_message(item):
    field = item['target'] or '(record)'
    return f"keep/merge must preserve prior support and conflicts: {field} mode {item['mode']}, evidence {', '.join(item['evidence_ids'])}"


def preserve_bindings(old, target):
    """A grouped direct citation may cover an earlier one. Keep the original entry, including its rationale."""
    supplied = list(target.get('support', []))
    retained = []
    for item in old.get('support', []):
        if item in supplied:
            continue
        if explicitly_cited(item, supplied):
            target.setdefault('support', []).append(deepcopy(item))
            retained.append(item)
        else:
            raise ValueError(missing_support_message(item))
    for item in old.get('conflicts', []):
        if item not in target.get('conflicts', []):
            raise ValueError('keep/merge must preserve prior support and conflicts: Conflict on ' + item['target'])
    return retained


def reworded_fields(old, target, id_field, stated_support, decision_evidence):
    """A decision needs the same citations with separate and grouped bindings."""
    before, after = assertion(old, id_field), assertion(target, id_field)
    for key in sorted(before.keys() | after.keys()):
        if before.get(key) == after.get(key):
            continue
        path = '/' + key
        cited = any((s['target'] == path or s['target'].startswith(path + '/'))
                    and decision_evidence.intersection(s['evidence_ids']) for s in stated_support)
        disputed = any(c['target'] == path and any(
            decision_evidence.intersection(s['evidence_ids'])
            for a in c['alternatives'] for s in a['support']) for c in target.get('conflicts', []))
        if not (cited or disputed):
            yield path
