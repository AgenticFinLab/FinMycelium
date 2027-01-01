# 4 · 收尾、内容审核与正式收录

成员送审、Codex 审核和负责人决定都指向一个具体版本。一批可以包含多条 Event，每条各有自己的输入、图、报告和决定。

## 从哪一版开始

主管本机从 [`handoff`](supervisor-execution.md) 取得输入目录和绑定信息。对原生运行先查看 `triage` 的覆盖、分流建议和归并组。每组列出原任务、纠错记录、已采纳项目和证据位置。每条未决记录仍须单独核销。按[职责表](0-overview.md#builder-和审核-skill-的分工)完成内容审核，再自审同一版报告。

| 手上的材料 | 操作 |
| --- | --- |
| 原生运行目录，完整 `draft` | Codex 直接做内容审核，按原文自行修订归属、时间、关系等问题，在最后一个版本自审 `review.md`。独立试跑交付到单独的工作目录。 |
| 已有部分图，冻结原文和回执足以处理待办 | Codex 离线修订并复检。后继成为完整 `draft` 后，在同一次任务中继续内容审核。 |
| 原生运行中断或只有部分结果，必要构建步骤缺少可用结果 | 定位尚未完成的步骤，核对原任务及可复用检查点。工作台「准备恢复构建」后，按该任务获准的调用范围启动。若原任务无法恢复，记录具体原因及所需输入。 |
| 成员批量提交的 `partial` 或 `draft` | 在「任务中心 → 批量送审」每个事件选一个版本，一次推送一个 PR。主管检出原分支，从 partial 的 `intake/<版本>/run/` 或 draft 的版本目录进入审核，把收尾记录或最终报告回交原 PR。[成员设置](../../../ENVIRONMENT.md) · [主管操作手册](supervisor-collection.md) |

在 FinMycelium 检出目录打开 Codex，选 `gpt-6.2-sol` 和 `high`。成员 PR 使用启动模板的 **Review a member batch PR**。对独立运行复制 **Review a partial build or a draft**，填入运行目录或审核包、独立审核工作目录。团队送审时再填负责人的本地 EPG-dataset 路径。已确认需要补证时，主管为每个事件新开一个窗口，使用 **Supplement and revise one event**，由该窗口完成补证、修图和自审。只需复核既有报告时，使用 **Revisit a review**，指定原版本、报告和反馈。[审核启动模板](../../../skills/review-person-epg/references/launch-template.md) · [审核 Skill](../../../skills/review-person-epg/SKILL.md)

## Codex 如何完成审核

1. **逐项处置未成稿的工作。** Codex 可以在「检查与收尾」处理适用的待办，也可以用冻结原文与保留的回执复演修订。如果还有步骤需要 Builder 续跑，先在独立副本保存可离线完成的处置，保留原任务。工作台会拒绝在已写入人工收尾修订的任务上继续模型构建。续建后，按新的图和输入逐项复核先前的修订。仍为 `partial` 时交付 `closeout.md`，注明已做的工作、缺失步骤及具体接续条件。[部分图收尾与续建](../../../skills/review-person-epg/references/partial-closeout.md)
2. **双向核对完整草稿。** 从图中重要字段定位到生效输入的样本和原段，再从冻结材料反查重要行动、反证或遗漏。重点核对谁说、谁做、何时发生，Stage 与 Phase 的边界，以及关系端点、背景适用范围和 Gantt 是否对应本版图。[内容审核指南](../../../skills/review-person-epg/references/content-review.md)
3. **按证据修订并复审。** Codex 自行修复原文足以解决的问题，保留父版本，记录对象、字段、原值、新值、理由及证据 ID。检查新图、重绘 Gantt、重新打开受影响的原文，复核关联对象和结论。仍缺证据时，写明缺口对判断的影响。[修订与复审](../../../skills/review-person-epg/references/revising-drafts.md)
4. **自审最终的 `review.md`。** 用工作台和 Skill 共用的报告模板，复读决定结论的原文并检查反证。报告绑定 Event ID、构建任务 ID，以及图、生效输入、Gantt 的三份 SHA-256。Codex 填 `recommendation: accept` 或 `recommendation: needs_revision`，保留 `decision: pending`，再对最终版本运行 `--check-review`。[审核报告模板](../../../skills/review-person-epg/assets/review-template.md)

独立试跑交付已校验的报告、对应版本及剩余限制。选用其中一版时，主管可用 `--archive-parent` 从已验证的原生草稿复演并登记，无需成员 PR。成员 PR 的最终版本和建议用 `--prepare-for-owner` 准备在该 PR 检出中。从交接的 partial 收尾成稿时同时指定 `--archive-parent` 和 `--from-intake`。若负责人此前已正式退修，从退修记录指向的父版本准备后继。完整命令见[修订与交接说明](../../../skills/review-person-epg/references/revising-drafts.md)。

交回前，从实际送审目录打开报告。对关键事实写明对象、证据 ID、来源或样本 ID 和原文区间。报告随版本归档时目录会变化，避免依赖个人绝对路径或临时工作目录。主管复核文件指纹，保留退修与待续建回执，按[主管手册](supervisor-collection.md#回读版本与登记用量)登记本批消耗。

### 从主管交接到版本核验

`handoff` 返回的 `inspect` 是供审核会话执行的命令，`template` 指向启动说明。收到这两个字段只表示交接入口已准备好。主管还须将 `binding`、`input_directory` 和任务范围一并交给对应事件的审核会话。

审核会话按材料状态选择下一份说明。构建前只核对[检索证据](../../../skills/review-person-epg/references/search-evidence.md)，交回判断后即停。部分图先查[收尾条件](../../../skills/review-person-epg/references/partial-closeout.md)，确认能否离线处理。完整草稿再进入[内容审核](../../../skills/review-person-epg/references/content-review.md)。

**程序能发现版本错配，原文是否支持判断仍由审核人复核。** [报告校验程序](../../../finmy/workbench/review_record.py)逐项比对事件编号、构建任务编号和三份文件摘要，并检查必填章节和决定状态。若工作台和审核脚本对同一报告给出不同结果，先比对两端使用的模板。源码检出可直接读技能目录的[审核模板](../../../skills/review-person-epg/assets/review-template.md)，安装包由[打包配置](../../../setup.py)分发该文件。模板版本一致后，再查报告实际绑定的图、输入和甘特图。

## 负责人如何决定

负责人看原 PR 的逐事件清单，明确各事件的版本和决定并亲自合并。主管同步 main，逐项办理获准的收录或退修，核对回执并提交正式变更。待续建事件保留其收尾记录。下一任主管可用相同入口查询或重试。初次登记独立归档时，同时保留原始包和数据集包之间的映射。[主管操作手册与命令](supervisor-collection.md)

负责人也可打开「任务中心 → 待处理 → 图审核 → 负责人审核」，阅读建议或上传同版 `review.md` 后进行选择。两种入口沿用同一套收录与退修操作。

| 负责人操作 | 结果 |
| --- | --- |
| 主管执行 `accept`，或在工作台点「正式收录」 | 正式报告记为 `decision: accepted`。事件的 `epg/` 保存 `epg.json`、`gantt.html` 和 `review.md`，人物的 `events.csv` 登记三条路径及 `accepted`。 |
| 主管执行 `return`，或在工作台点「退回此事件修订」 | 退修记录以 `decision: needs_revision` 保存在该事件送审目录的 `decisions/<版本>.md`。Codex 从该版按反馈修订、重绘和复审，再交负责人决定。 |

本机「舍弃本次草稿」会保留运行文件，可恢复待审核。已正式收录的版本若需更换，负责人先说明原因并撤回，原件归档，事件回到 `in_review`。[收录与撤回](../../workflows/catalog-collection.md)
