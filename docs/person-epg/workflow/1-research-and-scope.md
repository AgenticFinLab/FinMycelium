# 1 · 研究人物，确认一条 Event

1. **Codex 做人物研究。** 在 `EPG-dataset/person-epg/plan-person.csv` 中选择一位 `candidate`，复制该行 `initial_prompt`，选择 `gpt-6.2-sol`、`high` 并启用联网搜索。Codex 按 `plan-person-research` 打开并阅读公开来源，查别名、时间、当事人行动和相邻事项，把可独立研究的事件按 storyline 编组。计划默认用英文，来源标题和引文保留原文。第一轮交付后，在同一窗口发送该行 `revision_prompt`，复核重复事件、人物归属和证据缺口。[研究启动模板](../../../skills/plan-person-research/references/launch-template.md) · [研究 Skill](../../../skills/plan-person-research/SKILL.md)
2. **研究完成后登记人物。** 第二轮核对交付后，在 `EPG-dataset/person-epg/people.csv` 填入该人物和有效的研究计划路径，回读后将选人名单中该行的 `plan_status` 更新为 `registered`。人物目录保存 `research-plan.md`、`events.csv`、`sources.csv` 和导航 README，准备对应的 `<storyline>/<event>/` 目录。计划的 Source index 是研究来源表的依据。可在 FinMycelium 根目录运行下面的命令校对导出。[导出工具](../../../skills/plan-person-research/scripts/export_sources.py)

   ```bash
   python skills/plan-person-research/scripts/export_sources.py --check "/path/to/person/research-plan.md"
   ```

   多人并行研究时由主管预留互不重复的 Person ID，各窗口只写本人物目录并用临时目录表做离线检查。主管统一核对来源导出、目录、三层 ID 和任务可读性，再登记共享表。重跑时保留已有分工、执行状态、正式路径与确认历史。

3. **负责人确认本批事件。** 可选一条或多条。在研究计划第 7 节记录已确认的 Event ID、时期、纳入与排除范围、确认依据及后续范围变更。历史计划缺确认记录时按实际任务快照查证，未知信息留空。进度和分工从 `events.csv` 读取，人物备注只放长期说明。人物与机构分开归因，资料发表日期可晚于事件。计划里的概述、研究问题和链接作为后续检索的线索。
4. **在工作台保存任务。** 进入「数据集 → 人物事件」，选人物、筛 storyline、选 Event。打开「准备检索」或「重新检索」，检查研究范围与来源线索，勾选「确认本次研究范围与保存目录」，保存检索任务。核对任务里的三层 ID、范围和目录快照。日后计划更新，已存任务仍能追溯当时采用的版本。[目录读取与范围快照](../../../finmy/dataset.py)

主管直接启动时可用 [`plan` 与 `prepare-search`](supervisor-execution.md) 确认同一范围。下一步用这条 Event 的具体问题追查原文。[检索与冻结交接](2-search-and-handoff.md)
