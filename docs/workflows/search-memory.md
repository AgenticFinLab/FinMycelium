# Search working memory

The research agent reads a working view of the persisted `SearchState` and versioned source texts. A question can span several decisions and sources. The working view keeps the active question and recent originals available, with recall limited to earlier records in the same task. Evidence decisions and the final handoff use the persisted positions. See the [person Event search design](../person-epg/search/0-overview.md).

## Layers

- **Hot:** fixed task/scope and tool constraints, current feedback, resource counters, lightweight source and fact indices, selected active details, recent/related operations and the existing budgeted original previews. A question-driven research workspace uses the tiered view. A small state without that workspace can keep the full view when it fits.
- **Warm:** logical fact, source, evidence and accepted-operation registries backed by `run.json`. Fact recall IDs derive from the exact question (old IDs resolve through `replaces`); evidence IDs derive from original source/version/block/start/end, grouping all annotations at that location; history IDs address accepted operations. Source IDs are unchanged. Indices show total and visible counts; hidden detail is not missing evidence.
- **Cold:** versioned documents, raw acquisitions, the append-only event log, traces and checkpoints on disk. Search receipts and model traces reference compressed content in `raw_blobs/`. The latest handoff files are hard links to one revision. See [offline replay and storage](../person-epg/search/4-execution-and-workbench.md#离线重建某轮记忆).

On each decision the projection uses the current authoritative state, including after resume. It reserves the existing original-preview allowance before budgeting memory. `WORKING_TARGET=80000` is a soft serialized character target including the system prompt and original allowance; `max_model_context_chars` remains the hard ceiling. It is not a token guarantee. Current task and required feedback are not discarded to meet the soft target. Extremely small configured windows or oversized mandatory input can still hit the hard limit. When even light indices cannot all fit, the view explicitly reports partial indices and prioritizes current/queued sources and unresolved checks. The whole persisted queue survives; only visible source carriers can receive queued originals in that call.

## Recall

When `memory_view` is shown, the research phase permits a read-only JSON action on this task's records:

```json
{"action":"recall","type":"fact","ids":["Q-..."]}
```

`type` accepts `fact`, `source`, `evidence`, `history`, `direction`, `path` and `gain`. Choose `ids` (1–8) for direct lookup or `query` for ranked retrieval. Omit both to browse. With structural memory enabled, query recall combines exact matches and BM25 with optional dense retrieval. Hosted embeddings can make a separate API request. Only automatic retrieval uses direct links to the active direction. See [how to check ranking and injection](../person-epg/search/4-execution-and-workbench.md#44-按决策核对轨迹). For another page repeat the selector and pass `next_cursor` as `cursor`. Records exceeding one page are recoverable as exact serialized JSON fragments. Cursor fingerprints reject changed records instead of returning ambiguous offsets. Source and evidence memory returns saved metadata and coordinates, not a new document read. Continue to use `read_source` for original passages. The model must use exact saved questions and the existing schema for `fact_checks` updates; memory IDs are not `fact_ids` or citation IDs.

Recall is governed by the existing pending-evidence gate and is prohibited during reserved finalization. A recall action uses one existing model decision and no search/read-source budget. It does not assert new evidence gain; repeated recalls can trigger the existing no-progress stop. The last actual search/read query remains the retrieval focus, not a memory lookup query. The system automatically restores relevant fact/source details and related operation hints without an additional model call.

## Stagnation-triggered context reset and lightweight reflexion

For new v2 question-driven, substantive-gain, tiered-memory searches, the repository profile enables `research_direction.context_reset: reflexion`. After three consecutive substantive no-gain reviews, offer one task-level reorientation within the ordinary decision call. Use the original task and open-question frontier rather than the previous local query for that projection. Compress recent attempts into a short factual navigation history and suspend optional old-query semantic recall and automatic cached-original previews for the reset decision. Keep queued and pending originals, review obligations, supported facts, errors and explicit recall feedback. All durable records remain authoritative.

The optional `strategy_reflection` field is a short explanation of the stall and the next worthwhile route, submitted with the ordinary action. It is saved in `run.json` under `research_resets` and surfaced as bounded strategy notes. It is not evidence, a gain, or a hard constraint. A completed reset decision is recorded once per episode (including a deferred action); an uncompleted request may be retried. Only a genuine subsequent gain permits another episode. Existing hard limits, substantive-stall rules, and finalization take precedence; no counters or budgets are reset. Trace `context_reset_decision` records the actual chosen action, whether it executed, and reflection status. No extra model or embedding request is introduced by the reset mechanism itself.

For paired tests use the same task and model settings, varying only `research_direction.context_reset`: `"off"` (control, quote this YAML string), `reset` (projection only), `reflexion` (projection plus strategy note). Old saved configurations without the field remain off. Inspect the next executed actions and subsequent accepted gains rather than merely whether the model changed its query.

## Configuration and verification

New SearchConfig field `memory_mode` accepts `tiered` (default) or `legacy` (old projection, for controls). Existing checkpoints without this field inherit the new default when loaded; explicitly choose `legacy` to reproduce the old projection. This does not reopen completed runs or reset usage/finalization triggers. Configuration overrides may be supplied in the normal Search eval YAML, for example `memory_mode: legacy` versus `memory_mode: tiered`.

```bash
python -m pytest -q tests/test_search_memory.py tests/test_search_memory_integration.py \
  tests/test_search_presentation_scheduling.py tests/test_search_evidence_commit.py
PYTHONPATH=. python tests/replay_search_memory.py /path/to/eval-.../runs/initial/run.json --research-view
```

The replay reconstructs views over the same frozen saved state, does not invoke providers or a model, and does not modify the checkpoint. `--research-view` ignores the saved finalization trigger for that diagnostic only. It is not a replay of model decisions or a retrieval-quality score. Trace `context_size.memory` records before/after, reserved characters, registry and visible counts. Compare end-to-end with identical task, model, provider, limits and prior patch; measure the fixed 20 facts, 8 actions and 51 Context groups separately, along with termination trigger, presentation/selection, token cost and latency. Multiple runs are needed to distinguish memory effects from search variation.
