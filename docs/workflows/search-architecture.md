# Search 的十个模块

从 [agent.run_agent](../../finmy/search/agent.py) 读一次决策。所有模块共享同一份 [SearchState](../../finmy/search/state.py)，仍由单个进程写入。下表按职责划分代码，同一轮可能多次经过其中一个模块。

| 模块 | 从哪里读起 | 负责的判断或数据 |
| --- | --- | --- |
| 运行循环 | [agent](../../finmy/search/agent.py) · [model_transport](../../finmy/search/model_transport.py) | 何时扣模型预算、发起请求、保存 `pending_action`、回滚和续跑 |
| 研究规划 | [question_plan](../../finmy/search/question_plan.py) · [research_direction](../../finmy/search/research_direction.py) | 问题别名、暂缓与重开、方向身份、开放问题排序、`next_research_steps` |
| 研究策略 | [decision_policy](../../finmy/search/decision_policy.py) · [research_path](../../finmy/search/research_path.py) · [source_recovery](../../finmy/search/source_recovery.py) · [stopping](../../finmy/search/stopping.py) | 主备动作准入、重复路径、补救窗口与收尾优先级 |
| 上下文与记忆 | [working_context](../../finmy/search/working_context.py) · [memory](../../finmy/search/memory.py) · [context_excerpts](../../finmy/search/context_excerpts.py) | 按预算选择索引与详情，给待审原文留空间，支持按 ID 召回 |
| 检索和阅读 | [retrieval](../../finmy/search/retrieval.py) · [source_reading](../../finmy/search/source_reading.py) | 在缓存上建立候选集、排序和分配预览，按查询或游标读取固定版本 |
| 证据管理 | [inspection](../../finmy/search/inspection.py) · [fact_ledger](../../finmy/search/fact_ledger.py) · [review](../../finmy/search/review.py) | 按来源、版本、正文块和区间核验原文，合并事实检查，复核引用是否交付 |
| 进展与归因 | [progress](../../finmy/search/progress.py) · [research_gain](../../finmy/search/research_gain.py) · [attempt_ledger](../../finmy/search/attempt_ledger.py) | 分开记录操作进展和实质收益，把迟到的收益归回最早符合条件的读取 |
| 工具执行 | [dispatch](../../finmy/search/dispatch.py) · [tools](../../finmy/search/tools.py) · [providers](../../finmy/search/providers.py) · [sources](../../finmy/search/sources.py) | 校验与执行动作，处理服务差异、缓存、抓取和原件版本 |
| 最终交付 | [finish_action](../../finmy/search/finish_action.py) · [handoff_manifest](../../finmy/search/handoff_manifest.py) · [handoff](../../finmy/search/handoff.py) | 检查能否结束，冻结完整材料，再按 Builder 预算生成输入和选择记录 |
| 可观测性 | [raw_log](../../finmy/search/raw_log.py) · [trace_store](../../finmy/search/trace_store.py) · [token_ledger](../../finmy/search/token_ledger.py) | 保存请求、响应和工具结果，提交记忆差量，验证事件链并分摊用量 |

## 一轮研究的先后关系

1. **恢复优先。** 有 `pending_action` 时复用已经付费的决策。没有待执行动作才组装上下文。系统指令在 [prompt](../../finmy/search/prompt.py)，消息顺序和动作解析在 [protocol](../../finmy/search/protocol.py)。字符预算按实际序列化后的文本计算。
2. **先审上一轮材料。** 保存模型动作后，`dispatch.execute` 提交证据、处理问题暂缓、判定收益并归因。已展示但尚未处理的区间可以推迟新操作。此时记下反馈，不能把未执行的操作写成成功尝试。
3. **再执行一步。** v2 先检查主动作和模型给出的备选动作，最多执行一个。执行结果决定路径记录、来源补救和操作进展。一次决策完成后由 `raw_log.commit` 提交记忆。执行中嵌入服务不可用时恢复动作前的状态，保留待执行决策。
4. **交付时再验一次。** 例如，捐赠承诺和实际付款可以有不同的支持区间。检查问题是否得到支持时看 `fact_checks`，检查哪段原文真正进入 Builder 时看 `selection.json` 和 `builder_input.json`。若材料因预算被省略，可从 `complete_material.json` 核对原选择。

## 预算与停止

[任务配置](../../configs/search.yml) 控制模型调用、渠道请求、读取来源数和字符预算。续跑使用保存的配置。新任务的仓库配置与直接实例化 `SearchConfig()` 的默认值有区别。

[policy_limits](../../finmy/search/policy_limits.py) 集中存放算法阈值。连续 3 次无操作进展的提示与 3 次无实质收益后的 Reflexion 各自计数。方向暂缓和路径耗尽各用 4 次，连续拒绝为 5 次。实质收益模式下连续 6 次无收益或待审计数达到 8 次会触发停滞判断。关闭实质收益时才使用连续 6 次无阅读进展的判断。

`stopping.evaluate` 依次检查已存触发原因、模型预算预留、实质收益停滞、动作拒绝、阅读停滞和上下文限制。软停止仍可因已有补救步骤或可继续的待审判断而暂缓。补救窗口最多跨 6 次模型调用，仍受总预算约束。收尾预留按总模型预算的四分之一向下取整，最少 1 次、最多 2 次。

## 如何验证等效

在仓库根目录运行。第二条命令需要同级的原版工作树与本地任务归档。

```bash
python -m pytest -q tests/test_search_*equivalence.py
python tests/replay_search_archives.py ../baseline . cases/*.zip
```

回归测试用固定时钟、离线渠道和事先写好的模型响应，检查逐轮请求、记忆提交、断点恢复和交付。归档对照逐条校验并重建 `runs/initial` 里的已提交记忆，利用缓存原件重新生成上下文。它关闭联网、嵌入请求和残缺正文补抓，不复现在线模型决策。可加 `--limit 3` 先核对每份归档的前三次提交。

一般 Search 断点沿用原有字段和读写方式。源码变动会更新代码指纹，包含指纹的事件链标识也会变化。[补充检索](../../finmy/person_epg/event/supplement_search.py) 会拒绝与保存版本指纹不同的实现。需要继续这类任务时，应保留原版本工作树。
