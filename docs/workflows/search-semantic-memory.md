# Semantic memory (increment after substantive gain)

The existing `EmbeddingProvider`, `VectorStore`, and `Retriever` contracts now have local Qwen3/Sentence Transformers, exact NumPy cosine, and DenseRetriever implementations. There are no downloads at runtime, no extra LLM calls, no new read/search limits, and no change to evidence selection, original coordinates or finalization. Install `requirements-embedding.txt` in the existing environment with a compatible CUDA PyTorch build. Default model path is relative to the process working directory (run from the repo root). Choose the GPU via `CUDA_VISIBLE_DEVICES`. FP16, batch size 4 and 2048 token truncation are initial defaults, not measured hardware capacity. The local model must already exist.

## Preflight / historical diagnostic

```bash
python -m finmy.search.embedding_probe
python -m finmy.search.embedding_probe --run-json /path/to/runs/initial/run.json --call 68
```

The second command compares claims at the requested call to *earlier* accepted gains only; omit `--call` for all historical calls. It reports ranked candidates and scores, not semantic equivalence labels. Use it to calibrate the comparison threshold before production evaluation. Model dependencies and actual GPU capacity must be verified on the target machine.

## Retrieval and storage

A single lazily initialized session per SearchState reuses one provider. Vectors are normalized float32 in the store, exact cosine retrieval over current records. Cached vectors are keyed by model/preprocessing identity, encoding role/instruction and content; an immutable namespace includes small config/tokenizer hashes and shard metadata (size/mtime, not full shard checksums). Cache is saved atomically under the run directory, uses no pickle and is rebuildable. Stale record vectors cannot enter a current index. Query and document embeddings use different instructions/cache keys. Disable any feature independently via the nested `research_direction.embedding` options `memory`, `novelty`, `directions`; disable all with `enabled: false`. `on_error: lexical` traces degradation and disables embedding for this invocation; `raise` propagates an error (use preflight for strict evaluation). Do not mix fallback results into a dense experiment without recording the failure.

The existing lexical/direct memory retriever gets a dense candidate list, fused by its existing rank fusion. Gain recall accepts `G-000011-002` (individual proposition) or the existing `G-000011` (entire call ledger). Normal hot-memory projection remains bounded; semantic comparisons are added after evidence presentation selection using the same global context ceiling. Direction association requires high similarity plus lexical anchors and no disjoint explicit years, only when no existing explicit/lexical direction was selected. It does not merge facts, questions, sources, or path identity.

## Substantive gain

The model sees related earlier accepted gain descriptions (with exact evidence refs) for selected upcoming originals and the current research focus. At review time, newly kept located claims are matched against prior accepted claims, including earlier credits in the same response. Near neighbors above the configurable comparison threshold require a material-difference explanation keyed by the relevant gain IDs. A missing comparison defers *credit*, not evidence; the next ordinary decision can classify the same kept coordinates once. Redundant declarations, exact normalized repeated gain descriptions, and existing original-range/verbatim duplicate checks cannot reset the counter. An unresolved deferred gain expires without credit; the existing bounded grace still applies. The originating research read waits for the comparison before attribution. A score is not an entailment judgment: planned vs completed, different times/quantities, source attribution, and genuinely independent evidence may be distinct even at high similarity. The agent is still responsible for the semantic judgment. A false claim can still receive credit if the model asserts a false material distinction; neither cosine nor coordinates are fact verification.

Example additional field on an existing gain item:

```json
{"comparison":{"G-000011-002":"Previous evidence concerned planned delivery; this original confirms actual receipt."}}
```

Compare using the ordinary `information_gain` field; no extra model call, no new action type. Finalization does not introduce new comparison prompts. The 6-review stall threshold, bounded grace, 80-call default and other search resource limits stay unchanged. Whole cached documents are not embedded in this patch; only memory records and selected original excerpts are used.

## Validation

Run `python -m pytest -q tests/test_search_semantic_memory.py tests/test_search_substantive_gain.py` and the existing search integration tests. Tests use injected deterministic embeddings and test the controller, persistence, and interfaces, not Qwen quality. The historical 11/68 gain pair is an evaluation example; no event-specific facts or evaluation answers are used in runtime. For paired experiments keep the existing model/budgets constant: embedding off vs all on; independently turn off novelty, memory, and directions if an effect is observed. Inspect `embedding_session`, `embedding_retrieval`, `embedding_failed`, `semantic_direction_association`, and `substantive_progress` traces. Compare actual original evidence coverage and model calls; verify cached query/record counts and latency. The comparison threshold .78 and conservative direction threshold .85 are provisional and require local calibration.
