---
name: build-event-epg
description: 从 EPG-dataset 的事件集主表出发，用 FinMycelium 为普通事件准备证据交接包并衔接事件图构建。用于按 event_id 执行、复用或排查普通事件检索，以及核验检索材料能否交给 Builder。
---

# 用 FinMycelium 构建普通事件图

从同级 `EPG-dataset/event-epg/events.csv` 读取指定 `event_id` 的记录。以该行的 `coverage_start`、`coverage_end`、`scope_include` 和 `scope_exclude` 为研究边界。主表字段或标注含义见[事件集主表规范](../curate-event-dataset/references/input-format.md)。

1. **运行无模型检索。** 用[检索配置与自动流程](references/search.md)预览查询及版本。用 `--event-id` 选择事件，或用 `--all-events` 读取当前主表全量记录，保留已标注重复的事件 ID。用户要求实际检索时加 `--execute`。脚本负责查询、补查和组包。查询词和种子只能来自主表本行，运行时由脚本处理，检索模型调用为零。
2. **核验交接。** 从 `<运行目录>/<event_id>/final-handoff.json` 读取状态和 `builder_input`，该路径相对于运行目录。核对当前预览版本、交接文件 SHA-256、Builder 输入中的主表范围、来源与原文、检索缺口和正文字符总数。单份上限为 70,000 字符。`assembled` 表示组包成功，`review_required` 表示仍有已知的种子或服务缺口。两者的事实覆盖均需另行核验。`failed` 或 `in_progress` 的当前记录尚无交接。
3. **衔接构建、审核和收录。** 经用户确定构建方法、模型和参数后，使用该 `BuildInput` 进入 FinMycelium Builder。可查[仓库的 Builder 输入与入口](../../docs/workflows/sparse-rag-build.md#input-and-commands)。生成草稿后按事件范围和原文核对事件身份、阶段、情节及关键时间。最终图确定采用时，按数据集规范收录到 `EPG-dataset/event-epg/events/<event_id>/epg/epg.json`，随后登记主表 `epg_path`。

本版确定检索及交接配置。Builder 方法、模型、生成参数、并行策略及图质量验收指标由后续构建实验确定。

全表适用性、现有覆盖缺口和验证案例见[检索审查记录](references/search-audit.md)。
