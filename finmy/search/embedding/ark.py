"""Text-only semantic memory using Ark's multimodal embedding endpoint."""
import math
import os
import time

import httpx

from .base import EmbeddingProvider
from . import ARK_MODEL, ARK_DIMENSIONS
from ..errors import SearchConfigurationError, EmbeddingUnavailable, api_configuration_error


ENDPOINT = 'https://ark.cn-beijing.volces.com/api/v3/embeddings/multimodal'
CORPUS_INSTRUCTION = 'Instruction:Compress the text into one word.\nQuery:'
QUERY_TEMPLATE = 'Target_modality: text.\nInstruction:{}\nQuery:'


class ArkEmbedding(EmbeddingProvider):
    # A list of content parts describes one sample to Ark.
    request_batch_size = 1

    def __init__(self, *, dimensions=ARK_DIMENSIONS, timeout=120, trace=None):
        if type(dimensions) is not int or dimensions not in (1024, 2048):
            raise ValueError('Ark embedding dimensions must be 1024 or 2048')
        self._dimension = dimensions
        self.timeout = timeout
        self.trace = trace

    @property
    def model_id(self):
        # Changing the endpoint, encoding or role templates requires a new namespace.
        return f'ark:{ARK_MODEL}-cn-beijing-text-v1-{self.dimension}'

    @property
    def dimension(self):
        return self._dimension

    def _one(self, text, instructions):
        # Two retries in addition to the initial request. Each attempt is traced
        # separately so usage is never hidden or charged as a model decision.
        for attempt in range(1, 4):
            try:
                return self._attempt(text, instructions, attempt)
            except EmbeddingUnavailable:
                if attempt == 3:
                    raise
                delay = (2, 5)[attempt - 1]
                if self.trace is not None:
                    self.trace(dict(action='embedding_retry', attempt=attempt,
                                    next_attempt=attempt + 1, delay_seconds=delay))
                time.sleep(delay)

    def _attempt(self, text, instructions, attempt):
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Ark embedding requires a nonempty text')
        key = os.environ.get('ARK_API_KEY', '').strip()
        if not key:
            raise SearchConfigurationError('Set ARK_API_KEY before starting Ark embedding.')
        body = dict(model=ARK_MODEL, input=[dict(type='text', text=text)], instructions=instructions,
                    dimensions=self.dimension, encoding_format='float')
        started = time.monotonic()
        event = dict(action='embedding_batch', provider='ark', model=ARK_MODEL, dimensions=self.dimension,
                     count=1, status='failed', attempt=attempt)
        try:
            response = httpx.post(ENDPOINT, json=body, timeout=self.timeout,
                                  headers={'Authorization': 'Bearer ' + key})
            event['http_status'] = response.status_code
            response.raise_for_status()
            result = response.json()
            usage = result.get('usage') if isinstance(result, dict) else None
            if isinstance(usage, dict):
                tokens = usage.get('prompt_tokens', usage.get('total_tokens'))
                if type(tokens) is int and tokens >= 0:
                    event['input_tokens'] = tokens
            if not isinstance(result, dict) or result.get('model') != ARK_MODEL:
                raise ValueError('Ark returned an unexpected embedding model')
            data = result.get('data')
            vector = data.get('embedding') if isinstance(data, dict) else None
            if (not isinstance(vector, list) or len(vector) != self.dimension or not any(vector)
                    or not all(type(n) in (int, float) and math.isfinite(n) for n in vector)):
                raise ValueError('Ark returned an invalid dense embedding')
            event['status'] = 'success'
            return vector
        except httpx.HTTPStatusError as exc:
            error = api_configuration_error(exc, 'Ark embedding')
            if error is not None:
                raise error from None
            raise RuntimeError(f'Ark embedding request failed (HTTP {response.status_code})') from None
        except httpx.RequestError as exc:
            raise EmbeddingUnavailable(f'Ark embedding request failed ({type(exc).__name__})') from None
        finally:
            if self.trace is not None:
                self.trace({**event, 'duration_seconds': round(time.monotonic() - started, 3)})

    def embed_documents(self, texts):
        return [self._one(text, CORPUS_INSTRUCTION) for text in texts]

    def embed_queries(self, queries, *, instruction=None):
        instructions = QUERY_TEMPLATE.format(instruction or 'Retrieve relevant event research records.')
        return [self._one(text, instructions) for text in queries]
