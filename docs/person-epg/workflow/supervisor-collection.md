# 主管窗口执行人物事件收录与退修

负责人可以在主管 Codex 对话里决定收录或退修。主管执行决定、回读正式文件，并报告结果。成员继续通过 PR 送审，审核 Codex 继续交付绑定具体版本的 `review.md` 和建议。已有明确决定时，主管可直接执行。只有建议、或同一事件有两版而负责人尚未选定时，保留待审状态。工作台的「负责人审核」也可办理同一事项。

## 1. 在成员原 PR 中接手

主管直接运行的事件先按[原生执行手册](supervisor-execution.md)导出交接，转到[本机草稿与独立归档](#本机草稿与独立归档)。成员批次从本节开始。整理决定前逐条预览事件 ID、最终版本、报告指纹、建议和授权，保留尚未明确的条目。合并、退修或补证导致版本变化时重新核对，旧决定不顺延。

成员可以把多个事件的 `partial` 和 `draft` 放进一个 EPG-dataset PR，每个事件选一个构建版本。主管在原 PR 分支审核，负责人最后亲自合并。以下命令从可信的 FinMycelium 人物分支根目录运行，使用项目 Python。将 `PR` 设为成员的 PR 号，`DATASET` 指向平时使用的 EPG-dataset 的 `main` 检出，`WORK` 指向本批独立工作目录。

```bash
mkdir -p "$WORK"
PR_DATASET="$WORK/dataset-pr"
BRANCH=$(gh pr view "$PR" --repo AgenticFinLab/EPG-dataset --json headRefName --jq .headRefName)
git -C "$DATASET" fetch origin "refs/heads/$BRANCH:refs/remotes/origin/$BRANCH" refs/heads/main:refs/remotes/origin/main
git -C "$DATASET" worktree add --track -b "$BRANCH" "$PR_DATASET" "origin/$BRANCH"
python -m finmy.workbench.pr_review "$PR_DATASET"
REVIEW=skills/review-person-epg/scripts/review_event.py
```

接续同一批时使用已有的 PR 工作目录，在提交本地审核改动后用 `git pull --ff-only` 同步。清单按事件链接成员交付的原始版本；从旧版工作台送来的 draft 批次可按初始提交识别。审核指令见[英文启动模板](../../../skills/review-person-epg/references/launch-template.md)。

| PR 中的输入 | 主管操作 |
| --- | --- |
| `draft` | 打开事件版本目录，双向核对图与冻结证据，修订、重绘并复审。 |
| `partial` | 将 PR 中该事件的 `intake/<版本>` 目录设为 `INTAKE`。复制其中的 `run/` 到 `$WORK/<构建ID>/` 后检查。保留 PR 原件，在工作副本按证据收尾。需要 Builder 时使用原配置、实际输入与检查点续建；原生代码指纹、当前阻碍和可复用记录均须核对。待批准的模型调用留在收尾记录中。[收尾与续建](../../../skills/review-person-epg/references/partial-closeout.md) |
| 独立归档或本机已选草稿 | 从已有可信版本开始，按下节登记；正式决定仍由负责人作出。 |

## 2. 把逐事件结果交回原 PR

每个事件用单独的工作目录。以下 `FINAL` 是完成内容审核的最终版（原生运行、版本目录或 ZIP），`REPORT` 是自审完成的报告。报告记录 `recommendation`，正式决定保留 `pending`。

**成员提交的是 draft。** 将最终版本和报告登记在 PR 检出中。

```bash
python "$REVIEW" "$FINAL" --check-review "$REPORT" --prepare-for-owner "$PR_DATASET"
```

**成员提交的是 partial，现已收尾成稿。** 将 `PARENT` 指向工作副本中已通过原生校验的完整 draft。该命令核对成员原始产物、收尾前后状态和原生修订回执，保存归档与数据集包的对应关系。未再做内容修订时，`FINAL` 和 `PARENT` 可以指向同一目录。

```bash
python "$REVIEW" "$FINAL" --check-review "$REPORT" --archive-parent "$PARENT" \
  --from-intake "$INTAKE" --prepare-for-owner "$PR_DATASET"
```

**事件仍需续建。** 在 `workbench/review/<人物ID>/<故事线ID>/<事件ID>/closeouts/<原始交接版本>/closeout.md` 记录已处理的事项、仍缺的步骤、检查点与接续条件。若已有可复演的离线处置，写明证据、具体处置和父版本，供续建后核对。保留原生运行供后续恢复。归档若裁剪过检查点，`manifest.json` 中的 `missing_checkpoint_tasks` 列出未随包交付的已接受任务检查点。

交回清单前，先按[回读版本与登记用量](#回读版本与登记用量)检查报告可移植性、核对已发生的消耗。成员 PR 只交本批材料和处理结果，主管统一维护数据集用量台账。

**回交清单。** 主管在原 PR 分支生成并暂存已核验的包、报告、收尾记录和清单。检查暂存内容，提交并普通推送到同一分支。重复执行后若没有差异，直接复用已有提交。远端有新提交时，先核对差异及受影响的事件版本，再追加结果。

```bash
python -m finmy.workbench.pr_review "$PR_DATASET" --stage
git -C "$PR_DATASET" diff --cached --name-status
git -C "$PR_DATASET" diff --cached --check
git -C "$PR_DATASET" commit -m 'feat: record person event review outcomes'
git -C "$PR_DATASET" push origin "HEAD:refs/heads/$BRANCH"
git -C "$PR_DATASET" rev-parse HEAD
```

把最后的提交号和 `workbench/review/batches/<批次>.md` 交给负责人。清单逐事件列出建议收录、建议退修、待续建或尚待审核，并链接对应版本和报告。负责人明确每个事件采用的版本和决定，亲自合并成员 PR。同批待续建事件可以保留到下一次，继续时从清单定位原件和 `closeout.md`，将新版本另交负责人确认。

### 本机草稿与独立归档

对本机已选草稿，以 `"$DATASET"` 为 `--prepare-for-owner` 的目标。对独立归档，以经过原生核验的完整 draft 为 `--archive-parent`，在最终校验时登记归档。工具输出 `prepared_version` 和 `recommendation_sha256`，归档映射在事件送审目录 `imports/<数据集版本>.json`。同一事件已有另一待审选择时，主管先核对两版。冻结输入随审核包保存，单独办理检索材料收录见[材料收录](../../workflows/catalog-collection.md#confirm-search-material)。

### 已有草稿退修后补到新材料

主管固定事件 ID、父版本、上一份审核报告、已有材料和独立工作目录，填写[单事件英文启动模板](../../../skills/review-person-epg/references/launch-template.md#supplement-and-revise-one-event)。每个事件新开一个 `gpt6.2-sol-high` 窗口，由同一窗口完成补证、修图、重放和自审。主管回读父子版本、材料溯源、回执和建议，向负责人汇报；负责人确认后，由主管办理正式决定和获准的同步。

启动审核时显式指定模型和推理档位。每个实际执行内容审核的回合先按启动模板核验会话记录，并在交接中保留模型、档位、窗口及回合 ID。若已有报告出自其他档位，保留原报告和对应版本，后续正式复核在已验证的 High 回合完成。原生 Builder 按原任务配置继续执行。

从选中或退修的具体版本复制生效的 `input.json`，保留原样本和顺序，再追加有出处的正文。审核窗口逐份核对，编写绑定旧版本的字段修改记录，然后执行 `review_event.py "$parent" --apply-repairs "$ledger" --supplement-input "$input" --output "$versions"`。在独立目录重放回执并比较文件，复核新图、引文、时间线和 Gantt，最后以新的审核报告走步骤 2。补证修订不会产生 Builder 调用，旧任务的模型检查点只用于原输入的中断恢复。[补证格式与重放命令](../../../skills/review-person-epg/references/revising-drafts.md#extending-a-reviewed-draft-with-new-evidence)

## 3. 按负责人决定办理

成员 PR 合并后，回到数据集 main 检出执行下列命令。先核对 PR 已合并、分支同步成功，再按清单中的最终版本与报告指纹执行负责人的逐事件决定。

```bash
gh pr view "$PR" --repo AgenticFinLab/EPG-dataset --json state,mergeCommit
git -C "$DATASET" pull --ff-only origin main
```

负责人可以用能唯一对应版本的日期或简称。主管负责核对完整指纹。将 `PERSON`、`EVENT` 设为目录中的 ID，`OWNER` 设为作决定的人，`INSTRUCTION` 写入可共享的简短决定或可追溯的记录编号。退修时包含具体意见或其记录位置。审核建议和决定可以不同。

```bash
CASE=(--dataset "$DATASET" --person "$PERSON" --event "$EVENT")
python -m finmy.workbench.person_decision status "${CASE[@]}"
# VERSION 取负责人确认的最终包版本。REPORT_SHA 是该行报告文件名去掉 .md 后的指纹。
```

主管核对 `status` 中 `pending.version` 和 `pending.recommendation_sha256` 与批准的两值一致。接手续办时也可直接从该状态读取，并与负责人确认的版本核对。将 `ACTION` 设为负责人指定的 `accept` 或 `return` 后执行。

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

逐事件回读后再运行[人物验收](6-person-closeout.md)。验收可以随时重复，待续建和待决定的事件继续保留原件与任务，按本次授权范围办理其余事件。

主管报告事件 ID、数据集版本、决定、正式报告及回执路径，并区分本地写入与远端同步。归档登记还应报告原始版本到数据集版本的对应关系。成员送审 PR 和主管的正式决定各有各的记录。

### 回读版本与登记用量

1. **交接时核对引用。** 报告记录事件和任务 ID、证据 ID、来源或样本 ID 以及原文区间。分别从交接和正式目录核对相对链接。仅本机可用的附件在私有交接中保存位置，对外报告只写稳定标识与限制。
2. **收录后核对版本。** 从 `events.csv` 找到正式 `review.md`，用 `collection_id` 打开 `workbench/collections/<collection_id>.json`。核对三件套的文件哈希，再以 `package_version` 打开对应送审目录的 `manifest.json`。区分初始 `search/builder-input.json` 和审核时生效的 `input.json`。按 [追溯说明](https://github.com/AgenticFinLab/EPG-dataset/blob/main/workbench/review/traceability.md) 回查原建议、修订和证据。遇到缺件或指纹不符，保留原件，先查版本与归档映射。
3. **主管统一登记。** 以[数据集用量台账](https://github.com/AgenticFinLab/EPG-dataset/blob/main/person-epg-metrics/README.md)为准。按人物和事件关联任务及版本。研究验收后登记初稿、复核或补查，事件审核后登记 Search、Build、续建、补证、修订、复审及可归属的主管用量。退修、失败或放弃也计入。正式收录后对照回执只补增量。共享会话只计一次，累计值先扣除已登记部分。缺失用量和未计价项留待核对。
4. **提交或同步数据集前复算。** 在相应数据集检出运行下列命令，按批次清单核对明细与汇总。更新台账时只暂存本批变更，不把工作目录、访问凭据和原始响应放入 Git。

```bash
(cd "$DATASET" && python3 scripts/validate_tables.py && python3 person-epg-metrics/summarize.py)
```

### 按授权同步

```bash
git -C "$DATASET" status --short
git -C "$DATASET" diff --check
```

任务包括 Git 同步时，主管按实际变更逐路径暂存事件成果、该人物的 `events.csv`、该事件的送审选择变更、版本资料、审核建议及对应回执。用 `git diff --cached --name-status` 和 `git diff --cached --check` 核对范围，再按项目流程提交和同步，并记录提交号。本机 `output/` 运行目录与其他人的待提交修改留在各自工作区。

对已合并成员 PR 的日常批次，主管可以把多条获准事件的正式决定放在一次收录提交中。以 `status` 返回的正式文件与回执路径为准，暂存相应的 `epg/` 或退修记录、人物 `events.csv`、已撤下的送审选择，以及本次回执。`TABLE` 是该人物的 `events.csv`，`SELECTION` 是本事件已撤下的送审选择 JSON，`FILED` 来自回读结果的 `official.path`。收录时 `RECEIPT` 取同一结果的 `official.collection_receipts[0]`。这些变量均使用相对数据集根目录的路径。

独立归档中若能核对本机原始 partial，准备工具会在该事件的 `build-origins/<父版本>.json` 记录对应指纹。随本批审核包提交这份记录，成员即可从原构建追溯修订后的正式成果。

对每个已办理事件分别暂存：

```bash
git -C "$DATASET" add -A -- "$TABLE" "$SELECTION" "$FILED"
if [ "$ACTION" = accept ]; then
  git -C "$DATASET" add -- "$(dirname "$FILED")/epg.json" "$(dirname "$FILED")/gantt.html" "$RECEIPT"
fi
```

在 main 检出核对范围并发布本批正式变更：

```bash
git -C "$DATASET" diff --cached --name-status
git -C "$DATASET" diff --cached --check
git -C "$DATASET" commit -m 'feat: file approved person event decisions'
git -C "$DATASET" push origin main
git -C "$DATASET" rev-parse HEAD
git -C "$DATASET" ls-remote origin refs/heads/main
```

向负责人报告各事件的决定、正式路径和可在远端查到的收录提交号。比如，负责人可以一次说明“按 PR 清单收录 E0034 的最终版，E0035 继续收尾”；主管逐条对照这份授权办理。
