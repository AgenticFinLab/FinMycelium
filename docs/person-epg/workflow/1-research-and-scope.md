# 1 · 研究人物，确认一条 Event

1. **主管分配，Codex 分两轮研究。** 从 `EPG-dataset/person-epg/people.csv` 核对姓名、别名和编号。已有计划沿用原 `person_id` 和 `research_plan` 路径。新人物由主管核对现有计划与在途任务，在本机预留编号和目录。按[研究启动模板](../../../skills/plan-person-research/references/launch-template.md)填入人物、范围和计划路径。每人一个 `gpt-6.2-sol`、`high`、联网窗口，仅写本人目录。第一轮按[研究 Skill](../../../skills/plan-person-research/SKILL.md)查阅公开原文，核对人物行动和时间，按 storyline 编组。计划默认用英文，来源标题和引文保留原文。收到初稿后，在同一窗口发送第二轮提示词，复核重复事件、人物归属和证据缺口。
2. **主管验收并登记。** 核对 `research-plan.md`、`events.csv`、`sources.csv`、人物 README 和各 `<storyline>/<event>/` 目录。检查三层 ID，未登记人物先用临时主表离线读取各事件。在 FinMycelium 根目录校验[来源导出](../../../skills/plan-person-research/scripts/export_sources.py)。

   ```bash
   python skills/plan-person-research/scripts/export_sources.py --check "/path/to/person/research-plan.md"
   ```

   依据人物长期承担的专业职责，从 EPG-dataset 的 `person-epg/README.md` 选一组 `domain` 和 `subdomain`。分类只用于人物分组，不限制事件范围。验收后写入唯一人物主表 `people.csv`，计划路径相对 `person-epg/`，新登记状态为 `planned`。更新人物导航，从数据集根目录运行 `python3 scripts/validate_tables.py`，回读人物和事件，再将本批用量登记到 `person-epg-metrics/`。修订时沿用原分工、进度、成果路径和范围确认记录。

3. **负责人确认本批事件。** 可选一条或多条。在研究计划第 7 节记录已确认的 Event ID、时期、纳入与排除范围、确认依据及后续范围变更。历史计划缺确认记录时按实际任务快照查证，未知信息留空。进度和分工从 `events.csv` 读取，人物备注只放长期说明。人物与机构分开归因，资料发表日期可晚于事件。计划里的概述、研究问题和链接作为后续检索的线索。
4. **在工作台保存任务。** 进入「数据集 → 人物事件」，选人物、筛 storyline、选 Event。打开「准备检索」或「重新检索」，检查研究范围与来源线索，勾选「确认本次研究范围与保存目录」，保存检索任务。核对任务里的三层 ID、范围和目录快照。日后计划更新，已存任务仍能追溯当时采用的版本。[目录读取与范围快照](../../../finmy/dataset.py)

主管直接启动时可用 [`plan` 与 `prepare-search`](supervisor-execution.md) 确认同一范围。下一步用这条 Event 的具体问题追查原文。[检索与冻结交接](2-search-and-handoff.md)
