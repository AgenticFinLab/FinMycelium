from collections import defaultdict
from .base import Retriever, RetrievalHit


class HybridRetriever(Retriever):
    def __init__(self, retrievers):
        self.retrievers = tuple(retrievers)

    def retrieve(self, query, *, channels=None):
        scores, methods, records = defaultdict(float), defaultdict(set), {}
        for retriever in self.retrievers:
            for rank, hit in enumerate(retriever.retrieve(query), 1):
                key = hit.record.id
                if channels is not None and rank <= 10:
                    for method in hit.methods:
                        channels[method].append(dict(id=key, rank=rank))
                scores[key] += 1 / (60 + rank)
                methods[key].update(hit.methods)
                records[key] = hit.record
        # Exact or explicit links survive lexical top-k crowding; rank fusion
        # scores are not comparable to evidence quality or fact correctness.
        order = sorted(scores,key=lambda k:(not bool(methods[k] & {'direct','grep'}),-scores[k],k))
        return [RetrievalHit(records[k],scores[k],tuple(sorted(methods[k]))) for k in order[:query.top_k]]
