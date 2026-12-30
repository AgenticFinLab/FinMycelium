# 0 · 人物 Event 检索器

人物 Event 检索器接收一条已确认范围的 `person → storyline → event`，交付一份可供 Builder 逐来源阅读的原文包。检索同时追踪事件进程和焦点人物的行动。一个机构发布了公告，可能足以确认事件日期。要把决定归给某个人，还须找到能支持这项归属的原文。这个要求同样适用于投资、家庭、公共事务和公益等 storyline。

从人物研究计划进入本次检索，或将材料交给构建与审核，可按[数据集工作流](../workflow/0-overview.md)操作。

## 0.1 文档分工

| 文档 | 要解决的问题 |
| --- | --- |
| [1 · 任务与来源](1-task-and-sources.md) | 从已确认的 Event 取得哪些输入，如何区分来源版本并[核对目标原件](1-task-and-sources.md#13-抓取成功后怎样确认原件) |
| [2 · 研究、阅读与判断](2-research-and-reading.md) | Agent 如何追查问题、阅读正文、判断进展，[每次决策能看到什么](2-research-and-reading.md#24-每次决策能看到什么) |
| [3 · 原文选择与交接](3-evidence-and-handoff.md) | 如何固定证据核心，补入上下文，处理超预算并验证实际交付 |
| [4 · 配置、工作台与恢复](4-execution-and-workbench.md) | 如何配置与恢复任务、复现交接、[按决策核对轨迹和输入用量](4-execution-and-workbench.md#44-按决策核对轨迹) |
| [5 · 贯通示例](5-example.md) | 一份访谈、一份公告与一个待核实问题怎样进入同一次交接 |
| [6 · 原始事件日志与记忆回放](6-raw-event-log.md) | 如何核对原始回执、重建某轮记忆、排查归档与交付问题 |

## 0.2 六步与产物

| 步骤 | 动作 | 可检查的结果 |
| --- | --- | --- |
| 1 | 选定人物、storyline 和 Event，确认本次研究范围 | 目录快照、研究要求、种子线索和范围摘要 |
| 2 | 围绕一个可核实的问题查询所选搜索服务 | 实际查询、服务、候选 URL 与取得状态 |
| 3 | 打开来源或阅读已有正文，按需继续本篇或追到原始出处 | 固定版本的正文块、已返回和已展示的原文范围 |
| 4 | 将问题、支持位置、排除决定及仍然冲突的说法登记在本次任务中 | 可定位的标记、问题状态、来源归属 |
| 5 | 判断下一次搜索或阅读可能补足什么，或者带着已知缺口结束 | 后续尝试、停止原因与待核对事项 |
| 6 | 固定入选来源版本，先选核心再分配上下文 | `complete_material.json`、`selection.json`、`builder_input.json` 与交接版本 |

```mermaid
flowchart LR
    T["已确认的一条 Event"] --> Q["提出问题与发现来源"]
    Q --> R["获取并阅读原文"]
    R --> E["登记证据、归属与缺口"]
    E -->|值得追查| Q
    E -->|结束研究| H["冻结来源并组装交接"]
    H --> V["人工检查材料和缺口"]
    V --> B["人物 Event Builder"]
```

上层研究计划规定选哪条 Event。检索负责交付原文和已知缺口。Builder 从冻结输入生成行动、背景、关系和具体引文，图的收录另经内容审核。[研究计划 Skill](../../../skills/plan-person-research/SKILL.md) · [人物 Event 的结构](../structures/0-overview.md) · [构建器工程设计](../builder/0-overview.md)

## 0.3 研究判断与证据校验如何分工

**模型决定下一步值得查什么，程序检查这一步能否执行，以及依据能否交付。** 人物归属需要结合语境判断。原文是否展示过、引用坐标是否属于同一版本、最终材料是否包含这段文字，都可以直接核验。

```mermaid
flowchart LR
    S["任务范围与研究记录"] --> C["组装本轮上下文"]
    C --> M["模型判断证据与下一步"]
    M --> G{"程序校验"}
    G -->|暂缓或纠正| F["反馈与待复核项"]
    G -->|允许执行| T["搜索、阅读或召回"]
    T --> S
    F --> C
    G -->|申请收尾| V["组装并核对实际交付"]
    V -->|仍可补查| S
    V -->|保留依据与缺口| H["人工核对与范围检查"]
    H -->|通过后冻结| B["构建输入"]
    classDef ink fill:#203B89,stroke:#13285D,color:#FFFFFF
    classDef sun fill:#FFDA65,stroke:#B37A13,color:#17254B
    classDef sky fill:#E8EFFF,stroke:#5574B4,color:#152D64
    class M,T,B ink
    class G,H sun
    class S,C,F,V sky
```

一次模型回复可以同时包含对已展示原文的判断和下一步动作。程序先处理证据，再决定是否放行工具。因此，**动作被暂缓的轮次也可能产生有效研究进展**。排查时分别查[增益记录](../../workflows/search-substantive-gain.md#两种进展如何影响收尾)和[执行轨迹](4-execution-and-workbench.md#44-按决策核对轨迹)。

检索结束、材料已交付、允许开始构建是三个不同的判断。模型可以提出结束，程序仍要核对交付范围。即使已经生成材料包，人工确认也不能跳过[核心问题的覆盖检查](../../workflows/search-scope-recovery.md#freeze-and-compatibility)。

### 一次模型请求怎样变成一次工具调用

人物 Event 的默认 Search 走火山方舟的 Chat Completions 接口。每轮发送两条消息。`system` 放研究规则，`user` 放本轮任务、研究记录、原文和允许的动作。模型从这些材料中提出下一步，程序负责执行，并把结果写回任务状态。

| 环节 | 实际传递的内容 | 到哪里核对 |
| --- | --- | --- |
| 请求 | 工具说明在 `tool_constraints`，允许的动作在 `allowed_actions`，本轮输出要求在 `evidence_review.response_schema` | [消息组装](../../../finmy/search/agent.py)与[复核要求](../../../finmy/search/inspection.py) |
| 回复 | 默认模型用 `json_object` 模式生成一个动作对象。JSON 格式正确，参数、额度和原文判断仍可能不合格 | [单对象解析](../../../finmy/search/protocol.py)与[参数校验](../../../finmy/search/tool_contract.py) |
| 执行 | 程序按[主备动作规则](2-research-and-reading.md#主动作与备选动作怎样取舍)选择动作。`finish` 走交接检查，`recall` 查本任务记录 | [动作选择](../../../finmy/search/decision_policy.py)与[工具实现](../../../finmy/search/tools.py) |
| 下一轮 | 从更新后的状态重新选取反馈、待审原文、进展和剩余额度 | [本轮工作视图](2-research-and-reading.md#24-每次决策能看到什么) |

这里采用应用层的 JSON 动作协议。默认请求没有注册原生 `tools`，执行器也不等待 `finish_reason=tool_calls`。原始日志里的 `tool_result` 是本地事件，下一轮仍发送两条消息。排查一次动作时，用 `decision_call` 找决策，再用 `model_call` 找实际请求。

**一次搜索会发出几次外部请求？** 在[逐轮样本](4-execution-and-workbench.md#模型请求与用量样本)中，87 次 `search` 各考虑三个渠道，共 261 项。7 项因查询过长跳过，1 项命中本地查询缓存。实际发出 **253 次**请求，百度 79 次、博查 87 次、Exa 87 次。按 `provider_started` 统计请求量，按 `search` 统计工具动作量。渠道响应正常后，仍需[检查返回的原件](1-task-and-sources.md#阅读返回成功后还有多少新正文)。

### 模型回复结束后，检索还会继续吗？

一次请求结束、一次动作完成、整项研究结束，分别看三个信号。

| 信号 | 谁给出 | 判断边界 |
| --- | --- | --- |
| `finish_reason` | 模型接口 | 默认流式客户端收到 `stop` 才交给解析器。即使输出看起来完整，`length` 截断的内容也不能执行 |
| `action` | 研究模型 | 一次回复只接受一个 JSON 对象。`finish` 是向程序申请交接，仍可能退回补证或复核 |
| `status` 与 `stop_reason` | 检索程序 | 从 `run.json` 判断能否续跑、材料是否不足或检索是否结束。能否送入构建还要核对交付版本与范围 |

**只保存模型看到的两条消息，无法从中断处继续。** 系统指令和本轮研究视图用于做决定。程序还要保留本轮未展示的材料、已用额度和待执行动作。解析出动作后先保存 `pending_action`，再处理本轮判断和动作。恢复时有待执行决定就优先重放，否则从当前状态重新组装下一轮。重放时仍要校验动作，外部请求可能再次发生。

[流式响应](../../../finmy/search/model_transport.py) · [单动作解析](../../../finmy/search/protocol.py) · [检索循环](../../../finmy/search/agent.py) · [恢复与核查](4-execution-and-workbench.md#43-恢复与核查)
