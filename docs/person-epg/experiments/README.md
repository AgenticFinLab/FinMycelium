# Person-EPG 实验记录

从检索交接、构建到关系与引文审核，以下报告记录固定输入下的对照及其限制。[人物工作流](../workflow/0-overview.md) · [公共检索实验](../../experiments/README.md)

各报告保留实验当时的参数、输入、运行状态和已知缺口。复现过去的实验按该报告的配置。启动新的团队生产任务见[环境配置](../../../ENVIRONMENT.md)与[当前工作流](../workflow/0-overview.md)。

| 问题 | 实验与目前的判断 |
|---|---|
| Marks 首批任务的重复阅读和扫描 PDF 有改善吗？ | 同查询回放有 4 次读到了旧版本反复返回的段落之外。E0026 的一份扫描件恢复了 24 页正文。[续读、OCR 与交接核验](marks-search-reading-and-recovery.md) |
| 高盛人物 Event 的历次构建如何比较？ | [按启动时间排列的构建实验总表](person-build-timeline.md)列出 24 次整图运行和阶段重放。12 月 1 日选定的构建版本在相同材料上保留 27 项行动，直接背景关联由 40 增至 51 对，已回报的构建费用估算由 ¥49.51 降至 ¥32.98。成图与待审核事项分列。 |
| 证据选材、BM25 和任务范围复核对检索有何影响？ | 高盛实验逐版比较事实覆盖、费用和运行波动。投资、公益和健康披露的三组对照还比较了人物行动的覆盖。[高盛检索实验](search-feature-comparison.md) · [三个人物事件的检索对照](person-search-three-event-comparison.md) |
| Ark 向量检索交给人物 Builder 的证据有何变化？ | 高盛、合伙企业与 Dempster 的新旧交接逐项核对人物行动、实际履约、原文遗漏、引文校验和运行费用。[三事件原文对照](person-search-ark-embedding-handoffs.md) |
| 人物 Event 的交接应保留多少上下文？ | 同一检索缓存回放三种交接设置，并核对四次高盛构建实际采用的行动、背景和引文。[人物事件交接规则演进与实验](person-event-handoff-assembly.md) |
| 同一批材料交给不同人物构建模型，得到的行动和关系有什么差异？ | [人物构建模型对照](person-build-models.md)按固定正文分组，比较 Kimi、Doubao 和 DeepSeek 的图、调用量及收尾状态。 |
| Kimi 的输出模式和分阶段思考如何影响完整构建？ | [同一输入的 Kimi 构建](person-build-reasoning.md)按时间列出六轮结果。复用第 5 轮逐份抽取后追加一次全包补读的实跑中，引文由 89 条增至 94 条，新找到的两对行动联系有一对仍需核实。 |
| 初稿发现证据缺口后，补搜能补实什么，耗时和费用主要花在哪里？ | 两次高盛实跑对照补搜前后的证据、阶段和关系，分别统计查证与重新构图的开销，并记录常规构建默认关闭联网补搜的依据。[高盛事件的构建期补搜](person-builder-supplemental-search.md) |
| 人物行动的背景如何发现，按 Phase 审查有多少收益？ | 高盛事件的两组完整构建对照优化前基线，另用同一组织快照比较分批方式。[背景发现与按 Phase 审查](person-action-context-comparison.md) |
| 关系流程拆分是否优于联合执行？ | [联合与拆分实验](person-relation-joint-vs-split.md)从同一组织快照运行四种方法。实验采用逐行动审查，保留联合处理 Action 关系和 Context 的方式。 |
| 关系变多以后，新增的边是否站得住？ | [关系发现与独立复核](person-relation-evaluation.md)比较两版关系请求，并逐边检查两份固定快照上的联合图和复核图。 |

关系实验另保留三份原始方法说明，分别记录[如何冻结并回放组织快照](person-relation-replay.md)、[如何分配行动证据](person-relation-evidence.md)和[如何检查关系发现与局部修正](person-relation-discovery.md)。其中的补丁名、压缩包名和命令对应当时的实验环境。报告保留了运行 ID，可与已有归档核对。
