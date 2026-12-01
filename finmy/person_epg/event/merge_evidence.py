"""Reconstruct an unchanged survivor and retain exactly the source bindings a merge covers."""
from copy import deepcopy

from .records import pointer


ANNOTATIONS = ('support', 'conflicts', 'gaps')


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


def check_reworded_fields(old, target, id_field, stated_support, decision_evidence):
    """Regrouping citations cannot supply the basis for a changed claim."""
    before, after = assertion(old, id_field), assertion(target, id_field)
    for key in sorted(before.keys() | after.keys()):
        if before.get(key) == after.get(key):
            continue
        path = '/' + key
        if not any((s['target'] == path or s['target'].startswith(path + '/'))
                   and decision_evidence.intersection(s['evidence_ids']) for s in stated_support):
            raise ValueError('Regrouped citations need an explicit decision citation for changed field ' + path)
