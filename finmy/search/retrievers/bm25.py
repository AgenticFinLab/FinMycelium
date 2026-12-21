from .base import Retriever, RetrievalHit, eligible


class BM25Retriever(Retriever):
    def __init__(self, records):
        self.records = tuple(records)

    def retrieve(self, query):
        from ..budget import rank_blocks
        records = eligible(self.records, query)
        rows = rank_blocks({'blocks':list(range(len(records)))},
                           {'blocks':[{'text':r.text} for r in records]}, [query.text])
        return [RetrievalHit(records[i], score, ('bm25',)) for i,score in
                (rows[0]['ranking'][:query.top_k] if rows else [])]
