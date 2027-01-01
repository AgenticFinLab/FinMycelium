# 3 · 原文选择与交接

**能定位一句话，还要能读懂这句话。** 单独截出结论，往往会丢掉前文的说话者、限定条件或提问。把整份材料塞进交接包，又可能让后面的来源无处可放。Search 先保留有依据的原文位置，再把剩余篇幅分给能帮助理解这些位置的文字。

## 3.1 先固定来源，再分配额度

早期[固定材料对照](../experiments/person-event-handoff-assembly.md)里，按来源顺序从头截取，60,000 字符只容纳了 7 个来源中的前 2 个。改为共享余量后，7 个来源都进了交接包，5 组背景却只留下 1 组。数一数入选来源，回答不了关键段落是否完整。

```mermaid
block-beta
    columns 5
    a["原文顺序"]:5
    b["前文"] c["标记"] d["中间段"] e["标记"] f["后文"]
    g["只取核心"]:5
    space h["保留"] space i["保留"] space
    j["补足语境"]:5
    k["指代与条件"] l["保留"] m["衔接经过"] n["保留"] o["相邻说明"]
    classDef label fill:#142D4E,stroke:#75B5D6,color:#F6EBCB
    classDef raw fill:#24558A,stroke:#83BCDC,color:#FFF8DF
    classDef core fill:#E9B949,stroke:#B8862D,color:#172D48
    classDef extra fill:#93C9D5,stroke:#467D96,color:#142D4E
    class a,g,j label
    class b,d,f raw
    class c,e,h,i,l,n core
    class k,m,o extra
```

沿列看同一处原文在三行中的位置。星黄是核心，浅蓝是预算允许时可以补回的语境。格宽不代表字符数，交付时仍按原文顺序排列。

`entity_attribute_windows_v2` 使用冻结的 `semantic_coverage_v1`，优先保留有效引用和实质增益证据。只有语义复核确认整段冗余，才按整段冗余处理。`source_context_v2` 从同一预算中取用余量，扩展时继续排除这些区间。[交接程序](../../../finmy/search/handoff.py) · [语义选材](../../workflows/search-retrieval-selection.md)

| 层次 | 输入与处理 | 输出中可核对之处 |
| --- | --- | --- |
| 完整材料清单 | 固定入选来源版本、可用正文块、标记、范围、问题及排除位置 | `complete_material.json` 中的 `complete_id` 和 `source_versions`，可回到已有原文 |
| 证据核心 | 优先保留有效引用和实质增益；复用已有语义复核确认整段冗余，不再计算人工特征权重 | `selection.json` 的 `selected[].core_ranges` 及标记取舍记录 |
| 上下文扩展 | 从已有核心的来源选原文，先处理影响理解的补充，再依据同一来源的阅读问题寻找相关内容 | `allocation.context_expansion` 的版本、字符数和各候选结果 |
| 最终交接 | 合并重叠范围，按来源原顺序输出，分隔不连续的片段 | `builder_input.json` 中的 `user_query`、`samples[]`。`sample_ranges` 对照样本位置与原块位置 |

### 额度有余，为什么仍有来源落选

以下使用[同一组逐轮样本](4-execution-and-workbench.md#工具说明占多大空间)中的一份交接。运行标识摘要为 `0646cd`，共 31 次模型请求。按 `source_id` 逐层对齐。47 个登记来源中，37 个取得全部或部分正文，17 个在完整材料清单的 `selected` 中，最后 8 个进入交接。图中的漏斗按来源数计，右边的长条按字符数计。

![同一次运行的来源筛选漏斗和字符预算。47 个来源最终交付 8 个，共用 16,884 字符。](images/search-selection-budget.svg)

这次交接保留了 26 个优先标记，核心占 11,160 字符。程序又从其中 2 个来源补入 5,724 字符。剩余 73,116 字符没有继续分给其他来源，因为扩展只从已有核心的来源中选材。看到材料缺失，先查它是否有核心入选，再查扩展有没有碰到预算上限。

复核时，用 `run.json` 的 `sources`、`complete_material.json` 和 `selection.json` 的 `selected` 逐份对齐。字符数见 `allocation.context_expansion` 中的 `core_chars` 与 `added_chars`，余量见 `allocation.unused_chars`。

## 3.2 怎样补上下文

**90,000 字符由全部来源共享**，来源头和省略标记也要占用额度。组装时直接读取冻结原文，不额外调用模型或向量服务。

- **短且主题集中的材料**可以整段交付。一个完整的小节或问答单元最多 4,096 字符，可包含对理解叙述有帮助的旁支。问与答、说话者与后文尽量连读。
- **长文仍按原文位置取材。** 先找相邻的指代、条件、说话者与结果。在同一小节，两处已选位置之间可接回最多两个中间块、合计最多 1,200 字符的连续经过。较远的段落须与该来源关联的问题和事件线索相合。
- **显式排除继续生效。** 已排除范围、结构上独立的导航与联系栏等不参与扩展。某来源没有任何已交付核心时，上下文扩展不会把它单独引入。出处、数字和人名在普通叙述中可以保留。
- **超预算时先保已选核心。** 扩展按优先级分配，同级兼顾不同问题，计算实际渲染新增的字符。整单元放不下时尝试可独立阅读的较短单元，否则记为额度不足。重叠原文只计算一次，额度允许留余。

这里的 4,096 和 1,200 字符分别限制阅读单元和桥接范围，与[研究阶段的短文阈值](2-research-and-reading.md#22-阅读与原文判断)分开计量。[核心取舍](../../../finmy/search/coverage.py) · [上下文分配](../../../finmy/search/handoff_context.py) · [完整阅读单元](../../../finmy/search/handoff_units.py)

## 3.3 怎样解释证据与缺口

对问题标记为已支持时，系统复查所引用的精确区间是否进入交付核心。支持位置被预算挤出或版本不同，就记录交付缺口。新增上下文可供 Builder 发现行动或背景，Search 已支持的问题数不会因扩展自动增长。跨省略标记的两段分别定位，审核时应回到各自原段。形式上能找到一段引文，只证明位置可核对，内容是否足以支持人物归属仍需判断。[交付核对](../../../finmy/search/review.py)

模型正常完成来源审查后生成上述标准交接。如果收尾输出遭截断，或耗尽额度后仍未给出有效结束决定，系统可以抢救已展示、已标记且可验证的原文。抢救结果记为 `handoff_mode=emergency`、`research_complete=false`，同时列出尚未处置的区间，供人工判断能否使用。[异常收尾](../../../finmy/search/finalization.py)

旧交接按各自清单的规则回放，包括曾使用的 v3 长包、只选核心或 `source_context_v1`。显式升级旧的核心清单会产生带父清单 ID 的后继版本。比较规则时应保持检索缓存、来源和预算相同，再检查多带入的原文，以及 Builder 是否实际使用。[组装演进与固定缓存对照](../experiments/person-event-handoff-assembly.md)

实际核对时，从 `sample_ranges` 反查原块位置，再看它是否落进 `core_ranges`。[同一份缓存的三种交接](5-example.md)展示了如何识别后来补入、又被下游引用的文字。

### 同一份原文，为什么换个交接预算就不再支持人物判断？

[交接测试](../../../tests/test_search_delivery_equivalence.py)保存了一份公告和一份正文相同的镜像。公告写明 Ada Vale 批准了 Orion 教育计划。[`prepare_complete_sources`](../../../finmy/search/handoff_manifest.py) 在清单中记录镜像对应的原件，随后用同一份清单组装两次。

| 交接预算 | Builder 收到的内容 | `fact_checks[].citation_status` |
| --- | --- | --- |
| 默认额度 | 保留批准计划的原句 | `delivered` |
| 限为 8 字符 | 放不下原句，`samples` 为空 | `not_delivered` |

第二次的 `person_evidence.status` 降为 `limited`，完整清单逐字未变。排查这类降级，先核对两份 `selection.json` 的 `complete_id`。若相同，就从 [`derive_input`](../../../finmy/search/handoff.py) 的选段结果查起，往往可以省下一次搜索。
