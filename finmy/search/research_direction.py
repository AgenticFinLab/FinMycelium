"""Task-local research accounting. Directions are work queues, not factual claims."""
import re
from hashlib import sha256
from collections import Counter

STOP = set('a an the to of in on for and or is was were did does do what how why which when about say said with from by it this that its as at be been has have had'.split())


def terms(text):
    return set(re.findall(r'[a-z0-9]+|[\u3400-\u9fff]', str(text).lower())) - STOP


def similarity(a, b):
    a, b = terms(a), terms(b)
    return len(a & b) / max(1, len(a | b))


def loc(row):
    return tuple(row.get(k) for k in ('source_id', 'version', 'block', 'start', 'end'))


def intersects(a, b):
    return a[:3] == b[:3] and all(isinstance(x, int) for x in (*a[3:], *b[3:])) and a[3] < b[4] and b[3] < a[4]


def ledger(state):
    return state.data.setdefault('research_directions', {})


def source_id(state, action):
    key = action.get('source')
    if key is None:
        return None
    if key in state.data['sources']:
        return key
    return next((sid for sid, row in state.data['sources'].items() if row.get('url') == key), key)


def question_driven(state):
    opts = getattr(state.config, 'research_direction', {})
    return (opts.get('enabled', False) and opts.get('version') == 'v2'
            and opts.get('question_driven', False))


def question(action):
    return action.get('question') or action.get('gap') or action.get('query') or ''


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
    aliases = {q}
    for c in state.data.get('fact_checks', []):
        names = {c['question'], *c.get('replaces', [])}
        if q in names:
            aliases |= names
    candidates = []
    for rid, row in rows.items():
        if aliases & set(row['questions']) - {''}:
            candidates.append((2., rid))
            continue
        sim = max((similarity(q, old) for old in row['questions']), default=0.)
        if sim >= .62:
            candidates.append((sim, rid))
        elif not action.get('question') and sid:
            for attempt in reversed(row['attempts']):
                if attempt.get('source_id') == sid and (action.get('location') is not None or
                        similarity(action.get('query', ''), attempt.get('query', '')) >= .45):
                    candidates.append((.5, rid)); break
    # A familiar exact question cannot be made new merely by changing its label.
    exact = [x for x in candidates if x[0] == 2.]
    rid = max(exact or candidates, default=(0, None))[1] if (exact or not explicit) else explicit
    rid = rid or explicit
    if rid is None and q:
        from . import semantic_memory
        # Semantic association is conservative, and only used for directions.
        # A candidate must share lexical anchors and not contradict explicit years.
        # No question, fact, evidence or path ID is ever merged here.
        years = lambda t:set(re.findall(r'\b(?:18|19|20)\d{2}\b',t))
        for candidate,score in semantic_memory.related_directions(state,q,rows):
            old = rows[candidate]
            anchors = [old['label'], *old.get('questions',[])]
            compatible = [t for t in anchors if not (years(t) and years(q) and years(t).isdisjoint(years(q)))]
            if score >= .85 and any(similarity(q,t)>=.18 and len(terms(q)&terms(t))>=2 for t in compatible):
                rid = candidate
                state.trace(dict(action='semantic_direction_association',direction_id=rid,score=round(score,5),question=q[:240]))
                break
    if rid is None:
        name = label or q or ('Read ' + str(sid))
        rid = 'R-' + sha256(name.encode()).hexdigest()[:16]
        rows.setdefault(rid, dict(label=name[:240], questions=[], attempts=[], consecutive_no_gain=0,
                                 status='open', gains=0))
    row = rows[rid]
    if q and q not in row['questions']:
        row['questions'].append(q)
    return rid, row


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
        row['status'] = 'deferred' if row['consecutive_no_gain'] >= 4 else 'active'


def _new_part(mark, refs):
    intervals = sorted((max(mark[3],r[3]),min(mark[4],r[4])) for r in refs if intersects(mark,r))
    cursor = mark[3]
    for start,end in intervals:
        if start > cursor:
            return True
        cursor = max(cursor,end)
    return cursor < mark[4]


def reconcile(state, pending=()):
    """Credit later evidence decisions to the originating read, never other directions.

    Only located marks with newly covered ranges count; a new mark is an operational
    proxy, not semantic verification. Do not settle a read while its returned spans
    are still awaiting presentation or review. Credit each new range once globally.
    """
    from . import research_gain
    marks = (research_gain.gains(state) if research_gain.enabled(state) else
             [loc(m) for m in state.data.get('priority_passages', [])])
    waiting = [loc(p) for p in pending]
    # A located gain awaiting semantic comparison must be attributed back to
    # its original read after comparison, not marked no_gain prematurely.
    waiting.extend(loc(p['claim']) for p in state.data.get('substantive_progress',{}).get('semantic_pending',[]))
    # One coordinate cannot repeatedly refresh different directions.
    credited = [tuple(x) for row in ledger(state).values() for a in row['attempts'] for x in a.get('credited', [])]
    outstanding = [(a['call'], rid, row, a) for rid,row in ledger(state).items()
                   for a in row['attempts'] if a.get('outcome') is None]
    # Trace the accepted claim, even when the credited intersection is smaller.
    gain_by_mark = {}
    if outstanding and marks and research_gain.enabled(state):
        from .semantic_memory import gain_records
        try:
            for gid, claim in gain_records(state).items():
                gain_by_mark.setdefault(loc(claim), gid)
        except (KeyError, TypeError, ValueError):
            pass  # A legacy history without call numbers can still be reconciled.
    for _, rid, row, attempt in sorted(outstanding, key=lambda x:x[0]):
        ranges = [tuple(r) for r in attempt.get('ranges', [])]
        before = [tuple(r) for r in attempt.get('marks_before', [])]
        # Credit the new intersection, not an unrelated extension elsewhere in
        # a long mark. This also handles sentence-aligned marks and split ranges.
        fresh = []
        gain_ids = []
        for m in marks:
            for r in ranges:
                if intersects(m,r):
                    part = (*m[:3],max(m[3],r[3]),min(m[4],r[4]))
                    if _new_part(part,before+credited+fresh):
                        fresh.append(part)
                        if m in gain_by_mark:
                            gain_ids.append(gain_by_mark[m])
        if fresh:
            attempt['credited'] = [list(m) for m in fresh]
            credited.extend(fresh)
            _credit(row, attempt, True)
        elif not any(intersects(r,p) for r in ranges for p in waiting):
            _credit(row, attempt, False)
        else:
            continue
        state.trace(dict(action='direction_review', direction_id=rid, origin_call=attempt['call'],
                         resolved_call=state.data['usage']['model'], outcome=attempt['outcome'],
                         gain_ids=list(dict.fromkeys(gain_ids))))
    if research_gain.enabled(state):
        for row in ledger(state).values():
            count = 0
            for attempt in sorted(row['attempts'], key=lambda a:a['call']):
                if attempt.get('outcome') == 'gain':
                    count = 0
                elif attempt.get('outcome') == 'no_gain':
                    count += 1
            row['consecutive_no_gain'] = count
            if count >= 4:
                row['status'] = 'deferred'


def query_signature(q):
    # Similar questions may ask about different dates, values or negation.
    return (tuple(re.findall(r'\d+(?:[,.]\d+)*', str(q))),
            bool(re.search(r'\b(?:no|not|never|without|unless|only)\b|不|未|无', str(q), re.I)))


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
        repeated = any(terms(a.get('query','')) == terms(action.get('query','')) and
                       a.get('provider_queries', {}) == action.get('provider_queries', {}) for a in prior)
    elif op == 'read_source':
        same = [a for a in prior if a.get('source_id') == sid and a.get('version') == version
                and a.get('reading_mode','auto') == action.get('reading_mode','auto')]
        if action.get('location') is not None:
            repeated = any(a.get('location') == action['location'] for a in same)
            cursor = action['location']
            # A previously returned prefix may have been clipped; never block an unread offset.
            repeated = repeated and any(r.get('version') == version and r.get('block') == cursor.get('block',0)
                and r['start'] <= cursor.get('offset',0) < r['end']
                for r in state.data['sources'].get(sid, {}).get('read_ranges', []))
        elif action.get('query'):
            repeated = sum(similarity(a.get('query',''), action['query']) >= .55
                           and query_signature(a.get('query','')) == query_signature(action['query'])
                           for a in same) >= 2
            repeated = repeated and any(a.get('new_chars',0) == 0 for a in same)
    if not repeated:
        return None
    return dict(kind='research_direction_deferred', direction_id=rid, operation_deferred=True,
                consecutive_no_gain=row['consecutive_no_gain'],
                hint='This path repeatedly yielded no new located marks. Try a different direction, a new source/version, an unread cursor, or a materially different query. The question remains unresolved; no absence claim is made.')


def record_attempt(state, action, rid, row, result, *, marks_before, sources_before):
    op = action['action']
    sid = result.get('source_id') or source_id(state, action)
    version = result.get('version') or state.data['sources'].get(sid, {}).get('version')
    a = dict(call=state.data['usage']['model'], operation=op, source_id=sid, version=version,
             query=action.get('query',''), location=action.get('location'),
             reading_mode=action.get('reading_mode','auto'), new_chars=result.get('progress',{}).get('new_chars',0),
             provider_queries=action.get('provider_queries',{}), outcome=None)
    if getattr(state.config,'research_direction',{}).get('version') == 'v2':
        a['question'] = action.get('question')
        a['direction_id'] = rid
    if op == 'read_source':
        a['ranges'] = [list(loc(dict(source_id=sid,version=version,**{k:r[k] for k in ('block','start','end')})))
                       for r in result.get('spans',[]) if r['end'] > r['start']]
        a['marks_before'] = [list(m) for m in marks_before if any(intersects(m,r) for r in a['ranges'])]
        if not a['ranges'] and not result.get('progress',{}).get('source_version_changed'):
            _credit(row,a,False)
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
            _credit(row,a,False)
    if a['outcome'] is None and a['new_chars'] and not any(
            old.get('source_id')==sid and old.get('version')==version for old in row['attempts']):
        row['status']='active'  # new evidence-bearing path may reopen a deferred direction
    row['attempts'].append(a)
    if row['status'] == 'open':
        row['status'] = 'active'
    state.data['active_research_direction'] = rid
    from .memory import fact_memory_id
    state.trace(dict(action='direction_attempt', direction_id=rid, operation=op, outcome=a['outcome'],
                     origin_call=a['call'], question_id=fact_memory_id(action['question']) if action.get('question') else None,
                     consecutive_no_gain=row['consecutive_no_gain']))


def view(state, limit=10):
    rows = state.data.get('research_directions', {})
    active = state.data.get('active_research_direction')
    checks = {c['question']:c['status'] for c in state.data.get('fact_checks',[])}
    order = sorted(rows, key=lambda rid:(rid!=active,rows[rid]['status']=='deferred',len(rows[rid]['attempts']),rid))
    result = []
    for rid in order[:limit]:
        r = rows[rid]
        statuses = Counter(checks.get(q,'unknown') for q in r['questions'])
        status = ('resolved_current_checks' if r['status']!='deferred' and statuses
                  and set(statuses)=={'supported'} else r['status'])
        result.append(dict(direction_id=rid,label=r['label'],status=status,
            attempts=len(r['attempts']),gains=r['gains'],consecutive_no_gain=r['consecutive_no_gain'],
            pending=sum(a['outcome'] is None for a in r['attempts']),question_statuses=dict(statuses),
            recent_questions=[q[:180] for q in r['questions'][-2:]]))
    return dict(active=active,total=len(rows),directions=result,
                instruction='Direction progress is local, not fact verification. After 2 low-gain attempts consider other gaps; after 4 defer repeated paths. New leads, unread locations and distinct questions remain allowed. Reuse direction_id for related questions or name a new direction_label. Deferred is not resolved. All fact checks remain authoritative. Use recall type direction for complete historical attempts.')


def execute_research(state, action, operation):
    if not getattr(state.config,'research_direction',{}).get('enabled',False):
        return operation()
    rid,row = find_direction(state,action)
    if state.config.research_direction.get('version') == 'v2':
        from .research_path import guard as path_guard
        feedback = path_guard(state,action)
    else:
        feedback = guard(state,action,rid,row)
    if feedback:
        state.trace(dict(action='direction_path_deferred',direction_id=rid,operation=action['action']))
        return feedback
    marks_before = [loc(m) for m in state.data.get('priority_passages',[])]
    sources_before = set(state.data['sources'])
    result = operation()
    record_attempt(state,action,rid,row,result,marks_before=marks_before,sources_before=sources_before)
    # Never settle returned text until the next evidence review. Empty returns
    # and discovery-only operations were classified above.
    state.save()
    return result
