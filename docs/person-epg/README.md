# Person-EPG 人物事件文档

成员首次参与构建，先配置本机工作台与 GitHub 账号。[环境配置与启动](../../ENVIRONMENT.md)

人物目录按 Person → Storyline → Event 组织。一次检索、构建和审核对应一条 Event。首次操作从[数据集工作流](workflow/0-overview.md)开始，汇报可使用[可编辑流程图](workflow/person-epg-workflow.pptx)。

| 要做什么 | 文档入口 |
| --- | --- |
| 研究人物，确定一条 Event 的范围 | [研究与范围确认](workflow/1-research-and-scope.md) · [人物研究 Skill](../../skills/plan-person-research/SKILL.md) |
| 为已登记人物补查遗漏 | [补查与验收](workflow/1-research-and-scope.md#已登记人物按需补查) · [两轮补查模板](../../skills/supplement-person-research/references/launch-template.md) |
| 理解 Stage、Phase、Action、Context 和证据 | [结构设计](structures/0-overview.md) · [图与字段约定](builder/2-graph-contract.md) |
| 检索原文，确认并冻结构建输入 | [工作流中的检索交接](workflow/2-search-and-handoff.md) · [检索缺口处理](workflow/search-recovery.md) · [检索器设计](search/0-overview.md) |
| 构建草稿，检查输出或恢复任务 | [工作台构建操作](builder/usage.md) · [构建器设计](builder/0-overview.md) |
| 主管本机直接执行，续建或复用已收录材料 | [原生执行手册](workflow/supervisor-execution.md) · [按版本办理收录或退修](workflow/supervisor-collection.md) |
| 阅读和导出事件图，沿引文回查来源 | [交互图操作](visualization/usage.md) · [可视化设计](visualization/0-overview.md) |
| 审核内容、处理待办并正式收录 | [审核 Skill](../../skills/review-person-epg/SKILL.md) · [审核与收录](workflow/4-review-and-collection.md) · [接通前验收记录](workflow/5-verification.md) |
| 追溯正式版本、登记本批消耗 | [主管回读与对账](workflow/supervisor-collection.md#回读版本与登记用量) · [证据追溯](https://github.com/AgenticFinLab/EPG-dataset/blob/main/workbench/review/traceability.md) · [用量台账](https://github.com/AgenticFinLab/EPG-dataset/blob/main/person-epg-metrics/README.md) |
| 核验整个人物，抽检重复证据，预览可归档资产 | [人物验收](workflow/6-person-closeout.md) · [方案 B 验收记录](notes/builder-and-supervision-verification.md) |

[人物实验记录](experiments/README.md)按研究问题索引结果。早期设计笔记包括[术语映射](notes/glossary-and-mapping.md)、[生产复核设想](notes/production-review.md)和[训练与评测设想](notes/benchmark-and-dataset.md)。

普通事件与人物事件共用的操作见[工作台手册](../workflows/event-workbench.md)、[公共检索手册](../workflows/search-enhancement.md)和[目录收录与撤回](../workflows/catalog-collection.md)。
