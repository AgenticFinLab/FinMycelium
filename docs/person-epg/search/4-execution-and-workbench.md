# 4 · 配置、工作台与恢复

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

## 4.2 工作台交接

新任务将超时策略记录为 `separate_v1`。工作台中的「来源抓取超时」对应 `timeout`，「搜索渠道超时」对应 `search_timeout`，Ark 向量使用 `research_direction.embedding.timeout`。仓库预设分别是 15、15、10 秒。HTTP 客户端超时不保证整次操作在指定秒数内结束。PDF/OCR 的页面预算、OCR 读取预算、模型流超时和重试等待分别计算。旧任务缺少此标记时继续按原抓取超时请求渠道与向量，保留旧快照。主管可用 [`plan`](../workflow/supervisor-execution.md) 查看本工作区的实际新任务参数。

1. 在「数据集 → 人物事件」选择人物和 Event，核对时期、纳入和排除范围，保存检索任务。启动后，可在任务中心查看实际调用、阅读、来源与缺口。
2. 打开「资料与交接」核对来源、交付正文和未决问题。有有效正文但仍缺关键依据可显示「检索已结束 · 有缺口待核对」。空包显示「检索已结束 · 无可交接正文」。程序的停止原因与材料是否适于构建分别显示。
3. 确认材料即可把此次交接收录到 Event 的 `search/`。其中 `builder-input.json` 是确认的构建输入，`sources.csv` 记录实际入选来源，`manifest.json` 记录版本与摘要，`search-summary.md` 供人阅读。也可在检查完交接后直接保存人物构建任务。
4. 创建构建任务时，核对范围摘要、交接版本和样本来源，把 `person_event` 和 `source_registry` 写入 `user_query.extras`，保留交付的 `samples` 正文。执行目录的 `input.json` 固定本次 Builder 输入。每张图绑定自己的输入与来源。图的内容审核和正式收录独立进行。

默认人物 Builder 使用 Ark Kimi K3.1 Pro。逐来源抽取用 low，一次全文补读和后续归并、组织、关系与背景审查用 high，默认按 Phase 审查，构建期联网补搜默认关闭。[输入冻结](../../../finmy/person_epg/input.py) · [工作台收录](../../../finmy/workbench/collection.py) · [构建流程](../builder/3-construction-flow.md)

## 4.3 恢复与核查

暂停、继续和重试沿用同一任务的来源版本、已审核的区间、记忆和累计用量。工作台的「调整运行上限」记录显式变更。改变交接预算可基于原清单再次组装，生成独立交接修订，已确认构建任务仍可指回当时的材料。模型、搜索服务与向量分别统计，向量缓存按模型、维度和编码方式隔离。[运行控制](../../../finmy/search/control.py) · [工作台操作](../../workflows/event-workbench.md)

Ark Embedding 遇到连接或读取超时等网络异常时，首次请求后最多重试两次，间隔为 2 秒、5 秒；每次尝试分别记录。默认 `on_error: raise` 下，耗尽重试后保存为 `paused / embedding_unavailable`，不切换检索方式。工作台点击「开始／继续」恢复同一任务；CLI 可省略 `--task` 和 `--config`，使用原 `--root`、`--task-id` 加 `--execute`。成功生成的向量会复用；若模型已经返回决策，保存的 `pending_action` 会优先重放，不重复调用模型或增加模型用量。旧版已失败任务仍可点击「重试」，但只能利用当时实际保存的状态。

排查某项事实缺失时，可依次查看候选来源、正文获取状态、展示过的原文位置、核心选取与额度舍弃、最终 `sample_ranges`，最后再查 Builder 使用了哪些引文。这样可以区分需要补资料、调整阅读、检查组装或核对人物归属的情况。

## 4.4 按决策核对轨迹

从任务目录打开 `runs/initial/trace.jsonl`。先看最近一条适用于该轮的 `trace_profile`，核对代码、系统提示和配置的 SHA256。再按 `decision_call` 聚合同一次决策。模型重试沿用决策编号，每次实际请求有独立的 `model_call`。

```mermaid
flowchart LR
  D["决策编号<br/>decision_call"]
  D --> R["多路召回与融合排名"]
  R --> V["裁剪与实际注入位置"]
  D --> A["工具动作指纹"]
  A --> G["发起轮与复核轮<br/>关联新增证据"]
  D --> T["请求编号<br/>model_call"]
  T --> L["输入 Token 账本<br/>按模块分摊"]
  classDef rootNode fill:#172F67,stroke:#172F67,color:#FFF1C5
  classDef memory fill:#315BAC,stroke:#315BAC,color:#F5F7FF
  classDef action fill:#9BD1DD,stroke:#679DBD,color:#112B4D
  classDef usage fill:#F3BD30,stroke:#E2A922,color:#1A2D54
  class D rootNode
  class R,V memory
  class A,G action
  class T,L usage
  linkStyle default stroke:#7888A4,stroke-width:1.4px
```

| 要查的问题 | 在轨迹中怎样核对 |
| --- | --- |
| 召回后是否真正展示 | 查 `context_size.memory_trace`。比较 `rankings` 的各路和融合前十名与 `injected` 的实际条目。用 `level` 区分索引和详情。`start` 从序列化后的用户消息第 0 个字符起算，长度为 `chars` |
| 缺的是条目还是详情 | 查 `omitted` 中未展示的来源和事实，再查 `detail_denied` 中未展开的条目。待复核项另看 `review.deferred`，区分 `original_unavailable` 和 `context_limit` |
| 哪次动作带来了增量 | 查 `action_completed.action_sha256` 辨认动作。用 `direction_id` 和 `origin_call` 关联 `direction_attempt` 与 `direction_review`。看 `resolved_call`、`outcome` 和 `gain_ids`，复核可能晚于发起。暂缓的动作没有执行指纹 |
| 输入用量花在哪里 | 查 `model_attempt.token_ledger`，按 `model_call` 去重。总量取服务商上报的输入，含缓存命中。各模块默认按 UTF-8 字节权重估算。可将 `FINMY_SEARCH_TOKENIZER_JSON` 指向匹配的本地分词器文件，加载失败时回退到字节权重 |

记忆轨迹和账本只写入日志，不加入模型输入。显式召回的结果虽然出现在反馈区，账本仍归入 `memory`。分项用于比较上下文组成，计费以服务商记录为准。[记忆轨迹](../../../finmy/search/memory_trace.py) · [输入账本](../../../finmy/search/token_ledger.py)

### 离线重建某轮记忆

Agent Search 会在 `run.json` 旁追加 `raw_events.jsonl`。每条记录以 `previous` 连接上一条，`blob` 指向 `raw_blobs/<SHA256>.json.gz`。内容相同的重试共用一份压缩文件。归档时一起保存任务目录的 `sources/`，包括各版本的 `raw` 和 `parsed.json`。其中可能有完整提示词、任务信息和原文，只在受控目录保留。

| 记录 | 含义 |
| --- | --- |
| `model_request`、`model_response` | 保存实际系统和用户消息以及解析前的回复。按 `request` 找到请求。失败时保留已收到的正文，不采集推理流或认证请求头。工作台通过 `trace.jsonl` 的 `response_blob` 读取回复 |
| `provider_response`、`provider_failure` | 搜索服务返回的 JSON 在标准化前保存。显式错误只记错误码或错误类型。`responses/<编号>.json` 只保存 `provider` 和 `blob`，评测与费用核对共用原始回执 |
| `tool_result`、`action_deferred`、`action_rolled_back` | 区分实际执行、暂缓与回滚。复用待执行决策时不重复请求模型 |
| `memory_commit` | 首次保存当前记忆，后续记录生效的变更。复核与原件坐标均按当轮结果保留。无新决策的应急收尾使用空的 `decision_call` |

在仓库根目录运行。将 `RUN` 替换为实际运行目录，`--decision` 使用日志中已有的决策编号，省略时取最近一次提交。

```bash
RUN='output/search/<task_id>/runs/initial'
python -m finmy.search.raw_log "$RUN" --decision 1 --output memory-1.json
python -m finmy.search.raw_log "$RUN"
```

命令校验事件链、压缩内容、逐次记忆摘要和版本化原件，无需读取 `run.json`、向量缓存或调用外部服务。只在指定新文件时输出完整记忆。结果可从 `fact_checks`、`priority_passages` 和 `passage_reviews` 追到原文与当轮复核，不能代替执行断点。请新建任务使用此格式，旧轨迹请用生成它们的代码读取。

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

- 新任务沿用工作区覆盖项。旧表单若保存了整套内部默认值，升级时只恢复表单无法设置的默认策略，显式局部关闭仍有效。历史任务沿用自身快照。
- 位置阅读只传 `location`，关键词阅读只传 `query`。研究问题保存在 `question`。同时传入有效关键词和坐标时，程序会要求修正，保留原问题。已有重读限制仍按来源版本和已标记区间判断，新增标记或新的原文不会被一概跳过。
- 「运行过程」分别统计新增原文、复读、已抑制重复和未返回区间。复读可用于核对出处。模型调用计入累计额度，即使动作没有执行。
- 默认继续向所有选定渠道请求。可在设置或单次任务中开启 `provider_backoff`。同一渠道连续三次连接或超时失败后，若 60 秒内再次请求且先前渠道已返回结果，可略过这一轮。下一次该渠道的非缓存查询会恢复探测。没有其他结果时仍会尝试。已发出的失败请求计入额度，缓存命中和暂缓不计。鉴权失败按配置错误处理。
- 「资料与交接」优先展示事件和人物的原文位置，来源获取问题、阅读与选材记录分组保留。缺少核心依据时，交给主管执行[检索恢复](../workflow/search-recovery.md)。新检索交接在 `core_review` 保留每条引证的来源和样本坐标以及哈希。父任务用量和当前用量分列。若旧父记录缺失用量，合计为空。
- 本机「资料与交接」和已确认材料页按交接时的快照展示[阅读与分类记录](../workflow/supervisor-execution.md#3--确认实际原文再冻结)。未展示的原文没有经过模型判断。延后分类的原文可能已经进入交接，请按具体引证核对。
