"""Task-local research accounting. Directions are work queues, not factual claims."""

import re
from collections import Counter
from hashlib import sha256

from .attempt_ledger import _credit as _credit
from .attempt_ledger import _new_part as _new_part
from .attempt_ledger import intersects as intersects
from .attempt_ledger import ledger as ledger
from .attempt_ledger import loc as loc
from .attempt_ledger import reconcile as reconcile
from .attempt_ledger import record_attempt as record_attempt
from .attempt_ledger import source_id as source_id

STOP = set(
    'a an the to of in on for and or is was were did does do what how why which when about say said with from by it this that its as at be been has have had'.split()
)


def terms(text):
    return set(re.findall(r'[a-z0-9]+|[\u3400-\u9fff]', str(text).lower())) - STOP


def similarity(a, b):
    a, b = terms(a), terms(b)
    return len(a & b) / max(1, len(a | b))


def question_driven(state):
    opts = getattr(state.config, 'research_direction', {})
    return opts.get('enabled', False) and opts.get('version') == 'v2' and opts.get('question_driven', False)


def question(action):
    return action.get('question') or action.get('gap') or action.get('query') or ''


def _match_direction(state, rows, action, explicit, q, sid):
    """Exact aliases outrank an explicit direction. Otherwise respect explicit selection."""
    aliases = {q}
    for c in state.data.get('fact_checks', []):
        names = {c['question'], *c.get('replaces', [])}
        if q in names:
            aliases |= names
    candidates = []
    for rid, row in rows.items():
        if aliases & set(row['questions']) - {''}:
            candidates.append((2.0, rid))
            continue
        sim = max((similarity(q, old) for old in row['questions']), default=0.0)
        if sim >= 0.62:
            candidates.append((sim, rid))
        elif not action.get('question') and sid:
            for attempt in reversed(row['attempts']):
                if attempt.get('source_id') == sid and (
                    action.get('location') is not None
                    or similarity(action.get('query', ''), attempt.get('query', '')) >= 0.45
                ):
                    candidates.append((0.5, rid))
                    break
    # A familiar exact question cannot be made new merely by changing its label.
    exact = [x for x in candidates if x[0] == 2.0]
    rid = max(exact or candidates, default=(0, None))[1] if (exact or not explicit) else explicit
    return rid or explicit


def _semantic_direction(state, rows, q):
    from . import semantic_memory

    # Semantic association is conservative, and only used for directions.
    # A candidate must share lexical anchors and not contradict explicit years.
    # No question, fact, evidence or path ID is ever merged here.
    years = lambda t: set(re.findall(r'\b(?:18|19|20)\d{2}\b', t))
    for candidate, score in semantic_memory.related_directions(state, q, rows):
        old = rows[candidate]
        anchors = [old['label'], *old.get('questions', [])]
        compatible = [t for t in anchors if not (years(t) and years(q) and years(t).isdisjoint(years(q)))]
        if score >= 0.85 and any(
            similarity(q, t) >= 0.18 and len(terms(q) & terms(t)) >= 2 for t in compatible
        ):
            rid = candidate
            state.trace(
                dict(
                    action='semantic_direction_association',
                    direction_id=rid,
                    score=round(score, 5),
                    question=q[:240],
                )
            )
            return rid
    return None


def _register_question(rows, rid, label, q, sid):
    """Create the direction on demand and retain each distinct intent once."""
    if rid is None:
        name = label or q or ('Read ' + str(sid))
        rid = 'R-' + sha256(name.encode()).hexdigest()[:16]
        rows.setdefault(
            rid,
            dict(label=name[:240], questions=[], attempts=[], consecutive_no_gain=0, status='open', gains=0),
        )
    row = rows[rid]
    if q and q not in row['questions']:
        row['questions'].append(q)
    return rid, row


def find_direction(state, action):
    """Reuse stable identity, explicit question aliases, or conservative lexical links.

    No automatic fact merging. Different dates/negations remain separate checks.
    Source-only fallback is limited to a near-repeat query or a cursor continuation.
    """
    rows = ledger(state)
    explicit = action.get('direction_id')
    if explicit is not None and (not isinstance(explicit, str) or explicit not in rows):
        raise ValueError('direction_id must name an existing research direction')
    label = action.get('direction_label')
    if label is not None and (not isinstance(label, str) or not label.strip() or len(label) > 240):
        raise ValueError('direction_label must be nonempty text, at most 240 characters')
    q = question(action)
    sid = source_id(state, action)
    rid = _match_direction(state, rows, action, explicit, q, sid)
    if rid is None and q:
        rid = _semantic_direction(state, rows, q)
    return _register_question(rows, rid, label, q, sid)


def query_signature(q):
    # Similar questions may ask about different dates, values or negation.
    return (
        tuple(re.findall(r'\d+(?:[,.]\d+)*', str(q))),
        bool(re.search(r'\b(?:no|not|never|without|unless|only)\b|不|未|无', str(q), re.I)),
    )


def guard(state, action, rid, row):
    """Only veto a previously exhausted path, not an entire direction.

    A fresh source/version, an unread cursor or a substantially different query
    remains available. No fixed round robin or per-direction quota.
    """
    if row['status'] != 'deferred':
        return None
    sid = source_id(state, action)
    version = state.data['sources'].get(sid, {}).get('version')
    op = action['action']
    prior = [a for a in row['attempts'] if a.get('outcome') == 'no_gain' and a['operation'] == op]
    repeated = False
    if op == 'search':
        repeated = any(
            terms(a.get('query', '')) == terms(action.get('query', ''))
            and a.get('provider_queries', {}) == action.get('provider_queries', {})
            for a in prior
        )
    elif op == 'read_source':
        same = [
            a
            for a in prior
            if a.get('source_id') == sid
            and a.get('version') == version
            and a.get('reading_mode', 'auto') == action.get('reading_mode', 'auto')
        ]
        if action.get('location') is not None:
            repeated = any(a.get('location') == action['location'] for a in same)
            cursor = action['location']
            # A previously returned prefix may have been clipped; never block an unread offset.
            repeated = repeated and any(
                r.get('version') == version
                and r.get('block') == cursor.get('block', 0)
                and r['start'] <= cursor.get('offset', 0) < r['end']
                for r in state.data['sources'].get(sid, {}).get('read_ranges', [])
            )
        elif action.get('query'):
            repeated = (
                sum(
                    similarity(a.get('query', ''), action['query']) >= 0.55
                    and query_signature(a.get('query', '')) == query_signature(action['query'])
                    for a in same
                )
                >= 2
            )
            repeated = repeated and any(a.get('new_chars', 0) == 0 for a in same)
    if not repeated:
        return None
    return dict(
        kind='research_direction_deferred',
        direction_id=rid,
        operation_deferred=True,
        consecutive_no_gain=row['consecutive_no_gain'],
        hint='This path repeatedly yielded no new located marks. Try a different direction, a new source/version, an unread cursor, or a materially different query. The question remains unresolved; no absence claim is made.',
    )


def view(state, limit=10):
    rows = state.data.get('research_directions', {})
    active = state.data.get('active_research_direction')
    checks = {c['question']: c['status'] for c in state.data.get('fact_checks', [])}
    order = sorted(
        rows,
        key=lambda rid: (rid != active, rows[rid]['status'] == 'deferred', len(rows[rid]['attempts']), rid),
    )
    result = []
    for rid in order[:limit]:
        r = rows[rid]
        statuses = Counter(checks.get(q, 'unknown') for q in r['questions'])
        status = (
            'resolved_current_checks'
            if r['status'] != 'deferred' and statuses and set(statuses) == {'supported'}
            else r['status']
        )
        result.append(
            dict(
                direction_id=rid,
                label=r['label'],
                status=status,
                attempts=len(r['attempts']),
                gains=r['gains'],
                consecutive_no_gain=r['consecutive_no_gain'],
                pending=sum(a['outcome'] is None for a in r['attempts']),
                question_statuses=dict(statuses),
                recent_questions=[q[:180] for q in r['questions'][-2:]],
            )
        )
    return dict(
        active=active,
        total=len(rows),
        directions=result,
        instruction='Direction progress is local, not fact verification. After 2 low-gain attempts consider other gaps; after 4 defer repeated paths. New leads, unread locations and distinct questions remain allowed. Reuse direction_id for related questions or name a new direction_label. Deferred is not resolved. All fact checks remain authoritative. Use recall type direction for complete historical attempts.',
    )


def _path_feedback(state, action, rid, row):
    if state.config.research_direction.get('version') == 'v2':
        from .research_path import guard as path_guard

        return path_guard(state, action)
    return guard(state, action, rid, row)


def execute_research(state, action, operation):
    if not getattr(state.config, 'research_direction', {}).get('enabled', False):
        return operation()
    from .scope_schedule import schedule

    # Also protect direct dispatch and runs with optional fallback selection off.
    plan = schedule(state)
    if plan and (reason := plan.check(action)):
        return dict(kind='scope_schedule', operation_deferred=True, hint=reason)
    rid, row = find_direction(state, action)
    feedback = _path_feedback(state, action, rid, row)
    if feedback:
        state.trace(dict(action='direction_path_deferred', direction_id=rid, operation=action['action']))
        return feedback
    marks_before = [loc(m) for m in state.data.get('priority_passages', [])]
    sources_before = set(state.data['sources'])
    result = operation()
    if plan and not result.get('operation_deferred'):
        result = dict(result, requirement_id=plan.names[action['question']])
    record_attempt(state, action, rid, row, result, marks_before=marks_before, sources_before=sources_before)
    # Never settle returned text until the next evidence review. Empty returns
    # and discovery-only operations were classified above.
    state.save()
    return result
