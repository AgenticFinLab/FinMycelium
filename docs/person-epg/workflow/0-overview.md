# 0 · Person-EPG 数据集工作流

一个人物有多条 storyline。每条 Event 独立确认范围、冻结原文、建图、审核和收录。一次 PR 可交多条事件，每条都有单独的版本、建议和决定。人物验收从目录逐条回读这些成果。

| 顺序 | 交付 | 操作入口 |
| --- | --- | --- |
| [1 · 人物研究与分工](1-research-and-scope.md) | 研究计划、来源索引、事件目录、负责人和授权范围 | 初稿与复核后登记，已有计划按需补查 |
| [2 · 检索与冻结](2-search-and-handoff.md) | 事件核心和人物行动的原文位置、次要缺口、确认的构建输入 | 成员工作台或主管命令 |
| [3 · 构建与绘图](3-build-and-visualize.md) | 生效输入、原生图、检查回执和同版 Gantt | 成员批量送审或主管本机交接 |
| [4 · 收尾与收录](4-review-and-collection.md) | 收尾记录或版本绑定的审核报告、逐事件决定和正式三件套 | 一事件一审核窗口，负责人决定，主管执行 |
| [5 · 工程回归](5-verification.md) | 版本兼容、合成测试和真实样本核对 | 修改代码或准备发布时复验 |
| [6 · 人物验收](6-person-closeout.md) | 全部计划事件的验收表、跨事件抽检和只读清理预览 | 以正式数据集检出为准 |

```mermaid
flowchart TD
    A["新人物 · 初稿与复核 → 主管验收并登记"] --> V{"已登记计划有遗漏？"}
    I["已有计划"] --> V
    V -->|有| S["独立会话 · 补查与复核 → 主管核对变更"]
    V -->|无| T["负责人确认本批范围与分工"]
    S --> T
    T --> B["Search → 原文核对 → 冻结输入"]
    B --> C["Builder → 原生检查与绘图"]
    C --> W["成员工作台 · 批量送审 → 主管检出原 PR"]
    C --> X["主管直接运行 · 本机交接"]
    W --> Q{"按事件和版本检查"}
    X --> Q
    Q -->|partial| P{"尚缺哪些工作？"}
    P -->|必要步骤未完成| K["原生检查点续建，保留累计用量"]
    P -->|原文和回执充足| F["独立副本离线收尾"]
    P -->|核心证据不足| E["同范围补证并保存后继"]
    K --> Q
    F --> Q
    E --> Q
    Q -->|draft| R["逐项复核原文和图 → 必要修订、重绘与复演"]
    R --> M["自审 review.md → 给出收录或退修建议"]
    M --> U["主管核对审核版本，登记本批用量"]
    U --> O["负责人逐事件决定，成员批次在原 PR 回交并由负责人合并"]
    P -->|暂不能继续| N["保留 closeout.md 与恢复材料，不阻塞同批其他事件"]
    O -->|退修| R
    O -->|同意收录| D["主管办理 → 回读正式文件与收录回执 → 核对用量增量"]
    D --> H["人物验收 → 跨事件抽检 → 归档预览"]
```

研究计划中的每条事件都进入构建计划。补查用于查漏和纠正归属，保留有证据的日常行为与背景。按下游任务筛选事件和行动留到收录后的标注阶段。

主管在研究验收、事件审核和正式收录后[核对版本与用量](supervisor-collection.md#回读版本与登记用量)。失败、退修和待续建也保留已发生的消耗。

## 按交付物选择 Skill

先分清手里的主表。普通事件以独立事件为单位，人物事件还要追踪焦点人物在事件中的行动。两条流程共用部分检索代码，任务入口和交付要求各自独立。

| 工作范围 | Skill | 从哪里开始，交给谁 |
| --- | --- | --- |
| 普通事件 · 建库 | [curate-event-dataset](../../../skills/curate-event-dataset/SKILL.md) | 核对入选边界与来源，整理事件主表、来源表和重复事项，供后续按事件检索 |
| 普通事件 · 检索交接 | [build-event-epg](../../../skills/build-event-epg/SKILL.md) | 从事件主表取一行或一批任务，按脚本检索并核验交接包，再按确认的配置衔接构建 |
| 人物 · 初稿与修订 | [plan-person-research](../../../skills/plan-person-research/SKILL.md) | 研究会话自行查阅公开原文，交付研究计划、事件目录和来源索引，由主管验收登记 |
| 人物 · 已登记计划补查 | [supplement-person-research](../../../skills/supplement-person-research/SKILL.md) | 从主管准备的基线和分工开始，交回两轮核查结果与拟议变更，保留已有事件编号 |
| 人物事件 · 证据与图审核 | [review-person-epg](../../../skills/review-person-epg/SKILL.md) | 构建前交回证据判断或缺口。构建后核对指定版本，交回修订、收尾记录或审核建议 |
| 人物事件 · 交互图 | [person-epg-visualization](../../../skills/person-epg-visualization/SKILL.md) | 从事件图或布局草图出发，沿用对象编号，检查关系、证据导航和独立网页导出 |

### 技能与工程代码怎样衔接

```mermaid
flowchart LR
    A["普通事件检索技能"] --> B["运行脚本"]
    B --> C["检索控制器 · 简单模式"]
    C --> D["核验交接包"]
    E["人物事件主管命令"] --> F["版本信息与审核入口"]
    F --> G["独立审核会话"]
    G --> H["报告与版本校验"]
    classDef ink fill:#203B89,stroke:#13285D,color:#FFFFFF
    classDef sun fill:#FFDA65,stroke:#B37A13,color:#17254B
    classDef sky fill:#E8EFFF,stroke:#5574B4,color:#152D64
    class A,G ink
    class D,H sun
    class B,C,E,F sky
```

上行由技能脚本调用程序。[普通事件检索脚本](../../../skills/build-event-epg/scripts/search_runtime.py)通过 `SearchController` 的 `simple` 模式运行，检索阶段不调用决策模型。下行由程序交出技能入口。[主管命令](../../../finmy/person_epg/supervisor.py)返回审核所需的版本信息、命令和模板路径，主管据此分配审核窗口。[审核脚本](../../../skills/review-person-epg/scripts/review_event.py)再调用图检查与报告校验代码。

查技能和程序的衔接点时，先看谁发起调用。脚本运行失败，查它传给控制器的任务和配置。审核会话拿不到材料，先核对[交接命令与版本绑定](4-review-and-collection.md#从主管交接到版本核验)。

## Builder 和审核 Skill 的分工

| 工作内容 | Builder | 审核 Skill |
| --- | --- | --- |
| 阅读全部冻结材料 | 分批覆盖正文，记录遗漏区间 | 按覆盖和风险复核，寻找遗漏 |
| 提取行动和上下文 | 主责 | 核对行动、背景和说话者 |
| 初步去重和归并 | 主责，必要时组织前集中复核一次 | 处理困难组并逐项核销 |
| 组织 Stage 和 Phase | 主责 | 检查边界、基准与时间顺序 |
| 发现关系 | 主责，记录行动覆盖 | 检查遗漏、方向、跨阶段依据 |
| 证据定位和程序检查 | 主责 | 复核原文是否支持具体字段 |
| 复杂来源冲突 | 保留各方说法和依据 | 主责，无法裁定时写明不确定性 |
| 人物行动归属 | 初判身份、角色和行为 | 最终内容复核，区分个人与机构 |
| 补证及内容修订 | 按配置有限处理 | 主责，生成可复演后继 |
| 收录建议 | — | 自审同版报告后给出建议 |
| 正式收录决定 | — | 由数据集负责人决定，主管按授权执行 |

成员从[环境配置](../../../ENVIRONMENT.md)和[工作台手册](../../workflows/event-workbench.md)开始。主管从[原生执行手册](supervisor-execution.md)启动或接续任务，再按[审核模板](../../../skills/review-person-epg/references/launch-template.md)交接，依[收录与退修手册](supervisor-collection.md)办理。另有[可编辑流程图 PPTX](person-epg-workflow.pptx)。
