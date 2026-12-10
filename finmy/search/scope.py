"""Confirmed scope obligations share the existing fact ledger and exact originals."""
from copy import deepcopy
import re

from .state import digest


def requirements_for(task):
    scope = task.get('research_scope', {})
    if (task.get('catalog', {}).get('kind') != 'person_event'
            or task.get('scope_confirmation', {}).get('scope_sha256') != digest(scope)
            or not scope.get('include', '').strip()):
        return []
    # Keep conjunctions and qualifications together. Do not split a date/number
    # at its comma, or turn an example modifier into a separate required event.
    clauses = re.split(r';|；|\n+|，|,(?!\s*\d)', scope['include'])
    items = []
    for clause in clauses:
        clause = re.sub(r'^(?:and|including)\s+', '', clause.strip(' .'), flags=re.I)
        if not clause:
            continue
        if items and re.match(r'^(?:using|such as|with|where|including)\b', clause, re.I):
            items[-1] += ', ' + clause
        else:
            items.append(clause)
    title = task['catalog'].get('event_name') or task['target_name']
    rows = [dict(question=f'What original evidence establishes {part} in {title}?',
                 basis=part) for part in items]
    person = task['catalog'].get('person_name')
    if person:
        rows.append(dict(question=f'What actions or statements by {person} are evidenced in {title}?',
                         basis='Evidenced personal participation within the confirmed scope'))
    # Callers can pin a named document/page when that is itself the research
    # question. Alternative originals may answer other questions, not this one.
    questions = task.get('core_questions', [])
    if not isinstance(questions, list):
        raise ValueError('core_questions must be a list')
    for item in questions:
        row = dict(question=item) if isinstance(item, str) else deepcopy(item)
        if (not isinstance(row, dict) or not isinstance(row.get('question'), str)
                or not row['question'].strip() or set(row) - {'question', 'target'}):
            raise ValueError('core_questions needs question and optional target')
        target = row.get('target', {})
        if (not isinstance(target, dict) or set(target) - {'url', 'page'}
                or target and (not isinstance(target.get('url'), str) or not target['url'])):
            raise ValueError('A document target requires its original URL')
        if 'page' in target and (type(target['page']) is not int or target['page'] < 1):
            raise ValueError('A document target page must be positive')
        rows.append(dict(row, basis='Explicit task question'))
    return [dict(row, requirement_id='scope-' + digest([scope, row])[:16]) for row in rows]


def initialize(state):
    rows = requirements_for(state.data['task'])
    if not rows:
        return False
    contract = dict(version=1, scope_sha256=digest(state.data['task']['research_scope']), requirements=rows)
    old = state.data.get('scope_contract')
    if old is not None and old != contract:
        raise ValueError('Confirmed scope requirements changed; create a new task')
    changed = old is None
    state.data['scope_contract'] = contract
    checks = state.data.setdefault('fact_checks', [])
    for row in rows:
        if not any(row['question'] in {c['question'], *c.get('replaces', [])} for c in checks):
            checks.append(dict(question=row['question'], status='missing', source_ids=[], evidence=[],
                detail='Confirmed scope requirement; original support has not been established.'))
            changed = True
    return changed


def ordered_checks(state, checks=None):
    checks = state.data.get('fact_checks', []) if checks is None else checks
    names = {r['question'] for r in state.data.get('scope_contract', {}).get('requirements', [])}
    return sorted(checks, key=lambda c: not bool(names & {c['question'], *c.get('replaces', [])}))


def targets(state):
    """Navigation clues, never proof of document identity or passage support."""
    from urllib.parse import urldefrag
    return [dict(url=urldefrag(url)[0], locator=urldefrag(url)[1])
            for url in state.data['task'].get('seed_urls', [])]


def coverage(state, *, checks=None, selected=None, payload=None):
    from .evidence import validate_passage
    from .reading import unread_ranges
    from .review import selection_ranges
    from .sources import SourceStore, canonical_url
    contract = state.data.get('scope_contract')
    if not contract:
        return None
    checks = state.data.get('fact_checks', []) if checks is None else checks
    store, rows = SourceStore(state), []
    for requirement in contract['requirements']:
        linked = [c for c in checks if requirement['question'] in {c['question'], *c.get('replaces', [])}]
        row = dict(requirement, status='missing', questions=[c['question'] for c in linked], evidence=[])
        for check in linked:
            if check['status'] != 'supported' or not check.get('evidence'):
                continue
            try:
                refs = []
                for item in check['evidence']:
                    ref = validate_passage(state, item, versions={item['source_id']: item.get('version')
                        or state.data['sources'][item['source_id']]['version']})
                    if ref['source_id'] not in check['source_ids']:
                        raise ValueError('Support must cite its inspected source')
                    target = requirement.get('target')
                    document = store.document(ref['source_id'], ref['version'])
                    block = document['blocks'][ref['block']]
                    if target and (canonical_url(state.data['sources'][ref['source_id']]['url']) != canonical_url(target['url'])
                            or 'page' in target and block.get('page') != target['page']):
                        raise ValueError('The cited original does not match the required document/page')
                    marks = [m for m in state.data.get('priority_passages', [])
                             if m['source_id'] == ref['source_id'] and m['version'] == ref['version']]
                    if any(unread_ranges(ref['block'], ref['start'], ref['end'], marks)):
                        raise ValueError('Supporting original has not been selected')
                    if selected is not None:
                        ranges = [r for entry in selected if entry['source_id'] == ref['source_id']
                                  and entry['version'] == ref['version'] for r in selection_ranges(state, entry)]
                        if any(unread_ranges(ref['block'], ref['start'], ref['end'], ranges)):
                            raise ValueError('Supporting original was omitted from this handoff')
                    if payload is not None:
                        text = block['text'][ref['start']:ref['end']]
                        if not any(s['raw_data_id'] == ref['source_id'] and text in s['content']
                                   for s in payload['samples']):
                            raise ValueError('Supporting text is absent from the frozen samples')
                    refs.append(ref)
            except (ValueError, KeyError, TypeError, IndexError, OSError) as exc:
                row['detail'] = str(exc)
            else:
                row.update(status='supported', evidence=refs, detail=check['detail'])
                break
        row.setdefault('detail', 'No located, selected support establishes this core requirement.')
        rows.append(row)
    unresolved = [r for r in rows if r['status'] != 'supported']
    return dict(scope_sha256=contract['scope_sha256'], requirements=rows,
                ready=not unresolved, disposition='ready' if not unresolved else 'needs_research_or_scope_change')


def annotate(state, selection, payload):
    report = coverage(state, checks=selection.get('fact_checks', state.data.get('fact_checks', [])),
                      selected=selection['selected'], payload=payload)
    if report is None:
        return
    selection['scope_coverage'] = report
    if not report['ready']:
        selection['reason'] = 'insufficient'
        selection['gaps'] = list(dict.fromkeys(selection.get('gaps', []) + [
            'Core scope: ' + r['question'] + ' ' + r['detail']
            for r in report['requirements'] if r['status'] != 'supported']))


def require_ready(state, selection, payload):
    report = coverage(state, checks=selection.get('fact_checks', state.data.get('fact_checks', [])),
                      selected=selection['selected'], payload=payload)
    if report and not report['ready']:
        missing = [r['question'] for r in report['requirements'] if r['status'] != 'supported']
        raise ValueError('核心范围证据尚未交付：' + '; '.join(missing)
                         + '。请补充检索，或调整范围并重新确认后创建任务。')
    return report
