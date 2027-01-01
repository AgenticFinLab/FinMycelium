# 0 · 人物 Event 检索器

**一条事件的时间线可以很完整，人物在其中做过什么却仍然说不清。** 机构公开一项决定的日期、作出决定的人、当时可选的方案，往往散落在不同材料里。Search 要把每个判断带回出处，也要让后续读者看见哪些问题还缺依据。

检索从一条已确认范围的 `person → storyline → event` 开始。交给 Builder 的是按来源排列的原文包，能从包内的字符位置追溯到当时保存的版本。

![Search 系统架构。范围进入决策上下文，程序核对模型提案并调度工具，结束时组装交接，人工确认后冻结输入。](../../../images/search-architecture.svg)

朱红色标出模型负责的判断。检索程序把判断和动作分开处理，工具回执进入后续的工作视图。下方的任务存储贯穿整个过程，供研究中途恢复和交接后核查。核验时再把入选段落与最初的研究范围逐项对照。

[数据集工作流](../workflow/0-overview.md) · [研究计划 Skill](../../../skills/plan-person-research/SKILL.md) · [人物 Event 的结构](../structures/0-overview.md) · [构建器工程设计](../builder/0-overview.md)

## 0.1 文档分工

维护检索代码可从[十个模块与决策顺序](../../workflows/search-architecture.md)进入。

初次阅读，先看[任务与来源](1-task-and-sources.md)如何固定原件，再看[研究、阅读与判断](2-research-and-reading.md)如何控制下一步，最后看[原文选择与交接](3-evidence-and-handoff.md)怎样把证据放进有限的篇幅。[贯通示例](5-example.md)用同一份缓存对照三种交接结果。

运行或排错，直接查[配置、工作台与恢复](4-execution-and-workbench.md)、[逐轮轨迹与费用](4-execution-and-workbench.md#44-按决策核对轨迹)或[原始事件日志与记忆回放](6-raw-event-log.md)。

## 0.2 六步与产物

六步中，第二到第五步会反复发生。排查缺失的证据时，从最后一行往前查，找到它第一次消失的位置。

| 步骤 | 动作 | 可检查的结果 |
| --- | --- | --- |
| 1 | 选定人物、storyline 和 Event，确认本次研究范围 | 目录快照、研究要求、种子线索和范围摘要 |
| 2 | 围绕一个可核实的问题查询所选搜索服务 | 实际查询、服务、候选 URL 与取得状态 |
| 3 | 打开来源或阅读已有正文，按需继续本篇或追到原始出处 | 固定版本的正文块、已返回和已展示的原文范围 |
| 4 | 将问题、支持位置、排除决定及仍然冲突的说法登记在本次任务中 | 可定位的标记、问题状态、来源归属 |
| 5 | 判断下一次搜索或阅读可能补足什么，或者带着已知缺口结束 | 后续尝试、停止原因与待核对事项 |

## 0.3 研究判断与证据校验如何分工

**模型决定下一步值得查什么，程序检查这一步能否执行，以及依据能否交付。** 人物归属需要结合语境判断。原文是否展示过、引用坐标是否属于同一版本、最终材料是否包含这段文字，都可以直接核验。

```mermaid
---
config:
  theme: base
  themeVariables:
    actorBkg: "#262D30"
    actorTextColor: "#FFFFFF"
    actorBorder: "#262D30"
    actorLineColor: "#AF9E8F"
    loopTextColor: "#33251D"
    labelTextColor: "#FFFFFF"
    signalColor: "#B63823"
    signalTextColor: "#33251D"
  sequence:
    mirrorActors: false
    actorMargin: 56
    messageMargin: 25
    width: 115
    height: 42
---
sequenceDiagram
    participant M as 研究模型
    participant P as 检索程序
    participant T as 工具
    P->>M: 本轮问题与可见原文
    M-->>P: 证据判断和下一步提案
    P->>P: 先登记通过检查的判断
    alt 需要补判
      P-->>M: 下一轮反馈待审区间
    else 动作获准
      P->>T: 执行选定动作
      T-->>P: 回执与原文位置
    else 申请结束
      P->>P: 检查缺口与实际交付
    end
```

一次模型回复可以同时包含对已展示原文的判断和下一步动作。程序先处理证据，再决定是否放行工具。因此，**动作被暂缓的轮次也可能产生有效研究进展**。排查时分别查[增益记录](../../workflows/search-substantive-gain.md#两种进展如何影响收尾)和[执行轨迹](4-execution-and-workbench.md#44-按决策核对轨迹)。

检索结束、材料已交付、允许开始构建是三个不同的判断。模型可以提出结束，程序仍要核对交付范围。即使已经生成材料包，人工确认也不能跳过[核心问题的覆盖检查](../../workflows/search-scope-recovery.md#freeze-and-compatibility)。

### 一次模型请求怎样变成一次工具调用

人物 Event 的默认 Search 走火山方舟的 Chat Completions 接口。每轮发送两条消息。`system` 放研究规则，`user` 放本轮任务、研究记录、原文和允许的动作。模型从这些材料中提出下一步，程序负责执行，并把结果写回任务状态。

模型从 `tool_constraints` 读取工具约束，从 `allowed_actions` 得知当前可以选什么，再按 `evidence_review.response_schema` 提交一个 JSON 对象。默认采用 `json_object` 模式。解析成功后，程序仍要检查参数、额度和依据，按[主备动作规则](2-research-and-reading.md#主动作与备选动作怎样取舍)最多放行一个动作。下一轮根据最新状态重新组装两条消息。

[消息组装](../../../finmy/search/protocol.py) · [复核要求](../../../finmy/search/inspection.py) · [单对象解析](../../../finmy/search/protocol.py) · [参数校验](../../../finmy/search/tool_contract.py) · [动作选择](../../../finmy/search/decision_policy.py) · [工具实现](../../../finmy/search/tools.py)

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
