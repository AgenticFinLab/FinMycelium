# 2 · 检索原文，确认交接

1. **执行 Search。** 在已保存的任务中核对本次配置，允许外部调用后启动。围绕事件经过和焦点人物的具体行动搜索、打开来源、按需续读。对每个问题记录支持区间、说话者、冲突或缺口。[检索器设计](../person-event-searcher/0-overview.md)

   | 新任务的仓库默认值 | 实际口径 |
   | --- | --- |
   | Ark DeepSeek V4.1 Flash，high，API JSON | 单次最多 16,384 输出 tokens，累计 96 次模型请求 |
   | 百度 / 博查 / Exa 各返回至多 3 / 3 / 5 条 | 三家合计 30 次搜索请求。最多读 40 个来源，单次 16,000 字符，决策上下文 180,000 字符 |
   | BM25、分层 v2 记忆、自适应阅读、`reflexion` | 连续三次无实质增量时，在常规决策内重看原问题。Ark 向量 2,048 维，0.65 触发候选比较，另可选本地 Qwen3 或关闭 |

   设置页保存的工作区偏好和单次任务覆盖会影响新任务。恢复时查看该任务自己的快照。[仓库参数](../../configs/search.yml) · [参数、覆盖与计量](../person-event-searcher/4-execution-and-workbench.md)

2. **核对交付正文。** 在「资料与交接」读实际样本。程序冻结来源版本，按 `semantic_coverage_v1` 在 `entity_attribute_windows_v2` 中优先保留引文与实质增量，再用 `source_context_v2` 补同源上下文，总计最多 **90,000 字符**，含来源头和省略标记。在 `selection.json` 查核心取舍和 `sample_ranges`，沿位置回到冻结原文。问答可成组保留，支持某项事实仍须指向实际答句。[选材与交接](../person-event-searcher/3-evidence-and-handoff.md)
3. **决定能否交给 Builder。** 有缺口时，核对缺了哪项行动、归属或背景，必要时补查或重做检索。应急交接需单看 `research_complete=false` 和未处置区间。空包无法构建。材料可用时，填确认人并「确认并收录检索材料」，或在检索任务中检查并保存人物构建任务。[工作台交接](../workflows/catalog-collection.md)
4. **辨认三个输入文件。** Search 运行里的 `builder_input.json` 是此次组装。事件 `search/builder-input.json` 是适配后确认的输入，同目录有 `sources.csv`、`manifest.json` 和 `search-summary.md`。Builder 运行里的 `input.json` 是该图实际使用的输入，含原文 `samples`、`person_event` 和 `source_registry`。开启构建期补搜后须以运行的生效版本审核。[输入协议](../person-event-builder/1-input-and-facts.md) · [开始构建](3-build-and-visualize.md)
