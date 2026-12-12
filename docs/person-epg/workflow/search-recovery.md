# 主管处理检索缺口

适用于尚未冻结给 Builder 的单个事件。已生成图时，保留构建实际使用的输入，转到[审核与修订](4-review-and-collection.md)。命令沿用[主管执行手册](supervisor-execution.md)里的 `task` 数组、事件编号与当前检索任务 `SID`。每次只选适合当前问题的一个分支。

```bash
"${task[@]}" plan
"${task[@]}" materials "${SID:?}"
```

核对 `plan.scope_sha256` 并赋给 `SCOPE`。将本次 `materials.parent_sha256` 赋给 `PARENT`。后者绑定任务、原文版本及检查记录、配置、已用额度、当前选材和实际交接。核对前不要改动目录或运行。原交接存在时，即使 `ready=false`，也可打开 `input_path` 和 `selection_path`。

| 检查结果 | 选择 |
| --- | --- |
| 两项核心都有交付原文，只有次要问题未解 | 说明限制，按[冻结步骤](supervisor-execution.md)继续 |
| 来源已标记，交接长度裁掉原文 | A，调整材料分配，沿用原任务 |
| 缓存中确有原文，但原判断遗漏或错误 | B，离线补核，生成独立后继 |
| 原文仍缺或确认的范围已改变 | C，明确缺口并准备后继。未获调用授权时保持待启动 |
| 原任务仍在运行、可从中断点继续 | 先检查原任务。可续时按原 ID 恢复，避免重复建任务 |

## A　重新组装

`MAX_CHARS` 是本次明确核对过的材料上限，单位为字符。先看原交接遗漏原因和下游上下文余量。程序保存新修订号和旧交接文件，累计调用不变。支持 v2 完整来源清单的交接可选 `--expand-context`。此命令不会检索新来源。

```bash
"${task[@]}" reassemble "$SID" --parent-sha256 "${PARENT:?}" --max-chars "${MAX_CHARS:?}"
```

## B　用冻结原文离线补核

将 `materials` 的输出、交接和独立工作目录交给[单事件审核窗口](../../../skills/review-person-epg/references/launch-template.md#recheck-a-search-before-build)。从 `sources_path/<source_id>/<version>/parsed.json` 核实 `blocks[block].text`。源文件与解析文件由程序核对哈希。每个必答问题单独判断。缺证时保留缺口，不能凭身份或摘要给结论。

审核窗口将[补核清单](../../../skills/review-person-epg/references/search-evidence.md)写在忽略目录下。把路径赋给 `CHECKS`，将本次核对说明赋给 `NOTE`。若旧交接还没有问题清单，应按当前确认范围准备新版检索。不要自行编造问题编号。

```bash
"${task[@]}" recheck "$SID" --parent-sha256 "${PARENT:?}" --scope-sha256 "${SCOPE:?}" \
  --review-json "${CHECKS:?}" --note "${NOTE:?}"
```

程序核对原文、标记已复核区间、用同一套选材程序生成新交接。核心引证未交付时不发布新任务。成功后核实后继的 `search_id`、`input_path` 及 `coverage`，再决定是否冻结。重选后样本顺序和范围可能变化。父版本仍可查阅。

## C　准备定向补搜

`GAP` 只写允许发送的公开研究问题。它会随检索要求发给 Search 模型。命令创建待启动任务，网络默认关闭。同范围后继复用原始正文、证据检查与缓存，记录独立的用量。父任务原件通过同一文件系统的硬链接共享，只能读取，严禁原地编辑。新任务在旧任务累计上限内使用剩余额度，模型请求和渠道请求分别计数。

```bash
"${task[@]}" prepare-supplement "$SID" --parent-sha256 "${PARENT:?}" \
  --scope-sha256 "${SCOPE:?}" --note "${GAP:?}"
```

- 额度用尽时，只有负责人同意调整后才加 `--model-ceiling` 或 `--search-ceiling`。数值为整条检索链的新累计上限。例如原来已请求渠道 30 次，批准再用 3 次，对应 `--search-ceiling 33`。
- 已确认修改研究范围时，重新执行 `plan`，对照新旧范围，明确加入 `--changed-scope`。新任务保留父版本和用量，不沿用原结论或原缓存。需保持同一数据集、人物和事件 ID。
- 同一任务已有后继时优先查看该后继。查看 `usage`、`cumulative_usage`、配置和具体缺口。只有获得调用授权后，才对后继的新 ID 执行 `search --allow-network`。
- 后继交接须重新核对后再 `freeze`。确认说明会写入共享清单，避免包含密钥或机器路径。费用面板按单次任务记账，累计请求数不能直接换算为实际金额。
