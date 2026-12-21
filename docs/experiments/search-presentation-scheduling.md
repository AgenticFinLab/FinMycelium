# 搜索正文呈现、续读与候选调度修复

## 版本与范围

实施及交付前均核实远程 `person-epg-yuntao-consolidation`，base 为
`04d1ec2de75426efb4952687d65159159655edbc`（2026-11-29）。
本 patch 的五个生产模块为 `agent.py`、`reading.py`、`inspection.py`、
`retrieval.py`、`evidence.py`；其余为离线测试、重放脚本和本说明。

| 版本 | `search_fingerprint()` |
|---|---|
| 原始 base | `ae5b5d08ea8f46ddee2cc3fc4cb23e5e788250743d72f4d3809b287b9a65be54` |
| 本 patch | `657b25a836e5914b59e0bbdff4423680ea13613467ef72441b00a03180ad2f36` |

## 实际修改

### 工具返回、实际呈现、证据决定分别记录

- `read_ranges` 保留现有含义及坐标。成功模型响应后才将实际发送的范围合并到
  `presented_ranges`；`passage_reviews` 继续负责必须处理的范围及显式排除。
- 未展示队列由读取范围减去实际呈现、已保留和已排除范围得到，不复制正文、不增设规划器。
  旧检查点的 `passage_reviews` 也可用于恢复可见范围；无法证实已显示的范围保守地保留展示资格。
- 最近一次显式读取的正文先于标题和其他缓存预览分配空间。未放下的尾部留在原坐标，
  feedback 替换、失败调用、检查点恢复均不消费这些位置。已有待审阅段仍优先处理。
- 新式定位证据任务显示 `shown_chars` 和非零的 `tool_returned_unpresented_chars`。
  `read_chars` 不再是判断模型已看到正文的依据。最终预算裁剪也优先保留最近读取的正文。
- 若来源排除涉及工具已返回但未展示的正文，只记作 `partial_exclusions`，不据此删除整个来源。
  收尾时仍未呈现的工具范围写入定位 gap，并使 `supported` 降为 `low_gain`；不增加收尾关卡。
  **来源继续作为候选不等于交付正文；最终仍仅交付显式标记。**

### 后续窗口作为阅读候选

沿用已有分块和原文坐标。已保留窗口之后，同段或同节相邻段有共享主题词、指代、
条件或解释线索时，加入现有 BM25 缓存导航的探索候选。它不是语义相关性的判决。
只检查紧邻后续窗口和当前窗口的未选尾部；不递归展开全文。

候选携带 `continuation_of` 前文坐标（短前文可附原文）、必要的本地归属及
`unread_location`。明确排除范围会从候选、补充前文、续读位置中扣除；句子扩展也不能越过排除范围。
续读候选仍需通过模型的正常保留/排除流程。

### 三类调度与任务轮转

正常研究上下文最多展示三个缓存候选，分别尝试当前问题、任务未充分覆盖的方向、
探索或相关续读。空类及放不下的类让出名额，同一范围不能重复占位。
按现有任务 facets、fact checks、标记、读取记录和持久化调用计数派生排序，不新增模型调用。

取消人物条件/表态固定领先的分组及提示词。已保存证据与候选之间的词汇覆盖、重复措辞
用于降低重复材料优先级；方向按调用计数轮转，来源多样性用于排序。
相同转录正文跨网站去重，近似复述作软降权；不同数值、条件或后续结果仍可继续读取。
这些是导航启发式，不能可靠判定所有跨语言改写或语义重复，最终相关性由原有模型判断。
显式 question-only 的诊断调用保留聚焦查找；正常研究上下文使用三类调度。

没有修改 `progress.py` 的既有具体重复范围保护，也没有引入按同一问题失败次数禁止读取的规则。
没有恢复强制 `scope_review`，没有匹配片段自动交付，没有改动预算配置、评测口径或 Builder。

## 实际离线验证

以下均不调用付费模型或搜索服务。

- 搜索核心回归：**510 passed，1 deselected，5.40 秒**。含新增 11 项专门回归。
  其中旧的“人物本人表态必须排第一”断言改为保持候选资格并由具体问题决定排序；
  provider 测试保留“工具 feedback 不携带正文”和“未成功展示不记为已读”，允许任务缺口导航展示缓存候选。
- 覆盖最近返回正文优先、多轮截断续展、feedback 替换、失败调用、检查点恢复、
  后续窗口坐标及归属、排除不复活、当前问题长期存在时的任务轮转、转录镜像去重、
  阅读来源和字符上限，以及既有显式标记和交付检查。
- `test_search_build_contract.py`、`test_search_html.py`、`test_search_protocol.py`、
  `test_search_recovery.py` 及 `test_handoff_passes_sparse_input_validator` 依赖私有 `lmbase`，
  本环境无法取得，未完成这些集成验证。
- Workbench 单独尝试为 1 passed、2 failed；失败发生于 UI 启动缺少 `plotly`，尚未运行到搜索逻辑。
  未宣称整个仓库测试全部通过。

核心回归命令：

```bash
python -m pytest -q $(rg --files tests -g 'test_search_*.py' \
  | rg -v '(build_contract|html|protocol|recovery|workbench)\.py$') \
  -k 'not test_handoff_passes_sparse_input_validator' --tb=short
```

同一合成材料在 base 与 patch 的真实离线重放结果如下。
它不是 Reuters/Goldman 实际归档重放，也不是 51 组 HTML Context 的端到端评测。
原始 JSON 位于 `fixtures/search-presentation/base.json` 和 `patched.json`。

| 检查对象 | base | patch |
|---|---:|---:|
| 40 来源竞争下最新 832 字符正文可见量 | 0（缺失） | 832（完整） |
| 上述实际序列化上下文字符 | 50,615 | 52,940 |
| 上下文上限 | 180,000 | 180,000 |
| 已选窗口后 `[1200,2251)` 续读候选 | 无 | 有，带前文归属 |
| 当前问题及两个变体存在时，其他任务方向候选 | 无 | 有 |
| 外部模型调用 / 搜索请求 | 0 / 0 | 0 / 0 |
| 重放耗时（秒，单次） | 0.188812 | 0.189569 |
| Token | 不适用，未调用模型 | 不适用，未调用模型 |

此处正文完整/部分/缺失只针对该合成的 832 字符目标区间，不能外推端到端覆盖率。
复跑方式：

```bash
git worktree add --detach ../FinMycelium-base 04d1ec2de75426efb4952687d65159159655edbc
python tests/replay_search_presentation.py ../FinMycelium-base
python tests/replay_search_presentation.py .
```

## 端到端状态与固定比较口径

已执行现有 manual 入口，启动检查因缺少 `ARK_API_KEY`、`BAIDUSEARCH_API_KEY`、
`BOCHA_API_KEY`、`EXA_API_KEY` 在请求发出前失败。
当前 checkout 不包含 `eval-f904c823640dc16d.zip` 或参考 HTML；检索也未取得该归档。
故本 patch **没有新的端到端质量、Token、耗时结果，亦没有真实 51 组的逐项变化判定**。

以下旧版数值仅转录自本 base 的两份既有文档，并非本次重新运行或独立核验：
[搜索功能对比](../person-epg/experiments/search-feature-comparison.md#latest-20261129-state-compaction)、
[人物事件对比](../person-epg/experiments/person-search-three-event-comparison.md#latest-20261129-state-compaction)。

| 指标 | 既有 `eval-f904c823640dc16d` | 本 patch |
|---|---:|---|
| 固定事实 | 20/20 | 未运行 |
| 人物行动 | 7/8 | 未运行 |
| HTML Context 完整 / 部分 / 缺失 | 30 / 16 / 5（分母 51） | 未运行，变化未知 |
| 模型调用 / 搜索请求 / 阅读来源 | 50/80、24/24、40/40 | 未运行 |
| 交接字符（含出处） | 49,613/90,000 | 未运行 |
| 输入 Token / 输出 Token（含推理） | 1,898,874 / 216,548 | 未运行 |
| 总 Token | 2,115,422 | 未运行 |
| 执行时间 / 模型请求累计秒 | 69 分 09 秒 / 2,647.707 秒 | 未运行 |

具备原有配置后运行：

```bash
python -m finmy.search.eval --task examples/search_eval/buffett_goldman.json --eval_mode manual --fresh
```

比较时保持模型、high、JSON mode、8,192 输出 token，以及 80 次模型、24 搜索请求、
40 阅读来源、180,000 上下文、16,000 单轮正文、90,000 交付字符不变。
仍分别核对固定 20 项事实、8 项人物行动、54 个 Context 合并后的 51 组（5→4、11→10、42→41）。
完整要求关键内容、条件、主体和时间/完成状态齐备；部分只支持部分实质内容；缺失为无对应支持。
逐组记录旧/新类别、原文 source/version/block/start/end 和变化原因，允许跨段支持。
调用量、Token、耗时只从该次真实 `output.json` 和 trace 提取；manual 模式不加独立 Judge 调用。
