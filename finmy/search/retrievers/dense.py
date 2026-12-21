"""Dense candidates via the existing retrieval interface; never evidence judgments."""
from .base import Retriever, RetrievalHit, eligible


class DenseRetriever(Retriever):
    def __init__(self, records, session, *, instruction=None, candidate_limit=12):
        self.records = tuple(records)
        self.session, self.instruction, self.candidate_limit = session, instruction, candidate_limit

    def retrieve(self, query):
        records = eligible(self.records, query)
        if not records or not query.text.strip():
            return []
        hits = self.session.rank_many(records, [query.text], instruction=self.instruction,
                                      top_k=min(query.top_k,self.candidate_limit))[0]
        lookup = {r.id:r for r in records}
        return [RetrievalHit(lookup[h.id], h.score, ('dense',)) for h in hits]
