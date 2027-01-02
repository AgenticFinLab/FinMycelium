"""Explicit links and lexical retrieval over existing memory, not new facts."""
from hashlib import sha256

from .retrievers.base import RetrievalRecord, RetrievalQuery
from .retrievers.grep import GrepRetriever
from .retrievers.bm25 import BM25Retriever
from .retrievers.direct import DirectLinkRetriever
from .retrievers.hybrid import HybridRetriever


def enabled(state):
    return getattr(state.config, 'research_direction', {}).get('version') == 'v2' and getattr(state.config,'research_direction',{}).get('hybrid_memory',True) and state.config.research_direction.get('enabled',False)


def links(data, rid):
    from .memory import fact_memory_id, evidence_memory_id
    row = data.get('research_directions', {}).get(rid, {})
    questions = set(row.get('questions', []))
    checks = [c for c in data.get('fact_checks', []) if questions & {c['question'], *c.get('replaces',[])}]
    evidence = []
    for c in checks:
        for e in c.get('evidence', []):
            if all(k in e for k in ('source_id','version','block','start','end')):
                evidence.append(evidence_memory_id(e))
    return {'fact':[fact_memory_id(c['question']) for c in checks],
            'evidence':list(dict.fromkeys(evidence)),
            'source':list(dict.fromkeys(a['source_id'] for a in row.get('attempts',[]) if a.get('source_id')))}


def _retrieval_records(state, kind, records):
    """Attach each evidence span to the original from its own source version."""
    from .memory import _searchable
    rows = []
    docs = {}
    for mid, record in records.items():
        metadata = {'kind': kind}
        text = _searchable(kind, record)
        if kind == 'evidence':
            from .sources import SourceStore
            location = record['location']
            sid, version = location['source_id'], location['version']
            key = (sid, version)
            if key not in docs:
                docs[key] = SourceStore(state).document(sid, version)
            original = docs[key]['blocks'][location['block']]['text'][location['start']:location['end']]
            text = original + '\n' + text
            metadata.update(location)
        elif kind == 'source':
            metadata.update(source_id=mid, version=record.get('version'))
        rows.append(RetrievalRecord(mid, text, metadata))
    return rows


def rank(state, kind, records, query, *, linked=True):
    rows = _retrieval_records(state, kind, records)
    direct = links(state.data,state.data.get('active_research_direction')).get(kind,[]) if linked else []
    components = [DirectLinkRetriever(rows),GrepRetriever(rows),BM25Retriever(rows)]
    trace = getattr(state, '_rank_trace', None)
    channels = dict(direct=[], grep=[], bm25=[], dense=None) if trace is not None else None
    from . import semantic_memory
    if semantic_memory.enabled(state,'memory') and query.strip() and rows:
        from .retrievers.dense import DenseRetriever
        request = RetrievalQuery(query,max(1,len(rows)),linked_ids=direct)
        dense = semantic_memory.measured(state,'memory_'+kind,
            lambda session:DenseRetriever(rows,session).retrieve(request))
        if dense is not None:
            # Fuse precomputed dense hits with existing lexical/link hits.
            # The same candidate ranking and budget machinery remain authoritative.
            class RankedDense:
                def retrieve(self, query): return dense
            components.append(RankedDense())
            if channels is not None:
                channels['dense'] = []
    retriever = HybridRetriever(components)
    # Recall pagination must not silently truncate matched records. Auto recall
    # later applies its own small detail and context budgets.
    hits = retriever.retrieve(RetrievalQuery(query, max(1,len(rows)),linked_ids=direct), channels=channels)
    if trace is not None:
        trace.append(dict(kind=kind, mode='auto' if linked else 'explicit',
                          query_sha256=sha256(query.encode('utf-8')).hexdigest(), channels=channels,
                          fused=[dict(id=h.record.id, rank=i, rrf=h.score, methods=list(h.methods))
                                 for i, h in enumerate(hits[:10], 1)]))
    return [h.record.id for h in hits]
