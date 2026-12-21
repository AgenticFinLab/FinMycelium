# 6 · 人物级验收与归档预览

主管逐事件办理完决定后，从一份包含正式收录的 EPG-dataset 检出运行。验收以 `events.csv` 的所有事件为分母，先与研究计划核对。仅完成一批时也能出报告，未收录项会保留。命令只读，不依赖工作台数据库、GitHub 或模型服务。

## 运行

从 FinMycelium 根目录使用项目环境。报告可以输出到终端或数据集外的本机工作目录。共享摘要前核对版本和路径，避免把机器信息写进数据集。

```bash
DATASET=/path/to/EPG-dataset
PERSON=PERSON-0005
python -m finmy.person_epg.person_audit --dataset "$DATASET" --person "$PERSON"
```

| 退出码 | 判读和操作 |
| --- | --- |
| 0 | 全部目录事件均为 `verified`。再看跨事件抽检和证据风险 |
| 1 | 有 `pending` 或 `invalid`。按 `records` 查事件、目录状态、版本与具体问题。只有通过检查的事件进入汇总 |
| 2 | 人物主表、计划、批次或目录无法可靠读取。修正版本或路径后复验 |

## 按层核对

1. **计划与登记。** 核对人物、storyline 和事件 ID、事件归属、研究来源编号与网址。`research.plan_sha256` 固定当前研究计划。完整导出另用 `python skills/plan-person-research/scripts/export_sources.py --check "$DATASET/person-epg/Howard Marks/research-plan.md"` 逐字节核对。早期短来源表没有导出时标为 `export_checked=false`。历史范围以实际确认快照为准。
2. **决定与版本。** 逐事件核对主表状态、正式图、Gantt、报告、审批记录、原建议及收录回执。`origin` 区分本机、成员交接和有映射的跨任务后继。`revision_chain` 从正式版列到可核对的父稿。对每次内容修订，包括追加原文，按回执复演并逐文件比较。无法核验时保留原件，先核对代码版本和检出是否完整。
3. **证据与统计。** 分别核对最初 Search 输入和生效输入，检查原有样本未被替换。逐条比较引文与样本区间 `[start, end)`，运行原生检查并重绘 HTML。`sources` 为图内来源记录之和，`unique_urls` 按非空 URL 原字符串去重。样本数、引文条数、来源记录和独立文档是不同口径。`warnings` 与 `info` 分栏。`unknown_times` 只数时间类型为 unknown 的行动。
4. **待办与抽检。** `pending` 结合 `registry`、`pending_version`、`returned_versions` 和原 PR 的 `closeout.md` 判断具体工作。未保存原生回执时，不能从目录推断某一步能否续跑。`shared_urls` 统计跨事件出现的 URL 个数。`shared_quotes` 列出相同 URL 加完全一致引文的摘要与事件 ID。抽查是否重复记录同一行动、混用回顾性陈述和当时信息，必要时标注训练与测试切分风险。共享原文可以合理，不自动合并行动或建立关系。
5. **换机复核。** 在不含 `output/` 的完整检出运行同一命令。对照正式事件数、审核版本链、图和输入指纹。只读验收核对已保存的材料与复演能力，语义判断归审核窗口，最终决定归负责人。

转入归档前，按[主管清单](supervisor-collection.md#回读版本与登记用量)核对本批收录回执、已登记消耗和缺失项。旧报告中失效的本机链接单独登记，保留原始版本和决定。核对事件版本时优先读取收录回执及其关联的送审包。

## 只读清理预览

```bash
python -m finmy.person_epg.person_audit --dataset "$DATASET" --person "$PERSON" --cleanup-preview
```

预览仅检查通过验收事件对应的本机 `output/builds/<构建 ID>` 与 `output/workbench/search/<检索 ID>`。未发现目录时没有候选。未识别、未收录或其他版本的任务不在扫描范围内，不能据此判断整个工作区的磁盘占用。

- `archive_candidate` 表示运行已结束且关键版本核对相符。`candidate_bytes` 是这些路径的逻辑文件字节数。归档前还要核对本机原文、完整检索缓存、其他引用和恢复需要。
- `retain` 表示仍在写入、路径重定向、输入或图不一致，或缺少必要信息。保留运行目录。旧任务与后继使用不同 ID 时分别核对，不按标题清理。
- 命令没有删除或任务中心清理开关。实际归档需另行授权。保留 `person-epg/` 正式成果、`workbench/` 的审核链与回执以及必要的恢复原件。归档后从正式检出重新验收。

[实现](../../../finmy/person_epg/person_audit.py) · [合成正反例](../../../tests/test_person_audit.py) · [Marks 首次整体验收](../notes/builder-and-supervision-verification.md) · [返回工作流](0-overview.md)

## 验收 Search 交接

新回执随原有的四个交接文件提供。读取时按 `sources.csv` 的来源版本和样本哈希复算核心引证，检查问题、范围、原文坐标长度、样本内起止位置、逐字摘要和累计请求数。通过的事件在 `records[].search_review` 显示问题、引证和父任务数量。缺少旧版可携带回执时保留原核验范围，不推断两项判断均已独立完成。

共享交接可验证已交到 Builder 的文字。若需验证未交付的上下文、OCR 页或原始块坐标，仍需保留匹配的本机原件。不要据此自动清理。
