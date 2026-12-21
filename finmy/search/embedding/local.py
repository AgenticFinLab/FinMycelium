"""Offline Qwen3 embedding provider. Import ML dependencies only when used."""
import hashlib
import json
from pathlib import Path
from .base import EmbeddingProvider


class LocalQwenEmbedding(EmbeddingProvider):
    def __init__(self, model_path, *, device='cuda', dtype='float16', batch_size=4, max_length=2048):
        self.path = Path(model_path).expanduser().resolve()
        self.device, self.dtype = device, dtype
        self.batch_size, self.max_length = batch_size, max_length
        self._model = None
        if not self.path.is_dir():
            raise FileNotFoundError(f'Local embedding model not found: {self.path}')
        config = json.loads((self.path / 'config.json').read_text(encoding='utf-8'))
        self._dimension = int(config['hidden_size'])
        # A model revision is part of the vector space identity. Hash small
        # model/tokenizer files, and include shard size/mtime (not 15 GB of reads).
        files = []
        for p in sorted(self.path.rglob('*')):
            if not p.is_file() or '.cache' in p.relative_to(self.path).parts:
                continue
            if p.suffix == '.safetensors':
                st = p.stat()
                files.append((str(p.relative_to(self.path)), st.st_size, st.st_mtime_ns))
            elif p.suffix in ('.json', '.txt', '.model'):
                files.append((str(p.relative_to(self.path)), hashlib.sha256(p.read_bytes()).hexdigest()))
        identity = ['qwen3-st-last-token-v1', str(self.path), files, self._dimension, dtype, max_length]
        self._model_id = 'qwen3-local:' + hashlib.sha256(json.dumps(identity).encode()).hexdigest()

    @property
    def model_id(self):
        return self._model_id

    @property
    def dimension(self):
        return self._dimension

    def _load(self):
        if self._model is None:
            import torch
            from sentence_transformers import SentenceTransformer
            self._model = SentenceTransformer(str(self.path), device=self.device,
                local_files_only=True, trust_remote_code=False,
                model_kwargs={'torch_dtype': getattr(torch, self.dtype)},
                tokenizer_kwargs={'padding_side': 'left'})
            self._model.max_seq_length = self.max_length
            self._model.eval()
        return self._model

    def _encode(self, texts, prompt):
        if not texts:
            import numpy as np
            return np.empty((0, self.dimension), dtype=np.float32)
        # Passing prompt explicitly prevents a configured default query prompt
        # from accidentally being used for documents.
        return self._load().encode(list(texts), prompt=prompt,
            batch_size=self.batch_size, normalize_embeddings=True,
            convert_to_numpy=True, show_progress_bar=False)

    def embed_documents(self, texts):
        return self._encode(texts, '')

    def embed_queries(self, queries, *, instruction=None):
        instruction = instruction or 'Given a research question, retrieve relevant evidence and prior research memories.'
        return self._encode(queries, f'Instruct: {instruction}\nQuery: ')
