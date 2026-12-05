# 0 · Person-EPG 数据集工作流

一个人物可以有多条 storyline。每次选择其中一条 **Event**，独立检索、构建、审核和收录。最终交付是同一版本的 `epg.json`、`gantt.html` 和 `review.md`，以及人物 `events.csv` 中指向它们的 `accepted` 记录。

| 步骤 | 谁来做 | 本步完成时能查到什么 |
| --- | --- | --- |
| [1 · 研究人物，确认范围](1-research-and-scope.md) | Codex 使用研究 Skill，负责人选定 Event | 人物研究计划、目录登记、一次任务实际采用的范围 |
| [2 · 检索原文，确认交接](2-search-and-handoff.md) | FinMycelium Search 检索，操作者核对材料 | 来源版本、交付正文、已支持的问题和缺口、确认版输入 |
| [3 · 构建草稿，核对图和引文](3-build-and-visualize.md) | 人物 Builder 构建，工作台绘图 | 运行输入、草稿 JSON、结构检查和相应 HTML |
| [4 · 外部审核，正式收录](4-review-and-collection.md) | 成员按批次推送，负责人逐事件审核并确认收录 | 有内容结论和版本绑定的审核记录、正式成果和登记路径 |

```mermaid
flowchart LR
    A["研究计划"] --> B["确认一条 Event"]
    B --> C["Search 检索与交接"]
    C -->|核对材料与缺口| D["冻结输入 → 原生 Builder"]
    D --> E{"检查与绘图"}
    E -->|partial| F["核对并处置待办"]
    F -->|离线修订并重新检查| E
    F -->|需补材料| C
    F -->|需重新构建| D
    E -->|draft 与对应 Gantt| G["批量推送待审包 · 逐事件核对内容与原文"]
    G -->|需修订| F
    G -->|通过并确认收录| H["正式 epg/ 与 events.csv"]
```

从 FinMycelium 仓库根目录运行 `python -m finmy.workbench --port 8537`，在「设置」指定本地 EPG-dataset。已有确认材料可直接从「数据集 → 人物事件」进入构建。外部内容审核目前可人工完成，配套的专用 Codex Skill 待实现。[成员环境配置](../../../ENVIRONMENT.md) · [工作台手册](../../workflows/event-workbench.md) · [可编辑流程图 PPTX](person-epg-workflow.pptx)

已有材料和图应检查到哪一步，可对照[接通前的验收记录](5-verification.md)。
