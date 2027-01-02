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


_YEAR = re.compile(r'\b(?:19|20)\d{2}\b')
_YEAR_RANGE = re.compile(r'\b((?:19|20)\d{2})[-–/](\d{2}|\d{4})\b(?![-/]\d)')


def _reporting_year(phrase):
    """Map a single consecutive fiscal range to the year on the closing report."""
    ranges = _YEAR_RANGE.findall(phrase)
    if len(ranges) == 1:
        start, end = ranges[0]
        closing = str(int(start) + 1)
        if closing.endswith(end):
            return closing
    return None


def _identifiers(text):
    """Preserve complete codes and grouped amounts instead of matching their suffixes."""
    refs = re.findall(r'\b(?:[a-z]+[-/]?)?\d{1,3}(?:,\d{3})+\b|\b(?:[a-z]+[-/]?)?\d{3,}\b',
                      text.casefold())
    return {r.replace(',', '') for r in refs if not _YEAR.fullmatch(r)}


def _index_cache(state, store, plan, action, selected, unread_only) -> _CacheIndex:
    """Collect eligible windows in catalog order, keeping offsets on immutable versions."""
    from .coverage import normalized
    from .inspection import excluded_ranges
    from .evidence import sentence_bounds
    from .metadata import source_metadata
    from .reading import unread_ranges

    candidates = []
    candidate_texts, inspected_texts = {}, set()
    expected = state.data['task'].get('retrieval_constraints', {})
    subjects = plan['entities'] or plan['focal_people']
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
        # Identify a report by its title and short front matter. Publication
        # dates are not reporting periods and incidental body mentions stay local.
        blocks = doc['blocks']
        title = normalized(entry.get('title') or '')
        front = [b['text'] for b in blocks[:4] if len(b['text']) <= 160
                 and not b['text'].rstrip().endswith(('.', '?', '!', '。'))]
        cover = ' '.join([title, doc.get('metadata', {}).get('title') or '', *front])
        linked = any(mentions(cover, name) for name in subjects)
        cover_years = frozenset(_YEAR.findall(cover))
        windows = list(passage_windows(doc,min(1600,state.config.max_read_chars)))
        continuations = continuation_links(doc, windows, [m for m in marks if m['source_id']==sid],
                                           excluded_ranges(state,sid,version), plan)
        for wi, window in enumerate(windows):
            plain=normalized(window['text'].lstrip('#> '))
            if window['heading'] or (plain and title and plain in title):
                continue
            block = blocks[window['block']]
            if block.get('cells') and all(c.get('header') for c in block['cells']):
                continue
            actual = dict(scope, **block.get('evidence_scope', {}))
            if metadata_conflict(expected, actual, state.config.publication_start, state.config.publication_end):
                continue
            identified = linked or any(expected.get(k) and expected[k] == actual.get(k)
                                       for k in ('entity_id', 'event_id'))
            years = cover_years.union(str(actual[k])[:4] for k in ('activity_start', 'activity_end')
                                      if _day(actual.get(k)))
            # Local context is searchable, never spliced into the returned original.
            headers = [blocks[h]['text'] for h in window['headers']
                       if window['table'] is not None and h != window['block']]
            # A section can last hundreds of blocks. Only a direct heading,
            # an interview question or this table's headers can stand in for
            # missing words in the row itself.
            previous = blocks[window['block'] - 1]['text'].strip() if window['block'] else ''
            if len(previous) <= 400 and previous.endswith(('?', '？')):
                headers.append(previous)
            adjacent = bool(headers) or previous == window['section']
            local = ' '.join([window['section'], *headers]).strip()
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
                plain = normalized(text)
                if any(plain in old for old in known_texts):
                    continue
                passage = text + ' ' + local
                subject = any(mentions(passage, n) for n in subjects)
                person = any(mentions(passage, n) for n in plan['focal_people'])
                # Do not let an anonymous mirror hide the same words under a
                # relevant heading. Identical text still gets only one preview.
                fingerprint = (plain, local, adjacent, identified, years)
                row = dict(source_id=sid, version=version, block=window['block'], start=a, end=b,
                           text=text, continuation=continuations.get(wi), local=local, adjacent=adjacent,
                           subject=subject, identified=identified, person=person, years=years,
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


# Each family represents one concept, regardless of how many variants match.
_QUERY_ALIASES = (
    'condition conditions conditional consent require required stipulated unless',
    'decision decisions decide decided approve approved',
    'outcome outcomes completed completion impact result results',
)


def _cache_query_terms(state, plan, names):
    """Separate the requested attributes from task names and generated question text."""
    from functools import cache
    from .budget import tokens
    from .topic import SYNONYMS

    name_terms = set(tokens(' '.join(names)))
    # A generated scope question repeats the whole event title. Keep just
    # the requested facet. Descriptive labels must not replace explicit queries.
    requirements = (state.data.get('scope_contract') or {}).get('requirements', [])
    bases = {r['question']: r['basis'] for r in requirements
             if r['question'].startswith('What original evidence establishes ')
             and r.get('basis') and r['basis'] in r['question']}
    families = [*SYNONYMS, *(set(a.split()) for a in _QUERY_ALIASES)]
    aliases = {}
    for family in families:
        group = frozenset(family).union(*(aliases.get(t, ()) for t in family))
        aliases.update(dict.fromkeys(group, group))

    task = state.data['task']
    title = task.get('catalog', {}).get('event_name') or task.get('target_name', '')
    person = task.get('catalog', {}).get('person_name')
    personal = f'What actions or statements by {person} are evidenced in {title}?' if person else None
    task_query = task['query_text']
    if requirements and title:
        # Do not retrieve against instructions, excluded subjects or URLs in the brief.
        bases[task_query] = ' '.join([title, *plan['facets']])
        if personal:
            bases[personal] = title

    @cache
    def concepts(query):
        phrase = bases.get(query, query.removeprefix('What original evidence establishes '))
        phrase = re.sub(r"['’]s\b", " ", phrase, flags=re.I)
        # The suffix of a fiscal year (e.g. 2007-08) is not an attribute.
        if closing := _reporting_year(phrase):
            phrase = _YEAR_RANGE.sub(closing, phrase)
        terms = set(tokens(phrase)) - name_terms
        return {aliases.get(t, frozenset([t])) for t in terms}

    return concepts, bases, personal


def _local_pair(row, attributes):
    """A report can mention two parts of a scope clause in unrelated sentences."""
    from .budget import tokens
    from .evidence import closed_sentences

    text = row['text']
    context = set(tokens(row['local'])) if row['adjacent'] else set()
    left = 0
    for right in [*(end for _, end in closed_sentences(text)), len(text)]:
        if right > left:
            words = context.union(tokens(text[left:right]))
            if sum(not group.isdisjoint(words) for group in attributes) >= 2:
                return True
        left = right
    return False


def _rank_pools(state, action, plan, names, index):
    """Combine topic and attribution before pruning. Keep weak leads out of directed reads."""
    from .budget import rank_blocks, tokens
    from .topic import GENERIC

    candidates = index.candidates
    checks = action.get('fact_checks', state.data.get('fact_checks', []))
    questions = [c['question'] for c in checks if c['status'] != 'supported']
    questions += [g for g in action.get('gaps', []) if not any(
        g == c['question'] or g.startswith(c['question']+':') for c in checks)]
    active = action.get('question') or action.get('query')
    variants = list(dict.fromkeys(([active] if active else []) + list(action.get('provider_queries',{}).values())))
    concepts, bases, personal = _cache_query_terms(state, plan, names)
    task = state.data['task']
    task_query = task['query_text']
    # A single-word counterparty can be present in the event title but
    # absent from the saved name list. Require another topical hit with it.
    title = task.get('catalog', {}).get('event_name') or task.get('target_name', '')
    title_terms = set() if plan['entities'] else set(tokens(title)) - GENERIC - set(tokens(' '.join(names)))

    def focus(query):
        return set().union(*concepts(query))

    # Batch queries to tokenize the corpus only once in BM25. rank_blocks
    # collapses identical term sets, so map by terms rather than list position.
    directed = bool(action.get('question'))
    # Keep confirmed clauses intact. Splitting them again at conjunctions
    # can turn a qualification into an independent one-word reading request.
    scoped = [q for q in bases if q not in (task_query, personal)]
    topics = questions + (scoped or [*plan['facets'], task_query])
    directions = [] if directed else _gap_queries(state, topics, variants, index, focus)
    queries = variants + directions + ([] if directed else [task_query])
    blocks = [dict(text=c['text'] + ' ' + c['local']) for c in candidates]
    bags = [set(tokens(b['text'])) for b in blocks]
    content = [bag if c['adjacent'] or not c['local'] else set(tokens(c['text']))
               for c, bag in zip(candidates, bags)]
    # A single report date is a soft document signal. Comparisons across
    # multiple years also need lexical coverage of the individual dates.
    periods = {q: {t for t in focus(q) if _YEAR.fullmatch(t)} for q in queries}
    texts = {q: ' '.join(sorted(focus(q) - years if len(years) == 1 else focus(q)))
             for q, years in periods.items()}
    ranks = rank_blocks({'blocks': list(range(len(blocks)))}, {'blocks': blocks},
                        texts.values(), query_coverage=True)
    scores = {row['query']: row['ranking'] for row in ranks}
    weak = []

    def ranked(query):
        years = periods[query]
        attributes = [g for g in concepts(query) if not g <= years]
        scope_clause = query in scoped and len(attributes) > 1
        phrase = bases.get(query, query)
        closing = _reporting_year(phrase)
        identifiers = _identifiers(phrase)
        translated = query in action.get('provider_queries', {}).values() and not query.isascii()
        result, hints = [], []
        lexical = scores.get(texts[query], [])
        exact = set()
        if identifiers:
            # Grouped and ungrouped amounts can tokenize differently. Keep
            # strong topic matches even when the amount itself is absent.
            exact = {i for i, c in enumerate(candidates) if not identifiers.isdisjoint(_identifiers(c['text']))}
            lexical = (dict.fromkeys(sorted(exact), 0) | dict(lexical)).items()
        elif query == personal:
            # The event title can omit the action. A co-mention is still a
            # useful lead, unlike "statements" in a financial report heading.
            by_index = dict(lexical)
            lexical = [(i, by_index.get(i, 0)) for i, row in enumerate(candidates) if row['person']]
        for i, score in lexical:
            row, bag = candidates[i], bags[i]
            hits = sum(not group.isdisjoint(bag) for group in attributes)
            linked = row['subject'] or row['identified']
            personal_match = query == personal and linked and row['person']
            if identifiers and i not in exact and (hits < 2 or _identifiers(row['text'])):
                continue
            if not (i in exact or personal_match or any(not g.isdisjoint(content[i]) for g in attributes)):
                continue
            # Unknown identity is not a veto: retain exact references and
            # strong multi-term matches, including source-language variants.
            specific = hits >= 2 and (hits == len(attributes) or translated or bool(title_terms & bag))
            topical = hits >= 2 or len(attributes) == 1 or row['subject']
            # Count a matching period once, at most one average topic term.
            # A calendar year alone must not make a window topical.
            if len(years) == 1 and (years & bag or years & row['years']):
                score += score / max(1, len(attributes))
            report_match = hits >= 2 and closing in row['years']
            relevance = (i in exact, linked, hits >= 2, report_match, score,
                         row['subject'], row['identified'], row['person'])
            strong = specific or (linked and topical)
            if scope_clause and strong:
                strong = hits >= 2 and _local_pair(row, attributes)
            if i in exact or personal_match or strong:
                result.append((i, relevance))
            elif linked:
                hints.append((i, relevance))
        if hints:
            weak.append((query, hints))
        return result

    current = [(q, ranked(q)) for q in variants]
    if directed:
        return [('current', current)]
    breadth = [(q, ranked(q)) for q in directions]
    exploration = [('Related continuation', [(i,1) for i,c in enumerate(candidates) if c['continuation']])]
    exploration += [(task_query, ranked(task_query)), *weak]
    # Broad source-local leads are a fallback in the exploration slot, never a
    # fixed person/statement priority. Both corporate and individual acts qualify.
    predicates = re.compile(r'\b(?:said|says|told|explained|approved|announced|required|stipulated|'
                            r'received|completed|paid|delivered|signed|subject to)\b|表示|批准|完成|支付|要求|同意', re.I)
    exploration += [('Task-linked original', [(i,1) for i,c in enumerate(candidates)
                      if any(mentions(c['text'],n) for n in names) and predicates.search(c['text'])])]
    return [('current',current), ('task_gap',breadth), ('exploration',exploration)]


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
    from itertools import groupby
    from operator import itemgetter
    from .coverage import overlap

    def secondary(item):
        index, _ = item
        row = candidates[index]
        if 'novelty' not in row:
            row['novelty'] = 1 - overlap(row['text'], originals)
        similar = overlap(row['text'], [s['text'] for c in chosen for s in c['spans']]) > .7
        return (
            row['novelty'] < .5, similar, row['source_id'] in {c['source_id'] for c in chosen},
            row['source_id'] in recent_sources, not row['unread'], -row['novelty'], index,
        )

    # Expensive overlap comparisons are only needed to break relevance ties.
    score = itemgetter(1)
    for _, items in groupby(sorted(ranking, key=score, reverse=True), score):
        tied = list(items)
        yield from (sorted(tied, key=secondary) if len(tied) > 1 else tied)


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
