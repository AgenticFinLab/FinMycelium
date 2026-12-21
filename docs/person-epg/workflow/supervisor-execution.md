# 主管直接执行一条人物事件

主管接到启动任务的授权后，默认在终端前台运行。每次命令只处理一条 Event。成员仍可用工作台。两条路径共用目录、检索配置、材料适配、原生 Builder、任务锁与审核规则。主管命令写同一套任务记录，不启动 Streamlit，不提交后台队列，不创建 PR。

## 1 · 核对范围和额度

从可信的 FinMycelium 检出根目录运行，使用已配好的[项目环境](../../../ENVIRONMENT.md)。下面的 Bash 示例用 Marks 的一条已收录事件演示预览。真实开工前改成获准的未收录事件。已收录事件可以预览，不能在此重复启动。

```bash
source .venv/bin/activate
export PYTHONPATH="$PWD/../lmbase"
DATASET=/path/to/EPG-dataset
PERSON=PERSON-0005
EVENT=PERSON-0005-E0010
task=(python -m finmy.person_epg.supervisor --dataset "$DATASET" --person "$PERSON" --event "$EVENT")
"${task[@]}" plan
```

核对人名与事件编号、负责人、时期、纳入与排除范围、Search 模型与预算。`plan` 返回 `scope_sha256`，绑定本机数据集、事件和实际研究请求。Search 采用同一工作区的偏好，百度 query 改写关闭。Builder 使用 `kimi_workbench_config()`，默认 Kimi K3.1 Pro，累计 200 次，单次上下文 360,000 字符，输出最多 65,536 tokens，自动补搜关闭。[参数与例外](3-build-and-visualize.md)

## 2 · 保存并运行 Search

若 `plan` 返回了 `collected`，可以直接核对其 `path` 对应的初始输入。范围仍一致且材料足够时，将 `collected.manifest_sha256` 赋给 `MANIFEST`，按第 3 节要求填入 `NOTE`。执行下行后直接转到第 4 节。换机后无需本机检索目录。审核期间追加的材料需从对应审核版回查。

```bash
"${task[@]}" use-collected --manifest-sha256 "${MANIFEST:?}" --note "${NOTE:?}"
```

将上一条输出中的 `scope_sha256` 赋给 `SCOPE`，明确确认范围后再保存。成功后将 `search_id` 赋给 `SID`。下列命令分步执行，每步都先检查输出。

```bash
"${task[@]}" prepare-search --scope-sha256 "${SCOPE:?}"
```

```bash
"${task[@]}" search "${SID:?}" --allow-network
"${task[@]}" materials "$SID"
```

`prepare-search` 仅写本机任务。`search` 会向获准的服务发送公开查询或原文片段，可能产生费用。中断后先看 `materials` 的 `status`、`reason` 和用量，再对同一 ID 执行 `search`。重复保存会提示已有 ID。不要通过新建任务重置累计额度。

运行类命令可加 `--env-file /path/to/FinMycelium/.env`，默认读取当前检出配置。密钥只放在环境中。每次实际执行 `search`、`build` 或 `resume` 均须显式传入 `--allow-network`。并行时每个终端固定自己的事件和任务 ID。

## 3 · 确认实际原文再冻结

`materials` 报告选中样本、总字符、已知缺口、交接版本和材料指纹。`ready=true` 表示适配器可以读取。打开 `input_path` 指向的实际交接，按[原文核对要求](2-search-and-handoff.md)检查两项核心事实，逐项写出支持位置。空包、机构行为冒充个人行动、原文未交付或关键说法无法定位，均先暂停。若 `ready=false`，按[检索缺口处理手册](search-recovery.md)选择重新组装、离线补核或定向补搜。不能用说明文字跳过核心原文校验。旧版已确认交接可以按原回执复用。

`materials.presentation` 和共享回执 `core_review.presentation` 按类别给出交接时的区间数和字符数。需要定位时打开 `selection_path`，查看 `presentation` 下对应的 `*_ranges`。未记录的类别表示未知。

| 字段 | 核对方法 |
| --- | --- |
| `unpresented` | 工具已返回、模型未见。涉及核心疑点时回查原文。 |
| `undecided` | 已展示、待取舍。应急交接尤其要检查这些区间。 |
| `unclassified` / `deferred` | 已保留、尚待判断增量或已延后分类。按实际样本核对，无需清空队列。 |
| `semantic_pending` | 尚待比对命题是否重复。请勿将重复出处当成独立佐证。 |

将 `revision`、`material_sha256` 和审核说明分别赋给 `REV`、`MATERIAL`、`NOTE`。说明含事件核心与人物行动的样本 ID、原文区间和剩余缺口。执行后核对返回的 `build_id` 与 `directory`。

```bash
"${task[@]}" freeze "${SID:?}" --revision "${REV:?}" --material-sha256 "${MATERIAL:?}" --note "${NOTE:?}"
```

这一步会写事件 `search/`、共享记录及本机待启动的构建任务。暂不写 `epg/`。修订号、输入、来源指纹变化时重新核对，已有同事件任务则先查其状态。冻结后对构建输入的补证只追加新正文并保留旧版本，研究范围的实质变化交负责人确认。

## 4 · 构建、续建与审核

将 `build_id` 赋给 `BID`。构建在前台运行，另一个终端可以用相同参数查看状态。任务停止后查看实际结果、阶段用量、待核对组和最近成功步骤。

```bash
"${task[@]}" build "${BID:?}" --allow-network
"${task[@]}" status "$BID"
```

| `progress.next_step` | 主管动作 |
| --- | --- |
| `wait` | 检查任务锁和最近进展，避免并发启动同一 ID |
| `resume` | 先定位失败步骤，再核对原代码、输入、检查点和剩余额度。符合条件时对原 ID 续建 |
| `inspect` | 旧交接缺少足够的覆盖记录，先核对原件 |
| `evidence` | 查原文偏移、已有缓存和人物行动，必要时同范围补证 |
| `closeout` | 独立副本离线处理待办，复演至 draft 后继续审核 |
| `review` | 核对完整草稿和同版 Gantt，进入内容审核 |

仅对已判定需要续建且获准的原任务执行下行。调用预算不重置。若代码指纹不同、已做离线修订或原参数不足，保留现场，按[恢复条件](../builder/4-execution-and-recovery.md)选择兼容检出或登记后继。

```bash
"${task[@]}" resume "${BID:?}" --allow-network
```

已有稳定 partial 或 draft 后生成本机交接。

```bash
"${task[@]}" handoff "${BID:?}"
```

`handoff` 核对运行绑定，返回 `input_directory`、`binding`、检查命令和模板路径。在独立审核窗口使用[原生运行审核模板](../../../skills/review-person-epg/references/launch-template.md)，填真实目录和独立工作区。仅有收尾意见时保留 `closeout.md`。有完整建议后，按[本机草稿与独立归档](supervisor-collection.md#本机草稿与独立归档)登记，等待负责人逐事件决定。成员 PR 仍在原 PR 交回。最后执行[人物验收](6-person-closeout.md)。

CLI 返回 JSON。执行失败、中断或触及上限时返回非零状态，仍须检查保存的记录。成功退出只说明该命令执行完毕。运行源码见[主管入口](../../../finmy/person_epg/supervisor.py)和[离线示例](../../../tests/test_person_supervisor.py)。

## 交接与用量

向审核窗口交接时保留人物和事件 ID、Search 与 Build 任务 ID、冻结输入及当前图的指纹。续建或补证后同时交代父版本、已用额度和新增回执。任务失败、暂停或放弃时也先保存已知用量和缺失项，再决定如何恢复。审核后由主管[核对版本与登记用量](supervisor-collection.md#回读版本与登记用量)。
