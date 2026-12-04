# Semantic memory in search

Search can use semantic vectors to retrieve prior research memories, associate research directions and compare candidate facts. BM25 locates cached source passages. The search agent selects original evidence for the Builder.

The repository profile uses Ark Doubao with 2,048 dimensions. Set `research_direction.embedding.enabled` to `false` to work with lexical search alone. Runs saved before the provider setting existed use local Qwen3 when embedding is enabled.

**Local Qwen3** uses `provider: local_qwen`. Install `requirements-embedding.txt` in the existing environment with a compatible PyTorch build and make the model weights available at `model_path`. Paths are relative to the process working directory. The local encoder defaults to CUDA, FP16, batch size 4 and a 2048-token input limit.

**Volcengine Ark** uses `provider: ark`. Enable the model on the Beijing Ark account and configure `ARK_API_KEY`. From the workbench choose **语义向量比较 → 火山方舟**. The repository profile contains these settings.

```yaml
research_direction:
  embedding:
    enabled: true
    provider: ark
    model: doubao-embedding-vision-251215
    dimensions: 2048
```

Ark accepts pure text at `/api/v3/embeddings/multimodal`. Each independent text gets one dense vector. The provider uses separate corpus and query instructions for retrieval. Supported dimensions are 2048 (default) and 1024. Model, dimensions and preprocessing identify the cache. Resume reuses saved vectors, including completed requests before a later failure. A saved task or settings preview makes no request. Ark usage is tracked separately from agent calls and provider searches in the trace and exported summary. [Ark embedding API](https://console.volcengine.com/ark/region%3Acn-beijing/docs/multimodal-vectorization-api)

The model catalogue and retirement notice checked on 2026-12-03 list `251215` for new integrations. `250615` is restricted to existing customers, and the earlier text models have stopped accepting new deployments. The published price for text input is CNY 0.70 per million tokens. [Model catalogue](https://console.volcengine.com/ark/region%3Acn-beijing/docs/model-list) · [Deprecation notice](https://docs.volcengine.com/docs/ark/model-deprecation-notice?lang=zh) · [Pricing](https://console.volcengine.com/ark/region%3Acn-beijing/docs/model-pricing)

## Local Qwen3 diagnostic

```bash
python -m finmy.search.embedding_probe
python -m finmy.search.embedding_probe --run-json /path/to/runs/initial/run.json --call 68
```

The second command compares claims at the requested call to *earlier* accepted gains only; omit `--call` for all historical calls. It reports ranked candidates and scores, not semantic equivalence labels. Use it to calibrate the comparison threshold before production evaluation. Model dependencies and actual GPU capacity must be verified on the target machine.

## Retrieval and storage

A single lazily initialized session per SearchState reuses one provider. Vectors are normalized float32 in the store, exact cosine retrieval over current records. Cached vectors are keyed by model/preprocessing identity, encoding role/instruction and content. The local Qwen3 namespace includes config/tokenizer hashes and shard size/modification times. The Ark namespace records the service, region, pinned model version, text instruction version and dimension. Cache is saved atomically under the run directory, uses no pickle and is rebuildable. Stale record vectors cannot enter a current index. Query and document embeddings use different instructions/cache keys. Disable any feature independently via the nested `research_direction.embedding` options `memory`, `novelty`, `directions`; disable all with `enabled: false`. `on_error: lexical` traces degradation and disables embedding for this invocation; `raise` propagates an error (use preflight for strict evaluation). Do not mix fallback results into a dense experiment without recording the failure.

The existing lexical/direct memory retriever gets a dense candidate list, fused by its existing rank fusion. Gain recall accepts `G-000011-002` (individual proposition) or the existing `G-000011` (entire call ledger). Normal hot-memory projection remains bounded; semantic comparisons are added after evidence presentation selection using the same global context ceiling. Direction association requires high similarity plus lexical anchors and no disjoint explicit years, only when no existing explicit/lexical direction was selected. It does not merge facts, questions, sources, or path identity.

## Substantive gain

The model sees related earlier accepted gain descriptions (with exact evidence refs) for selected upcoming originals and the current research focus. At review time, newly kept located claims are matched against prior accepted claims, including earlier credits in the same response. Near neighbors above the configurable comparison threshold require a material-difference explanation keyed by the relevant gain IDs. A missing comparison defers *credit*, not evidence; the next ordinary decision can classify the same kept coordinates once. Redundant declarations, exact normalized repeated gain descriptions, and existing original-range/verbatim duplicate checks cannot reset the counter. An unresolved deferred gain expires without credit; the existing bounded grace still applies. The originating research read waits for the comparison before attribution. A score is not an entailment judgment: planned vs completed, different times/quantities, source attribution, and genuinely independent evidence may be distinct even at high similarity. The agent is still responsible for the semantic judgment. A false claim can still receive credit if the model asserts a false material distinction; neither cosine nor coordinates are fact verification.

Example additional field on an existing gain item:

```json
{"comparison":{"G-000011-002":"Previous evidence concerned planned delivery; this original confirms actual receipt."}}
```

Compare using the ordinary `information_gain` field; no extra model call, no new action type. Finalization does not introduce new comparison prompts. The 6-review stall threshold, bounded grace, 80-call default and other search resource limits stay unchanged. Whole cached documents are not embedded in this patch; only memory records and selected original excerpts are used.

## Validation

Run `python -m pytest -q tests/test_search_semantic_memory.py tests/test_search_ark_embedding.py tests/test_search_substantive_gain.py` and the existing search integration tests. The offline tests cover the controller, retrieval, Ark request and response formats, interrupted requests and cache reuse. The historical 11/68 gain pair is an evaluation example; no event-specific facts or evaluation answers are used in runtime. For paired experiments keep the existing model/budgets constant: embedding off vs all on; independently turn off novelty, memory, and directions if an effect is observed. Inspect `embedding_session`, `embedding_retrieval`, `embedding_failed`, `semantic_direction_association`, and `substantive_progress` traces. Compare actual original evidence coverage and model calls; verify cached query/record counts and latency. The repository profile uses 0.65 as the trigger for the agent to compare candidate facts. The library fallback uses 0.78. Similarity scores depend on the encoder. Inspect the same decisions and original passages before interpreting an Ark score against the local Qwen3 baseline.
