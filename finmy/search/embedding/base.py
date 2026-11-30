"""Dependency-free embedding contract. No provider is instantiated in this patch."""
from abc import ABC, abstractmethod
from collections.abc import Sequence


class EmbeddingProvider(ABC):
    @property
    @abstractmethod
    def model_id(self) -> str:
        """Immutable model/revision and preprocessing identity for cache compatibility."""

    @property
    @abstractmethod
    def dimension(self) -> int:
        ...

    @abstractmethod
    def embed_documents(self, texts: Sequence[str]) -> Sequence[Sequence[float]]:
        """One finite vector per input, in order."""

    @abstractmethod
    def embed_queries(self, queries: Sequence[str], *, instruction: str | None = None) -> Sequence[Sequence[float]]:
        """Query-specific instruction, independent of document encoding."""
