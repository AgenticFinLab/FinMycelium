# 1 · 任务与来源

## 1.1 一次任务的边界

从数据集目录选择一条 Event，沿用研究计划中的说明、纳入范围、排除范围和可用线索。工作台保存确认后的范围。不同 Event 分别计数、保存来源版本和生成交接，即使它们属于同一人物或使用了同一份年报。[目录到检索任务的实现](../../../finmy/dataset.py)

| 输入 | 用途 |
| --- | --- |
| `catalog` | 固定 `kind=person_event`、人物、storyline、Event 的 ID 与名称及目录快照 |
| `query_text`、`target_name` | 保存这次实际的研究要求与研究对象。工作台把事件说明和确认的范围写入研究要求 |
| `research_scope.period / include / exclude` | 界定行动发生的时期和本次所研究的经过。之后发表的访谈、判决、回顾仍有取证价值 |
| `key_words`、`seed_urls` | 为首次探索提供入口。研究计划的陈述与来源线索都要回原文核实 |
| `publication_start / publication_end` | 需要限制材料发表日期时显式设置，默认留空 |

人物 Event 总是建立针对该事件的检索计划，包括题名仅描述家庭或公共事务、没有单独命名交易对手的情形。初搜与补搜共用搜索服务、阅读工具和预算。查询与阅读关键词可按来源语言调整，必要时使用别名或追溯原始语言。交付说明使用英文，引文和正文保留原语言。[范围与检索计划](../../../finmy/search/topic.py) · [公共检索工作流](../../workflows/search-enhancement.md)

## 1.2 从候选到原文

| 对象 | 怎样辨认 | 供后续使用的信息 |
| --- | --- | --- |
| 候选来源 | 搜索结果中的 URL、标题、摘要或种子链接 | 发现渠道和实际查询。一个 URL 可由多个服务找到 |
| 保存的来源 | 规范化 URL 对应稳定的 `source_id` | 获取状态、元数据、原始出处及历次内容版本 |
| 一次正文版本 | `version` 绑定所存原始内容的 SHA256，解析结果另有哈希 | 正文块、原语言、可获得的标题和发布日期。局部正文和获取失败各自留痕 |
| 一段原文 | `source_id / version / block / start / end` | `[start, end)` 是解析后该块中的字符区间，可逐字还原。展示过的区间还可用 `passage_id` 引用 |

搜索摘要可帮助决定先读哪份材料。已缓存正文可用于局部阅读。URL 很有价值但尚无正文时也可试读。正文获取失败后，可以沿已有链接追到原始公告、访谈或另一份公开载体。对只拿到一部分的来源应记录边界，特别是说话者、问答上下文、文件附件或表格表头缺失时。[原文与版本](../../../finmy/search/sources.py) · [阅读位置](../../../finmy/search/reading.py)

### 从来源索引到原文

**一份正文已经落盘，怎样知道模型究竟看过哪几段？** 从来源索引找到版本，再核对该版本的展示区间。下面沿一条最终保留的证据回看各步记录。

```mermaid
flowchart LR
    A["候选线索"] -->|取得正文| B["已存版本"]
    B -->|预览或阅读| C["已展示区间"]
    C -->|核对原文| D["保留的证据"]
    D -->|核验交接包| E["实际交付区间"]
    classDef ink fill:#203B89,stroke:#13285D,color:#FFFFFF
    classDef sun fill:#FFDA65,stroke:#B37A13,color:#17254B
    classDef sky fill:#E8EFFF,stroke:#5574B4,color:#152D64
    class A,B sky
    class C sun
    class D,E ink
```

先用标题和来源信息选材。缓存正文可直接预览，缺少上下文时再用 `read_source` 扩读。工具返回的内容可能只有一部分能放进本轮请求。核对模型当时可见的文字，以[展示记录](../../../finmy/search/inspection.py)为准。追查交付遗漏时，再用同一版本的原文坐标对照[交接包](3-evidence-and-handoff.md)。交接包还可包含帮助理解证据的上下文。

[搜索工具](../../../finmy/search/tools.py)对百度、博查返回的缺正文线索，可并发补抓符合条件的网页，最多同时下载三份。解析和写入仍按顺序进行，下载线程共享同一研究任务，不各自决定下一步。

## 1.3 抓取成功后，怎样确认原件

先看来源的 `status`。只有 `success` 和 `partial` 进入原件检查。再按 `source_id` 和 `version` 查看 `target_match`。HTML 会核对请求地址、最终地址、标题和正文开头。仅换域名不会判为错页。其他格式通过获取检查后默认记为 `matched`。

```mermaid
flowchart TD
  A["抓取成功或部分成功"] --> B{"是目标原件吗？"}
  B -->|matched| M["匹配 · 正常阅读<br/>仍需核对事实"]
  B -->|uncertain| U["待确认 · 可核对一般事实<br/>指定原件仍待核实"]
  B -->|mismatch| X["错页 · 不返回正文片段<br/>保留原档，改找原件"]
  classDef entry fill:#172F67,stroke:#172F67,color:#FFF1C5
  classDef check fill:#9BD1DD,stroke:#679DBD,color:#112B4D
  classDef ok fill:#315BAC,stroke:#315BAC,color:#F5F7FF
  classDef wait fill:#F3BD30,stroke:#E2A922,color:#1A2D54
  classDef wrong fill:#E5EAF3,stroke:#54698E,stroke-dasharray:5 3,color:#203354
  class A entry
  class B check
  class M ok
  class U wait
  class X wrong
  linkStyle default stroke:#7888A4,stroke-width:1.4px
```

- **匹配**　继续核对原文位置、说话者和事实。指定来源还要有实际阅读记录。
- **待确认**　保留能独立支持一般事实的区间。若任务指定了原件，继续核实出处。这些区间不能单独满足指定原件要求。
- **错页**　抓取状态和原档留作核查。此次阅读的 `spans` 为空，`progress.new_chars` 为零，不新增已读区间。缓存也会跳过错页。取得新版本后，先核对新版本再阅读。

旧任务缺少判定时会按保存的版本重新检查。排查历史标记时，按标记绑定的版本核对，避免用新版本的结果替代旧版本。[原件检查](../../../finmy/search/sources.py) · [指定来源判定](../../../finmy/search/scope.py) · [回归测试](../../../tests/test_search_target_match.py)

### 阅读返回成功后，还有多少新正文

在[逐轮样本](4-execution-and-workbench.md#模型请求与用量样本)中，4 次运行的系统指令指纹与当前版本相同，均针对同一事件。下图按这 4 次运行的 `read_source` 回执逐层筛选。各列都是阅读次数，同一来源可以读多次。

```mermaid
flowchart LR
    A["阅读回执 · 88"] --> B["取得全部或部分正文 · 81"]
    B --> C["目标匹配 · 79"]
    C --> D["返回原文区间 · 69"]
    D --> E["读到新字符 · 61"]
    A --> F["抓取失败 · 7"]
    B --> G["错页 · 2"]
    C --> H["无返回区间 · 10"]
    D --> I["只有已读文字 · 8"]
    classDef ink fill:#203B89,stroke:#13285D,color:#FFFFFF
    classDef sun fill:#FFDA65,stroke:#B37A13,color:#17254B
    classDef sky fill:#E8EFFF,stroke:#5574B4,color:#152D64
    class A,B,C,D ink
    class E,G sun
    class F,H,I sky
```

**两次错页同时记为 `action_completed` 和 `status=success`。** 工具完成了抓取，原件检查发现内容不符，`target_match=mismatch`，返回的 `spans` 为空。只数成功状态就会把这两次当成读到了目标材料。

目标匹配后仍有 10 次没有返回区间。其中 7 次关键词未命中，2 次标为已读，1 次发生正文版本变化。最后 61 次的 `progress.new_chars` 大于零。要确认新增文字是否支持研究判断，还要看[实际展示与增益归因](4-execution-and-workbench.md#44-按决策核对轨迹)。历史回执缺少 `target_match` 时单列为未知。
