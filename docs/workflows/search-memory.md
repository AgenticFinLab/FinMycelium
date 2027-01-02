# Search working memory

The research agent reads a working view of the persisted `SearchState` and versioned source texts. A question can span several decisions and sources. The working view keeps the active question and recent originals available, with recall limited to earlier records in the same task. Evidence decisions and the final handoff use the persisted positions. See the [person Event search design](../person-epg/search/0-overview.md).

## Layers

- **Hot:** fixed task/scope and tool constraints, current feedback, resource counters, lightweight source and fact indices, selected active details, recent/related operations and the existing budgeted original previews. A question-driven research workspace uses the tiered view. A small state without that workspace can keep the full view when it fits.
- **Warm:** logical fact, source, evidence and accepted-operation registries backed by `run.json`. Fact recall IDs derive from the exact question (old IDs resolve through `replaces`); evidence IDs derive from original source/version/block/start/end, grouping all annotations at that location; history IDs address accepted operations. Source IDs are unchanged. Indices show total and visible counts; hidden detail is not missing evidence.
- **Cold:** versioned documents, raw acquisitions, the append-only event log, traces and checkpoints on disk. Search receipts and model traces reference compressed content in `raw_blobs/`. The latest handoff files are hard links to one revision. See [offline replay and storage](../person-epg/search/4-execution-and-workbench.md#离线重建某轮记忆).

On each decision the projection uses the current authoritative state, including after resume. It reserves the existing original-preview allowance before budgeting memory. `WORKING_TARGET=168000` is a soft serialized character target including the system prompt and original allowance; `max_model_context_chars` remains the hard ceiling. It is not a token guarantee. Current task and required feedback are not discarded to meet the soft target. Extremely small configured windows or oversized mandatory input can still hit the hard limit. When even light indices cannot all fit, the view explicitly reports partial indices and prioritizes current/queued sources and unresolved checks. The whole persisted queue survives; only visible source carriers can receive queued originals in that call.

## 哪些记录会改变下一轮判断

**Hot、Warm、Cold 描述的是材料如何存取。能否用来支持事实，还要看它经过了哪一步核验。** 同一段原文可以留在磁盘上，坐标进入证据表，本轮只展示与问题有关的区间。三层共用来源编号和版本。

```mermaid
flowchart LR
    C["Cold · 版本化原件"] -->|预览或按位置读取| H["Hot · 本轮视图"]
    H -->|提交原文判断| G{"逐项校验"}
    G -->|有效记录| W["Warm · 任务记录"]
    G -->|退回原因| F["待修正项"]
    F --> H
    W -->|按问题选取或主动召回| H
    W -->|提交记忆变化| L["Cold · 事件日志"]
    M["模型和工具回执"] -->|另行留存| L
    classDef ink fill:#203B89,stroke:#13285D,color:#FFFFFF
    classDef sun fill:#FFDA65,stroke:#B37A13,color:#17254B
    classDef sky fill:#E8EFFF,stroke:#5574B4,color:#152D64
    class H,W ink
    class G sun
    class C,F,L,M sky
```

[记忆模块](../../finmy/search/memory.py)从当前任务状态生成七类可查询记录。打开一条记录前，先明确想核查什么。

| 需要核查 | 取回哪些记录 | 能据此判断什么 |
| --- | --- | --- |
| 执行经过 | `history`、`direction`、`path` | 查已执行的操作、各方向的尝试和被拒路径。`history` 排除召回动作本身，查完整请求与失败经过要回到原始日志 |
| 事实依据 | `source`、`fact`、`evidence` | 分别查来源、问题状态和保留区间。保留原文时，问题仍可处于待查、缺证或冲突状态 |
| 增益判断 | `gain` | 查哪些内容带来新认识、哪些仍待比较。仅用于解释背景的材料可以保留，无需计为实质增益 |

反思记录 `research_resets` 只在本任务内提供策略提示。操作规则由系统指令和[工作流技能](../person-epg/workflow/0-overview.md#按交付物选择-skill)维护。检索器不会把一次反思自动写成新规则，也不会按人物姓名从另一条事件引入结论。

### 问题改名、来源更新和说法冲突

| 变化 | 如何处理 |
| --- | --- |
| 问题改名或合并 | 在事实检查中用 `replaces` 指向旧问题。原编号仍能召回现记录，独立的必答问题必须分别核验 |
| 同一来源更新正文 | 保留原版本和段落坐标。核验旧引文时读引用所指的版本。新版本要重新检查内容，旧游标不能直接移用 |
| 多份材料说法不一 | 比较行动发生时间、材料发表时间、陈述主体和原文限定条件。无法消解时标记 `conflicting`，按[收尾规则](../person-epg/search/2-research-and-reading.md#23-判断进展与结束)保留分歧 |

后发表的材料可能补足早期经过，也可能只是转述。**检索时间决定操作先后，不能决定哪条说法更可信。** 研究记忆的[混合排序](../person-epg/search/2-research-and-reading.md#研究记忆如何召回)按问题关联和匹配结果分配展示空间。`replaces` 维护的是问题沿革，不会按日期自动裁决冲突。

[证据提交](../../finmy/search/inspection.py) · [问题校验与合并](../../finmy/search/fact_ledger.py) · [范围与争议测试](../../tests/test_search_scope_contract.py)

## 工作上下文怎样装进预算

每轮决策从当前研究状态重新组装视图。程序可以缩短来源列表和操作记录，同时保留原文版本、证据坐标与问题状态。这样无需额外调用模型反复改写摘要，也能在恢复任务后按新问题重新选材。

| 窗口吃紧时 | 本轮保留什么 | 以后如何找回 |
| --- | --- | --- |
| 任务描述与目录重复 | 保留任务原文，仅移除已在规划段完整出现的指定目录字段 | 查任务快照 |
| 来源和事实过多 | 先放轻量索引，活跃事实与引用优先于来源详情。放不下全部索引时标明缺省，优先照顾待展示来源 | 按编号或查询调用 `recall`，长记录可分页 |
| 连续阅读挤掉搜索历史 | 轻量索引之后，优先放入最近三次搜索的原始查询、渠道统计和最近动作，最多提前使用一页召回额度。剩余空间再补详情和相关旧查询 | 通过 `recall` 的 `history` 查看完整操作 |
| 阅读结果过长 | 最新读取的原文可以使用工作视图的剩余空间。按输出预算估算本轮可逐段判断的数量，未展示区间继续排队 | 按版本与位置调用 `read_source`，核对真正展示过的区间 |
| 进入反思或收尾 | 反思时保留错误与显式召回反馈，抑制旧查询的自动预览。收尾时移除普通工具反馈，保留复核诊断 | 查研究记录与[原始事件](../person-epg/search/6-raw-event-log.md) |

**软目标指导取舍，硬上限决定能否发出请求。** 默认 168,000 字符是工作视图的组装目标，包含系统指令和为原文预留的空间。程序可以提前整理，也可为必要内容突破软目标。补入原文和语义复核候选后，再按默认 240,000 字符硬上限核对系统指令与完整用户消息。超限先改用收尾视图，仍超限则停止发送。两者都按字符计算。

**核对开销时分两步看。** 先比较 `context_size.memory` 中的 `base_before_chars` 和 `base_after_chars`，判断本轮基础视图缩短了多少。短任务增加索引后可能略长。再看实际请求上报的输入与缓存命中量。系统指令和任务前缀可以复用，后续状态每轮重组，不能把视图缩减比例直接当作费用降幅。

[视图组装](../../finmy/search/memory.py) · [完整请求检查](../../finmy/search/agent.py) · [原任务与范围保留测试](../../tests/test_search_context_projection.py)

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
