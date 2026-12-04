"""Spend remaining handoff characters on located context from frozen, inspected sources."""
from collections import defaultdict
from dataclasses import dataclass, replace
from heapq import heappop, heappush
import re

from .budget import rank_blocks, refers_to_previous, tokens
from .coverage import normalized
from .evidence import closed_sentences, sentence_bounds
from .handoff_units import readable_units, structural_boundary
from .inspection import excluded_ranges
from .reading import unread_ranges
from .retrieval import metadata_conflict
from .sources import SourceStore
from .state import digest
from .topic import POLICY, contains, heading, noise

FIRST_REVISION = 'source_context_v1'
REVISION = 'source_context_v2'
# Occupies the same two characters as a paragraph separator, even at a tight ceiling.
GAP = '…\n'
QUALIFIER = re.compile(r'\b(?:unless|except|only if|provided that|subject to|however|although|not|never|without|according to)\b|除非|仅当|尚未|并非|据.{1,12}称', re.I)
ACTION = re.compile(r'\b(?:said|told|asked|responded|explained|indicated|intended|because|agreed|decided|refused|afterwards|as a result)\b|表示|回应|决定|因而|随后|拒绝', re.I)
OTHER_MATTER = re.compile(r'\b(?:a different|an unrelated|an entirely separate)\b|无关的|另一家客户', re.I)
FIELDS = ('block', 'start', 'end')


def frozen_settings(state, complete, *, revision=None):
    revision = revision or state.data.get('handoff_context_revision', REVISION)
    if revision not in (FIRST_REVISION, REVISION) or complete['budget_policy'] != POLICY:
        raise ValueError('Unknown handoff context revision or incompatible core policy')
    exclusions = {}
    for entry in complete['selected']:
        sid, version = entry['source_id'], entry['version']
        values = excluded_ranges(state, sid, version)
        if values:
            exclusions[sid] = [dict((k, r[k]) for k in FIELDS) for r in values]
    return dict(revision=revision, exclusions=exclusions,
                constraints=state.data['task'].get('retrieval_constraints', {}),
                publication_start=state.config.publication_start, publication_end=state.config.publication_end)


def revised_manifest(state, complete, *, revision=REVISION):
    """Explicitly derive a successor from a historical manifest. Never edit its run."""
    from .handoff import materialize_complete
    materialize_complete(state, complete)
    if revision not in (FIRST_REVISION, REVISION) or complete.get('budget_policy') != POLICY:
        raise ValueError('Unknown handoff context revision or incompatible core policy')
    previous = complete.get('context_selection')
    if previous:
        if previous['revision'] == revision:
            return complete
        if (previous['revision'], revision) != (FIRST_REVISION, REVISION):
            raise ValueError('Unsupported context revision transition')
        settings = dict(previous, revision=revision)
    else:
        settings = frozen_settings(state, complete, revision=revision)
    successor = dict(complete, parent_complete_id=complete['complete_id'],
                     context_selection=settings)
    del successor['complete_id']
    successor['complete_id'] = digest(successor)
    return successor


def merge(spans):
    out = []
    for b, a, z in sorted(spans):
        if out and out[-1][0] == b and a <= out[-1][2]:
            out[-1] = (b, out[-1][1], max(out[-1][2], z))
        else:
            out.append((b, a, z))
    return out


def location(span):
    return dict(zip(FIELDS, span))


def render(entry, blocks, spans):
    parts, offsets = [entry['header']], []
    pos = len(parts[0])
    for i, (b, a, z) in enumerate(spans):
        if i:
            last, _, end = spans[i - 1]
            contiguous = b == last + 1 and end == len(blocks[last]['text']) and a == 0
            sep = '\n\n' if contiguous else GAP
            parts.append(sep)
            pos += len(sep)
        parts.append(blocks[b]['text'][a:z])
        offsets.append(dict(block=b, start=a, end=z, sample_start=pos, sample_end=pos + z - a))
        pos += z - a
    return ''.join(parts), offsets


def material_size(entry, spans):
    return len(entry['header']) + sum(z - a for _, a, z in spans) + 2 * (len(spans) - 1) if spans else 0


@dataclass(frozen=True)
class Candidate:
    source: str
    span: tuple
    shorter: tuple | None
    level: int
    score: float
    question: str
    reason: str
    anchor: tuple | None = None
    following: tuple = ()
    end_anchor: tuple | None = None

    @property
    def spans(self):
        return (self.span, *self.following)


def passage(text, terms, side=0):
    """Prefer short originals. A smaller alternative must stand on its own."""
    sentences = [(a, z) for a, z in closed_sentences(text) if tokens(text[a:z].strip('0123456789.)( '))]
    if not sentences:
        return (0, len(text)), None
    if side:
        best = 0 if side > 0 else len(sentences) - 1
    else:
        best = max(range(len(sentences)), key=lambda i: len(terms.intersection(
            tokens(text[sentences[i][0]:sentences[i][1]]))))
    a, z = sentences[best]
    sentence = text[a:z]
    # Keep attribution, a preceding referent, and adjacent qualifications together.
    start, end = a, z
    if best and (refers_to_previous(sentence) or sentence.lstrip().startswith(('"', '“', '「'))):
        start = sentences[best - 1][0]
    if best + 1 < len(sentences) and QUALIFIER.search(text[z:sentences[best + 1][1]]):
        end = sentences[best + 1][1]
    window = (start, end)
    if len(text) > 650:
        return window, None
    # If shortening changes a qualification, keep the whole group or skip it.
    shorter = window if window != (0, len(text)) and not (
        QUALIFIER.search(text[:start]) or QUALIFIER.search(text[end:]) or
        (start == a and (refers_to_previous(sentence) or sentence.lstrip().startswith(('"', '“', '「'))))
    ) else None
    return (0, len(text)), shorter


def navigation(text, *, legacy_wording=False):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    # Tag lists, related-link lists and numeric table footers often lose their
    # HTML structure during extraction. Keep full prose bullet points eligible.
    link_list = len(lines) > 1 and all(
        re.match(r'^[-*•]\s+', line) and not re.search(r'[.!?。！？][”"]?$', line) for line in lines)
    return (link_list or bool(re.match(r'^\s*(?:\$\s*[\d,.]+\s+){2,}', text))
            or (legacy_wording and bool(re.search(
                r'\bis a leading (?:global|international).{0,70}\b(?:firm|company|services)\b', text, re.I))))


def candidates(entry, doc, core, complete, blocked):
    sid, version = entry['source_id'], entry['version']
    settings, plan = complete['context_selection'], complete['retrieval_plan']
    if not core or sid in complete.get('source_review', {}).get('partial_exclusions', {}):
        return
    blocks = doc['blocks']
    names = plan['entities'] + plan.get('focal_people', [])
    names += [p.split()[-1] for p in plan.get('focal_people', []) if len(p.split()) > 1]
    name_terms = set(tokens(' '.join(names)))
    queries = list(plan['facets'])
    queries += [r['query'] for r in complete.get('reading_queries', [])
                if r['source_id'] == sid and r['version'] == version]
    queries += [r['question'] for r in complete.get('fact_checks', []) if sid in r['source_ids']]
    queries = list(dict.fromkeys(q for q in queries if q.strip())) or complete.get('scope_queries', [])
    topic_terms = set(tokens(' '.join(plan['facets'])))
    sections, eligible, named, term_sets = {}, set(), set(), {}
    section = -1
    allowed = set(entry['blocks'])
    use_units = settings['revision'] == REVISION
    header_lines = {normalized(line) for line in entry['header'].splitlines() if line.strip()} if use_units else set()
    for b, block in enumerate(blocks):
        if (heading(block) or re.match(r'^\s*#{1,6}\s+', block['text'])
                or (use_units and structural_boundary(block['text']))):
            section = b
            continue
        text = block['text']
        excluded = any(contains(text, n) for n in plan['excluded_entities'])
        pipe_table = text.strip().startswith('|') and text.strip().endswith('|') if use_units else '|' in text
        if (b not in allowed or noise(text) or (use_units and normalized(text) in header_lines)
                or navigation(text, legacy_wording=not use_units)
                or block.get('cells') or block.get('table') is not None or pipe_table
                or (OTHER_MATTER.search(text) and not any(contains(text, n) for n in plan.get('focal_people', [])))
                or (excluded and not any(contains(text, n) for n in plan['entities']))):
            continue
        metadata = {**doc.get('metadata', {}).get('evidence_scope', {}), **block.get('evidence_scope', {})}
        if metadata_conflict(settings['constraints'], metadata, settings['publication_start'], settings['publication_end']):
            continue
        eligible.add(b)
        sections[b] = section
        term_sets[b] = set(tokens(text))
        if any(contains(text, n) for n in names):
            named.add(b)

    anchor_questions = {anchor:next((m.get('reason') for m in complete['priority_passages']
                        if m['source_id'] == sid and m['version'] == version and m['block'] == anchor[0]
                        and m['start'] < anchor[2] and m['end'] > anchor[1] and m.get('reason')), '') or sid
                        for anchor in core}
    exchanges = {}
    if use_units:
        questions = {a:q if q != sid else None for a, q in anchor_questions.items()}
        units, exchanges = readable_units(blocks, sections, named, topic_terms, name_terms, core, blocked, questions)
        for unit in units:
            yield Candidate(sid, unit.spans[0], None, unit.priority, 1, anchor_questions[unit.anchor],
                            unit.reason, unit.anchor, unit.spans[1:], unit.end_anchor)

    def with_exchange(candidate):
        # Keep an identified question and its answer together, including on a BM25 hit.
        if candidate.span[0] not in exchanges:
            yield candidate
        elif turns := exchanges[candidate.span[0]]:
            yield replace(candidate, span=turns[0], following=turns[1:], shorter=None)

    # Explanatory neighbours extend only the original core, never an extension.
    for anchor in core:
        b, a, z = anchor
        if b not in eligible:
            continue
        text = blocks[b]['text']
        key = anchor_questions[anchor]
        left, right = sentence_bounds(blocks[b], a, z)
        if (left, right) != (a, z):
            yield Candidate(sid, (b, left, right), None, 0, 1, key, 'complete_sentence', anchor)
        for n in (b - 1, b + 1):
            if n not in eligible or sections[n] != sections[b]:
                continue
            other = blocks[n]['text']
            follows_reference = refers_to_previous(text[a:z] if n < b else other)
            qualification = QUALIFIER.search(other) and (n in named or term_sets[n] & topic_terms or follows_reference)
            shared_terms = term_sets[n].intersection(term_sets[b]) - name_terms
            relevance = bool(term_sets[n] & topic_terms) or (n in named and (ACTION.search(other) or shared_terms))
            if not (follows_reference or qualification or relevance):
                continue
            level = 0 if follows_reference or qualification else (1 if ACTION.search(other) else 2)
            span, short = passage(other, topic_terms, n - b)
            yield from with_exchange(Candidate(sid, (n, *span), (n, *short) if short else None,
                                               level, 1, key, 'neighbour', anchor))

    # Rank questions within each source. A remote passage needs an event or focal-person
    # cue and a substantive question term. A whole annual report is not an entity alias.
    rows = rank_blocks(dict(blocks=sorted(eligible)), doc, queries, focused=True,
                       min_relative_score=0.5, query_coverage=True)
    core_blocks = {b for b, _, _ in core}
    for row in rows:
        ranking = row['ranking']
        terms = set(tokens(row['query']))
        if row['query'] not in plan['facets']:
            terms -= name_terms
        for b, score in ranking:
            if b in core_blocks:
                continue  # A hit on the core sentence cannot qualify its unmarked paragraph tail.
            adjacent_name = any(n in named and sections[n] == sections[b] for n in (b - 1, b + 1))
            if not terms.intersection(term_sets[b]) or not (b in named or (
                    adjacent_name and refers_to_previous(blocks[b]['text']))):
                continue
            text = blocks[b]['text']
            span, short = passage(text, terms)
            yield from with_exchange(Candidate(sid, (b, *span), (b, *short) if short else None, 1,
                                               score / ranking[0][1], row['query'], 'question_match'))


def expand(state, complete, payload, allocation, budget):
    """Add context after marginal selection, charging the final rendered characters."""
    settings = complete['context_selection']
    if settings['revision'] not in (FIRST_REVISION, REVISION):
        raise ValueError('Unknown handoff context revision')
    core_chars = allocation['material_chars']
    report = dict(revision=settings['revision'], core_chars=core_chars, added_chars=0, decisions=[])
    allocation = dict(allocation, context_expansion=report)
    if not payload['samples']:
        return payload, allocation

    store = SourceStore(state)
    entries = {e['source_id']:e for e in complete['selected']}
    docs = {sid:store.document(sid, e['version']) for sid, e in entries.items()}
    core = {sid:[] for sid in entries}
    for row in allocation['selected']:
        core[row['source_id']] = [tuple(r[k] for k in FIELDS) for r in row['ranges']]
    picked = {sid:list(spans) for sid, spans in core.items()}
    sizes = {sid:material_size(entries[sid], spans) for sid, spans in core.items()}
    if sum(sizes.values()) != core_chars:
        raise ValueError('Inconsistent v2 core material length')
    seen = {normalized(docs[sid]['blocks'][b]['text'][a:z]) for sid in entries for b, a, z in core[sid]}
    blocked = {sid:list(settings['exclusions'].get(sid, [])) for sid in entries}
    for decision in allocation.get('priority_decisions', []):
        mark = decision['passage']
        # A confirmed whole-span omission must not be undone by expansion,
        # including a context-role mark. Historical marginal decisions keep
        # their existing behavior; only newly added ranges are blocked below.
        if (decision['status'] == 'material_limit'
                or (decision['status'] == 'redundant'
                    and (decision.get('omission_reason') == 'semantic_whole_span_redundant'
                         or mark.get('evidence_role') != 'context'))):
            blocked[mark['source_id']].append(mark)
    by_span = {}
    for sid, entry in entries.items():
        for c in candidates(entry, docs[sid], core[sid], complete, blocked[sid]):
            key = (sid, c.spans)
            if key not in by_span or (c.level, -c.score) < (by_span[key].level, -by_span[key].score):
                by_span[key] = c

    # Within a tier, give each question a turn before its next passage.
    queues = defaultdict(list)
    for c in by_span.values():
        queues[c.level, c.question].append(c)
    covered_questions = {check['question'] for check in complete.get('fact_checks', [])
                         if check['status'] == 'supported' and check.get('evidence')
                         and all(isinstance(ref, dict) and isinstance(ref.get('source_id'), str)
                                 and all(type(ref.get(k)) is int for k in FIELDS)
                                 and ref.get('version', complete['source_versions'].get(ref['source_id']))
                                     == complete['source_versions'].get(ref['source_id'])
                                 and any(b == ref['block'] and a <= ref['start'] and z >= ref['end']
                                         for b, a, z in core.get(ref.get('source_id'), ()))
                                 for ref in check['evidence'])}
    remaining = budget - core_chars
    for level in sorted({c.level for c in by_span.values()}):
        heap = []
        for (tier, question), queue in queues.items():
            if tier == level:
                queue.sort(key=lambda c: (-c.score, c.source, c.span))
                heappush(heap, (int(question in covered_questions), -queue[0].score, question, 0))
        while heap:
            turns, _, question, i = heappop(heap)
            queue = queues[level, question]
            c = queue[i]
            sid = c.source
            status = 'redundant'
            proposals = (c.spans, (c.shorter,)) if c.shorter else (c.spans,)
            for group in proposals:
                old = [location(r) for r in picked[sid]]
                new = [(b, lo, hi) for b, a, z in group for lo, hi in unread_ranges(b, a, z, old)]
                if not new:
                    break
                if any(x['block'] == b and x['start'] < hi and x['end'] > lo
                       for b, lo, hi in new for x in blocked[sid]):
                    status = 'excluded'
                    continue
                wordforms = {normalized(docs[sid]['blocks'][b]['text'][a:z]) for b, a, z in group}
                if wordforms <= seen:
                    continue
                spans = merge([*picked[sid], *group])
                size = material_size(entries[sid], spans)
                cost = size - sizes[sid]
                if cost > remaining:
                    status = 'material_limit'
                    continue
                remaining -= cost
                sizes[sid], picked[sid] = size, spans
                seen.update(wordforms)
                turns += 1
                status = 'retained'
                break
            if status in ('retained', 'material_limit') or (c.following and status == 'excluded'):
                reported = group if status == 'retained' else c.spans
                decision = dict(source_id=sid, version=entries[sid]['version'], reason=c.reason,
                                status=status, question=question, **location(reported[0]))
                if len(reported) > 1:
                    decision['ranges'] = [location(span) for span in reported]
                if c.anchor:
                    decision['anchor'] = location(c.anchor)
                if c.end_anchor:
                    decision['end_anchor'] = location(c.end_anchor)
                report['decisions'].append(decision)
            if i + 1 < len(queue):
                heappush(heap, (turns, -queue[i+1].score, question, i + 1))

    selected, samples, omitted = [], [], []
    for sid, entry in entries.items():
        spans, blocks = picked[sid], docs[sid]['blocks']
        ranges = [location(r) for r in spans]
        if spans:
            content, offsets = render(entry, blocks, spans)
            if len(content) != sizes[sid]:
                raise ValueError('Inconsistent rendered character count')
            selected.append(dict(source_id=sid, version=entry['version'], ranges=ranges, sample_ranges=offsets,
                                 core_ranges=[location(r) for r in core[sid]], blocks=sorted({r[0] for r in spans}),
                                 material_chars=len(content)))
            samples.append(dict(sample_id=sid+'-document', raw_data_id=sid, content=content))
        missing = [dict(block=b, start=a, end=z) for b in entry['blocks']
                   for a, z in unread_ranges(b, 0, len(blocks[b]['text']), ranges)]
        if missing:
            omitted.append(dict(source_id=sid, blocks=sorted({r['block'] for r in missing}), ranges=missing,
                                omission_reason='outside_selected_ranges', retained_in_complete=True))
    total = sum(sizes.values())
    report['added_chars'] = total - core_chars
    allocation.update(selected=selected, omitted=omitted, material_chars=total, unused_chars=remaining)
    return dict(payload, samples=samples), allocation
