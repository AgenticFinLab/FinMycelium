"""Shared retrieval contract for task-local memory; hits are not evidence marks."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from collections.abc import Mapping, Sequence


@dataclass(frozen=True)
class RetrievalRecord:
    id: str
    text: str
    metadata: Mapping = field(default_factory=dict)


@dataclass(frozen=True)
class RetrievalQuery:
    text: str = ''
    top_k: int = 20
    filters: Mapping = field(default_factory=dict)
    linked_ids: Sequence[str] = ()
    regex: bool = False


@dataclass(frozen=True)
class RetrievalHit:
    record: RetrievalRecord
    score: float
    methods: tuple[str, ...]


class Retriever(ABC):
    @abstractmethod
    def retrieve(self, query: RetrievalQuery) -> list[RetrievalHit]: ...


def eligible(records, query):
    if type(query.top_k) is not int or query.top_k < 1:
        raise ValueError('top_k must be positive')
    return [r for r in records if all(r.metadata.get(k) == v for k,v in query.filters.items())]
