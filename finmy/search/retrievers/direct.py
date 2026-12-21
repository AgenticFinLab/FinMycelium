from .base import Retriever, RetrievalHit, eligible


class DirectLinkRetriever(Retriever):
    def __init__(self, records):
        self.records = tuple(records)

    def retrieve(self, query):
        by_id = {r.id:r for r in eligible(self.records,query)}
        return [RetrievalHit(by_id[i], 1., ('direct',)) for i in dict.fromkeys(query.linked_ids)
                if i in by_id][:query.top_k]
