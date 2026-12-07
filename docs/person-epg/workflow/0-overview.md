# 0 · Person-EPG 数据集工作流

一个人物可以有多条 storyline。以一条 **Event** 为单位冻结材料、建图和收录。成员可以批量送审，Codex 和负责人都按事件、按版本审核。收录后，事件的 `epg/` 保存同版的 `epg.json`、`gantt.html` 和 `review.md`，人物的 `events.csv` 登记三条路径和 `accepted` 状态。

| 步骤 | 谁来做 | 本步交付 |
| --- | --- | --- |
| [1 · 研究人物，确认范围](1-research-and-scope.md) | Codex 做研究，负责人选定 Event | 研究计划、来源索引、确认的事件范围 |
| [2 · 检索原文，冻结交接](2-search-and-handoff.md) | 成员运行 Search，核对材料和缺口 | 可定位的原文和人工确认的构建输入 |
| [3 · 构建与绘图](3-build-and-visualize.md) | 成员运行 Builder，核对状态与 Gantt | 生效输入、图、原生检查及同版 HTML |
| [4 · 收尾、内容审核与正式收录](4-review-and-collection.md) | 成员批量送审部分图和完整草稿，Codex 收尾或审核、修订并给建议，负责人逐事件决定 | 未完成的构建有收尾记录，完整草稿有绑定版本的审核报告，主管按负责人决定登记收录或退修 |

```mermaid
flowchart TD
    A["研究计划 → 确认一条 Event"] --> B["Search → 核对并冻结材料"]
    B --> C["Builder → 原生检查与绘图"]
    C --> Q["成员批量送审 → 主管检出同一 PR"]
    Q -->|partial| P{"冻结证据和检查点能完成哪些工作？"}
    P -->|可复演| F["在独立副本离线收尾"]
    P -->|尚缺必要步骤| K["从原生检查点续建"]
    F -->|后继通过原生检查| R["Codex 双向核对 draft 与原文"]
    K -->|后继通过原生检查| R
    K -->|仍需续建| N["原 PR 留 closeout.md"]
    Q -->|draft| R
    R -->|有据可修| S["另存修订版 → 原生检查 → 重绘 Gantt"]
    S --> R
    R -->|完成内容审核| M["自审 review.md，校验最终版本并给出建议"]
    M --> L["原 PR 回交最终版本、review.md 和逐事件清单"]
    N --> L
    L --> O["负责人逐事件确认，亲自合并 PR"]
    O --> D["主管同步 main，办理获准事件"]
    D -->|正式收录| H["事件 epg/ 与人物 events.csv"]
    D -->|退修| T["按退修记录复核被退回的版本"]
    T --> R
```

一个批次可混选多个事件的 `partial` 和 `draft`。主管只凭 PR 文件接手，在原分支交回逐事件结果。尚需续建的事件可随本批交接留待后续，其余事件按负责人确认的版本办理。[审核启动模板](../../../skills/review-person-epg/references/launch-template.md) · [主管操作手册](supervisor-collection.md)

从 FinMycelium 根目录按环境手册启动工作台，在「设置」选本地 EPG-dataset。已有确认材料的事件可直接从「数据集 → 人物事件」进入构建。[成员环境配置](../../../ENVIRONMENT.md) · [工作台手册](../../workflows/event-workbench.md) · [工程与真实样例验收](5-verification.md) · [可编辑流程图 PPTX](person-epg-workflow.pptx)
