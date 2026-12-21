"""Vector backend contract, independent of numpy, torch or any service."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from collections.abc import Sequence, Mapping


@dataclass(frozen=True)
class VectorRecord:
    id: str
    vector: Sequence[float]
    metadata: Mapping = field(default_factory=dict)


@dataclass(frozen=True)
class VectorHit:
    id: str
    score: float
    metadata: Mapping = field(default_factory=dict)


class VectorStore(ABC):
    @property
    @abstractmethod
    def model_id(self) -> str: ...

    @property
    @abstractmethod
    def dimension(self) -> int: ...

    @property
    @abstractmethod
    def metric(self) -> str: ...

    @abstractmethod
    def get(self, id: str) -> Sequence[float] | None:
        """Return a copy of a stored vector or None (content cache lookup)."""

    @abstractmethod
    def upsert(self, records: Sequence[VectorRecord]) -> None: ...

    @abstractmethod
    def search(self, vector: Sequence[float], top_k: int, *, filters: Mapping | None = None) -> list[VectorHit]:
        """Ranked descending similarity; filters use exact metadata equality."""

    @abstractmethod
    def delete(self, ids: Sequence[str]) -> None: ...

    @abstractmethod
    def persist(self) -> None: ...
