# 主管窗口执行人物事件收录与退修

负责人可以在主管 Codex 对话里决定收录或退修。主管执行决定、回读正式文件，并报告结果。成员继续通过 PR 送审，审核 Codex 继续交付绑定具体版本的 `review.md` 和建议。已有明确决定时，主管可直接执行。只有建议、或同一事件有两版而负责人尚未选定时，保留待审状态。工作台的「负责人审核」也可办理同一事项。

## 1. 确认版本从哪里来

| 情形 | 主管从哪里开始 |
| --- | --- |
| 成员通过 EPG-dataset PR 送审 | 先确认该 PR 已合并、本地检出已同步。当前选择在 `workbench/review/<人物ID>/<故事线ID>/<事件ID>.json`。使用该版本的审核包、或以它为父版本完成的内容修订包。 |
| 独立归档，原始运行是 `partial` | 保留原始运行与离线收尾记录。找到**已通过原生校验的 draft 运行目录**、从它生成的最终版本和最终报告。主管可以把这套材料离线登记到待审队列。原始 partial、单份报告或提案预览都不足以登记。 |
| 工作台已登记且在本机选送的 draft | 从当前送审包开始，操作同已合并的成员送审包。 |

全程在 FinMycelium 根目录运行，使用项目的 Python 环境。令 `DATASET` 指向本机 EPG-dataset，`WORK` 为独立工作目录，`FINAL` 为审核选定的最终版本目录或 ZIP，`REPORT` 为已填写并自审的报告。包内的 `review.md` 是模板。下文命令使用 Bash。

```bash
REVIEW=skills/review-person-epg/scripts/review_event.py
python "$REVIEW" "$FINAL" --check-review "$REPORT"
```

## 2. 备好候选与审核建议

对已送审的版本，在本机核对父版本并复演修订。若负责人此前退修，从退修记录所指的包接续。

```bash
python "$REVIEW" "$FINAL" --check-review "$REPORT" \
  --prepare-for-owner "$DATASET" > "$WORK/prepared.json"
```

对独立归档，仅在准备采用该样例时运行下面的命令。`PARENT` 指向步骤 1 中的原生 draft 目录。工具重新校验该运行，在原始材料上逐项重放修改，再用数据集的真实目录身份登记父包和最终包。归档未另作内容修订时，`FINAL`、`PARENT` 可以同指已审核的原生 draft。已有其他待审版本时，主管先核对冲突。工作台允许负责人明确撤回旧的送审选择。

```bash
python "$REVIEW" "$FINAL" --check-review "$REPORT" \
  --archive-parent "$PARENT" --prepare-for-owner "$DATASET" > "$WORK/prepared.json"
```

两条命令均只准备待审。成功后 `prepared_version` 是数据集包的版本，`recommendation_sha256` 是审核建议指纹。独立包登记时，目录身份会改变包版本号，图、输入和 Gantt 必须逐字节一致。归档对照保存在事件送审目录的 `imports/<数据集版本>.json`，含原归档版本、归档父版本和已登记的父版本。首次登记归档无需成员 PR、运行数据库或新增模型调用。该步骤保存审核所用的冻结输入；检索材料单独收录到事件 `search/` 的操作见[材料收录](../../workflows/catalog-collection.md#confirm-search-material)。

## 3. 按负责人决定办理

确认事件、版本、报告和实际授权。负责人可以用能唯一对应版本的日期或简称。主管负责核对完整指纹。将 `PERSON`、`EVENT` 设为目录中的 ID，`OWNER` 设为作决定的人，`INSTRUCTION` 写入可共享的简短决定或可追溯的记录编号。退修时包含具体意见或其记录位置。审核建议和决定可以不同。

```bash
CASE=(--dataset "$DATASET" --person "$PERSON" --event "$EVENT")
python -m finmy.workbench.person_decision status "${CASE[@]}"
VERSION=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["prepared_version"])' "$WORK/prepared.json")
REPORT_SHA=$(python -c 'import json,sys; print(json.load(open(sys.argv[1]))["recommendation_sha256"])' "$WORK/prepared.json")
```

主管核对 `status` 中 `pending.version` 和 `pending.recommendation_sha256` 与上述两值一致。接手续办时也可直接从该状态读取，并与负责人确认的版本核对。将 `ACTION` 设为负责人指定的 `accept` 或 `return` 后执行。

```bash
python -m finmy.workbench.person_decision "$ACTION" "${CASE[@]}" \
  --version "$VERSION" --report-sha256 "$REPORT_SHA" \
  --owner "$OWNER" --authorization "$INSTRUCTION"
python -m finmy.workbench.person_decision status "${CASE[@]}" --version "$VERSION"
```

- **收录。** 回读应显示 `registry_status=accepted`、`pending=null` 和正式报告路径。事件的 `epg/` 含 `epg.json`、`gantt.html`、`review.md`，人物的 `events.csv` 登记三条路径。`official.collection_receipts` 指向 `workbench/collections/` 下的回执，可核对三份文件的 SHA-256。
- **退修。** 回读应显示 `registry_status=needs_revision`、`pending=null` 及 `decisions/<版本>.md`。如有多次退修，`returned_versions` 列出可用版本，指定 `--version` 可回读该次决定。主管把正式退修意见和对应包交回审核窗口。有依据的修订形成后继版本，再按步骤 2 准备。
- **接续或重试。** 正式报告保留原建议，并记录负责人、执行人 `supervisor-codex`、授权依据、决定时间、版本和建议指纹。用相同参数重试会读回既有决定和时间。指纹变化、另一正式决定或缺少回执时，核对状态及版本记录。已收录成果如需替换，按[撤回流程](../../workflows/catalog-collection.md#withdraw-a-collection)办理。

## 4. 记录完成与同步

主管报告事件 ID、数据集版本、决定、正式报告及回执路径，并区分本地写入与远端同步。归档登记还应报告原始版本到数据集版本的对应关系。成员送审 PR 和主管的正式决定各有各的记录。

在其他检出中，从数据集送审目录按版本读取冻结输入、图和修订记录。历史试跑报告里指向本地复演脚本的链接，仍按主管交接记录回到原工作目录读取。

```bash
git -C "$DATASET" status --short
git -C "$DATASET" diff --check
```

任务包括 Git 同步时，主管按实际变更逐路径暂存事件成果、人物主表、该事件的送审选择变更、版本资料、审核建议及对应回执。用 `git diff --cached --name-status` 和 `git diff --cached --check` 核对范围，再按项目流程提交和同步，并记录提交号。本机 `output/` 运行目录与其他人的待提交修改留在各自工作区。
