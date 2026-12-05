# 0 · Person-EPG 数据集工作流

一个人物可以有多条 storyline。以一条 **Event** 为单位冻结材料、建图和收录。成员可以批量送审，Codex 和负责人都按事件、按版本审核。收录后，事件的 `epg/` 保存同版的 `epg.json`、`gantt.html` 和 `review.md`，人物的 `events.csv` 登记三条路径和 `accepted` 状态。

| 步骤 | 谁来做 | 本步交付 |
| --- | --- | --- |
| [1 · 研究人物，确认范围](1-research-and-scope.md) | Codex 做研究，负责人选定 Event | 研究计划、来源索引、确认的事件范围 |
| [2 · 检索原文，冻结交接](2-search-and-handoff.md) | 成员运行 Search，核对材料和缺口 | 可定位的原文和人工确认的构建输入 |
| [3 · 构建与绘图](3-build-and-visualize.md) | 成员运行 Builder，核对状态与 Gantt | 生效输入、图、原生检查及同版 HTML |
| [4 · 收尾、内容审核与正式收录](4-review-and-collection.md) | 成员送审完整草稿，Codex 收尾或审核、修订并给建议，负责人逐事件决定 | 未完成的构建有收尾记录，完整草稿有绑定版本的审核报告，主管按负责人决定登记收录或退修 |

```mermaid
flowchart TD
    A["研究计划 → 确认一条 Event"] --> B["Search → 核对并冻结材料"]
    B --> C["Builder → 原生检查与绘图"]
    C -->|partial 或中断| P{"哪项构建工作尚未完成？"}
    P -->|原文和回执足以处置| F["Codex 离线修订并核验后继"]
    P -->|必要步骤缺少可用结果| K["从原任务可用检查点续建"]
    F -->|另有步骤需续建| K
    K -->|重新检查实际产物| C
    P -->|缺材料、原任务或调用授权| N["交付 closeout.md，列出阻碍与下一步"]
    F -->|后继通过原生检查| V["完整 draft"]
    C -->|draft| V
    V -->|本机审核| R["Codex 双向核对草稿与冻结原文"]
    V -->|团队交接| Q["成员批量送审 → 合并 PR 并同步数据集"]
    Q --> R
    R -->|有据可修| S["另存修订版 → 原生检查 → 重绘 Gantt"]
    S --> R
    R -->|完成内容审核| M["自审 review.md，校验最终版本并给出建议"]
    M -->|独立试跑| L["交付本地报告与对应版本"]
    L -->|选作候选，核验并登记归档父版本| O{"负责人逐事件决定"}
    M -->|团队送审版本| O
    O --> D["主管按对话授权办理，或负责人在工作台确认"]
    D -->|正式收录| H["事件 epg/ 与人物 events.csv"]
    D -->|退修| T["按退修记录复核被退回的版本"]
    T --> R
```

成员在「任务中心 → 批量送审」选择完整 `draft`，负责人合并送审 PR 并同步 EPG-dataset 后，Codex 即可从共享包进入内容审核。本机也可以直接审核原生草稿。如果同一份 `partial` 既有可离线处置的候选，又有必须续建的步骤，保留可恢复的原任务，在独立副本准备修订，待续建产出后再核对新版本。[审核启动模板](../../../skills/review-person-epg/references/launch-template.md)

从 FinMycelium 根目录按环境手册启动工作台，在「设置」选本地 EPG-dataset。已有确认材料的事件可直接从「数据集 → 人物事件」进入构建。[成员环境配置](../../../ENVIRONMENT.md) · [工作台手册](../../workflows/event-workbench.md) · [工程与真实样例验收](5-verification.md) · [可编辑流程图 PPTX](person-epg-workflow.pptx)
