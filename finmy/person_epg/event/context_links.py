"""Find existing Context worth checking against an Action's cited passages."""
from collections import Counter, defaultdict
from itertools import zip_longest

from .grouping import terms


def _content_citations(record, fields):
    citations = set()
    for support in record.get('support', []):
        target = support.get('target', '/')
        if target == '' or target.removeprefix('/').split('/', 1)[0] in fields:
            citations.update(support['evidence_ids'])
    return citations


def shared_passage_leads(indexes, action_ids):
    """Yield evidence for inspection. Co-citation alone cannot establish an association."""
    by_passage = defaultdict(list)
    for cid, context in indexes['contexts'].items():
        for eid in _content_citations(context, ('description',)):
            if indexes['evidence'].get(eid, {}).get('location_status') == 'matched':
                by_passage[eid].append(cid)

    for aid in action_ids:
        action = indexes['actions'][aid]
        phase = indexes['phases'].get(action.get('phase_id'), {})
        # A Phase reference was already considered, including an explicit exception.
        attached = {r['context_id'] for r in phase.get('baseline_context_refs', [])}
        attached.update(r['context_id'] for r in action.get('delta_context_refs', []))
        matches = defaultdict(list)
        for eid in sorted(_content_citations(action, ('name', 'description', 'actor', 'object'))):
            for cid in by_passage.get(eid, ()):
                if cid not in attached:
                    matches[cid].append(eid)
        for cid in sorted(matches):
            yield dict(action_id=aid, context_id=cid, evidence_ids=matches[cid])


def review_candidates(indexes, action_ids, cross_source_limit=4):
    """Nominate pairs for reading; each endpoint must have a located content quote."""
    actions, contexts, evidence = (indexes[key] for key in ('actions', 'contexts', 'evidence'))
    names = {word for entity in indexes['entities'].values()
             for name in [entity['name'], *entity.get('aliases', [])] for word in terms(name)}

    def matter(record):
        text = ' '.join((record.get('name', ''), record.get('description', ''), record.get('object', {}).get('description', '')))
        return {word for word in terms(text) - names if not word.isdecimal()}

    def located(record, fields):
        return sorted(eid for eid in _content_citations(record, fields)
                      if evidence.get(eid, {}).get('location_status') == 'matched')

    context_terms = {cid: matter(c) for cid, c in contexts.items()}
    action_terms = {aid: matter(a) for aid, a in actions.items()}
    frequency = Counter(w for words in (*context_terms.values(), *action_terms.values()) for w in words)
    frequent = max(2, (len(contexts) + len(actions)) // 5)
    by_sample, by_term = defaultdict(list), defaultdict(set)
    context_quotes = {}
    quote_terms = {}

    def passage_terms(eid):
        if eid not in quote_terms:
            quote_terms[eid] = terms(evidence[eid]['quote'])
        return quote_terms[eid]

    for cid, context in contexts.items():
        ids = located(context, ('description',))
        context_quotes[cid] = ids
        for eid in ids:
            passage = evidence[eid]
            by_sample[passage['sample_id']].append((cid, eid))
        if ids:
            for word in context_terms[cid]:
                if frequency[word] <= frequent:
                    by_term[word].add(cid)

    def candidates_for(aid):
        action = actions[aid]
        phase = indexes['phases'].get(action.get('phase_id'), {})
        attached = {r['context_id'] for r in [*phase.get('baseline_context_refs', []),
                                              *action.get('delta_context_refs', [])]}
        quotes = located(action, ('name', 'description', 'actor', 'object'))
        ranked = {}

        def offer(cid, rank, cue, action_eid, context_eid):
            item = (rank, action_eid, context_eid, cue)
            if cid not in attached and (cid not in ranked or item < ranked[cid]):
                ranked[cid] = item

        for aeid in quotes:
            a = evidence[aeid]
            for cid, ceid in by_sample[a['sample_id']]:
                c = evidence[ceid]
                if aeid == ceid:
                    offer(cid, (0, 0), 'shared_passage', aeid, ceid)
                elif a['source_id'] == c['source_id']:
                    gap = max(a['start'], c['start']) - min(a['end'], c['end'])
                    if gap <= 400:
                        offer(cid, (1 if gap <= 0 else 3, max(gap, 0)), 'nearby_passages', aeid, ceid)

        # An attributed explanation can be explicit in the quote and absent from the Action title.
        action_words = action_terms[aid]
        quoted = set().union(*(passage_terms(eid) for eid in quotes))
        overlaps = defaultdict(set)
        for word in action_words | quoted:
            for cid in by_term.get(word, ()):
                overlaps[cid].add(word)
        others = set(action.get('object', {}).get('entity_refs', [])) - indexes.get('person', {}).keys()
        for cid, shared in overlaps.items():
            if cid in attached:
                continue
            same_party = bool(others.intersection(contexts[cid].get('entity_refs', ())))
            for ceid in context_quotes[cid]:
                for aeid in quotes:
                    if evidence[aeid]['source_id'] == evidence[ceid]['source_id']:
                        continue
                    anchors = shared & passage_terms(aeid) & passage_terms(ceid)
                    described = shared & action_words
                    if not (len(anchors) >= 2 or (anchors and same_party) or len(described) >= 3):
                        continue
                    score = sum(1 / frequency[w] for w in sorted(anchors)) + sum(
                        1 / frequency[w] for w in sorted(described))
                    offer(cid, (2, -score), 'cross_source_matter', aeid, ceid)
        cross_source_count = 0
        for cid, (_, aeid, ceid, cue) in sorted(ranked.items(), key=lambda x: (x[1][0], x[0])):
            if cue == 'cross_source_matter':
                if cross_source_count >= cross_source_limit:
                    continue
                cross_source_count += 1
            yield dict(action_id=aid, context_id=cid, cue=cue, description=contexts[cid]['description'],
                       action_evidence_id=aeid, evidence_ids=[ceid])

    # Rotate owners so an early, well-documented Action cannot consume every opportunity.
    owners = [list(candidates_for(aid)) for aid in action_ids]
    for shared_first in (True, False):
        queues = [[lead for lead in leads if (lead['cue'] == 'shared_passage') == shared_first]
                  for leads in owners]
        for turn in zip_longest(*queues):
            yield from (lead for lead in turn if lead is not None)
