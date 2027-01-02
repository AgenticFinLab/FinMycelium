"""Local research paths derived from the accepted direction-attempt ledger.

A path is an investigative query family within a current source/version family,
not a question, fact, or permission to mark evidence. New direction IDs cannot
reset its history. Only reviewed attempts contribute to the stall counter.
"""
import re
from hashlib import sha256

from . import source_family as families
from .attempt_ledger import attempts as attempts
from .attempt_ledger import source_id
from .policy_limits import PATH_STALL as STALL
from .research_direction import question_driven, terms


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
    from .metadata import source_metadata
    from .retrieval import RetrievalSession
    query = action['query']
    from types import SimpleNamespace
    # Ranking preview is not a tool read; keep ordinary passage_retrieval traces
    # reserved for actual retrieval.
    preview_state = SimpleNamespace(config=state.config,data=state.data,trace=lambda row: None)
    ranked,_ = RetrievalSession(preview_state).rank(doc,query,source_id=sid,
        metadata=source_metadata(state.data['sources'][sid],doc),
        read_ranges=state.data['sources'][sid].get('read_ranges',[]))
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


_DOC_TYPES = set('letter report transcript filing interview agreement announcement prospectus presentation statement release 10k 10q 8k 13f'.split())
_DOC_NOISE = set('archive official website pdf html www com inc ltd download copy read from s'.split())


def _doc_terms(text):
    text = re.sub(r"['’]s\b", '', str(text).casefold())
    text = re.sub(r'\b(10|8|13)[ -]([kqf])\b', r'\1\2', text)
    return terms(text) - _DOC_NOISE


def _same_document_variant(provider, q, kinds, years):
    if provider != 'baidu' or not re.search(r'[\u3400-\u9fff]', q):
        return False
    cues = {'letter': r'股东信|致股东|股东书信', 'report': r'年报|年度报告|财报',
            'transcript': r'逐字稿|实录', 'interview': r'采访|访谈',
            'filing': r'监管申报|申报文件', 'agreement': r'协议|合同',
            'announcement': r'公告', '10k': r'10[ -]?k', '10q': r'10[ -]?q',
            '8k': r'8[ -]?k', '13f': r'13[ -]?f'}
    seen_types = {kind for kind, pattern in cues.items() if re.search(pattern, q, re.I)}
    return bool(seen_types and seen_types <= kinds and all(y in q for y in years)
                and not re.search(r'完整版|新版本|修订版|不同版本|附录|附件|首次公开|原始文件', q))


def _cross_tool_guard(state, action):
    """A web search for an exhausted saved document is not a new evidence route.

    Only block clear repetition. A different document type, date, novel cue,
    incomplete body or ambiguous provider variant remains admissible.
    """
    if not question_driven(state):
        return None
    query = action.get('query', '')
    history = reading_attempts(state)
    sids = list(dict.fromkeys(a['source_id'] for _, a in history))
    for sid in sids:
        entry = state.data['sources'][sid]
        if entry.get('status') != 'success':
            continue
        doc_terms = _doc_terms(entry.get('title', ''))
        kinds = doc_terms & _DOC_TYPES
        years = {t for t in doc_terms if re.fullmatch(r'(?:18|19|20)\d{2}', t)}
        names = doc_terms - kinds - years
        if not (kinds and years and names):
            continue
        def target(q):
            words = _doc_terms(q)
            return doc_terms <= words and not (words & _DOC_TYPES) - kinds
        if not target(query):
            continue
        siblings = families.members(state, sid, sids) if state.config.research_direction.get('source_family', True) else [sid]
        def content(q):
            return focus(' '.join(_doc_terms(q) - doc_terms))
        wanted = content(query)
        def same(q):
            old = content(q)
            return bool(old and wanted and len(old & wanted) >= min(3, len(old), len(wanted))
                        and len(old & wanted) / min(len(old), len(wanted)) >= .5)
        rows = [a for _, a in history if a['source_id'] in siblings and same(a.get('query',''))]
        if streak(rows) < STALL:
            continue
        known = set().union(*(content(a.get('query','')) for a in rows))
        numeric = lambda q: set(re.findall(r'\d+(?:[,.]\d+)*', q))
        known_numbers = set().union(numeric(entry.get('title','')), *(numeric(a.get('query','')) for a in rows))
        # Failed requests do not establish exhaustion; once exhaustion is
        # established, their clues cannot be used to bypass the same path.
        for r in state.data.get('research_path_rejections', {}).values():
            for a in r.get('attempts', []):
                if a.get('source_id') in siblings and current(state,a) and same(a.get('query','')):
                    known.update(content(a['query']))
                    known_numbers.update(numeric(a['query']))
        def repeats(q):
            return target(q) and same(q) and not (content(q)-known) and not (numeric(q)-known_numbers)
        if not repeats(query):
            continue
        # Provider overrides are defined by the tool contract as SAME-question
        # variants. Recognize a Chinese variant only when it identifies the
        # same dated document type and no alternative type/version. Ambiguity
        # is a reason to allow, not to infer a repeated route.
        def same_variant(provider, q):
            if repeats(q):
                return True
            return _same_document_variant(provider, q, kinds, years)

        if not all(same_variant(p, q) for p, q in action.get('provider_queries', {}).items()):
            continue
        return _blocked(rows, siblings, 'Search repeats an exhausted cached-document route; seek an independent source or a concrete new clue')
    return None


def guard(state, action):
    if action['action'] == 'search':
        return _guard_search(state, action)
    return _guard_read(state, action)


def _guard_search(state, action):
    cross = _cross_tool_guard(state, action)
    if cross:
        return cross
    # Exact normalized query + provider overrides across all directions.
    rows = [
        a for _, a in attempts(state)
        if a['operation'] == 'search'
        and terms(a.get('query', '')) == terms(action.get('query', ''))
        and a.get('provider_queries', {}) == action.get('provider_queries', {})
    ]
    if streak(rows) >= STALL and not any(a.get('outcome') == 'new_lead' for a in rows[-STALL:]):
        return _blocked(rows, [], 'Repeated search without new leads')
    return None


def _guard_read(state, action):
    sid = source_id(state, action)
    entry = state.data['sources'].get(sid,{})
    if not entry.get('version') or entry.get('status') not in ('success','partial'):
        return None  # acquisition/changed body remains an available path
    from .sources import SourceStore
    if entry.get('status') == 'partial' and SourceStore(state).can_resume_pdf(sid):
        return None  # Bounded local OCR can acquire text absent from the saved body.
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


def _rejection_id(rows, pid, op, versions, probe, action):
    """Reuse the first matching path even when the proposed ID has changed."""
    for key, row in rows.items():
        if row['operation'] != op:
            continue
        if op == 'search':
            matches = (
                terms(row['query']) == terms(probe['query'])
                and row.get('provider_queries', {}) == action.get('provider_queries', {})
            )
        else:
            matches = (
                any(versions.get(s) == v for s, v in row['versions'].items() if s in versions)
                and _matches(row, probe)
            )
        if matches or (key == pid and (op == 'search' or versions == row['versions'])):
            return key
    return pid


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
    if question_driven(state) and op == 'search' and versions:
        # Same exhausted read route, even when the attempted tool is search.
        op = 'read_source'
        sid = next(iter(versions))
        entry = state.data['sources'][sid]
    probe = dict(query=action.get('query',''), location=action.get('location'))
    pid = blocked.get('path_id')
    if not pid:
        return blocked
    pid = _rejection_id(rows, pid, op, versions, probe, action)
    row = rows.setdefault(pid, dict(path_id=pid, operation=op, query=probe['query'],
        location=probe['location'], provider_queries=action.get('provider_queries',{}), versions=versions,
        rejected_attempts=0, last_call=None, attempts=[]))
    # Primary/fallback may ask for the same blocked path in one decision.
    call = state.data['usage']['model']
    if row['last_call'] != call or not row['attempts']:
        row['rejected_attempts'] += 1
        row['last_call'] = call
        row['attempts'].append(dict(call=call, source_id=sid, version=entry.get('version'),
                                    query=probe['query'], location=probe['location'],
                                    **({'question': action.get('question'), 'operation': action['action']}
                                       if question_driven(state) else {})))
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


def frontier_paths(state, rid):
    """Project active and exhausted paths in workspace order, without the display limit."""
    paths = workspace(state, limit=None)['paths']
    return [
        dict(
            path_id=p['path_id'],
            source_ids=p['source_ids'],
            query=p['query'],
            status=p['status'],
            consecutive_no_gain=p['consecutive_no_gain'],
            cumulative_rejections=p.get('cumulative_rejections', 0),
        )
        for p in paths
        if rid in p['direction_ids'] or p['status'] == 'exhausted'
    ]
