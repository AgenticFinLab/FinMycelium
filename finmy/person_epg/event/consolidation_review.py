"""Project original receipts for adjudication and bound an optional pre-organization pass."""
from collections import defaultdict
from copy import deepcopy

from ..building.completion_errors import IncompleteCompletionError
from .feedback import clear_resolved_pending
from .prompts import system_prompt
from .proposals import Receiver, reference, validate_envelope
from .records import IdMap, fingerprint, index_records, prompt_json
from .runtime import InvalidResponse, LimitReached


def grouped_receipts(tasks):
    """Keep the source task IDs. A rejected operation and its derived warnings share one group."""
    groups = {}
    for task in tasks:
        if task.get('role') != 'consolidation':
            continue
        name = task['task_id'].split('.correct.')[0]
        row = groups.setdefault(name, dict(group=name, tasks=[], refs=[], reasons=[], latest=[], accepted=[]))
        report = task['report']
        row['tasks'].append(task['task_id'])
        row['accepted'].extend(report.get('accepted_items', []))
        latest = []
        for item in report.get('rejected', []) + report.get('reported_pending', []):
            for ref in item.get('refs', []):
                if isinstance(ref, dict) and ref not in row['refs']:
                    row['refs'].append(ref)
            if item.get('item') != 'unhandled_candidate':
                if item['reason'] not in row['reasons']:
                    row['reasons'].append(item['reason'])
                latest.append(dict(item=item.get('item', 'pending'), reason=item['reason'],
                                   operation=(item.get('proposal') or {}).get('operation')
                                   if isinstance(item.get('proposal'), dict) else None))
        if latest:
            row['latest'] = latest
    return list(groups.values())


def shortlist(tasks, facts):
    """Use only repeatedly proposed, still unhandled Actions. Never combine different groups."""
    index = index_records(facts)
    links = {c.get(key) for c in facts.get('relation_candidates', [])
             for key in ('from_action_id', 'to_action_id')}
    proposals, unhandled, reasons = defaultdict(set), defaultdict(set), defaultdict(list)
    for task in tasks:
        if task['role'] != 'consolidation':
            continue
        group = task['task_id'].split('.correct.')[0]
        for issue in task['report']['rejected']:
            refs = issue.get('refs', [])
            if not refs or not all(isinstance(r, dict) and r.get('collection') == 'actions'
                    and isinstance(r.get('object_id'), str) and r['object_id'] in index['actions'] for r in refs):
                continue
            ids = tuple(sorted({r['object_id'] for r in refs}))
            if issue['item'] == 'unhandled_candidate':
                unhandled[group].update(ids)
            proposal = issue.get('proposal')
            if isinstance(proposal, dict) and proposal.get('operation') == 'merge' and len(ids) >= 2:
                proposals[group, ids].add(task['task_id'])
                reasons[group, ids].append(issue['reason'])

    choices = []
    for (group, ids), tries in proposals.items():
        if len(tries) < 2 or not set(ids) <= unhandled[group]:
            continue
        actions = [index['actions'][oid] for oid in ids]
        if any(a['actor'] != actions[0]['actor'] for a in actions):
            continue
        if any(not any(s['target'] == '/description' and any(
                index['evidence'].get(eid, {}).get('location_status') == 'matched'
                for eid in s['evidence_ids']) for s in a['support']) for a in actions):
            continue
        choices.append(dict(group=group, ids=list(ids), endpoints=len(links.intersection(ids)),
                            attempts=len(tries), reason=reasons[group, ids][-1][:400]))
    # Prefer groups touching known relation endpoints. A single group, a lone
    # proposal, and small isolated clusters do not warrant another model call.
    selected, used = [], set()
    for choice in sorted(choices, key=lambda c: (-c['endpoints'], -c['attempts'], len(c['ids']), c['group'])):
        if (any(r['group'] == choice['group'] for r in selected)
                or used.intersection(choice['ids']) or len(used) + len(choice['ids']) > 8):
            continue
        selected.append(choice)
        used.update(choice['ids'])
    impact = any(c['endpoints'] for c in selected) or len(used) * 5 >= len(facts['actions'])
    return dict(groups=selected, candidate_count=len(used), action_count=len(facts['actions']),
                eligible=len(selected) >= 2 and impact)


def _validate(raw, groups):
    validate_envelope('consolidation', raw)
    if raw['evidence'] or raw['pending']:
        raise ValueError('One-pass review only selects among supplied decisions')
    seen = set()
    for decision in raw['decisions']:
        if not isinstance(decision, dict) or decision.get('operation') not in ('keep', 'merge'):
            raise ValueError('Expected keep or merge')
        refs = decision.get('input_refs')
        if not isinstance(refs, list) or not refs or any(
                not isinstance(ref, dict) or ref.get('collection') != 'actions' or
                not isinstance(ref.get('object_id'), str) for ref in refs):
            raise ValueError('Missing action references')
        ids = {ref['object_id'] for ref in refs}
        group = next((g for g in groups if ids <= set(g['ids'])), None)
        if seen & ids or len(ids) != len(refs) or group is None:
            raise ValueError('No overlap or cross-group decisions allowed')
        seen.update(ids)


def _validate_group(decisions, citations, group):
    for decision in decisions:
        ids = {ref['object_id'] for ref in decision['input_refs']}
        allowed = set().union(*(citations[oid] for oid in ids))
        if not isinstance(decision.get('evidence_ids'), list) or not decision['evidence_ids'] or not set(
                decision['evidence_ids']) <= allowed:
            raise ValueError('Each adjudication needs matched evidence from its assigned inputs')
        _check_support(decision.get('outputs'), allowed, set(group['ids']))
        if decision['operation'] == 'keep' and decision.get('outputs') != []:
            raise ValueError('Only unchanged keeps allowed')


def _check_support(value, allowed, members):
    """Do not let a patch import a new citation or premise from another group."""
    if isinstance(value, list):
        for item in value:
            _check_support(item, allowed, members)
    elif isinstance(value, dict):
        if not set(value.get('evidence_ids', [])) <= allowed:
            raise ValueError('Evidence outside this group')
        for premise in value.get('premise_refs', []):
            if not isinstance(premise, dict) or premise.get('object_id') not in members:
                raise ValueError('New external premise in one-pass review')
        for child in value.values():
            _check_support(child, allowed, members)


def review_before_organization(build):
    """At most one extra response per event, within the original budget. No implicit keeps."""
    run = build.run
    if getattr(build, 'revised', False):
        return  # The original pass already had its chance before supplementary retrieval.
    tasks = [dict(t, report=build.outstanding(t)) for t in build.reports if t['role'] == 'consolidation']
    plan = shortlist(tasks, build.facts)
    name = 'consolidate.review'
    previous = run.state.get('consolidation_review')
    key = fingerprint(dict(plan=plan, facts=build.facts))
    receipt = dict(plan, input_fingerprint=key, outcomes=[])
    run.state['consolidation_review'] = receipt

    def finish(status):
        receipt['status'] = status
        run.save('consolidation-review.json', receipt)
        run.persist()

    if not plan['eligible']:
        return finish('not_needed')
    # Leave room for organization, phase batches and final repair even on long events.
    reserve = 2 + max(4, (len(build.facts['actions']) + 3) // 4)
    if previous and previous.get('input_fingerprint') == key and previous.get('status') in ('budget', 'context'):
        return finish(previous['status'])
    if not any(c['task_id'] == name for c in run.state['calls']) and (
            run.config.max_calls - len(run.state['calls']) <= reserve):
        return finish('budget')
    index = index_records(build.facts)
    ids = [oid for group in plan['groups'] for oid in group['ids']]
    records = [index['actions'][oid] for oid in ids]
    evidence = {eid: index['evidence'][eid] for r in records for s in r['support'] for eid in s['evidence_ids']
                if eid in index['evidence'] and index['evidence'][eid]['location_status'] == 'matched'}
    citations = {r['action_id']: {eid for s in r['support'] for eid in s['evidence_ids'] if eid in evidence}
                 for r in records}
    request = dict(role='consolidation', identity=run.payload['user_query']['extras']['person_event'],
                   groups=plan['groups'], candidates=[dict(collection='actions', record=r) for r in records],
                   assigned=[reference('actions', oid) for oid in ids], evidence=list(evidence.values()))
    system = system_prompt('consolidation') + """
One final review before organization. Each listed group is independent. For a group with enough
evidence return a complete partition using only merge or unchanged keep, with concrete reasons
and supplied evidence IDs. Never cross groups. Omit a whole uncertain group without resolving it.
No reads, new evidence, pending, edits on keep or additional candidates. Return empty arrays if unsure."""
    if len(system) + len(prompt_json(dict(task=request, read_results=[]))) > run.config.max_context_chars:
        return finish('context')
    receipt['status'] = 'requested'
    try:
        raw = run.infer(name, system, request, build.facts,
                        lambda v: _validate(v, plan['groups']), single_response=True)
    except (InvalidResponse, LimitReached, IncompleteCompletionError) as exc:
        if previous and previous.get('status') == 'applied':
            raise ValueError('Missing previously applied pre-organization checkpoint')
        receipt['reason'] = type(exc).__name__
        return finish('deferred')
    for g in plan['groups']:
        assigned = {('actions', oid) for oid in g['ids']}
        decisions = [d for d in raw['decisions'] if d['input_refs'][0]['object_id'] in g['ids']]
        if not decisions:
            receipt['outcomes'].append(dict(group=g['group'], status='omitted'))
            continue
        try:
            _validate_group(decisions, citations, g)
        except (ValueError, TypeError) as exc:
            receipt['outcomes'].append(dict(group=g['group'], status='rejected', reasons=[str(exc)]))
            continue
        # Atomic per original group. A bad neighbor cannot leak partial mappings or new pending rows.
        namespace = name + ':' + fingerprint(dict(input=key, group=g, decisions=decisions))
        receiver = Receiver(build.facts, run.payload, IdMap(build.ids.mapping), namespace)
        proposed, report = receiver.consolidate(dict(decisions=decisions, evidence=[], pending=[]), assigned)
        if report['pending'] or report['rejected']:
            receipt['outcomes'].append(dict(group=g['group'], status='rejected',
                reasons=[i['reason'] for i in report['rejected']]))
            continue
        record = dict(task_id=name, role='consolidation', report=report, origin=g['group'])
        originals = [t for t in build.reports if t['task_id'].split('.correct.')[0] == g['group']]
        build.resolve_fact_corrections(originals, record)
        build.reports.append(record)
        build.facts = proposed
        clear_resolved_pending(build.facts, build.reports, build.outstanding)
        receipt['outcomes'].append(dict(group=g['group'], status='accepted', report=deepcopy(report)))
    finish('applied' if any(o['status'] == 'accepted' for o in receipt['outcomes']) else 'deferred')
