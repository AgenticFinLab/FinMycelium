"""Optional BM25 passage retrieval; scores never become delivery marks."""
from dataclasses import dataclass
from datetime import date
import re
from .state import digest

MODES = {'topic', 'bm25'}
OPTIONS = {'mode', 'top_k', 'window_chars'}


def validate_options(options):
    if not isinstance(options, dict) or set(options) - OPTIONS:
        raise ValueError('Retrieval accepts only mode, top_k and window_chars')
    if options.get('mode', 'topic') not in MODES:
        raise ValueError('Retrieval mode must be topic or bm25')
    for k in ('top_k', 'window_chars'):
        if k in options and (type(options[k]) is not int or options[k] < 1):
            raise ValueError(k + ' must be a positive integer')


def _day(value):
    try:
        return date.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        return None


def metadata_conflict(expected, actual, publication_start=None, publication_end=None):
    """Only explicit known mismatches filter; missing/ambiguous values survive.

    evidence_scope is explicit structured metadata, never inferred from a company
    mention, source URL, publication year or filename.
    """
    for key in ('entity_id', 'event_id'):
        left, right = expected.get(key), actual.get(key)
        if isinstance(left, str) and left and isinstance(right, str) and right and left != right:
            return key
    a, b = _day(actual.get('activity_start')), _day(actual.get('activity_end'))
    x, y = _day(expected.get('activity_start')), _day(expected.get('activity_end'))
    if a and b and a <= b and x and y and x <= y and (b < x or a > y):
        return 'activity_period'
    published = _day(actual.get('published_at'))
    if published and ((publication_start and published < _day(publication_start)) or
                      (publication_end and published > _day(publication_end))):
        return 'publication_filter'
    return None


def passage_windows(document, width):
    """Bound cached and explicit reads alike; Chinese full stops need no whitespace."""
    from .topic import windows
    for window in windows(document):
        text=document['blocks'][window['block']]['text']
        start=window['start']
        while start<window['end']:
            end=min(start+width,window['end'])
            if end<window['end']:
                boundaries=list(re.finditer(r'[。！？]|[.!?](?=\s)',text[start:end]))
                if boundaries:end=start+boundaries[-1].end()
            yield dict(window,start=start,end=end,text=text[start:end])
            start=end


class RetrievalSession:
    def __init__(self, state):
        self.state, self.options = state, state.config.retrieval

    def _candidates(self, document, source_id, metadata, width):
        items = passage_windows(document, width)
        candidates, rejected = [], []
        expected = self.state.data['task'].get('retrieval_constraints', {})
        base = dict(document.get('metadata', {}).get('evidence_scope', {}))
        if metadata and metadata.get('published_at'):
            base['published_at'] = metadata['published_at']
        for w in items:
            scope = dict(base, **document['blocks'][w['block']].get('evidence_scope', {}))
            conflict = metadata_conflict(
                expected, scope, self.state.config.publication_start, self.state.config.publication_end
            )
            if conflict:
                rejected.append(dict(block=w['block'], start=w['start'], end=w['end'], reason=conflict))
                continue
            uid = digest(dict(
                source=source_id, version=document['version'], block=w['block'], start=w['start'], end=w['end']
            ))[:24]
            candidates.append(dict(
                id=uid, block=w['block'], start=w['start'], end=w['end'], text=w['text'], metadata=scope
            ))
        return candidates, rejected

    def rank(self, document, query, *, source_id='', metadata=None, read_ranges=()):
        from .budget import rank_blocks
        from .reading import unread_ranges
        options = self.options
        mode = options.get('mode', 'topic')
        k = options.get('top_k', 24)
        if mode != 'bm25':
            raise ValueError('Use existing topic reader for topic mode')
        width = options.get('window_chars', 1600)
        candidates, rejected = self._candidates(document, source_id, metadata, width)
        rows = rank_blocks({'blocks':list(range(len(candidates)))}, {'blocks':candidates}, [query])
        ordered = [candidates[i] for i, _ in rows[0]['ranking']] if rows else []
        current = [r for r in read_ranges if r['version'] == document['version']]
        # Keep BM25 scores based on the full corpus, but apply top_k only after
        # skipping fully read windows. Partial windows remain eligible.
        unread = [row for row in ordered if any(unread_ranges(
            row['block'], row['start'], row['end'], current))]
        # Preserve verification replay once every matching window has been read.
        result = (unread or ordered)[:k]
        lexical = [row['id'] for row in result]
        record = dict(mode=mode, bm25_ids=lexical, ranked_ids=lexical,
                      metadata_exclusions=rejected,
                      source_id=source_id, version=document['version'], query=query)
        self.state.trace(dict(action='passage_retrieval', **record))
        return result, record


def read_retrieved(session, document, query, limit, read_ranges, *, source_id='', metadata=None):
    from .reading import unread_ranges
    ranked, record = session.rank(document, query, source_id=source_id, metadata=metadata,
                                  read_ranges=read_ranges)
    current = [r for r in read_ranges if r['version'] == document['version']]
    def take(covered):
        chosen = []; remaining = limit
        for row in ranked:
            for start, end in unread_ranges(row['block'], row['start'], row['end'], covered+chosen):
                if remaining <= 0: break
                end = min(end, start+remaining)
                chosen.append(dict(block=row['block'], start=start, end=end)); remaining -= end-start
        return chosen
    chosen = take(current); replayed = False
    if not chosen and ranked:
        chosen = take([]); replayed = bool(chosen)
    spans = [dict(r, text=document['blocks'][r['block']]['text'][r['start']:r['end']],
                  locator={k:v for k,v in document['blocks'][r['block']].items() if k != 'text'}) for r in chosen]
    match_status = 'matched' if spans else 'no_match'
    if replayed:
        match_status = 'already_read'
    reading = dict(mode=record['mode'], query=query, match_status=match_status,
                   replayed=replayed, ranking=record,
                   note='Candidates only; validated explicit marks control final delivery.')
    if spans:
        reading['preview_location'] = {k:spans[0][k] for k in ('block', 'start', 'end')}
    return spans, reading


def mentions(text, phrase):
    """Latin names can adjoin Chinese prose without adjoining a Latin word."""
    text,phrase = ' '.join(text.casefold().split()),' '.join(phrase.casefold().split())
    if not phrase.isascii():
        return phrase in text
    return bool(re.search(r'(?<![a-z0-9_])'+re.escape(phrase)+r'(?![a-z0-9_])',text))


def continuation_links(document, windows, marks, exclusions, plan):
    """Offer only the immediate continuation of selected originals with local cues.

    Same paragraph is a structural cue, not automatic relevance. A shared topic
    term, anaphora or qualification must connect the successor. No transitive
    expansion: selecting the next window is a later, explicit model decision.
    """
    from .topic import words, continuation, excluded, WEAK
    from .reading import unread_ranges
    name_terms = set().union(*(words(e) for e in plan['entities']+plan['focal_people']))
    links, by_block = {}, {}
    for i,window in enumerate(windows):
        by_block.setdefault(window['block'], []).append(i)
    for mark in marks:
        anchors = [i for i in by_block.get(mark['block'], [])
                   if windows[i]['start']<mark['end'] and windows[i]['end']>mark['start']]
        if not anchors:
            continue
        index = anchors[-1]; anchor = windows[index]
        for i in (index, index+1):
            if i >= len(windows):
                continue
            window = windows[i]
            if window['heading'] or excluded(window,plan):
                continue
            adjacent = (window['block']==anchor['block'] and window['start']==anchor['end'])
            adjacent |= (i==index+1 and window['section']==anchor['section']
                         and window['block']==anchor['block']+1)
            # A clipped selection can also leave a relevant tail in its own window.
            adjacent |= i==index and mark['end']<window['end']
            if not adjacent:
                continue
            original = document['blocks'][mark['block']]['text']
            text = original[mark['start']:mark['end']]
            tail = window['text'] if i!=index else original[mark['end']:window['end']]
            shared = (words(text) & words(tail)) - name_terms - WEAK
            qualification = bool(re.search(r'\b(?:unless|subject to|provided that|as a result|in addition)\b|因此|此外|前提|除非',tail,re.I))
            if not (shared or continuation(tail) or qualification):
                continue
            # Attribution is a previously selected exact location, never an unseen prefix.
            if list(unread_ranges(mark['block'],mark['start'],mark['end'],exclusions)) != [(mark['start'],mark['end'])]:
                continue
            ref = {k:mark[k] for k in ('block','start','end')}
            if len(text)<=400: ref['text']=text
            links.setdefault(i, dict(ref, note='Possible local continuation; verify relevance before selecting.'))
    return links


@dataclass
class _CacheIndex:
    """One in-memory view of the saved originals. Nothing here is evidence credit."""

    candidates: list[dict]
    marks: list[dict]
    known: list[str]
    known_texts: list[str]
    inspected_texts: set[str]


def cached_candidates(state, action, selected=None, *, unread_only=False, max_chars=3200):
    """Three navigation slots: current question, task gaps, and exploration.

    No selection marks, extra calls or question-level prohibition. Explicit
    question-only callers (finish diagnostics) still request a focused lookup.
    """
    from .sources import SourceStore
    from .topic import plan_for

    plan = state.data.get('retrieval_plan') or plan_for(state.data['task'])
    people = list(dict.fromkeys(plan['focal_people'] + [alias for p in plan['focal_people'] if p.split()
                  for alias in (p.split()[-1],' '.join((p.split()[0],p.split()[-1])) if len(p.split())>1 else p)]))
    names = plan['entities'] + people
    if not names:
        return []
    store = SourceStore(state)
    index = _index_cache(state, store, plan, action, selected, unread_only)
    pools = _rank_pools(state, action, plan, names, index)
    return _allocate_previews(state, store, plan, index, pools, max_chars)


def _known_passages(state, store, action, selected):
    """Use explicit selections when provided, including an empty selection."""
    from .coverage import normalized

    marks = [m for m in state.data.get('priority_passages', [])
             if state.data['sources'].get(m['source_id'], {}).get('version') == m['version']]
    if selected is None:
        selected = [dict(source_id=m['source_id'], version=m['version'], ranges=[m]) for m in marks
                    if m['source_id'] not in action.get('source_exclusions', {})]
    known = []
    for entry in selected:
        doc = store.document(entry['source_id'], entry['version'])
        ranges = entry.get('ranges', [
            dict(block=b, start=0, end=len(doc['blocks'][b]['text'])) for b in entry.get('blocks', [])
        ])
        known.extend(doc['blocks'][r['block']]['text'][r['start']:r['end']] for r in ranges)
    known_texts = [normalized(text) for text in known]
    return marks, known, known_texts


def _index_cache(state, store, plan, action, selected, unread_only) -> _CacheIndex:
    """Collect eligible windows in catalog order, keeping offsets on immutable versions."""
    from .coverage import normalized
    from .inspection import excluded_ranges
    from .evidence import sentence_bounds
    from .metadata import source_metadata
    from .reading import unread_ranges

    candidates = []
    candidate_texts, inspected_texts = {}, set()
    marks, known, known_texts = _known_passages(state, store, action, selected)
    for sid, entry in state.data['sources'].items():
        version = entry.get('version')
        if not version or entry['status'] not in {'success', 'partial'} or store.target_match(sid) == 'mismatch':
            continue
        doc = store.document(sid, version)
        current = [r for r in entry.get('read_ranges', []) if r['version'] == version]
        inspected_texts.update(normalized(doc['blocks'][r['block']]['text'][r['start']:r['end']]) for r in current)
        own_marks = [m for m in marks if m['source_id'] == sid] + excluded_ranges(state,sid,version)
        metadata = source_metadata(entry, doc)
        scope = dict(doc.get('metadata', {}).get('evidence_scope', {}))
        if metadata.get('published_at'):
            scope['published_at'] = metadata['published_at']
        windows = list(passage_windows(doc,min(1600,state.config.max_read_chars)))
        continuations = continuation_links(doc, windows, [m for m in marks if m['source_id']==sid],
                                           excluded_ranges(state,sid,version), plan)
        for wi, window in enumerate(windows):
            plain=normalized(window['text'].lstrip('#> '))
            title=normalized(entry['title'])
            if window['heading'] or (plain and title and plain in title):
                continue
            if metadata_conflict(state.data['task'].get('retrieval_constraints', {}),
                    dict(scope, **doc['blocks'][window['block']].get('evidence_scope', {})),
                    state.config.publication_start, state.config.publication_end):
                continue
            # Subtract selected marks, not the whole source's visited flag.
            for a,b in unread_ranges(window['block'],window['start'],window['end'],
                                     own_marks + (current if unread_only else [])):
                left,right = sentence_bounds(doc['blocks'][window['block']],a,b)
                # Expansion stays inside the same paragraph; it never propagates aliases
                # across a report or reinstates already-read text in a decision preview.
                if not unread_only:
                    # Sentence expansion cannot cross a kept or excluded interval.
                    blocked = list(unread_ranges(window['block'], max(window['start'],left),
                                   min(window['end'],right), own_marks))
                    a,b = next(((x,y) for x,y in blocked if x<=a and y>=b), (a,b))
                text = doc['blocks'][window['block']]['text'][a:b]
                if (not text.strip() or text.rstrip().rstrip('\"”’').endswith(('?', '？'))
                        or len(text) > min(1600,state.config.max_read_chars)):
                    continue
                fingerprint = normalized(text)
                if any(fingerprint in old for old in known_texts):
                    continue
                row = dict(source_id=sid, version=version, block=window['block'], start=a, end=b,
                           text=text, continuation=continuations.get(wi),
                           unread=bool(list(unread_ranges(window['block'], a, b, current))))
                # Rank the wording once. Source slots can run out between offers.
                if fingerprint in candidate_texts:
                    first = candidate_texts[fingerprint]
                    if first['source_id'] != sid:
                        first.setdefault('copies', {}).setdefault(sid, row)
                    continue
                candidate_texts[fingerprint] = row
                candidates.append(row)
    if unread_only:
        candidates = [c for c in candidates if normalized(c['text']) not in inspected_texts]
    return _CacheIndex(candidates, marks, known, known_texts, inspected_texts)


def _gap_queries(state, topics, variants, index, focus):
    from .topic import words

    # Rotation is derived from the persisted call count; no new planning state.
    # Prefer less covered directions, then rotate ties. Coverage here is a lexical
    # navigation heuristic, never a factual verdict or a ban on further reads.
    directions = list(dict.fromkeys(topics))
    directions = [q for q in directions if not any(focus(q) == focus(v) for v in variants)]
    turn = state.data['usage']['model']
    if directions:
        offset = turn % len(directions)
        directions = directions[offset:] + directions[:offset]
    known_terms = [words(text) for text in index.known]

    def coverage(q):
        terms = focus(q)
        return max((len(terms & old) / max(1, len(terms)) for old in known_terms), default=0)

    directions.sort(key=coverage)
    return directions


def _rank_pools(state, action, plan, names, index):
    """Rank per query. Preserve the task's persisted rotation and slot order."""
    from .budget import rank_blocks, tokens
    from .topic import words

    candidates = index.candidates
    all_indexes = list(range(len(candidates)))
    checks = action.get('fact_checks', state.data.get('fact_checks', []))
    questions = [c['question'] for c in checks if c['status'] != 'supported']
    # A rendered ledger gap is the same question, not a second retrieval request.
    questions += [g for g in action.get('gaps', []) if not any(
        g == c['question'] or g.startswith(c['question']+':') for c in checks)]
    active = action.get('question') or action.get('query')
    variants = list(dict.fromkeys(([active] if active else []) + list(action.get('provider_queries',{}).values())))
    name_terms = set(tokens(' '.join(names)))
    def focus(query):
        terms = words(query) - name_terms
        # Task-triggered vocabulary expansion, with equal treatment of aspects.
        for group in ('condition conditions conditional consent require required stipulated unless',
                      'decision decisions decide decided approve approved',
                      'outcome outcomes completed completion impact result results'):
            aliases = set(group.split())
            if terms & aliases:
                terms |= aliases
        return terms
    def ranked(query):
        ranks = rank_blocks({'blocks':all_indexes}, {'blocks':candidates},
                            [' '.join(sorted(focus(query)))], focused=True, query_coverage=True)
        return ranks[0]['ranking'] if ranks else []

    topics = questions + plan['facets'] + [state.data['task']['query_text']]
    directions = _gap_queries(state, topics, variants, index, focus)
    current = [(q, ranked(q)) for q in variants]
    breadth = [(q, ranked(q)) for q in directions]
    exploration = [('Related continuation', [(i,1) for i,c in enumerate(candidates) if c['continuation']])]
    exploration += [(state.data['task']['query_text'], ranked(state.data['task']['query_text']))]
    # Broad source-local leads are a fallback in the exploration slot, never a
    # fixed person/statement priority. Both corporate and individual acts qualify.
    predicates = re.compile(r'\b(?:said|says|told|explained|approved|announced|required|stipulated|'
                            r'received|completed|paid|delivered|signed|subject to)\b|表示|批准|完成|支付|要求|同意', re.I)
    exploration += [('Task-linked original', [(i,1) for i,c in enumerate(candidates)
                      if any(mentions(c['text'],n) for n in names) and predicates.search(c['text'])])]
    pools = [('current',current), ('task_gap',breadth), ('exploration',exploration)]
    if action.get('question'):
        pools = [('current',current)]
    return pools


def _preview(state, store, plan, marks, row, chosen, slot, query, limit):
    """Attach local context only when the prefix and the candidate both fit."""
    from .evidence import sentence_bounds
    from .reading import unread_ranges
    from .inspection import excluded_ranges

    sid = row['source_id']
    doc = store.document(sid,row['version'])
    exclusions = excluded_ranges(state,sid,row['version'])
    spans = [dict(block=row['block'],start=row['start'],end=row['end'],text=row['text'],
                  read_location=dict(block=row['block'],offset=row['start']))]
    def prefix(block, start, end):
        # Never revive an excluded prefix or overlap another offered span.
        if any(r['block']==block and r['start']<end and r['end']>start for r in exclusions):
            return
        if any(c['source_id']==sid and s['block']==block and s['start']<end and s['end']>start
               for c in chosen for s in c['spans']):
            return
        if sum(len(s['text']) for s in spans)+end-start <= limit:
            spans.insert(0,dict(block=block,start=start,end=end,text=doc['blocks'][block]['text'][start:end],
                                read_location=dict(block=block,offset=start)))
    if row['start'] and not any(mentions(row['text'],e) for e in plan['entities']):
        _,end = sentence_bounds(doc['blocks'][row['block']],0,1)
        if end<=row['start'] and end<=600 and any(mentions(doc['blocks'][row['block']]['text'][:end],e) for e in plan['entities']):
            prefix(row['block'],0,end)
    if row['block'] and row['start']==0:
        previous=doc['blocks'][row['block']-1]['text']
        if len(previous)<=400 and previous.rstrip().rstrip('"”’').endswith(('?', '？')):
            prefix(row['block']-1,0,len(previous))
    candidate = dict(source_id=sid,version=row['version'],query=query,spans=spans,slot=slot,
                     reading_status='cached_unread' if row['unread'] else 'read_unmarked')
    if row['continuation']:
        candidate['continuation_of'] = row['continuation']
    # Describe partial originals even when the next window is not ranked.
    covered = exclusions + [m for m in marks if m['source_id']==sid] + [
        r for r in state.data['sources'][sid].get('read_ranges',[]) if r['version']==row['version']]
    following = list(unread_ranges(row['block'],row['end'],len(doc['blocks'][row['block']]['text']),covered))
    if following:
        candidate['unread_location'] = dict(block=row['block'],offset=following[0][0])
    return candidate


def _preview_order(ranking, candidates, originals, chosen, recent_sources):
    """Reuse novelty against saved originals, but compare with this offer on every pass."""
    from .coverage import overlap

    for index, _ in ranking:
        row = candidates[index]
        if 'novelty' not in row:
            row['novelty'] = 1 - overlap(row['text'], originals)

    def order(item):
        index, score = item
        row = candidates[index]
        duplicate = row['novelty'] < .5
        similar = overlap(row['text'], [s['text'] for c in chosen for s in c['spans']]) > .7
        return (
            duplicate, similar, row['source_id'] in {c['source_id'] for c in chosen},
            row['source_id'] in recent_sources, not row['unread'], -score, -row['novelty'], index,
        )

    return sorted(ranking, key=order)


def _allocate_previews(state, store, plan, cache, pools, max_chars):
    """Allocate the shared character and source limits across ranked slots."""
    from .coverage import normalized

    candidates = cache.candidates
    known_texts = cache.known_texts
    # Copied wording across hosts is not new evidence. Novel values, conditions,
    # dates and outcome terms remain eligible even in a mostly repeated paragraph.
    originals = list(dict.fromkeys(cache.known + sorted(cache.inspected_texts)))
    chosen, locations, new_sources = [], set(), set()
    remaining = min(max_chars,state.config.max_read_chars)
    recent_sources = {a.get('source') for a in state.data.get('actions',[])[-3:] if a.get('action')=='read_source'}

    def offer(slot, groups, allowance):
        nonlocal remaining
        reserved = set(state.data['read_sources']) | new_sources
        for query, ranking in groups:
            ordered = _preview_order(ranking, candidates, originals, chosen, recent_sources)
            for index, _ in ordered:
                row = candidates[index]
                if len(reserved) >= state.config.max_read_sources and row['source_id'] not in reserved:
                    row = next((copy for sid, copy in row.get('copies', {}).items() if sid in reserved), None)
                    if row is None:
                        continue
                sid = row['source_id']
                location = (sid,row['block'],row['start'],row['end'])
                if (location in locations or len(row['text']) > min(allowance,remaining)
                        or any(c['source_id']==sid and s['block']==row['block']
                               and s['start']<row['end'] and s['end']>row['start']
                               for c in chosen for s in c['spans'])
                        or any(normalized(row['text']) in old for old in known_texts)):
                    continue
                candidate = _preview(state, store, plan, cache.marks, row, chosen, slot, query,
                                     min(allowance,remaining))
                chosen.append(candidate)
                locations.add(location)
                known_texts.append(normalized(row['text']))
                if sid not in state.data['read_sources']:
                    new_sources.add(sid)
                remaining -= sum(len(s['text']) for s in candidate['spans'])
                return True
        return False

    # Reserve each available role first. Empty/oversized roles lend their space
    # in the second pass; never let current-question variants fill all slots first.
    initial = remaining
    filled = set()
    for slot,groups in pools:
        if offer(slot, groups, initial//len(pools)):
            filled.add(slot)
    for slot,groups in pools:
        if slot not in filled and len(chosen)<3:
            offer(slot, groups, remaining)
    while len(chosen)<3:
        if not any(offer(slot,groups,remaining) for slot,groups in pools):
            break
    return chosen
