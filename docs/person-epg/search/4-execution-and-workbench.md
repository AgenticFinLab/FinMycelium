# 4 · 配置、工作台与恢复

首次启动，按[工作台交接](#42-工作台交接)操作。任务中断，先查[恢复位置](#出错后从哪里继续)。研究已结束但材料不全，从[逐轮轨迹](#44-按决策核对轨迹)追查原文有没有展示。核算费用，先选定[统计样本](#模型请求与用量样本)，再[核对账本](#离线核对输入用量)。

## 4.1 新建人物 Event 的默认配置

| 参数 | 默认值 | 计量口径 |
| --- | --- | --- |
| 检索决策模型 | Ark DeepSeek V4.1 Flash，`ark/deepseek-v4-1-flash-261017` | high 思考，API JSON 对象模式 |
| 单次模型输出 | 16,384 tokens | 包含本模型的思考和最终回答 |
| 搜索渠道 | 百度、博查、Exa | 单次每服务分别最多返回 3、3、5 条 |
| 搜索请求 | 30 次 | 三家服务与初搜、补搜共享。一次未命中缓存的三服务查询消耗 3 次 |
| 模型调用 | 96 次 | 搜索侧尝试的模型请求，包含失败请求。向量请求单列 |
| 来源与阅读 | 40 个不同来源，单次 16,000 字符 | 同一来源续读与首次阅读分别记录 |
| 模型上下文 | 180,000 字符 | 序列化决策上下文与系统提示的字符上限 |
| 文内检索与语义比较 | BM25、Ark `doubao-embedding-vision-251215`，2,048 维 | 默认阈值 0.65 用于提出比较候选。也可显式选择本地 Qwen3 或关闭向量 |
| 工作记忆与阅读 | 分层记忆、v2 问题驱动、自适应阅读 | 研究方向、原文原址及事实判断各自留存 |
| 停滞后的策略 | `research_direction.context_reset: reflexion` | 连续三次无实质增量时，在同一决策中重置视图并允许简短反思。配置还支持 `reset` 和 `"off"` |
| 交接选材 | `entity_attribute_windows_v2` + `semantic_coverage_v1`，再用 `source_context_v2` | 前两者选择有位置的核心原文，后者从已有核心的同一来源补足上下文 |
| Builder 正文交接 | 90,000 字符 | 所有来源的核心与扩展合计 |

仓库配置、人物目录任务的 Python 入口、评估入口及新工作台均可使用同一套参数。工作区明确保存的偏好和单次覆盖优先，已保存的任务按自身快照恢复。`SearchConfig` 实例可以携带一套完整的显式配置。新工作台在保存和预览时只写本地。启动真实检索前须在任务中允许外部调用。默认 Ark 向量与搜索模型使用 `ARK_API_KEY`。[仓库配置](../../../configs/search.yml) · [搜索入口](../../../finmy/search/pipeline.py) · [工作台偏好](../../../finmy/workbench/search_defaults.py)

新任务将超时策略记录为 `separate_v1`。工作台中的「来源抓取超时」对应 `timeout`，「搜索渠道超时」对应 `search_timeout`，Ark 向量使用 `research_direction.embedding.timeout`。仓库预设分别是 15、15、10 秒。HTTP 客户端超时不保证整次操作在指定秒数内结束。PDF/OCR 的页面预算、OCR 读取预算、模型流超时和重试等待分别计算。旧任务缺少此标记时继续按原抓取超时请求渠道与向量，保留旧快照。主管可用 [`plan`](../workflow/supervisor-execution.md) 查看本工作区的实际新任务参数。

## 4.2 工作台交接

1. **划定范围。** 在「数据集 → 人物事件」选择人物和 Event，核对时期、纳入和排除范围，保存检索任务。启动后，可在任务中心查看实际调用、阅读、来源与缺口。
2. **检查缺口。** 打开「资料与交接」核对来源、交付正文和未决问题。已有正文但缺关键依据时，页面可能显示「检索已结束 · 有缺口待核对」。空包显示「检索已结束 · 无可交接正文」。程序的停止原因与材料是否适于构建分别显示。
3. **确认版本。** 确认材料即可把此次交接收录到 Event 的 `search/`。其中 `builder-input.json` 是确认的构建输入，`sources.csv` 记录实际入选来源，`manifest.json` 记录版本与摘要，`search-summary.md` 供人阅读。也可在检查完交接后直接保存人物构建任务。
4. **冻结输入。** 创建构建任务时，核对范围摘要、交接版本和样本来源，把 `person_event` 和 `source_registry` 写入 `user_query.extras`，保留交付的 `samples` 正文。执行目录的 `input.json` 固定本次 Builder 输入。每张图绑定自己的输入与来源。图的内容审核和正式收录独立进行。

确认前，先区分“有正文可交接”和“充分支持核心问题”。交接版本只固定当时选中的材料。[输入冻结](../../../finmy/person_epg/input.py) · [工作台收录](../../../finmy/workbench/collection.py) · [构建流程](../builder/3-construction-flow.md)

## 4.3 恢复与核查

暂停、继续和重试沿用同一任务的来源版本、已审核的区间、记忆和累计用量。工作台的「调整运行上限」记录显式变更。改变交接预算可基于原清单再次组装，生成独立交接修订，已确认构建任务仍可指回当时的材料。模型、搜索服务与向量分别统计，向量缓存按模型、维度和编码方式隔离。[运行控制](../../../finmy/search/control.py) · [工作台操作](../../workflows/event-workbench.md)

Ark Embedding 遇到连接或读取超时等网络异常时，首次请求后最多重试两次，间隔为 2 秒、5 秒；每次尝试分别记录。默认 `on_error: raise` 下，耗尽重试后保存为 `paused / embedding_unavailable`，不切换检索方式。工作台点击「开始／继续」恢复同一任务；CLI 可省略 `--task` 和 `--config`，使用原 `--root`、`--task-id` 加 `--execute`。成功生成的向量会复用；若模型已经返回决策，保存的 `pending_action` 会优先重放，不重复调用模型或增加模型用量。旧版已失败任务仍可点击「重试」，但只能利用当时实际保存的状态。

排查某项事实缺失时，可依次查看候选来源、正文获取状态、展示过的原文位置、核心选取与额度舍弃、最终 `sample_ranges`，最后再查 Builder 使用了哪些引文。这样可以区分需要补资料、调整阅读、检查组装或核对人物归属的情况。

### 出错后从哪里继续

先查 `run.json` 的 `status`、`stop_reason` 和 `pending_action`，再按决策编号查模型请求与工具结果。**重试请求、重放已保存的决策和重新搜索会消耗不同的额度。**

| 现场 | 程序如何处理 | 恢复前核对 |
| --- | --- | --- |
| 动作参数被拒或原文待审 | 回传原因，暂缓对应工具。已发出的模型请求计入用量 | 查看 `action_deferred` 或 `action_error`，不要把未执行的动作计为搜索失败 |
| 模型流连续 30 秒未收到数据 | 额度允许时最多再试两次，每次请求单独计数。仍超时则暂停 | 同一 `decision_call` 下逐次核对 `model_call`。空闲超时不限制整个任务的总时长 |
| 向量服务在动作执行中中断 | 严格模式下回滚本次动作的状态变更，保存待执行决策 | 查 `action_rolled_back` 与向量缓存。重放决策不保证外部请求只发生一次 |
| 用户暂停或配置错误 | 保留已有记录，不自动把未完成的材料认定为交付 | 分别检查暂停请求或权限与配置，再显式继续或重试 |
| 研究视图超过硬上限 | 改用收尾视图，仍超限则停止发送该请求 | 检查是否产生[应急交接](../../workflows/search-scope-recovery.md#结束研究后如何判断交付)，并核对未解决的缺口 |

渠道请求、模型调用和向量请求各有自己的限制。费用账本用于核算，当前没有统一的任务金额、总时长或跨工具错误次数熔断。需要查证某轮发生了什么时，使用[原始事件回放](6-raw-event-log.md)，继续执行仍使用任务断点。

[请求重试](../../../finmy/search/model_transport.py) · [动作与断点](../../../finmy/search/agent.py) · [构建前冻结](../../../finmy/person_epg/input.py)

### 预算、低收益和动作被拒同时触发，先看哪个？

[停止条件测试](../../../tests/test_search_runtime_equivalence.py)把模型调用上限设为 10 次，预留 2 次收尾。下面是三个独立的断点，都没有保存过收尾原因，也没有可用的补救步骤。

| 已用调用 | 连续无实质增益 | 连续拒绝 | `finalization_reason` |
| ---: | ---: | ---: | --- |
| 7 | 5 | 5 | `research_path_stall` |
| 7 | 6 | 5 | `substantive_stall` |
| 8 | 6 | 5 | `model_call_budget` |

最后一行仍有两次调用，但都已留给交接。恢复旧任务时先看 `run.json` 的 `finalization_trigger`。若已有记录，[`stopping.evaluate`](../../../finmy/search/stopping.py) 优先沿用它。即便计数与最后一行相同，也可能看到原先保存的 `research_path_stall`。

## 4.4 按决策核对轨迹

从任务目录打开 `runs/initial/trace.jsonl`。先看最近一条适用于该轮的 `trace_profile`，核对代码、系统提示和配置的 SHA256。再按 `decision_call` 聚合同一次决策。模型重试沿用决策编号，每次实际请求有独立的 `model_call`。

同一轮可能留下多次请求，一次阅读的收益也可能在几轮之后才得到确认。按下面三条线索分别查，避免用日志行号配对。

```mermaid
flowchart LR
  D["决策编号 decision_call"]
  D --> R["多路召回与融合排名"]
  R --> V["裁剪与实际注入位置"]
  D --> A["工具动作指纹"]
  A --> G["新增证据的发起轮与复核轮"]
  D --> T["请求编号 model_call"]
  T --> L["按模块分摊输入 Token"]
    classDef input fill:#142D4E,stroke:#75B5D6,color:#F6EBCB,stroke-width:2px
    classDef process fill:#24558A,stroke:#83BCDC,color:#FFF8DF,stroke-width:2px
    classDef core fill:#E9B949,stroke:#B8862D,color:#172D48,stroke-width:2px
    classDef output fill:#467D96,stroke:#93C9D5,color:#FFFFFF,stroke-width:2px
    class D input
    class R,T process
    class A core
    class V,G,L output
    linkStyle default stroke:#7297B6,stroke-width:2px
```

| 要查的问题 | 在轨迹中怎样核对 |
| --- | --- |
| 召回后是否真正展示 | 查 `context_size.memory_trace`。比较 `rankings` 的各路和融合前十名与 `injected` 的实际条目。用 `level` 区分索引和详情。`start` 从序列化后的用户消息第 0 个字符起算，长度为 `chars` |
| 缺的是条目还是详情 | 查 `omitted` 中未展示的来源和事实，再查 `detail_denied` 中未展开的条目。待复核项另看 `review.deferred`，区分 `original_unavailable` 和 `context_limit` |
| 哪次动作带来了增量 | 查 `action_completed.action_sha256` 辨认动作。用 `direction_id` 和 `origin_call` 关联 `direction_attempt` 与 `direction_review`。看 `resolved_call`、`outcome` 和 `gain_ids`，复核可能晚于发起。暂缓的动作没有执行指纹 |
| 输入用量花在哪里 | 查 `model_attempt.token_ledger`，按 `model_call` 去重。总量取服务商上报的输入，含缓存命中。各模块默认按 UTF-8 字节权重估算。可将 `FINMY_SEARCH_TOKENIZER_JSON` 指向匹配的本地分词器文件，加载失败时回退到字节权重 |

记忆轨迹和账本只写入日志，不加入模型输入。显式召回的结果虽然出现在反馈区，账本仍归入 `memory`。分项用于比较上下文组成，计费以服务商记录为准。[记忆轨迹](../../../finmy/search/memory_trace.py) · [输入账本](../../../finmy/search/token_ledger.py)

### 模型请求与用量样本

以下统计只覆盖人物 Event 的 Search 决策模型 `ark/deepseek-v4-1-flash-261017`。工作台归档回答跨事件的总量问题，逐轮轨迹用于解释命中位置和成本。两组有 3 个相同任务，不能相加。

| 记录来源 | 统计范围 | 输入 token | 其中缓存命中 | 命中占比 |
| --- | --- | ---: | ---: | ---: |
| EPG-Dataset 工作台归档 | 38 个事件，1,626 次有用量的请求 | 31,257,796 | 9,265,408 | 29.64% |
| 本地逐轮轨迹 | 5 个事件的 22 次运行，631 次有用量的请求 | 11,799,978 | 4,507,648 | 38.20% |

- **工作台归档**　取 [EPG-Dataset 快照](https://github.com/AgenticFinLab/EPG-dataset/tree/0ebf92a1be4363a4e216bc8eaba2edbdc36ed855/workbench/search) 的 `summary.json`。40 个任务中 2 个没有模型请求。其余任务按 `monetary_cost.lines` 筛选同一模型，累加同时具备 `input_tokens` 和 `cached_tokens` 的行。1,640 次请求中有 14 次用量不完整。
- **逐轮轨迹**　取 2026 年 12 月 9 至 30 日留存的 `runs/initial/trace.jsonl`。按任务编号去掉重复副本，纳入 8 次 `finished` 和 14 次 `insufficient`。共 20 个历史代码指纹，17 次运行集中在同一事件。两组命中率之差不能归因于版本变更。

### 推理占了多少输出

逐轮轨迹有 631 个决策，发生 2 次流式空闲超时重试，共发出 633 次模型请求。两次超时缺少用量，其余 631 次都以 `stop` 结束。客户端收到首个流式数据块的中位时间为 **1.121 秒**，成功请求耗时中位数为 **16.68 秒**。首个数据块可能还没有动作正文，不能把这段耗时当作模型的纯预填充时间。

默认配置的 `reasoning_effort` 为 `high`，推理和最终动作共用 16,384 个输出 token 的上限。上述请求共上报 **2,203,804** 个输出 token，其中 **1,637,960** 个用于推理，占 **74.32%**。核算时取 `completion_tokens_details.reasoning_tokens` 作分项，不能再加到 `completion_tokens` 上。

[流式客户端](../../../finmy/search/model_transport.py)分别统计推理字符和正文字符，只将正文交给动作解析器。上一轮的研究决定、证据和策略反思可进入下一轮，推理草稿不写进后续消息。排查输出超限时，同时核对 `finish_reason` 和推理用量，不能只看最终 JSON 多长。

### KV Cache 与可观测的前缀命中

推理服务在生成过程中可以复用前文的键和值。Search 在客户端能直接核对的是服务商上报的缓存输入量。当前轨迹没有服务端 KV 显存占用、缓存驻留时间或逐层复用数据。

**有多少请求命中过，与多少输入被复用，是两个问题。** 631 次有用量的请求中，621 次至少命中过一个 token，占 98.42%。按输入量加权，命中占比为 **38.20%**。计算时用 `model_attempt.attempt_usage` 中的 `prompt_tokens_details.cached_tokens` 总和除以 `prompt_tokens` 总和。输入总量已含命中部分，同一次请求的 `model_response.usage` 不再重复计入。

下图把常规研究与强制收尾的[消息分段](../../../finmy/search/protocol.py)对齐。深蓝标出相同前缀，星黄标出最早出现差异的位置。色块仅表示顺序和文本比较结果。

```mermaid
block-beta
    columns 2
    a["研究"] h["收尾"]
    b["系统指令"] i["系统指令"]
    c["任务"] j["任务"]
    d["检索计划"] k["检索计划"]
    e["工具约束"] l["空约束"]
    f["研究状态"] m["收尾状态"]
    g["可选动作"] n["只许结束"]
    classDef prefix fill:#142D4E,stroke:#75B5D6,color:#F6EBCB
    classDef split fill:#E9B949,stroke:#B8862D,color:#172D48
    classDef header fill:#24558A,stroke:#83BCDC,color:#FFF8DF
    classDef tail fill:#93C9D5,stroke:#467D96,color:#142D4E
    class b,c,d,i,j,k prefix
    class e,l split
    class a,h header
    class f,g,m,n tail
```

用[原始事件日志](6-raw-event-log.md)核对一份与当前 Search 代码指纹 `913d07875` 相同的运行。31 次请求都是 `system` 与 `user` 两条消息。比较相邻请求的序列化文本，30 对中，27 对最先变在 `sources`，2 对变在 `source_leads`，最后转入收尾时变在 `tool_constraints`。

其中 19 对的系统消息相同，用户消息也有完全相同的 17,901 字符公共前缀。后一次请求的缓存命中量仍分布在 6,144、7,168 和 7,424 个 token。**文本比较能定位哪里开始变化，实际复用量要读回执。** 字符长度、分区估算和缓存 token 数不能互换。

### 工具说明占多大空间

[阅读回执统计](1-task-and-sources.md#阅读返回成功后还有多少新正文)对应的 4 次运行都有分区账本。116 次请求共输入 2,086,062 个 token，其中 `tools` 分区估算为 112,016 个，占 **5.37%**。该区包含工具约束、允许动作、阅读策略与输出结构。系统指令中涉及工具的文字计入 `system`，工具返回的正文另计。排查长文挤占窗口时，应继续查 `evidence` 和 `sources`。

![四次运行的累计输入堆叠条形图。任务、系统、来源三项共占约 62.5%，工具说明占 5.37%。](images/search-token-ledger.svg)

每行汇总一次运行的全部请求，左侧标识取任务编号 SHA-256 的前六位。图例百分比按四次运行的输入总量加权。任务、系统和来源合计 **1,303,905 token**，占 **62.51%**。核对单次请求的成本时，还要把不同运行的请求次数分开看。[证据预算图](3-evidence-and-handoff.md#额度有余为什么仍有来源落选)沿用其中的 `0646cd`，那张图统计交接字符数。

这批账本按 UTF-8 字节权重分摊。各区可以用来定位输入的大头，服务商只上报整个请求的命中量，无法据此认定工具说明命中了多少。

### 缓存对决策模型费用的影响

按[仓库历史价表](../../../finmy/workbench/pricing.py)逐请求保留完成时段、输入与输出量，只把缓存命中量改为零再算一次。下表覆盖同一批 631 次有用量的请求。

| 计价方式 | 输入 | 输出 | 模型合计 |
| --- | ---: | ---: | ---: |
| 按回执中的缓存量估算 | ¥9.98 | ¥11.82 | ¥21.80 |
| 全部输入按未命中估算 | ¥15.90 | ¥11.82 | ¥27.72 |

按未取整金额计算，已有缓存相对全价输入节省约 **¥5.92**，占无缓存模型费用的 **21.35%**。估算使用 2026 年 12 月 6 日版仓库价格，未计搜索渠道、向量、历史重排和构建费用。它描述这批请求已经获得的折扣，不能当作一次提示词改动带来的新增收益。

### 离线重建某轮记忆

轨迹能告诉你某一轮执行了什么。要核实程序最终保留了哪些判断，再按相同的 `decision_call` 查询 `raw_events.jsonl`。

| 记录 | 含义 |
| --- | --- |
| `model_request`、`model_response` | 保存实际系统和用户消息以及解析前的回复。按 `request` 找到请求。失败时保留已收到的正文，不采集推理流或认证请求头。工作台通过 `trace.jsonl` 的 `response_blob` 读取回复 |
| `provider_response`、`provider_failure` | 搜索服务返回的 JSON 在标准化前保存。显式错误只记错误码或错误类型。`responses/<编号>.json` 只保存 `provider` 和 `blob`，评测与费用核对共用原始回执 |
| `tool_result`、`action_deferred`、`action_rolled_back` | 区分实际执行、暂缓与回滚。复用待执行决策时不重复请求模型 |
| `memory_commit` | 首次保存当前记忆，后续记录生效的变更。复核与原件坐标均按当轮结果保留。无新决策的应急收尾使用空的 `decision_call` |

按[离线验证步骤](6-raw-event-log.md#62-离线验证)检查日志、载荷和原件，导出指定提交的记忆。离线回放无需调用模型，也无需读取 `run.json` 或向量缓存。若要继续执行，请回到[原任务断点](#43-恢复与核查)。

### 交付文件与版本

`handoffs/<版本号>/` 保存选材记录、Builder 输入和适用时的完整材料清单。运行目录下的同名文件通过硬链接指向当前版本，要求文件系统支持硬链接。重新组装会创建新版本并替换链接。请勿原地修改文件，这会同时改动两个路径的内容。确认、收录和恢复时会用 `run.json` 中的 `handoff_sha256` 核验内容。

### 离线核对输入用量

在已有检索任务目录用 Bash 运行。脚本只读轨迹，逐次比较各分项合计与上报总量。输出依次为决策编号、请求编号、输入总量和核对结果。正常为 `OK`。旧轨迹缺少账本或服务商未上报用量时显示 `N/A`，不能按零计算。

```bash
python - runs/initial/trace.jsonl <<'PY'
import json
import sys

attempts = {}
with open(sys.argv[1], encoding="utf-8") as trace:
    for line in trace:
        row = json.loads(line)
        if row.get("action") == "model_attempt" and "model_call" in row:
            attempts[row["model_call"]] = row
if not attempts:
    print("N/A")
for call, row in attempts.items():
    ledger = row.get("token_ledger") or {}
    total = ledger.get("input_tokens")
    parts = ledger.get("estimated_by_section")
    status = "N/A"
    if total is not None and parts is not None:
        status = "OK" if sum(parts.values()) == total else "MISMATCH"
    print(row.get("decision_call", "-"), call, total if total is not None else "-", status)
PY
```

### 离线回归

按[环境说明](../../../ENVIRONMENT.md)配置 Python 3.12、检索依赖和同级 `lmbase`。在仓库根目录激活虚拟环境并安装 `pytest` 后，用 Bash 运行以下测试，无需真实搜索或模型密钥。

```bash
export PYTHONPATH="$PWD/../lmbase"
python -m pytest -q \
  tests/test_search_{context_projection,recent_floor,semantic_floor,state_context}.py \
  tests/test_search_{tool_contract,target_match,semantic_memory,memory_trace}.py \
  tests/test_search_{decision_trace,trace_gain,rank_trace,token_ledger}.py
```

确认测试通过。重点核对错页不会新增已读区间、受限窗口会优先保留最近动作和可完整放入的待审原文、重试不重复计算同一次请求的用量。

全量回归另需[通用流水线环境](../../workflows/sparse-rag-build.md)、`pypdf`、Playwright 和本机 Chromium。将 `FINMY_TEST_CHROMIUM` 设为浏览器可执行文件的绝对路径。Linux 最小环境还应检查浏览器依赖和字体。继续在仓库根目录运行以下命令。

```bash
python -m pytest -q -rs
```

检查输出中的失败和跳过项。未设置 `FINMY_TEST_CHROMIUM` 时，人物图的视口测试会被跳过。

## 复读、渠道和交接

工作台排查时，先确定要核对的是本次操作、渠道请求，还是已确认的交接快照。

- 新任务沿用工作区覆盖项。旧表单若保存了整套内部默认值，升级时只恢复表单无法设置的默认策略，显式局部关闭仍有效。历史任务沿用自身快照。
- 位置阅读只传 `location`，关键词阅读只传 `query`。研究问题保存在 `question`。同时传入有效关键词和坐标时，程序会要求修正，保留原问题。已有重读限制仍按来源版本和已标记区间判断，新增标记或新的原文不会被一概跳过。
- 「运行过程」分别统计新增原文、复读、已抑制重复和未返回区间。复读可用于核对出处。模型调用计入累计额度，即使动作没有执行。
- 默认继续向所有选定渠道请求。可在设置或单次任务中开启 `provider_backoff`。同一渠道连续三次连接或超时失败后，若 60 秒内再次请求且先前渠道已返回结果，可略过这一轮。下一次该渠道的非缓存查询会恢复探测。没有其他结果时仍会尝试。已发出的失败请求计入额度，缓存命中和暂缓不计。鉴权失败按配置错误处理。
- 「资料与交接」优先展示事件和人物的原文位置，来源获取问题、阅读与选材记录分组保留。缺少核心依据时，交给主管执行[检索恢复](../workflow/search-recovery.md)。新检索交接在 `core_review` 保留每条引证的来源和样本坐标以及哈希。父任务用量和当前用量分列。若旧父记录缺失用量，合计为空。
- 本机「资料与交接」和已确认材料页按交接时的快照展示[阅读与分类记录](../workflow/supervisor-execution.md#3--确认实际原文再冻结)。未展示的原文没有经过模型判断。延后分类的原文可能已经进入交接，请按具体引证核对。
