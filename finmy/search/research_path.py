"""Local research paths derived from the accepted direction-attempt ledger.

A path is an investigative query family within a current source/version family,
not a question, fact, or permission to mark evidence. New direction IDs cannot
reset its history. Only reviewed attempts contribute to the stall counter.
"""
from hashlib import sha256
import re
from . import source_family as families
from .research_direction import terms, source_id

STALL = 4


def focus(text):
    # Small deterministic normalization, not semantic equivalence. Numbers are
    # checked against actual new originals rather than used as path boundaries.
    result = set()
    for t in terms(text):
        if t.isdigit():
            continue
        if len(t) > 4 and t.endswith('s') and not t.endswith('ss'):
            t = t[:-1]
        result.add(t)
    return result


def related(a, b):
    x,y = focus(a),focus(b)
    return bool(x and y and len(x&y) >= min(2,len(x),len(y)) and
                len(x&y)/min(len(x),len(y)) >= .65 and len(x&y)/len(x|y) >= .32)


def attempts(state):
    return sorted(((rid,a) for rid,r in state.data.get('research_directions',{}).items()
                   for a in r.get('attempts',[])),key=lambda x:x[1]['call'])


def current(state, a):
    return a.get('source_id') in state.data['sources'] and a.get('version') == state.data['sources'][a['source_id']].get('version')


def reading_attempts(state):
    return [(rid,a) for rid,a in attempts(state) if a['operation']=='read_source' and current(state,a)]


def streak(rows):
    count = 0
    for a in reversed(rows):
        if a.get('outcome') in ('gain','new_lead'):
            break
        if a.get('outcome') == 'no_gain':
            count += 1
    return count


def path_id(a):
    return 'P-' + sha256(repr((a['call'],a.get('source_id'),a.get('version'),a.get('query'),a.get('location'))).encode()).hexdigest()[:16]


def _matches(a, action):
    q = action.get('query') or ''
    old = a.get('query') or ''
    if q and old:
        return related(old,q)
    if not q and not old:
        return (a.get('location') or {}) == (action.get('location') or {})
    return False


def _unread(state, sid, block, start, end):
    from .reading import unread_ranges
    e = state.data['sources'][sid]
    ranges = [r for r in e.get('read_ranges',[]) if r['version']==e.get('version')]
    return list(unread_ranges(block,start,end,ranges))


def _novel_cursor(state, sid, action, doc):
    cursor = action.get('location') or {}
    b,o = cursor.get('block',0),cursor.get('offset',0)
    if b >= len(doc['blocks']) or o >= len(doc['blocks'][b]['text']):
        return False
    return any(lo == o for lo,hi in _unread(state,sid,b,o,len(doc['blocks'][b]['text'])))


def _reviewed_shingles(state, rows, sid):
    # Cross-version equality never licenses reuse of coordinates. Compare only
    # originals from earlier attempts, not a full body's unseen text.
    result = set()
    docs = {}
    for a in rows:
        other = a.get('source_id')
        if other == sid or not current(state,a) or a.get('outcome') not in ('gain','no_gain'):
            continue
        if other not in docs:
            docs[other] = families.document(state,other)
        for _,version,b,start,end in a.get('ranges',[]):
            if version == docs[other]['version']:
                result.update(families.shingles(docs[other]['blocks'][b]['text'][start:end]))
    return result


def _novel_query(state, sid, action, rows, doc):
    """Check actual top BM25 ranges, not model claims about novelty.

    An exhausted path may reopen through a discriminating new term in an unread
    relevant match, or unique text in a sibling version. The existing reader
    will still enforce its own metadata, acquisition and presentation rules.
    """
    if state.config.retrieval.get('mode') != 'bm25':
        return False
    from .retrieval import RetrievalSession
    from .metadata import source_metadata
    query = action['query']
    from types import SimpleNamespace
    # Ranking preview is not a tool read; keep ordinary passage_retrieval traces
    # reserved for actual retrieval.
    preview_state = SimpleNamespace(config=state.config,data=state.data,trace=lambda row: None)
    ranked,_ = RetrievalSession(preview_state).rank(doc,query,source_id=sid,
        metadata=source_metadata(state.data['sources'][sid],doc))
    old_terms = set().union(*(focus(a.get('query','')) for a in rows))
    new_terms = focus(query)-old_terms
    numbers = set(re.findall(r'\d+(?:[,.]\d+)*',query)) - set().union(*(
        set(re.findall(r'\d+(?:[,.]\d+)*',a.get('query',''))) for a in rows))
    family_rows = [a for a in rows if a.get('source_id') != sid]
    seen = _reviewed_shingles(state,family_rows,sid) if family_rows else set()
    q = focus(query)
    for hit in ranked[:5]:
        for start,end in _unread(state,sid,hit['block'],hit['start'],hit['end']):
            text = doc['blocks'][hit['block']]['text'][start:end]
            words = focus(text)
            if len(q & words)/max(1,len(q)) < .65:
                continue
            shingles = families.shingles(text)
            if seen and shingles and len(shingles & seen)/len(shingles) >= .85:
                continue
            if new_terms & words or any(n in text for n in numbers):
                return True
            # A previously unvisited sibling may contain independent missing
            # text, even with the same query. Do not veto simply by family ID.
            if family_rows and not any(a.get('source_id')==sid for a in rows) and shingles:
                if not seen or len(shingles & seen)/len(shingles) < .50:
                    return True
    return False


def guard(state, action):
    if action['action']=='search':
        # Exact normalized query + provider overrides across all directions.
        rows = [a for _,a in attempts(state) if a['operation']=='search' and
                terms(a.get('query','')) == terms(action.get('query','')) and
                a.get('provider_queries',{}) == action.get('provider_queries',{})]
        if streak(rows) >= STALL and not any(a.get('outcome')=='new_lead' for a in rows[-STALL:]):
            return _blocked(rows,[], 'Repeated search without new leads')
        return None
    sid = source_id(state,action)
    entry = state.data['sources'].get(sid,{})
    if not entry.get('version') or entry.get('status') not in ('success','partial'):
        return None  # acquisition/changed body remains an available path
    history = reading_attempts(state)
    # A newly acquired version must be eligible for first inspection, even if
    # another version had an exhausted query.
    older = any(a.get('source_id') == sid and a.get('version') != entry['version']
                for _,a in attempts(state) if a['operation']=='read_source')
    if older and not any(a['source_id']==sid for _,a in history):
        return None
    siblings = families.members(state,sid,[a['source_id'] for _,a in history]) if state.config.research_direction.get('source_family',True) else [sid]
    rows = [a for _,a in history if a['source_id'] in siblings and _matches(a,action)]
    # An explicit new cursor is independent of a prior exhausted query.
    if streak(rows) < STALL:
        return None
    doc = families.document(state,sid)
    if action.get('query'):
        from .adaptive_reading import select_mode
        if select_mode(state.config,doc,action.get('reading_mode','auto'),query=action['query'],
                       ranges=entry.get('read_ranges',[])) == 'full':
            return None
        if _novel_query(state,sid,action,rows,doc):
            return None
    elif _novel_cursor(state,sid,action,doc):
        return None
    return _blocked(rows,siblings,'Repeated related reads of current source family without new located evidence')


def _blocked(rows,siblings,reason):
    return dict(kind='research_path_exhausted',operation_deferred=True,path_id=path_id(rows[0]),
                source_family_id=families.family_id(siblings) if siblings else None,
                source_ids=siblings,consecutive_no_gain=streak(rows),reason=reason,
                hint='Use another research path/direction or a verifiably unread position/new query match. '
                     'Changing the direction ID or paraphrasing does not reopen this path. '
                     'This is not a claim that the fact is absent.')



def record_rejection(state, action, blocked):
    """Persist rejected path attempts independently of intervening legal actions.

    Use the current-version family plus conservative lexical path matching;
    preserve the first ID even when a later query selects a different subset
    of the historical attempts. No rejection itself establishes absence.
    """
    rows = state.data.setdefault('research_path_rejections', {})
    sid = source_id(state, action)
    entry = state.data.get('sources', {}).get(sid, {})
    versions = {s:state.data['sources'][s].get('version') for s in blocked.get('source_ids', [])
                if s in state.data['sources']}
    op = action['action']
    probe = dict(query=action.get('query',''), location=action.get('location'))
    pid = blocked.get('path_id')
    if not pid:
        return blocked
    for key, row in rows.items():
        if row['operation'] != op:
            continue
        if op == 'search':
            matches = (terms(row['query']) == terms(probe['query']) and
                       row.get('provider_queries',{}) == action.get('provider_queries',{}))
        else:
            matches = (any(versions.get(s) == v for s,v in row['versions'].items() if s in versions)
                       and _matches(row, probe))
        if matches or (key == pid and (op == 'search' or versions == row['versions'])):
            pid = key
            break
    row = rows.setdefault(pid, dict(path_id=pid, operation=op, query=probe['query'],
        location=probe['location'], provider_queries=action.get('provider_queries',{}), versions=versions,
        rejected_attempts=0, last_call=None, attempts=[]))
    # Primary/fallback may ask for the same blocked path in one decision.
    call = state.data['usage']['model']
    if row['last_call'] != call or not row['attempts']:
        row['rejected_attempts'] += 1
        row['last_call'] = call
        row['attempts'].append(dict(call=call, source_id=sid, version=entry.get('version'),
                                    query=probe['query'], location=probe['location']))
    row['versions'].update(versions)
    state.trace(dict(action='path_rejection_recorded', path_id=pid, rejected_attempts=row['rejected_attempts']))
    state.save()
    return dict(blocked,path_id=pid,cumulative_rejections=row['rejected_attempts'])

def workspace(state, limit=12):
    """Bounded model-facing path view; full original history is recallable."""
    history = reading_attempts(state)
    groups = []
    all_sids = [a['source_id'] for _,a in history]
    for rid,a in history:
        sibs = families.members(state,a['source_id'],all_sids) if state.config.research_direction.get('source_family',True) else [a['source_id']]
        g = next((g for g in groups if g['representative']['source_id'] in sibs and
                  _matches(g['representative'],a)),None)
        if g is None:
            g = dict(representative=a,attempts=[],directions=set(),siblings=sibs)
            groups.append(g)
        g['attempts'].append(a);g['directions'].add(rid)
    items = []
    for g in groups:
        a=g['representative'];rows=g['attempts'];count=streak(rows)
        items.append(dict(path_id=path_id(a),source_family_id=families.family_id(g['siblings']),
            source_ids=g['siblings'],direction_ids=sorted(g['directions']),query=a.get('query','')[:160],
            latest_query=rows[-1].get('query','')[:160],attempts=len(rows),consecutive_no_gain=count,
            status='exhausted' if count>=STALL else 'stalled' if count>=2 else 'productive' if rows[-1].get('outcome')=='gain' else 'active'))
    searches = {}
    for rid,a in attempts(state):
        if a['operation'] != 'search':
            continue
        key = (tuple(sorted(terms(a.get('query','')))),tuple(sorted(a.get('provider_queries',{}).items())))
        searches.setdefault(key,[]).append((rid,a))
    for group in searches.values():
        rows=[a for _,a in group]; count=streak(rows)
        items.append(dict(path_id=path_id(rows[0]),source_ids=[],direction_ids=sorted({rid for rid,_ in group}),
            query=rows[0].get('query','')[:160],latest_query=rows[-1].get('query','')[:160],attempts=len(rows),
            consecutive_no_gain=count,status='exhausted' if count>=STALL else 'stalled' if count>=2 else
            'productive' if rows[-1].get('outcome')=='new_lead' else 'active'))
    for p in items:
        matches = [r for r in state.data.get('research_path_rejections',{}).values()
                   if r['path_id'] == p['path_id'] or (p['source_ids'] and
                       any(state.data['sources'].get(s,{}).get('version') == r['versions'].get(s)
                           for s in p['source_ids'] if s in r['versions']) and related(r['query'],p['query']))]
        if matches:
            p['cumulative_rejections'] = sum(r['rejected_attempts'] for r in matches)
    items.sort(key=lambda p:(p['status']!='exhausted',-p['consecutive_no_gain'],-p['attempts'],p['path_id']))
    return dict(total=len(items),paths=items[:limit])
