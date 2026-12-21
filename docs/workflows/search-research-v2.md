# Research direction V2 (structural, no embeddings)

Apply after `FinMycelium_research_policies_increment.patch`. No EPG schema,
Builder, Qwen weights, neural dependencies, or additional model stage changes.
Use a fresh eval; saved configs without `version` keep V1.

```yaml
research_direction:
  enabled: true
  version: v2
  decision_policy: true
  source_family: true
  hybrid_memory: true
adaptive_reading: {enabled: true, short_document_max_chars: 6000}
```

Ablation A: `{enabled: true, version: v1}`. B: V2 with decision_policy and
hybrid_memory false. C: V2 decision_policy true, hybrid_memory false. D: all
true. `source_family: false` isolates cross-source family effects. These
switches do not change existing model/search/read/handoff budgets.

## State and execution

* Existing direction attempts remain the authoritative historical ledger. V2
  adds explicit direction and question references to new attempts. Facts keep
  independent statuses and evidence IDs; no automatic question equivalence.
  Path views are derived from attempts across direction IDs, and current
  document versions. Family IDs are derived from members, may evolve, and are
  never evidence identifiers. Full records remain in `run.json`.
* Six-token shingle similarity identifies high-overlap saved bodies. Both >=90%
  containment and >=75% Jaccard (or exact shingle equality) are needed. This is
  conservative near-duplicate detection, not authority or exact version identity.
* Four reviewed no-gain attempts along a related source-family/query path cause
  an admission constraint. Relatedness uses normalized lexical overlap; it is
  not a semantic or fact-equivalence decision. New source/version, valid unread
  cursor, short-body completion or genuinely novel top BM25 match can reopen.
  A query reopening preview checks up to five ranked windows and requires
  lexical coverage plus an unseen discriminating term/number or unique sibling
  text. It is not a proof that the question was answered. This heuristic can
  miss paraphrases and overgroup unrelated questions; inspect before tuning.
* Every research context contains a compact workspace with unresolved and
  supported linked questions, exhausted paths and candidate alternatives derived
  from existing state. No evaluation answers are injected. A model may offer an
  optional flat `fallback_action` alongside its normal top-level action:

```json
{"action":"read_source","source":"<source_id>","direction_id":"<R-id>","question_id":"<Q-id>","query":"original query","fallback_action":{"action":"search","query":"another query","gap":"why existing evidence is insufficient"},"passage_exclusions":{}}
```

  The existing review gate commits once before choice; fallback cannot contain
  evidence decisions or another fallback. Only one validated research operation
  executes. Actual operation is recorded in the accepted action history, while
  the original proposal remains in the raw response trace. After five rejected
  decisions, reserve the ordinary finalization flow with `research_path_stall`;
  cannot claim supported/completeness from this stop. Existing global no-progress
  and hard budgets still apply. A successful admissible research operation
  resets the separate rejection count; unrelated evidence review does not.

## Retrieval contracts

`embedding/base.py` and `vector_store/base.py` define contracts only. The
retriever package provides exact grep, existing BM25 via `rank_blocks`, explicit
ID links and rank-fused hybrid retrieval. No model provider, vector backend,
embedding cache, dense retrieval, clustering or semantic equivalence is active.
`memory.py` uses hybrid retrieval for query recall and tiered working-set
selection (facts/sources), preserving existing ID recall, pagination, source
versions, original presentation rules and context ceilings. Evidence recall
can match the exact saved marked original; returned metadata remains metadata,
not newly presented evidence. Existing cached-original BM25 and Adaptive Reading
are unchanged. Full-source grep/dense evidence acquisition is not implemented.

## Validation

Run `python -m pytest -q tests/test_search_research_v2.py tests/test_search_research_v2_integration.py tests/test_search_research_policies.py tests/test_search_research_policies_integration.py tests/test_search_memory.py tests/test_search_memory_integration.py` in the full repository. Compare actual delivered originals, not just fact ledger status. Track rejection rates, fallback execution, path share, reopened paths, and the fixed evidence rubric. Single-run latency is confounded by provider and model timing.
