# 1 · 研究人物，确认一条 Event

新人物从初稿开始。已登记人物先读现有计划，发现遗漏时再[补查](#已登记人物按需补查)，其余直接[确认本批范围](#确认本批范围)。人物主表的 `planned` 表示计划可用，逐事件状态和负责人见本人的 `events.csv`。

## 新人物研究与登记

1. **主管分配，Codex 分两轮研究。** 从 `EPG-dataset/person-epg/people.csv` 核对姓名、别名和编号。新人物由主管核对现有计划与在途任务，在本机预留编号和目录。按[研究启动模板](../../../skills/plan-person-research/references/launch-template.md)填入人物、范围和计划路径。每人一个 `gpt-6.2-sol`、`high`、联网窗口，仅写本人目录。第一轮按[研究 Skill](../../../skills/plan-person-research/SKILL.md)查阅公开原文，核对人物行动和时间，按 storyline 编组。计划默认用英文，来源标题和引文保留原文。收到初稿后，在同一窗口发送第二轮提示词，复核重复事件、人物归属和证据缺口。
2. **主管验收并登记。** 核对 `research-plan.md`、`events.csv`、`sources.csv`、人物 README 和各 `<storyline>/<event>/` 路径。Git 不跟踪空目录，新检出可由事件表和计划定位尚未构建的事件。检查三层 ID，未登记人物先用临时主表离线读取各事件。在 FinMycelium 根目录校验[来源导出](../../../skills/plan-person-research/scripts/export_sources.py)。

   ```bash
   python skills/plan-person-research/scripts/export_sources.py --check "/path/to/person/research-plan.md"
   ```

   依据人物长期承担的专业职责，从 EPG-dataset 的 `person-epg/README.md` 选一组 `domain` 和 `subdomain`。分类只用于人物分组，不限制事件范围。验收后写入唯一人物主表 `people.csv`，计划路径相对 `person-epg/`，新登记状态为 `planned`。更新人物导航，从数据集根目录运行 `python3 scripts/validate_tables.py`，回读人物和事件，再将本批用量登记到 `person-epg-metrics/`。修订时沿用原分工、进度、成果路径和范围确认记录。

## 已登记人物按需补查

当计划只列机构结果、缺少人物的实际行动，或检索线索偏重履历时，使用[补查 Skill](../../../skills/supplement-person-research/SKILL.md)。原计划是明确提供的基线。保留有证据的普通行为和背景，主动查找取舍、拒绝、等待、反转与失败。追加问题用于加强检索，后续 Search 仍覆盖整条事件。

| 顺序 | 主管操作 | 交付与边界 |
| --- | --- | --- |
| 准备 | 按[启动模板](../../../skills/supplement-person-research/references/launch-template.md)核对在途分工，指定获准的 main 提交、人物 ID 和两库之外的私有工作目录，运行 `prepare` | 每人一个新会话，`gpt-6.2-sol`、`high`、联网。确认只可读取分配材料，隔离其他工作区、会话记忆和仓库历史。单独切换目录不足以限制读取 |
| 第一轮 | 原样发送补查提示词，按事件核对 `findings.md`、实际访问记录和关键原文，确认覆盖后执行 `round1` | 保持候选文件不变。保留工作目录外的核验回执及结果指纹 |
| 第二轮 | 在同一会话发送复核提示词。中断时恢复原会话。执行 `round2`，逐条对照 `supplement-report.md` 的 Source checks、访问回执和基线差异 | 核对本人和机构的归属、独立事件边界、来源原意与定位。未核实的陈述仅作线索，必要时撤下 |
| 采纳 | 主管先核对并发修改，再把通过的变更转入该人物目录。两轮报告、工作副本和访问回执留在库外 | 保留既有 ID、分工、状态、收录路径和范围确认记录。校验来源导出、表格及目录，离线预览受影响的事件，按 `research_supplement` 登记两轮增量 |

重点检查计划第 3 节的 **Main sources** 能否在第 4 节对应事件中定位，并回到第 6 节的来源条目。按计划重导 `sources.csv`，同步事件数、人物 README 和目录树。对照原文确认来源确实支持行动与人物归属。时段变更获准前保留原范围和提议理由，获准后同步主表、Activity period、相关说明、确认记录与 `events.csv`。不回写既有任务快照。

## 确认本批范围

1. **负责人确认本批事件。** 可选一条或多条。在研究计划第 7 节记录已确认的 Event ID、时期、纳入与排除范围、确认依据及后续范围变更。历史计划缺确认记录时按实际任务快照查证，未知信息留空。进度和分工从 `events.csv` 读取，人物备注只放长期说明。人物与机构分开归因，资料发表日期可晚于事件。计划里的概述、研究问题和链接作为后续检索的线索。
2. **在工作台保存任务。** 进入「数据集 → 人物事件」，选人物、筛 storyline、选 Event。打开「准备检索」或「重新检索」，检查研究范围与来源线索，勾选「确认本次研究范围与保存目录」，保存检索任务。核对任务里的三层 ID、范围和目录快照。日后计划更新，已存任务仍能追溯当时采用的版本。[目录读取与范围快照](../../../finmy/dataset.py)

主管直接启动时可用 [`plan` 与 `prepare-search`](supervisor-execution.md) 确认同一范围。下一步用这条 Event 的具体问题追查原文。[检索与冻结交接](2-search-and-handoff.md)
