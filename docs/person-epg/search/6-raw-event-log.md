# 6 · 原始事件日志与记忆回放

[返回检索总览](0-overview.md) · [执行与恢复](4-execution-and-workbench.md) · [证据与交接](3-evidence-and-handoff.md)

**查当时收到了什么，读事件。查当时采信了什么，回放提交。继续执行，使用原任务断点。** 一次工具调用可以留下回执，随后又被回滚。仅凭回执无法判断证据是否进入当轮记忆。

![原始事件时间轴与记忆快照。提交前的回执可查，回放只在追加提交后更新。](images/search-event-replay.svg)

上排按写入顺序读事件，下排比较两次提交之间的记忆。正常路径中，[提交程序](../../../finmy/search/raw_log.py)先把待追加的提交写进 `run.json` 的 `raw_commit`，保存断点后才向事件链追加 `memory_commit`。底部单列的是另一条路径，动作回滚后若没有新提交，回放仍停在上次快照。

断点已经写好、提交事件却还没追加时，先由正常续跑流程补齐提交，再做离线核查。

原始回执较大，事件行只用 `blob` 指向 `raw_blobs/<SHA256>.json.gz`。同一内容多次出现，只需保存一份压缩载荷。复制日志时要保留这些相对路径。

## 6.1 沿一轮决策查证据

1. 在运行目录的 `raw_events.jsonl` 找到 `decision_call`。同一决策可能重试，用 `request` 配对模型请求和回复。按文件顺序读，`previous` 指向上一条记录的 `id`。
2. 查 [事件类型表](4-execution-and-workbench.md#离线重建某轮记忆)。先看服务商原始回执，再查动作执行、暂缓或回滚。工作台的 `trace.jsonl` 用 `response_blob` 引用回复，`responses/<编号>.json` 用 `blob` 引用搜索回执。两者都依赖本次运行的 `raw_blobs/`。
3. 以 `memory_commit` 为准。首轮从空字典写入记忆，后续用 `set`、`extend`、`delete` 表达变化。每次应用后核对 `memory_sha256`。未提交的动作仍可审计，但不会自动进入回放结果。

## 6.2 离线验证

按 [环境说明](../../../ENVIRONMENT.md) 启用工作台环境，在仓库根目录运行。将路径替换为实际运行目录，编号取自已有的 `memory_commit`。

```bash
python -m finmy.search.raw_log "output/search/<task_id>/runs/initial"
python -m finmy.search.raw_log "output/search/<task_id>/runs/initial" --decision 1 --output memory-1.json
```

第一条检查整条链、载荷、提交摘要及最终记忆引用的原件，输出 `memory_sha256`、事实检查条数 `facts` 和证据标记数 `marks`。第二条只检查至指定提交，导出到新文件。比较两轮的 `fact_checks`、`priority_passages` 和 `passage_reviews`，可定位证据在哪一轮被采纳或移除。

回放不调用模型，也不重新执行工具。它恢复的是 [记忆字段](../../../finmy/search/raw_log.py)，不能用导出的 JSON 覆盖 `run.json`。完整性校验通过也不代表证据充分或 Build 已通过。

### 为什么回放看不到某个问题的暂缓理由

`memory_commit` 只记录 [FIELDS](../../../finmy/search/raw_log.py) 选中的字段。回放可还原 `fact_checks` 和 `research_path_rejections`，但不含 `question_deferrals`。问题仍显示 `missing` 时，不能据此推断当轮还计划继续查它。

核对当前暂缓理由，查原任务 `run.json` 的 `question_deferrals`。追查历史变动，先在 `trace.jsonl` 找 `question_deferrals` 的采纳记录和后续 `question_reopened`，再按决策编号核对模型回复里的 `defer_questions` 及是否发生回滚。模型提出暂缓、程序接受和之后重新打开是三个不同的动作。

### 同一份记忆，两个版本会给模型看相同的内容吗？

一次记忆提交可以完全相同，下一轮却因排序或裁剪的变化而少了一段原文。要检查这类差异，可让[跨版本回放脚本](../../../tests/replay_search_archives.py)在两个版本上分别组装下一轮输入。

在待比较的版本根目录运行。假设旧版源码在同级的 `baseline/`，`cases/` 下每个 ZIP 各含一份任务归档，保留 `runs/initial/` 和 `sources/` 的相对位置。

```bash
python tests/replay_search_archives.py ../baseline . cases/*.zip --limit 3
```

`--limit 3` 取每份归档的前三次记忆提交。首处差异会列出归档序号、提交序号和字段。若 `system_prompt` 一致而 `model_context` 不同，先查[工作视图](../../../finmy/search/working_context.py)里哪些内容进入了窗口。脚本关闭网络和向量检索，仅比较重建的输入、状态和轨迹，不会重新调用模型。

## 6.3 归档与故障处理

归档时保留整个任务目录的相对结构。运行目录在 `runs/<run_id>/`，原件在任务级 `sources/`。日志可能含完整提示词、回复和原文，按原始研究材料控制访问权限。

| 现象 | 处理 |
| --- | --- |
| 找不到指定决策 | 核对运行目录及实际提交编号。应急收尾可能没有编号，省略 `--decision` 读取最后提交 |
| 事件链断裂或载荷摘要不符 | 保留现场，从同一次运行的备份恢复日志和载荷。不要手改哈希或跳过坏行 |
| 回放时原件校验失败 | 检查任务级 `sources/` 中对应版本的 `raw` 与 `parsed.json`，不要用重新下载的网页覆盖历史版本 |
| 断点已保存，提交行尚未追加 | 使用正常续跑入口。恢复逻辑会核对 `raw_commit`、载荷及前序事件，再补写缺失提交 |
| 交付校验失败 | 单独核对 [交付版本与硬链接](4-execution-and-workbench.md#交付文件与版本)。Build 消费组装后的输入，无需回放事件链。勿原地编辑硬链接文件 |

旧任务缺少原始事件时，使用生成该任务的版本查阅。仅凭最终断点无法还原每次请求和回执。
