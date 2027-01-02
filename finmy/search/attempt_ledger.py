"""Accepted direction attempts and delayed attribution of located evidence.

This is the sole writer of attempt outcomes. One committed source interval
is credited to its earliest eligible read, even across direction changes.
"""

from .policy_limits import DIRECTION_DEFERRAL


def loc(row):
    return tuple(row.get(k) for k in ('source_id', 'version', 'block', 'start', 'end'))


def intersects(a, b):
    # Live marks are tuples, while attempt ranges are JSON lists.
    return (
        tuple(a[:3]) == tuple(b[:3])
        and all(isinstance(x, int) for x in (*a[3:], *b[3:]))
        and a[3] < b[4] and b[3] < a[4]
    )


def ledger(state):
    return state.data.setdefault('research_directions', {})


def source_id(state, action):
    key = action.get('source')
    if key is None:
        return None
    if key in state.data['sources']:
        return key
    return next((sid for sid, row in state.data['sources'].items() if row.get('url') == key), key)


def attempts(state):
    return sorted(
        (
            (rid, a)
            for rid, r in state.data.get('research_directions', {}).items()
            for a in r.get('attempts', [])
        ),
        key=lambda x: x[1]['call'],
    )


def _credit(row, attempt, gain):
    if attempt.get('outcome') is not None:
        return
    attempt['outcome'] = 'gain' if gain else 'no_gain'
    if gain:
        row['gains'] += 1
        row['consecutive_no_gain'] = 0
        row['status'] = 'active'
    else:
        row['consecutive_no_gain'] += 1
        row['status'] = 'deferred' if row['consecutive_no_gain'] >= DIRECTION_DEFERRAL else 'active'


def _new_part(mark, refs):
    intervals = sorted((max(mark[3], r[3]), min(mark[4], r[4])) for r in refs if intersects(mark, r))
    cursor = mark[3]
    for start, end in intervals:
        if start > cursor:
            return True
        cursor = max(cursor, end)
    return cursor < mark[4]


def _gain_ids_by_location(state):
    """Keep the first gain ID for tracing, even if only a subrange earns credit."""
    from .semantic_memory import gain_records

    gain_by_mark = {}
    try:
        for gid, claim in gain_records(state).items():
            gain_by_mark.setdefault(loc(claim), gid)
    except (KeyError, TypeError, ValueError):
        pass  # Legacy histories can lack call numbers.
    return gain_by_mark


def _fresh_intersections(attempt, ranges, marks, credited, gain_by_mark):
    """Return the intersections in mark order, without mutating either ledger."""
    before = [tuple(r) for r in attempt.get('marks_before', [])]
    # Credit the new intersection, not an unrelated extension elsewhere in
    # a long mark. This also handles sentence-aligned marks and split ranges.
    fresh = []
    gain_ids = []
    for m in marks:
        for r in ranges:
            if intersects(m, r):
                part = (*m[:3], max(m[3], r[3]), min(m[4], r[4]))
                if _new_part(part, before + credited + fresh):
                    fresh.append(part)
                    if m in gain_by_mark:
                        gain_ids.append(gain_by_mark[m])
    return fresh, gain_ids


def _recount_streaks(state):
    """Late decisions affect the streak in read order, not review order."""
    for row in ledger(state).values():
        count = 0
        for attempt in sorted(row['attempts'], key=lambda a: a['call']):
            if attempt.get('outcome') == 'gain':
                count = 0
            elif attempt.get('outcome') == 'no_gain':
                count += 1
        row['consecutive_no_gain'] = count
        if count >= DIRECTION_DEFERRAL:
            row['status'] = 'deferred'


def reconcile(state, pending=()):
    """Credit later evidence decisions to the originating read, never other directions.

    Only located marks with newly covered ranges count; a new mark is an operational
    proxy, not semantic verification. Do not settle a read while its returned spans
    are still awaiting presentation or review. Credit each new range once globally.
    """
    from . import research_gain

    marks = (
        research_gain.gains(state)
        if research_gain.enabled(state)
        else [loc(m) for m in state.data.get('priority_passages', [])]
    )
    waiting = [loc(p) for p in pending]
    # A kept passage can receive its first gain classification on a later call.
    if research_gain.enabled(state):
        waiting.extend(
            loc(p) for p in state.data.get('substantive_progress', {}).get('unclassified_ranges', [])
        )
    # A located gain awaiting semantic comparison must be attributed back to
    # its original read after comparison, not marked no_gain prematurely.
    waiting.extend(
        loc(p['claim']) for p in state.data.get('substantive_progress', {}).get('semantic_pending', [])
    )
    # One coordinate cannot repeatedly refresh different directions.
    credited = [
        tuple(x) for row in ledger(state).values() for a in row['attempts'] for x in a.get('credited', [])
    ]
    outstanding = [
        (a['call'], rid, row, a)
        for rid, row in ledger(state).items()
        for a in row['attempts']
        if a.get('outcome') is None
    ]
    gain_by_mark = {}
    if outstanding and marks and research_gain.enabled(state):
        gain_by_mark = _gain_ids_by_location(state)
    for _, rid, row, attempt in sorted(outstanding, key=lambda x: x[0]):
        ranges = [tuple(r) for r in attempt.get('ranges', [])]
        fresh, gain_ids = _fresh_intersections(attempt, ranges, marks, credited, gain_by_mark)
        if fresh:
            attempt['credited'] = [list(m) for m in fresh]
            credited.extend(fresh)
            _credit(row, attempt, True)
        elif not any(intersects(r, p) for r in ranges for p in waiting):
            _credit(row, attempt, False)
        else:
            continue
        state.trace(
            dict(
                action='direction_review',
                direction_id=rid,
                origin_call=attempt['call'],
                resolved_call=state.data['usage']['model'],
                outcome=attempt['outcome'],
                gain_ids=list(dict.fromkeys(gain_ids)),
            )
        )
    if research_gain.enabled(state):
        _recount_streaks(state)


def record_attempt(state, action, rid, row, result, *, marks_before, sources_before):
    op = action['action']
    sid = result.get('source_id') or source_id(state, action)
    version = result.get('version') or state.data['sources'].get(sid, {}).get('version')
    a = dict(
        call=state.data['usage']['model'],
        operation=op,
        source_id=sid,
        version=version,
        query=action.get('query', ''),
        location=action.get('location'),
        reading_mode=action.get('reading_mode', 'auto'),
        new_chars=result.get('progress', {}).get('new_chars', 0),
        provider_queries=action.get('provider_queries', {}),
        outcome=None,
    )
    if getattr(state.config, 'research_direction', {}).get('version') == 'v2':
        a['question'] = action.get('question')
        a['direction_id'] = rid
        if 'requirement_id' in result:
            a['requirement_id'] = result['requirement_id']
    if op == 'read_source':
        a['ranges'] = [
            list(loc(dict(source_id=sid, version=version, **{k: r[k] for k in ('block', 'start', 'end')})))
            for r in result.get('spans', [])
            if r['end'] > r['start']
        ]
        a['marks_before'] = [list(m) for m in marks_before if any(intersects(m, r) for r in a['ranges'])]
        if not a['ranges'] and not result.get('progress', {}).get('source_version_changed'):
            _credit(row, a, False)
        elif not a['ranges']:
            a['outcome'] = 'version_changed'  # new cursor, not evidence gain
    else:
        added = set(state.data['sources']) - sources_before
        a['new_source_count'] = len(added)
        # Discovery is a lead, not evidence gain. A genuinely new lead permits
        # further work without claiming it has answered the question.
        if added:
            a['outcome'] = 'new_lead'
            row['status'] = 'active'
        else:
            _credit(row, a, False)
    if (
        a['outcome'] is None
        and a['new_chars']
        and not any(old.get('source_id') == sid and old.get('version') == version for old in row['attempts'])
    ):
        row['status'] = 'active'  # new evidence-bearing path may reopen a deferred direction
    row['attempts'].append(a)
    if row['status'] == 'open':
        row['status'] = 'active'
    state.data['active_research_direction'] = rid
    from .memory import fact_memory_id

    state.trace(
        dict(
            action='direction_attempt',
            direction_id=rid,
            operation=op,
            outcome=a['outcome'],
            origin_call=a['call'],
            **({'requirement_id': a['requirement_id']} if 'requirement_id' in a else {}),
            question_id=fact_memory_id(action['question']) if action.get('question') else None,
            consecutive_no_gain=row['consecutive_no_gain'],
        )
    )
