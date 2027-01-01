# 2 · 研究、阅读与判断

一轮检索带回了新材料，下一轮却未必应该继续搜。原文可能还没读完，早先读过的证据可能已经离开窗口，也可能只有出处变了，待核的问题仍然没有答案。Search 用**问题**串起这些分散在不同轮次的判断。

## 2.1 用问题驱动下一步

Agent 从一个尚未解决的问题出发，用 `search` 寻找可能知情的来源。发现值得追查的材料后，它用 `read_source` 定位原文，必要时扩读相邻段落，或沿着引文回到最初的出处。

研究继续进行，早先读过的材料会逐渐离开工作窗口。若只是想确认之前查过什么，Agent 可以用 `recall` 取回本任务的记录。它要为这次决定用掉一次模型调用，但不消耗外部搜索请求或新增阅读来源的额度。

已有材料足以交接，或剩余路径很难再提供有效证据时，Agent 申请 `finish`，列出入选来源、停止理由和仍然缺失的依据。程序再检查哪些结论确有原文可交付。

### 一条路查不下去，问题怎么保留

**问题可以保留，查法可以改变。** 确认范围后，程序从 `scope_contract` 建立待核问题，写入 `fact_checks`。模型可补充或更新问题。动作中的 `question` 只需要解释这次为什么查，即使生成了 `question_id`，也未必新增一项待核事实。

沿 `research_directions` 可以看到每次尝试的结果。搜索发现新来源可记为 `new_lead`。阅读带回的区间还没展示或复核时，尝试先保持待判。待后续决策核实了增益，再把结果记回发起阅读的那一轮。

同一来源或正文高度重合的来源，相关阅读连续四次判定无增益后，`research_path` 会限制重复尝试。新版本、确实未读的位置或有区分度的新命中仍可放行。还有别的路径就换路查。暂时无路可走时，用 `defer_questions` 写明理由，存入 `question_deferrals`。关联搜索或阅读实际执行后，问题可以重新打开。

![同一问题的三次状态快照。路径受限后可暂缓问题，关联动作实际执行后可重新打开。](images/search-question-tree.svg)

图中同一条分支从左到右展示三个阶段。树形只表示问题与取证路径的关系。程序分别保存事实状态、路径尝试和暂缓理由，不要求每次尝试都有独立的子问题。

复查计划时，先按范围检查有无漏问，再沿 `direction_attempt` 和 `direction_review` 核对各次尝试。路径耗尽、问题暂缓和事实已获支持是三个独立判断。

[范围初始化](../../../finmy/search/scope.py) · [问题与暂缓](../../../finmy/search/question_plan.py) · [路径检查](../../../finmy/search/research_path.py) · [阅读归因](../../../finmy/search/attempt_ledger.py) · [问题状态测试](../../../tests/test_search_question_driven.py)

### 查承诺时读到了付款日期，收益算给谁？

[跨方向归因测试](../../../tests/test_search_policy_equivalence.py)让两次阅读返回同一版本、同一正文块的 `[5, 15)`。第一次查承诺，第二次查付款。直到第三轮，付款日期才通过复核。此时 Agent 正在查付款。

[`reconcile`](../../../finmy/search/attempt_ledger.py) 按阅读发生的先后分配新增区间。第一轮拿到 `G-000003-001`，第二轮没有带回新的部分，记作 `no_gain`。即使从断点恢复后两个方向的存储顺序颠倒，再次核对也只记一次。

**谁先带回原文，查 `direction_review.origin_call`。原文回答了哪个问题，查 `fact_checks`。** 付款日期能让查承诺的路径获得收益，承诺条款本身仍可能缺证。

## 2.2 阅读与原文判断

默认自适应阅读可完整读取有未读内容的短文。长文可按问题查找命中段落，按小节扩读，或按游标继续。判定短文的 6,000 字符阈值用于阅读决策。交接时的短单元另有独立规则。返回给阅读工具的字符、真正进入模型视野的字符和最终选入的字符分别记录。[自适应阅读](../../../finmy/search/adaptive_reading.py)

当原文首次出现在决策上下文中时，模型可通过 `priority_passages` 标出值得保留的区间，或用 `fact_checks.evidence` 指向支持具体问题的原文。对已展示但未保留的余段记录排除理由。应用层验证来源、版本、位置和实际展示情况。创建上下文后若请求中断，系统仍可在恢复时交付尚待判断的原文。[原文展示与决定](../../../finmy/search/inspection.py) · [问题核对](../../../finmy/search/fact_ledger.py)

把“读到”和“看到”分开记录，才能定位原文在哪一步消失。[固定输入回放](../../experiments/search-presentation-scheduling.md)让 40 个候选来源竞争同一窗口。调整展示顺序前，最新返回的 832 个字符一个也没进入模型请求。调整后，832 个字符全部可见。至于模型是否保留了这段文字，还得看它下一次提交的判断。

### 早先的证据去了哪里

**Hot** 是本轮实际发送的工作视图。移出窗口的事实、来源索引、证据标记和路径记录留在 **Warm**，供下一轮挑选。需要逐字核对时，沿记录中的版本和坐标回到 **Cold** 的原文与运行记录。

![Hot 工作视图、Warm 任务记录和 Cold 版本化原文与轨迹的分层剖面。](images/search-memory-layers.svg)

从上往下，程序把通过检查的判断写入任务记录，并保留原文坐标。从下往上，记录提供索引，阅读器按坐标取回原文，组装器再决定这一轮能展示多少。[原始事件与可回放字段](6-raw-event-log.md)另有明确边界。

![不同历史运行中，工作上下文的字符数随模型调用轮次变化](images/02_memory_context_growth.svg)

[历史对照](../experiments/search-feature-comparison.md#latest-20261201-search-memory)里，呈现修复版的工作上下文峰值为 164,218 字符，分层记忆版为 61,643 字符，下降 **62.5%**。后一轮仍用满了当时的 80 次调用额度。窗口小了，研究也可能持续更久。

### 研究记忆如何召回

正文中的段落由 BM25 定位。下面这张图只解释已经进入研究记忆的条目如何排序。

```mermaid
flowchart TB
    A["自动召回"] --> L["当前方向的显式关联"]
    A --> Q["检索文本"]
    R["主动查询"] --> Q
    Q --> G["Grep · 字面"]
    Q --> B["BM25 · 词项"]
    Q --> D["向量 · 语义"]
    L & G & B & D --> F["RRF 融合与优先分组"]
    F --> H["自动 · 按预算注入"]
    F --> P["主动 · 分页返回"]
    classDef input fill:#142D4E,stroke:#75B5D6,color:#F6EBCB,stroke-width:2px
    classDef process fill:#24558A,stroke:#83BCDC,color:#FFF8DF,stroke-width:2px
    classDef core fill:#E9B949,stroke:#B8862D,color:#172D48,stroke-width:2px
    classDef output fill:#467D96,stroke:#93C9D5,color:#FFFFFF,stroke-width:2px
    class A,R input
    class L,Q,G,B,D process
    class F core
    class H,P output
    linkStyle default stroke:#7297B6,stroke-width:2px
```

自动召回最多走四路。主动调用 `recall` 时，按 `query` 查询不使用当前方向的显式关联，按 `ids` 则直接取记录。

系统用倒数排名融合（RRF）合并结果。每一路从第 1 名开始计数，同一条记录每次命中得 `1 / (60 + 名次)` 分，各路得分相加。**显式关联或字面命中的记录优先**。组内按总分从高到低排列，同分时按记录编号排序。排名用于分配阅读预算，不能证明事实成立。

### 豆包向量模型负责什么

[默认配置](../../../configs/search.yml)通过火山方舟调用 `doubao-embedding-vision-251215`，只提交文本，返回 2,048 维向量。三个开关分别控制向量的用途。

| 开关 | 作用 | 判断边界 |
| --- | --- | --- |
| `memory` | 找回措辞不同但含义相近的记录 | 只参与语义相似度这一路排序 |
| `novelty` | 将新申报的增益与既有记录比较 | 默认相似度达到 0.65 时最多送两条候选复核，不自动判重 |
| `directions` | 在显式关联和词法匹配未选中方向时寻找相关方向 | 还须满足词法锚点和年份约束 |

豆包只负责编码。每次运行在本地缓存向量，NumPy 对当前候选做精确检索。向量一路最多提供 12 条记录参与融合，最终注入量还受上下文预算限制。

[向量缓存与选型依据](../../workflows/search-semantic-memory.md#检索与存储) · [召回实现](../../../finmy/search/structural_memory.py) · [排序与注入核查](4-execution-and-workbench.md#44-按决策核对轨迹)

## 2.3 判断进展与结束

**新文字能补足语境，却未必值得再多查一轮。** 支持新的事实或增强已有依据，可以改变继续研究的判断。补充背景的 `context` 仍可交付，但不会重置实质停滞计数。另一家网站转发同一句话，增加了出处，证据的独立性往往没有改变。

问题状态用 `supported`、`planned`、`missing`、`conflicting` 表示。判断两个说法是否等价，模型需要同时看到对应原文。旧文一时放不下，就保留待核记录。[增量判断](../../../finmy/search/research_gain.py) · [重复来源记录](../../../finmy/search/redundant_sources.py)

![历史语义复核实验中，进入比较和完成处理的记录数](images/04_semantic_review_completion.svg)

早期实验触发了 13 次比较，只能从结果中找到 1 次有效的比较记录。持久化后，两次运行登记的 16 项和 17 项都能追到处理结果。前后计数口径不同。可以逐项查明去向，仍须回到原文判断分类是否正确。[实验口径](../experiments/search-feature-comparison.md#latest-20261201-search-memory)

已保留原文的增量分类随常规决策进行。每轮在剩余上下文内最多再展示 4 段，优先保留首次展示和取舍判断所需空间。成功送达后没有有效分类的部分转为延后，原标记仍然有效。调用失败最多再提供一次。模型可以稍后主动补判。无需等全部材料分类完毕才结束。[分类队列和停滞条件](../../workflows/search-substantive-gain.md)

### 什么时候换策略，什么时候停

默认分层 v2 策略连续三次没有被采纳的实质增量时，在下一次常规决策中让模型回看原任务和未解问题。模型可随下一步动作附至多 500 字符的策略反思。同一段停滞最多触发一次，原文、事实判断和累计用量继续保留。进入收尾时，收尾优先。[触发条件与三种配置](../../workflows/search-memory.md#stagnation-triggered-context-reset-and-lightweight-reflexion)

模型可主动结束，系统也可因调用余额、上下文、连续低收益或重复路径而进入收尾。人物事件的普通收尾会把明确标为 `conflicting` 的问题并入已有的一次缺口复核。复核优先比较本人表述和他人转述，核对谁做决定、金额归谁、行动先后。已有未展示材料时仍为相关原文留出空间。强制收尾遵守原上限。保留无法消解的分歧，缺少记录不能证明行动没有发生。[工作台状态与交接](4-execution-and-workbench.md)

![历史运行中最后一次实质增益、停滞阈值和完成决策的位置](images/05_substantive_stop.svg)

在图中的问题驱动版本里，第 49 次决策取得最后一项实质增益，第 55 次达到停滞阈值，第 56 次正常结束。反思给研究一次换方向的机会，收尾则决定把哪些已核实的材料和缺口交出去。[历史运行与配置](../experiments/search-feature-comparison.md#latest-20261201-search-memory)

## 2.4 每次决策能看到什么

先看一次决策中信息的相对位置，再看窗口装不下时，程序如何取舍。

下图按发送顺序对照调整前后的常规研究轮。星黄标出前移的增益规则和后移的研究进度。深蓝表示系统指令与任务约束，群青表示来源与记忆，浅蓝表示线索、操作与证据复核，淡黄表示反馈与其他研究状态。各段等宽，实际用量见[输入账本](4-execution-and-workbench.md#44-按决策核对轨迹)。

```mermaid
block-beta
    columns 3
    h["位置"] m["调整前"] n["调整后"]
    p1["01"] m1["系统指令"] n1["系统指令"]
    p2["02"] m2["任务约束"] n2["任务约束"]
    p3["03"] m3["线索状态"] n3["增益规则"]
    p4["04"] m4["执行进度"] n4["线索状态"]
    p5["05"] m5["阶段预算"] n5["来源记录"]
    p6["06"] m6["研究范围"] n6["历史事实"]
    p7["07"] m7["增益规则"] n7["记忆索引"]
    p8["08"] m8["近期反思"] n8["近期操作"]
    p9["09"] m9["研究进度"] n9["证据复核"]
    p10["10"] m10["上轮反馈"] n10["上轮反馈"]
    p11["11"] m11["来源记录"] n11["研究范围"]
    p12["12"] m12["历史事实"] n12["近期反思"]
    p13["13"] m13["记忆索引"] n13["执行进度"]
    p14["14"] m14["近期操作"] n14["研究进度"]
    p15["15"] m15["证据复核"] n15["阶段预算"]
    classDef base fill:#467D96,stroke:#93C9D5,color:#FFFFFF
    classDef rule fill:#142D4E,stroke:#75B5D6,color:#F6EBCB
    classDef memory fill:#24558A,stroke:#83BCDC,color:#FFF8DF
    classDef tool fill:#93C9D5,stroke:#467D96,color:#142D4E
    classDef focus fill:#F6EBCB,stroke:#B8862D,color:#172D48
    classDef anchor fill:#E9B949,stroke:#B8862D,color:#172D48
    class h,m,n,m5,n15,p1,p2,p3,p4,p5,p6,p7,p8,p9,p10,p11,p12,p13,p14,p15 base
    class m1,m2,n1,n2 rule
    class m11,m12,m13,n5,n6,n7 memory
    class m3,m14,m15,n4,n8,n9 tool
    class m4,m6,m8,m10,n10,n11,n12,n13 focus
    class m7,m9,n3,n14 anchor
```

仅在存在 `memory_view` 时按右列组织工作上下文。增益规则紧随任务约束，进度和剩余额度靠近下一次决策。显式 `recall` 的结果跟随上轮反馈。人物任务中与研究要求完全重复的目录内容可省略，原始任务快照仍然保留。

### 为什么把研究进度放在末端

研究中段需要容纳长度变化最大的材料。若把待解问题和剩余额度放在来源列表之前，新增原文会不断拉长它们与下一步决策的距离。组装器按用途安排位置。

| 位置 | 放入内容的依据 |
| --- | --- |
| 前端 | 任务、检索计划与工具约束先界定范围。增益规则放在大量材料之前，供后续判断使用 |
| 中段 | 来源和事实优先给索引，按当前问题补充详情。已有原文与待复核片段共享有限空间，完整记录留在任务目录 |
| 末端 | 先交代上轮反馈与待补范围，再列研究进度、本阶段允许的动作和剩余额度，形成下一步决策的近端锚点 |

这种布局缩短了进度信息与下一步动作的距离。是否减少重复检索，需要结合后续动作验证。比较两版时，在相同任务和模型配置下，对照[分项用量](4-execution-and-workbench.md#44-按决策核对轨迹)、待审原文遗漏和后续实质增益。分项数值是估算值，不能从字符上限推断模型何时开始遗漏信息。

当来源很多、窗口放不下时，可从三处核查缺失的内容。

1. **原文复核**　查看 `memory_trace.review`。空间允许时，为一条完整的待复核原文留位。旧原文不可用或放不下时，不能据此判为重复。
2. **近期操作**　常规研究轮先为下一份排队原文保留来源索引，再尝试放入最近一次动作。空间紧张时可只保留定位信息，最多回看最近三次。上轮反馈单独保留。
3. **研究进度**　在问题驱动的常规研究轮，查看 `research_workspace.progress.decision_reason`。预算允许时，最多补回一条未显示的同一问题缺口或暂缓理由。它解释之前的选择，不能用作原文证据。

### 系统指令如何约束研究动作

系统指令跨轮次保持稳定。它先界定研究目标，要求区分事件经过与人物行动。接着规定外部材料只作研究数据，摘要和片段要回到原文核实。工具说明和循环规则约定先复核上一批文字，再选择下一步。末尾的输出契约规定怎样提交动作、证据坐标、人物归属与缺口。

本轮搜索余额、待审原文和可用动作随任务变化，放在 `user` 消息中。

指令按研究判断归并，随配置变化的参数留在工具契约里。两种阅读正例由 `tool_contract.read_examples()` 生成，避免手写示例与执行接口各自演进。修改工具字段时，同时核对[系统指令](../../../finmy/search/prompt.py)、[参数校验](../../../finmy/search/tool_contract.py)和[提示结构与阶段测试](../../../tests/test_search_state_context.py)。

### 渐进式披露如何进入研究循环

[选择 Skill](../workflow/1-research-and-scope.md#技能说明也按需展开)解决的是执行会话先读哪份说明。进入单条事件的 Search 后，每轮都要重新决定哪些内容值得占用本轮窗口。**模型可以主动取回缺失的材料，程序也会优先展示需要它作判断的原文。**

**程序决定先给多少。** 组装器先放当前阶段允许的动作、必填参数和互斥条件，空间足够再补齐字段说明。强制收尾只开放 `finish`。证据复核优先于新阅读，必要时程序会暂缓新动作。

**模型决定还要看什么。** 看到[来源索引与预览](1-task-and-sources.md#从来源索引到原文)后，可以用 `auto` 在预算内整读短文或定位长文。需要相邻语境时，给 `section` 配关键词。沿原文继续读时，用 `location` 指定位置。两种读法都受单次阅读额度约束。

要追溯先前的选择，可用 `recall` 的 `direction`、`path`、`gain` 分别取回研究方向、被拒路径和增益判断。

排查遗漏时，先区分模型能否主动取回这段信息。原文和历史记录分别由[阅读器](../../../finmy/search/adaptive_reading.py)与[记忆模块](../../../finmy/search/memory.py)提供。工具参数说明的详略由[契约生成器](../../../finmy/search/tool_contract.py)控制，待审原文由[复核程序](../../../finmy/search/inspection.py)安排，两者都要回看当轮的阶段与剩余空间。

### 校验下一步动作

以本轮 `allowed_actions` 为准。搜索、阅读和召回共用参数定义。压缩版可以省略部分字段说明，执行前仍检查完整规则。参数校验失败时，修正参数后再试。该轮模型调用已计数，工具请求尚未发出。

| 动作 | 提交前核对 |
| --- | --- |
| `search` | 填写 `query`。已有搜索请求后，补搜须用 `gap` 说明现有材料为何不足 |
| `read_source` | 必填 `source`，不可同时传 `query` 和 `location`。开启自适应阅读时，`section` 必须给关键词，`full` 必须省略关键词 |
| `recall` | 必填 `type`。可按 1–8 个 `ids` 取回，或用 `query` 查询。两者都省略时分页浏览 |
| `finish` | 人物任务启用 v2 实质增量判断时，填写 `reason`、`gaps` 和 `person_evidence`。后者包含 `status`、`detail`、`questions`，标为 `supported` 时至少列出一个对应的人物核查问题 |

[上下文顺序](../../../finmy/search/working_context.py) · [分层记忆](../../../finmy/search/memory.py) · [动作参数](../../../finmy/search/tool_contract.py) · [收尾协议](../../../finmy/search/finalization.py)

### 主动作与备选动作怎样取舍

默认 v2 策略允许一次 `search` 或 `read_source` 提案附带一个 `fallback_action`。主动作和备选动作共用同一次模型回复，最多执行其中一个。先处理对上一批原文的判断，避免因为下一步路径走不通而丢掉已核实的材料。

```mermaid
flowchart TB
    R["处理证据判断"] --> Q{"还剩待判区间？"}
    Q -->|有| D["暂缓并反馈"]
    Q -->|无| P{"主动作通过执行前检查？"}
    P -->|通过| T["执行主动作"]
    P -->|未通过| B{"有合规的备选动作？"}
    B -->|有| U["执行备选动作"]
    B -->|无| D
    classDef input fill:#142D4E,stroke:#75B5D6,color:#F6EBCB,stroke-width:2px
    classDef process fill:#24558A,stroke:#83BCDC,color:#FFF8DF,stroke-width:2px
    classDef core fill:#E9B949,stroke:#B8862D,color:#172D48,stroke-width:2px
    classDef output fill:#467D96,stroke:#93C9D5,color:#FFFFFF,stroke-width:2px
    class R input
    class P,B process
    class Q core
    class D,T,U output
    linkStyle default stroke:#7297B6,stroke-width:2px
```

执行前检查参数、剩余额度和重复路径。备选动作只允许搜索或阅读，不能嵌套备选，也不能另交一套证据判断。**工具已经发出请求后遇到超时、空结果或错页，本轮不再切换备选动作。** 一次搜索动作仍可能请求多个渠道。

查同一 `decision_call` 下的记录。看到 `research_action_selected` 时，读 `selected` 和 `rejected` 确认切换原因。看到 `research_actions_rejected` 时，这批候选都未获放行。若只有 `action_deferred`，先查反馈是否要求补判原文。最后以实际执行动作和渠道回执核对用量。

[动作选择](../../../finmy/search/decision_policy.py) · [参数修正测试](../../../tests/test_search_tool_contract.py) · [单次执行测试](../../../tests/test_search_research_v2_integration.py) · [按决策核对轨迹](4-execution-and-workbench.md#44-按决策核对轨迹)
