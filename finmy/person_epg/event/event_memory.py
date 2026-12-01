"""Read-only history for one source passage or one assigned consolidation group."""
from collections import Counter
import re

from .grouping import terms
from .schema import COLLECTION_IDS


FACT_COLLECTIONS = ('actions', 'contexts', 'relation_candidates')


def _words(text):
    words = terms(text)
    for run in re.findall(r'[\u3400-\u9fff]+', text):
        words.discard(run)
        words.update(run[i:i + 2] for i in range(len(run) - 1))
    return words


def extraction_leads(indexes, body, top_k):
    """Prefer exact overlap, then distinctive matter in the same passage. Entity names alone never qualify."""
    evidence = indexes['evidence']
    overlap = {eid for eid, e in evidence.items()
               if e['sample_id'] == body.get('sample_id') and e['start'] is not None and e['end'] is not None
               and max(e['start'], body.get('start', 0)) < min(e['end'], body.get('end', 0))}
    aliases = {oid: [name.casefold() for name in [e['name'], *e.get('aliases', [])] if name.strip()]
               for oid, e in indexes['entities'].items()}
    names = {w for variants in aliases.values() for name in variants for w in _words(name)}
    passages = []
    for line in re.split(r'[\n。！？]+|(?<=[.!?])\s+', body.get('text', '').casefold()):
        if line.strip():
            parties = {oid for oid, variants in aliases.items()
                       if any(len(name) >= 2 and name in line for name in variants)}
            passages.append((_words(line) - names, parties))
    vocabulary = {}
    quotes = {}
    for collection in FACT_COLLECTIONS:
        for oid, row in indexes[collection].items():
            ref = (collection, oid)
            quotes[ref] = {eid for s in row.get('support', []) for eid in s['evidence_ids']}
            matter = ' '.join((row.get('name', ''), row.get('description', ''), row.get('object', {}).get('description', '')))
            vocabulary[ref] = _words(matter) - names
            # An English record may describe a passage originally reported in another script.
            for eid in quotes[ref]:
                original = evidence.get(eid, {}).get('quote', '')
                if re.search(r'[\u3400-\u9fff]', original):
                    vocabulary[ref].update(_words(original) - names)
    frequency = Counter(w for words in vocabulary.values() for w in words)
    local, ranked = [], {c: [] for c in FACT_COLLECTIONS}
    for ref, words in vocabulary.items():
        if overlap & quotes[ref]:
            local.append(ref)
            continue
        best = 0
        record = indexes[ref[0]][ref[1]]
        parties = set(record.get('entity_refs', [])) | set(record.get('object', {}).get('entity_refs', []))
        time = record.get('time', {})
        years = {str(time[k])[:4] for k in ('start', 'end') if time.get(k)}
        for passage, mentions in passages:
            shared = words & passage
            anchored = bool(parties & mentions or years & passage)
            specific = [w for w in shared if not w.isdecimal()]
            if specific and (len(shared) >= 2 or (anchored and any(frequency[w] == 1 for w in specific))):
                best = max(best, (1 + .25 * anchored) * sum(1 / frequency[w] for w in sorted(shared)))
        if best:
            ranked[ref[0]].append((-best, ref))
    # Interleave record types so repeated accounts of one kind cannot crowd out all others.
    groups = [sorted(rows)[:top_k] for rows in ranked.values()]
    leads = [rows[i][1] for i in range(top_k) for rows in groups if i < len(rows)]
    return local + leads, sorted(overlap)


def memory_directory(package, refs, *, role, correction=False, preview=80):
    """Keep stable IDs for lookup. The citation directory covers just the records in play."""
    result = {}
    for collection in ('entities', *FACT_COLLECTIONS, 'stages', 'phases'):
        key = COLLECTION_IDS[collection]
        entries = []
        for record in package.get(collection, ()):
            local = (collection, record[key]) in refs
            if not local and (correction or (role == 'extraction' and collection in ('contexts', 'relation_candidates'))):
                continue
            entry = {key: record[key]}
            if preview:
                if collection == 'entities':
                    entry.update((k, record[k]) for k in ('name', 'type', 'aliases') if k in record)
                elif 'name' in record:
                    entry['name'] = record['name']
                elif collection == 'relation_candidates':
                    entry.update((k, record.get(k)) for k in ('from_action_id', 'to_action_id', 'type'))
                elif record.get('description'):
                    entry['description_preview'] = record['description'][:preview]
            entries.append(entry)
        result[collection] = entries
    result['evidence_index'] = [
        {k: e[k] for k in ('evidence_id', 'sample_id', 'source_id', 'start', 'end')}
        for e in package.get('evidence', ()) if ('evidence', e['evidence_id']) in refs]
    result['sources'] = [{k: s.get(k) for k in ('source_id', 'title', 'published_at')}
                         for s in package.get('sources', ()) if ('sources', s['source_id']) in refs]
    return result
