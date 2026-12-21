"""Located evidence selection; legacy marginal scoring is kept for frozen replay."""
import re
from .state import digest

ROLES = {'terms', 'personal', 'condition', 'outcome', 'corroboration', 'contradiction', 'context'}


def annotation(item):
    """Optional model judgments; never substitute these fields for original text."""
    result = {}
    if 'fact_ids' in item:
        value = item['fact_ids']
        if (not isinstance(value, list) or not value or len(value) > 32
                or any(not isinstance(x, str) or not x.strip() or len(x) > 120 for x in value)):
            raise ValueError('fact_ids needs 1..32 short nonempty coverage keys')
        result['fact_ids'] = sorted(set(value))
    for key in ('claim_id', 'independence_key'):
        if key in item:
            if not isinstance(item[key], str) or not item[key].strip() or len(item[key]) > 180:
                raise ValueError(key + ' must be a short nonempty semantic key')
            result[key] = item[key]
    if 'evidence_role' in item:
        if item['evidence_role'] not in ROLES:
            raise ValueError('Unknown evidence_role')
        result['evidence_role'] = item['evidence_role']
    return result


def normalized(text):
    return ' '.join(text.split())


def overlap(text, originals):
    """Copied wording lowers candidate priority; it does not prove equivalence."""
    from difflib import SequenceMatcher
    words = re.findall(r'\w+', text.casefold())
    if not words:
        return 0
    return max((max(m.size for m in SequenceMatcher(None, words,
                re.findall(r'\w+', old.casefold()), autojunk=False).get_matching_blocks()) / len(words)
                for old in originals), default=0)


def features(mark, text):
    facts = set(mark.get('fact_ids', []))
    role = mark.get('evidence_role', 'unclassified')
    # Without semantic annotations preserve unique inspected evidence; do not
    # manufacture semantic coverage/independence from shared words or hostnames.
    claim = mark.get('claim_id') or digest(normalized(text))
    keys = facts or {'unclassified'}
    result = {('claim', f, claim, role) for f in keys}
    if role == 'context':
        # Context earns value only for facts not already covered by selected evidence.
        return {('fact', f) for f in facts}
    result |= {('fact', f) for f in facts}
    result |= {('role', f, role) for f in facts if role != 'unclassified'}
    if mark.get('independence_key') and role == 'corroboration':
        result |= {('independent', f, claim, mark['independence_key']) for f in keys}
    # Differing numbers, dates and negation are protected even if the model
    # accidentally assigns the same semantic claim ID to different statements.
    values = tuple(re.findall(r'\b\d[\d.,%/-]*|\b(?:not|never|no|denied|unless)\b', text.casefold()))
    result |= {('qualification', f, claim, values) for f in keys}
    return result


def choose(entries, render, picked, sizes, budget, *, deduplicate=False, support=()):
    candidates = []
    for sid, (_, items) in entries.items():
        for i, w in enumerate(items):
            mark = w['mark']
            keys = features(mark, w['text'])
            # Fact/claim labels guide coverage, but cannot replace a cited answer
            # with another passage carrying the same labels. Only existing marks
            # are eligible; a citation never reads or selects unmarked originals.
            for ref in support:
                if (not isinstance(ref, dict) or ref.get('source_id') != sid
                        or ref.get('version', mark['version']) != mark['version']
                        or any(type(ref.get(k)) is not int for k in ('block','start','end'))
                        or not 0 <= ref['start'] < ref['end']):
                    continue
                for r in w.get('ranges', [mark]):
                    a,z = max(r['start'], ref['start']),min(r['end'], ref['end'])
                    if r['block'] == ref['block'] and a < z:
                        keys.add(('support', sid, mark['version'], r['block'], a, z))
            candidates.append(dict(sid=sid, index=i, mark=mark, text=normalized(w['text']),
                                   features=keys,ranges=w.get('ranges')))
    seen, texts, decisions = set(), set(), []
    remaining = budget
    weights = {'fact': 4, 'claim': 2, 'role': 2, 'independent': 1, 'qualification': 1, 'support': 1}
    while candidates:
        ranked = []
        for c in candidates:
            new = c['features'] - seen
            independent = any(f[0] == 'independent' for f in new)
            # A changed label cannot make identical original text independent.
            gain = 0 if c['text'] in texts and (deduplicate or not independent) else sum(weights[f[0]] for f in new)
            content, _ = render(c['sid'], picked[c['sid']] | {c['index']})
            cost = len(content) - sizes[c['sid']]
            ranked.append((c, gain, cost, new))
        feasible = [r for r in ranked if r[1] > 0 and r[2] <= remaining]
        if not feasible:
            for c, gain, cost, new in ranked:
                decisions.append(dict(passage=c['mark'], status='redundant' if gain == 0 else 'material_limit',
                                      marginal_gain=gain))
            break
        c, gain, cost, new = min(feasible, key=lambda r: (
            not any(f[0] == 'support' for f in r[3]), -r[1], r[2], r[0]['sid'], r[0]['index']))
        picked[c['sid']].add(c['index']); sizes[c['sid']] += cost; remaining -= cost
        seen.update(c['features']); texts.add(c['text']); candidates.remove(c)
        decisions.append(dict(passage=c['mark'], status='retained', marginal_gain=gain,
                              new_facts=sorted(f[1] for f in new if f[0] == 'fact')))
        if c['ranges']:
            decisions[-1].update(selection='target_table_rows',
                delivered_ranges=[{k:r[k] for k in ('block','start','end')} for r in c['ranges']])
    return remaining, decisions


SEMANTIC_POLICY = 'semantic_coverage_v1'
LEGACY_COVERAGE_POLICY = 'marginal_evidence_v1'


FIELDS = ('source_id', 'version', 'block', 'start', 'end')


def location(item):
    if not isinstance(item, dict):
        return None
    sid, version, block, start, end = (item.get(k) for k in FIELDS)
    if (not isinstance(sid, str) or not isinstance(version, str)
            or any(type(v) is not int for v in (block, start, end))
            or block < 0 or not 0 <= start < end):
        return None
    return sid, version, block, start, end


def intersects(a, b):
    return a[:3] == b[:3] and a[3] < b[4] and b[3] < a[4]


def covers(ref, ranges):
    """Complete coverage of one immutable span, including adjacent selections."""
    cursor = ref[3]
    for r in sorted(r for r in ranges if r[:3] == ref[:3]):
        if r[3] > cursor:
            break
        cursor = max(cursor, r[4])
        if cursor >= ref[4]:
            return True
    return False


def substantive_ranges(state):
    """Freeze only located positive gains, not generated descriptions or scores."""
    return [dict(zip(FIELDS, ref))
            for row in state.data.get('substantive_progress', {}).get('history', [])
            for claim in row.get('accepted', [])
            if claim.get('kind') in ('new', 'strengthening')
            for ref in [location(claim)] if ref is not None]


def choose_semantic(entries, render, picked, sizes, budget, *, deduplicate=False, support=(),
           substantive_gains=(), additional_sources=(), original_text=None, core_support=()):
    """Deliver marked evidence, prioritizing citations then substantive gains.

    A proposition-level provenance link alone cannot justify discarding a span.
    Whole-span equivalence must be explicitly reviewed (or be an exact original
    copy), and its representative must actually be delivered. Unreviewed,
    ambiguous, mixed and unsupported-link candidates remain eligible. No model
    calls or fact/claim/role/qualification scoring are performed here.
    """
    def located_ranges(sid, version, ranges):
        return [ref for r in ranges
                for ref in [location(dict(r, source_id=sid, version=version))]
                if ref is not None]

    citations = []
    for ref in support:
        if not isinstance(ref, dict) or ref.get('source_id') not in entries:
            continue
        entry = entries[ref['source_id']][0]
        loc = location(dict(ref, version=ref.get('version', entry['version'])))
        if loc is not None:
            citations.append(loc)
    gains = [ref for row in substantive_gains for ref in [location(row)] if ref is not None]
    core = [ref for row in core_support for ref in [location(row)] if ref is not None]
    candidates = []
    for sid, (entry, items) in entries.items():
        for i, w in enumerate(items):
            mark = w['mark']
            ref = location(mark)
            actual = located_ranges(sid, entry['version'], w.get('ranges', [mark]))
            # The legacy table trimmer may keep only target rows. Never trim
            # a cited or positive-gain subrange out of an otherwise valid mark.
            if w.get('ranges') and ref is not None:
                required = [(*ref[:3], max(ref[3], r[3]), min(ref[4], r[4]))
                            for r in core + citations + gains if intersects(ref, r)]
                if any(not covers(r, actual) for r in required):
                    w['ranges'] = list(w['ranges']) + [dict(block=ref[2], start=ref[3], end=ref[4])]
                    actual = located_ranges(sid, entry['version'], w['ranges'])
            cited = any(intersects(a, b) for a in actual for b in citations)
            essential = any(intersects(a, b) for a in actual for b in core)
            material = any(intersects(a, b) for a in actual for b in gains)
            candidates.append(dict(sid=sid, index=i, mark=mark, ref=ref, actual=actual,
                tier=-1 if essential else 0 if cited else 1 if material else 2, table=w.get('ranges'),
                protected=(essential or cited or material or bool(w.get('ranges'))
                    or mark.get('evidence_role') == 'contradiction'
                    or (mark.get('evidence_role') == 'corroboration' and bool(mark.get('independence_key')))),
                links=[]))

    # Only links for the entire candidate span are actionable. A narrower
    # reviewed claim cannot suppress a longer marked paragraph or table.
    available = [r for c in candidates for r in c['actual']]
    if deduplicate and original_text is not None:
        for link in additional_sources:
            if not isinstance(link, dict) or not isinstance(link.get('gain_id'), str):
                continue
            source, target = location(link.get('source')), location(link.get('representative'))
            if source is None or target is None or source == target or not covers(target, available):
                continue
            match = link.get('match')
            if match != 'exact_original' and not (match == 'reviewed_equivalence'
                    and link.get('whole_span_redundant') is True and link.get('review_id')):
                continue
            # The frozen source versions and exact offsets must still exist.
            a, b = original_text(source), original_text(target)
            if not a or not b or not a.strip() or not b.strip():
                continue
            if match == 'exact_original' and normalized(a) != normalized(b):
                continue
            for c in candidates:
                if not c['protected'] and c['ref'] == source:
                    c['links'].append((target, link))

    remaining = budget - sum(sizes.values())
    delivered = {}
    for sid, (entry, _) in entries.items():
        _, ranges = render(sid, picked[sid])
        delivered[sid] = located_ranges(sid, entry['version'], ranges)

    def is_delivered(ref):
        return covers(ref, delivered.get(ref[0], ()))

    def add(c):
        nonlocal remaining
        sid, i = c['sid'], c['index']
        if i in picked[sid]:
            return True
        content, ranges = render(sid, picked[sid] | {i})
        cost = len(content) - sizes[sid]
        if cost > remaining:
            return False
        picked[sid].add(i)
        sizes[sid] = len(content)
        remaining -= cost
        delivered[sid] = located_ranges(sid, entries[sid][0]['version'], ranges)
        return True

    def representative(c):
        return next((link for target, link in c['links'] if is_delivered(target)), None)

    # Stable, unweighted priority tiers. Defer possible redundant copies until
    # their representatives have had a chance to fit. A missing/over-budget
    # representative never blocks delivery of the original candidate.
    ordered = sorted(candidates, key=lambda c: (c['tier'], c['sid'], c['index']))
    waiting = []
    for c in ordered:
        if c['links'] or not add(c):
            waiting.append(c)
    # Overlapping marks can become affordable after neighboring marks are kept.
    # Retry only while an actual selection is added; no forced budget filling.
    while waiting:
        rest = []
        for c in waiting:
            if representative(c) is not None or not add(c):
                rest.append(c)
        if len(rest) == len(waiting):
            break
        waiting = rest

    decisions = []
    for c in ordered:
        mark = c['mark']
        row = dict(passage=mark, priority=('citation', 'substantive_gain', 'reviewed_original')[c['tier']])
        if c['actual'] and all(is_delivered(r) for r in c['actual']):
            row.update(status='retained')
            if c['table']:
                row.update(selection='target_table_rows', delivered_ranges=[
                    {k:r[k] for k in ('block','start','end')} for r in c['table']])
        else:
            link = representative(c)
            if link is not None:
                row.update(status='redundant', omission_reason='semantic_whole_span_redundant',
                           duplicate_of=link['gain_id'], representative=link['representative'],
                           review_id=link.get('review_id'))
            else:
                row.update(status='material_limit')
        decisions.append(row)
    return remaining, decisions
