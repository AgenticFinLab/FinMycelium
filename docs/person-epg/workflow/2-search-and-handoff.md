# 2 · 检索原文，确认交接

1. **执行 Search。** 在已保存的任务中核对本次配置，允许外部调用后启动。围绕事件经过和焦点人物的具体行动搜索、打开来源、按需续读。对每个问题记录支持区间、说话者、冲突或缺口。[检索器设计](../search/0-overview.md)

   | 新任务的仓库默认值 | 实际口径 |
   | --- | --- |
   | Ark DeepSeek V4.1 Flash，high，API JSON | 单次最多 16,384 输出 tokens，累计 96 次模型请求 |
   | 百度 / 博查 / Exa 各返回至多 3 / 3 / 5 条 | 三家合计 30 次搜索请求。最多读 40 个来源，单次 16,000 字符，决策上下文 180,000 字符 |
   | BM25、分层 v2 记忆、自适应阅读、`reflexion` | 连续三次无实质增量时，在常规决策内重看原问题。Ark 向量 2,048 维，0.65 触发候选比较，另可选本地 Qwen3 或关闭 |

   设置页保存的工作区偏好和单次任务覆盖会影响新任务。恢复时查看该任务自己的快照。[仓库参数](../../../configs/search.yml) · [参数、覆盖与计量](../search/4-execution-and-workbench.md)

   新任务的抓取、搜索渠道、向量客户端分别读取 `timeout`、`search_timeout`、`research_direction.embedding.timeout`。旧任务没有 `timeout_policy` 时沿用原来共用的超时。主管用 [`materials`](supervisor-execution.md) 查看手上的实际交接，重新组装后须复核新的版本与指纹。

2. **核对交付正文。** 在「资料与交接」读实际样本。程序冻结来源版本，按 `semantic_coverage_v1` 在 `entity_attribute_windows_v2` 中优先保留引文与实质增量，再用 `source_context_v2` 补同源上下文，总计最多 **90,000 字符**，含来源头和省略标记。在 `selection.json` 查核心取舍和 `sample_ranges`，沿位置回到冻结原文。问答可成组保留，支持某项事实仍须指向实际答句。[选材与交接](../search/3-evidence-and-handoff.md)
3. **决定能否交给 Builder。** 分别核对事件核心事实和焦点人物本人的行动或发言，两项均须有可定位且确实交入包内的原文。同一段原文可以分别支持两项。次要日期、金额等细节缺证时，在交接中列明，核心证据充足即可构建。例如，受托人合计捐赠不能证明某位委员个人付款。缺少核心证据时，先按[检索缺口处理手册](search-recovery.md)判断是否已有原件、是否被预算裁掉、是否需要补搜。来源状态 `partial` 只表示取得了部分正文，先查上下文、表头和说话人。材料通过后，填确认人并「确认并收录检索材料」，或在检索任务中保存人物构建任务。应急包还须核对 `research_complete=false` 和未处置区间。[范围核验与旧交接](../../workflows/search-scope-recovery.md) · [工作台交接](../../workflows/catalog-collection.md)
4. **辨认三个输入文件。** Search 运行里的 `builder_input.json` 是此次组装。事件 `search/builder-input.json` 是适配后确认的输入，同目录有 `sources.csv`、`manifest.json` 和 `search-summary.md`。Builder 运行里的 `input.json` 是该图实际使用的输入，含原文 `samples`、`person_event` 和 `source_registry`。开启构建期补搜后须以运行的生效版本审核。[输入协议](../builder/1-input-and-facts.md) · [开始构建](3-build-and-visualize.md)

新版交接把两项判断、来源版本、样本坐标、原文摘要值和次要缺口保存在 `manifest.json` 的 `search_handoffs[].core_review`。工作台可展开原文。旧回执未记录这些字段时，保留原版并注明复核边界。

核对人物归属时，对照当事人的具体表述和第三方概括。例如，访谈主持人称两人共同撰写备忘录，当事人则区分了执笔和提供思路。分别记录可证实的贡献。若当事人的说法无法定位，保留转述的来源和局限。核对表格或扫描件时，遇到 OCR 更新后的 `needs_review`，先复查原页、限定词和重复段落。[OCR 版本与引用](../../workflows/search-pdf-ocr.md)

若审核期间另加原文，正式版以 `review.md` 绑定的审核包 `input.json` 为准。保存原始交接、追加清单和父版本。仅补原范围内的证据可以另存后继，改变人物、研究事项或范围需重新确认。[补证与审核](4-review-and-collection.md)
