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

## 两种进展如何影响收尾

**新材料能推动阅读，却未必改变已有判断。** 因此要把同一 `decision_call` 下的两条记录放在一起看。它们都含有 `consecutive_no_gain`，但清零条件不同。

| 轨迹事件 | 什么算进展 | 对下一轮的影响 |
| --- | --- | --- |
| `research_progress` | 新字符、新来源、新标记、已复核区间或原文版本变化 | 说明执行仍在推进。未启用实质增益策略时，这条记录用于判断阅读停滞 |
| `substantive_progress` | 有已展示且保留的原文支持，新增或加强了既有认识，并通过增益核验 | 默认 v2 策略用它决定何时重新定向、何时考虑收尾 |

默认配置下，连续三次判定无实质增益后，下一次常规决策会从原任务和未解问题重新选择方向。同一段停滞只触发一次。反思随普通动作提交，不额外调用模型，也不清零计数。若已进入收尾，收尾优先。

以下条件分别计数，任一达到都可能改变流程，不能把它们按轮次串成固定步骤。

| 条件 | 处理 |
| --- | --- |
| 连续六次已结算的无实质增益判断 | 触发实质停滞。等待语义复核的轮次可暂缓增加这一计数 |
| 上次有效增益后已有八轮实际提供分类或语义复核机会，仍无增益 | 同样触发实质停滞，避免待审队列无限延长研究 |
| 研究策略连续拒绝五次 | 触发路径停滞。放行并执行研究动作后清零，其他工具错误不计入此项 |

停滞触发后仍要检查[有限补救窗口](search-scope-recovery.md#补救窗口如何消耗)。因停滞进入收尾时，模型声称已有充分支持也不能消除缺口。程序将该轮的 `supported` 结束理由改为 `low_gain`，并记录触发原因。

[执行进展](../../finmy/search/progress.py) · [实质增益](../../finmy/search/research_gain.py) · [反思触发](../../finmy/search/reflexion.py) · [路径拒绝](../../finmy/search/decision_policy.py)
