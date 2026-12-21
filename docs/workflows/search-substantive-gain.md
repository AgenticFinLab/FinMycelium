# Substantive gain and reliable finish

The search profile opts into `research_direction.substantive_gain: true` with direction V2. Older saved configurations retain their original behavior. The existing model-call budget, adaptive reader, evidence validation and Builder input contract remain in place. Classification uses the existing model requests.

Each ordinary decision can include `information_gain`, a list of `{kind, detail, source_id, version, block, start, end}` alongside the existing evidence review. `kind` is `new`, `strengthening` or `redundant`. A classification does not itself retain evidence. Only a positive claim grounded in kept, presented originals can reset substantive stagnation. Original coordinate union and conservative text-copy checks reject repeats; semantic usefulness remains a model judgment.

### Presentation and classification

* Tool results awaiting first presentation stay in the existing reading queue. Normal and emergency handoffs store leftover coordinates, count and character total under `selection.json` → `presentation`. The research gaps list stays separate. Shown passages still require selection or exclusion.
* A kept original can receive `information_gain` in the same response. Remaining ranges enter `substantive_progress.unclassified_ranges`. Each normal request, including finish, offers up to four complete originals in queue order where space permits. Clipped candidates cost no attempt. Only the final request determines the offered coordinates.
* A parsed decision with a recognized action settles each offer independently, before execution of the next tool. Accepted classifications and referrals to semantic review cover the union of their ranges within one source, version and block. Skipped or invalid portions move to `deferred_ranges` with their coordinates, reason, call and attempt count. Deferral preserves the mark and earns no gain. Re-reading and re-marking leave it deferred. A later explicit `information_gain` can still classify it.
* Idle timeouts, transport failures, malformed JSON and unknown actions allow one further send per item. The normal retry or next decision carries it. A second failure defers it. Configuration and permission errors, unsent previews and budget limits consume no item attempts. A saved `pending_action` reuses the paid offer. Old checkpoints infer no previous attempts. With OCR reference synchronization installed, remapped queue rows retain their retry and deferral history.

Only actual offers on valid decisions count toward `pending_rounds` since the last gain. Skipping a batch counts as one no-gain decision. New semantic review work can wait for its first comparison, and outstanding comparisons shown again can use the review window. Queue length alone never suspends or resets the streak. Six settled no-gain decisions or eight review opportunities without gain trigger bounded source recovery. Recovery has one six-model-call window, at most one alternative search and three reads per case, all within the existing search, read-source and model limits. Neither a new query nor resume renews those allowances. See [scope and recovery](search-scope-recovery.md).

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
