# 1 · 任务与来源

**先确定要研究的时间，再决定要搜哪些材料。** 事件发生期决定哪些行动属于本次研究。材料发表期决定哪些来源能被检索。把两者设成同一个区间，会漏掉事后披露的当时情况。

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

### 捐赠承诺和实际付款，怎样分别要求取证？

[一份捐赠事件样本](../../../tests/test_search_scope_contract.py)的交接包里能搜到 £25,000，也有当事人的任职记录。可这笔钱由谁支付、何时到账，仍然没有对应的原文。查 `scope_coverage.requirements`，实际付款一项仍为 `missing`。

对已确认范围的人物事件，[`requirements_for`](../../../finmy/search/scope.py) 将事件主线和具名人物的参与情况列为必答。由 `research_scope.include` 拆出的细项默认是 `required=false`。如果承诺和履约都要单独验收，建任务时可在顶层 `core_questions` 分列两个问题。

```json
{
  "core_questions": [
    "What terms did the donor agree to in the original pledge?",
    "Which records identify the payer, date and amount of each payment?"
  ]
}
```

这样，承诺函可以回答第一问。要回答第二问，还得查收款记录或逐笔披露。

## 1.2 从候选到原文

搜索结果只提供入口。多个服务可以发现同一个 URL，同一 URL 也可能在两次抓取之间改写正文。要复核一段引文，需要同时回答三个问题。它来自哪份材料？取的是哪个版本？具体落在哪几个字上？

```mermaid
flowchart TB
  A["候选链接 · 标题与摘要"] -->|规范化 URL| S["来源 · source_id"]
  S --> O["先前版本"]
  S --> V["取证版本 · version"]
  V --> B["正文块 · block"]
  B --> C["字符区间 · [start, end)"]
    classDef input fill:#142D4E,stroke:#75B5D6,color:#F6EBCB,stroke-width:2px
    classDef process fill:#24558A,stroke:#83BCDC,color:#FFF8DF,stroke-width:2px
    classDef core fill:#E9B949,stroke:#B8862D,color:#172D48,stroke-width:2px
    classDef output fill:#467D96,stroke:#93C9D5,color:#FFFFFF,stroke-width:2px
    class A,O input
    class S,V process
    class C core
    class B output
    linkStyle default stroke:#7297B6,stroke-width:2px
```

`version` 绑定原始内容的 SHA256，解析结果另记哈希。`[start, end)` 在该版本解析后的单个正文块内计数。展示过的区间也能用 `passage_id` 引用。同一来源后来出现新版本，旧标记仍然指回原来的文字。

搜索摘要可帮助决定先读哪份材料。已缓存正文可用于局部阅读。URL 很有价值但尚无正文时也可试读。正文获取失败后，可以沿已有链接追到原始公告、访谈或另一份公开载体。对只拿到一部分的来源应记录边界，特别是说话者、问答上下文、文件附件或表格表头缺失时。[原文与版本](../../../finmy/search/sources.py) · [阅读位置](../../../finmy/search/reading.py)

### 从来源索引到原文

**落盘、返回、展示、交付是四份不同的记录。** 阅读器可以从缓存中返回若干段，组装器只把其中一部分放进当轮请求。核对当时可见的文字，要看[展示记录](../../../finmy/search/inspection.py)。检查最后送达了什么，再用同一版本的坐标对照[交接包](3-evidence-and-handoff.md)。包内还可能包含后补的上下文。

[搜索工具](../../../finmy/search/tools.py)对百度、博查返回的缺正文线索，可并发补抓符合条件的网页，最多同时下载三份。解析和写入仍按顺序进行，下载线程共享同一研究任务，不各自决定下一步。

## 1.3 抓取成功后，怎样确认原件

先看来源的 `status`。只有 `success` 和 `partial` 进入原件检查。再按 `source_id` 和 `version` 查看 `target_match`。HTML 会核对请求地址、最终地址、标题和正文开头。仅换域名不会判为错页。其他格式通过获取检查后默认记为 `matched`。

![来源状态图。未读来源抓取后区分失败、无正文和成功，再按版本判定匹配、待确认或错页。](images/search-source-states.svg)

[来源获取](../../../finmy/search/sources.py)只在尚无正文版本、失败允许重试且等待期已过时再次发起网络抓取，最多尝试两次。已经取得网页却落到错页时，应改查原始出处。

- **匹配**　继续核对原文位置、说话者和事实。指定来源还要有实际阅读记录。
- **待确认**　保留能独立支持一般事实的区间。若任务指定了原件，继续核实出处。这些区间不能单独满足指定原件要求。
- **错页**　抓取状态和原档留作核查。此次阅读的 `spans` 为空，`progress.new_chars` 为零，不新增已读区间。缓存也会跳过错页。取得新版本后，先核对新版本再阅读。

旧任务缺少判定时会按保存的版本重新检查。排查历史标记时，按标记绑定的版本核对，避免用新版本的结果替代旧版本。[原件检查](../../../finmy/search/sources.py) · [指定来源判定](../../../finmy/search/scope.py) · [回归测试](../../../tests/test_search_target_match.py)

### 阅读返回成功后，还有多少新正文

在[逐轮样本](4-execution-and-workbench.md#模型请求与用量样本)中，4 次运行的系统指令指纹与当前版本相同，均针对同一事件。下图按这 4 次运行的 `read_source` 回执逐层筛选。各条横柱都按阅读次数计数，同一来源可以读多次。

![四次运行共阅读 88 次，其中 81 次取得正文、79 次原件匹配、69 次返回区间、61 次有新增字符。](images/search-read-counts.svg)

88 次阅读中，7 次未能取得正文。**两次错页同时记为 `action_completed` 和 `status=success`。** 工具完成了抓取，原件检查发现内容不符，`target_match=mismatch`，返回的 `spans` 为空。只数成功状态就会把这两次当成读到了目标材料。

目标匹配后仍有 10 次没有返回区间。其中 7 次关键词未命中，2 次标为已读，1 次发生正文版本变化。69 次返回区间的阅读中，8 次只读到了旧文字，剩下 61 次的 `progress.new_chars` 大于零。要确认新增文字是否支持研究判断，还要看[实际展示与增益归因](4-execution-and-workbench.md#44-按决策核对轨迹)。历史回执缺少 `target_match` 时单列为未知。

另一个容易漏查的环节是正文解析。[扫描件离线复查](../experiments/marks-search-reading-and-recovery.md)固定了同一份 24 页 PDF。旧缓存提取了 0 字符，英文 OCR 重放得到 43,969 字符。这一步恢复了可供阅读的文字，涉及人名、金额和期间的判断还须对照原页。
