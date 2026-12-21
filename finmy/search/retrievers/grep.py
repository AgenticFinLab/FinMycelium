import re
from .base import Retriever, RetrievalHit, eligible


class GrepRetriever(Retriever):
    def __init__(self, records):
        self.records = tuple(records)

    def retrieve(self, query):
        if not query.text:
            return []
        pattern = re.compile(query.text if query.regex else re.escape(query.text), re.I)
        return [RetrievalHit(r, 1., ('grep',)) for r in eligible(self.records,query)
                if pattern.search(r.text)][:query.top_k]
