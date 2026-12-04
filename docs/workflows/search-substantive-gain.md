# Substantive gain and reliable finish

The search profile opts into `research_direction.substantive_gain: true` with direction V2. Older saved configurations retain their original behavior. The existing model-call budget, adaptive reader, evidence validation and Builder input contract remain in place. No batch, embedding model or extra model call is introduced.

Each ordinary decision can include `information_gain`, a list of `{kind, detail, source_id, version, block, start, end}` alongside the existing evidence review. `kind` is `new`, `strengthening` or `redundant`. A classification does not itself retain evidence. Only a positive claim grounded in a newly kept, presented original can reset substantive stagnation. Original coordinate union and conservative text-copy checks reject repeats; model judgment of semantic usefulness is still a proxy, not verified truth. Unclassified marks remain retained but are not credited. Operational progress is recorded separately. Six reviewed decisions without substantive gain enter finalization, with at most two additional review decisions when originals remain outstanding. The existing maximum model-call budget remains the hard backstop.

Path rejections retain their cumulative counts across unrelated actions. Existing path guards still allow genuinely new locations or versions. The workspace projects Goal, Progress and Frontier under the existing memory budget. Full direction histories, rejection ledger (`recall` type `path`) and reviewed gain records (`recall` type `gain`) stay in persistent state. Finalization projects unresolved rather than all supported fact details. A compact finish can omit source IDs to inherit kept sources; explicit selections are still supported.

If finalization is truncated or model/context budget is exhausted, emergency handoff uses only current validated presented marks, merging overlapping intervals and applying the existing material limit. It records unresolved and undecided originals, delivery issues, omissions, `handoff_mode: emergency` and `research_complete: false`. It uses existing terminal status names for runner compatibility. No automatic handoff on user pause or configuration failure. Integrity mismatch fails closed.

The gain streak measures accepted progress in the current search. A search can
exhaust its leads while delivering evidence for most of the event. An unresolved
question is scoped to the sources inspected. Review the final fact checks and
the passages actually delivered when deciding whether to use the handoff.
Evidence references may include the displayed passage ID alongside the exact
coordinates of a quote within it. Both locators must refer to the same original.

Offline recovery of a stopped run (back up the directory first):

```sh
python -m finmy.search.recover --run-dir /path/to/task/runs/initial
```

No model/network call is required. Recovery is restricted to budget/context/finalization failures; it does not override a normal completed handoff. Check `selection.json` for omissions and review flags. Run `python -m pytest -q tests/test_search_substantive_gain.py` and the existing search integration tests before a fresh evaluation. Compare against V2 with the same 80-call ceiling; measure factual/context coverage, actual substantive gain streaks, and stopping reason, not merely fewer calls.
