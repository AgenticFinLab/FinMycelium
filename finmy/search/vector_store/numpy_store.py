"""Exact cosine index with optional atomic, non-pickle local persistence."""
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from .base import VectorStore, VectorRecord, VectorHit


class NumPyVectorStore(VectorStore):
    def __init__(self, model_id, dimension, path=None):
        import numpy as np
        if type(dimension) is not int or dimension < 1:
            raise ValueError('Invalid vector dimension')
        self.np = np
        self._model_id, self._dimension = model_id, dimension
        self.path = Path(path) if path is not None else None
        self._rows = {}
        self.dirty = False
        if self.path is not None and self.path.exists():
            self._restore()

    @property
    def model_id(self): return self._model_id
    @property
    def dimension(self): return self._dimension
    @property
    def metric(self): return 'cosine'

    def _vector(self, value):
        v = self.np.asarray(value, dtype=self.np.float32)
        if v.shape != (self.dimension,) or not self.np.isfinite(v).all():
            raise ValueError('Invalid vector shape or nonfinite values')
        norm = float(self.np.linalg.norm(v))
        if not self.np.isfinite(norm) or norm <= 0:
            raise ValueError('Invalid zero/nonfinite vector norm')
        return v / norm

    def get(self, id):
        row = self._rows.get(id)
        return None if row is None else row.vector.copy()

    def upsert(self, records):
        pending = {}
        for r in records:
            if not isinstance(r.id, str) or not r.id:
                raise ValueError('Vector ID must be nonempty text')
            metadata = dict(r.metadata)
            json.dumps(metadata, allow_nan=False)  # safe persistence only
            pending[r.id] = VectorRecord(r.id, self._vector(r.vector), metadata)
        self._rows.update(pending)
        self.dirty |= bool(pending)

    def search(self, vector, top_k, *, filters=None):
        if type(top_k) is not int or top_k < 1:
            raise ValueError('top_k must be positive')
        q = self._vector(vector)
        rows = [r for r in self._rows.values() if all(r.metadata.get(k)==v for k,v in (filters or {}).items())]
        if not rows:
            return []
        scores = self.np.clip(self.np.stack([r.vector for r in rows]) @ q, -1, 1)
        order = sorted(range(len(rows)), key=lambda i:(-float(scores[i]), rows[i].id))[:top_k]
        return [VectorHit(rows[i].id, float(scores[i]), dict(rows[i].metadata)) for i in order]

    def delete(self, ids):
        for key in ids:
            if key in self._rows:
                del self._rows[key]; self.dirty = True

    def _restore(self):
        with self.np.load(self.path, allow_pickle=False) as data:
            header = json.loads(str(data['manifest'].item()))
            if (header['schema'], header['model_id'], header['dimension'], header['metric']) != (
                    1, self.model_id, self.dimension, self.metric):
                raise ValueError('Vector cache is incompatible with the embedding model')
            rows = header['records']; vectors = data['vectors']
            if vectors.shape != (len(rows), self.dimension) or len({r['id'] for r in rows}) != len(rows):
                raise ValueError('Invalid vector cache manifest')
            self.upsert([VectorRecord(r['id'], v, r['metadata']) for r,v in zip(rows,vectors)])
            self.dirty = False

    def persist(self):
        if self.path is None or not self.dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        rows = list(self._rows.values())
        manifest = dict(schema=1, model_id=self.model_id, dimension=self.dimension, metric=self.metric,
                        records=[dict(id=r.id,metadata=dict(r.metadata)) for r in rows])
        matrix = self.np.stack([r.vector for r in rows]) if rows else self.np.empty((0,self.dimension), dtype=self.np.float32)
        temp = None
        try:
            with NamedTemporaryFile(dir=self.path.parent, suffix='.npz', delete=False) as f:
                temp = Path(f.name)
                self.np.savez(f, manifest=json.dumps(manifest, ensure_ascii=False), vectors=matrix)
            os.replace(temp, self.path)
            self.dirty = False
        finally:
            if temp is not None and temp.exists(): temp.unlink()
