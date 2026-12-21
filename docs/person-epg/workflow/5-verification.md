# 5 · 工程验收与真实样例

## 2026-12-12 · Search 与材料交接

在内存中回放 Marks 的 13 份检索交接，核对 26 项核心判断、52 处交付引证。另在独立目录对 E0018 完整检索一次。模型请求从 95 次降至 77 次，阅读参数冲突从 8 次降至 0 次。两笔计费回执缺失，实际费用高低尚无法确认。[检索验收记录与费用](../notes/search-quality-verification.md) · [主管处理检索缺口](search-recovery.md)

## 2026-12-12 · 首个完整人物与方案 B

Howard Marks 的 5 条 storyline、33 条事件均从正式检出回读。核对 4 批 9 条成员交接、40 次包内修订及 2,899 条原文位置。另对照 Warren Buffett 的 7 条正式收录。恢复、归并和费用按离线回放及合成测试验证。[验收记录与适用边界](../notes/builder-and-supervision-verification.md) · [复跑人物验收](6-person-closeout.md)

以下为各日期的历史验收。12 月 7 日起，具备稳定图与必要原件的 partial 已支持批量送审。

2026-12-05 的验收覆盖部分构建离线收尾、内容审核与修订，以及主管按负责人决定登记、回读正式文件。真实归档用于审核复测，收录和退修在独立的临时数据集中演练。

## 2026-12-07 · 在原 PR 审核混合批次

发布前在带本机 Chromium 的环境执行 `python -m pytest -q`，1,869 项测试和 82 个子测试通过。

同一批送一份 draft、两份 partial。移开成员运行目录后，主管从新 Git 检出打开全部材料。一份部分图在工作副本中离线收尾成 draft，另一份保留待续建记录，并在单独副本中用离线模型从原生检查点走完关系阶段。成员重试仍返回原 PR。模拟负责人合并后，从新的 main 检出按版本办理一条收录、一条退修，第三条保留收尾记录。测试使用真实本地 Git 远端，GitHub 接口用模拟响应。[混合批次、旧 PR 与工作台测试](../../../tests/test_member_pr_review.py)

两份 E0034 历史归档按同一规则导出并重开。12 月 4 日版本共 11 个文件、约 4.02 MiB，Skill 读到 13 项未完成任务；12 月 1 日版本共 11 个文件、约 4.26 MiB，读到 22 项。两份裁剪归档均未保留原生检查点，覆盖的是冻结材料与收尾待办的可读性。成员报告的 36 项待复核属于另一运行，须从该成员实际 PR 核对。

## 两份真实样例的内容审核结果

两份归档都是巴菲特的高盛危机投资 `PERSON-0001-E0034`。原始运行保存在 EPG-work 的试跑区。复测窗口使用 `gpt-6.2-sol` 和 `high`，在各自冻结材料上复用了第一轮提案。原始运行保持 `partial`，两个离线后继都通过了 `draft` 和内容审核。本轮新增 Builder 及检索调用均为零。

| 原始构建 | 冻结输入与待办 | 最终审核包 |
| --- | --- | --- |
| 12 月 4 日 `PBUILD-10cccd589d5d` | 22 份材料、41,707 字符，53 条任务回执均已处置 | `369d5666afe0…`。101 条引文逐字匹配，0 个结构错误、19 项警告。 |
| 12 月 1 日 `PBUILD-ad60efad2d0b` | 25 份材料、89,916 字符。先处理 1 条，再处理 92 条 | `c0dd2e361632…`。105 条引文逐字匹配，0 个结构错误、16 项警告。 |

两份 Gantt 均与最终图一致，两份报告都是 `recommendation: accept` 和 `decision: pending`。两个样例共用事件身份，实际采用需要指定一个版本。这组试跑验证了有依据的离线修订，尚未覆盖全新事件中确需 Builder 补做步骤的分流。

主管入口另在两个独立的临时数据集副本中演练。12 月 4 日版登记为 `26024ad7547a…`，用于验证收录与三份正式文件；12 月 1 日版登记为 `eff489d0bed2…`，用于验证退修与对应版本的退修记录。相同指令重试读回相同回执，错误报告指纹被拒绝。这里的两个决定仅用于隔离验收，正式 EPG-dataset 的事件仍待选版。[主管命令与文件布局](supervisor-collection.md)

**与旧项目主管窗口对照。** 11 月 23 日的数据集快照 `EPG-dataset@16fe021` 有 26 个高盛任务，其中 14 份达到 `draft`，11 份草稿的图路径指向后继修订。旧窗口既用过工作台快捷收尾，也针对个案编写过离线脚本。11 月 16 日的 `PBUILD-2459ce9ac5cb` 从保存的响应中恢复 5 个 Action 和 7 个 Context。11 月 23 日的 `PBUILD-4baacc3b053d` 逐组核对五组归并，保留原事实和各自出处，原图与后继图字节相同。两例均未追加模型或搜索调用。当前两份构建在原窗口结束时已是 `partial`。[历次构建](../experiments/person-build-timeline.md) · [模型与收尾对照](../experiments/person-build-models.md)

## 2026-12-05 · 早期工程验收

| 环节 | 核对结果 |
| --- | --- |
| 研究、检索与冻结 | 较早基线 `d1cfc3a` 的巴菲特目录能读取 7 条 storyline、68 条 Event 和 68 份冻结材料，63 条研究来源通过索引校验。当时为 67 条 `planned`、1 条 `in_progress`，正式图为 0 份。工作台新任务中的模型、预算、语义向量与 `reflexion` 配置符合预设。Search 在预算允许时交付完整问答，受限时优先答句。答句能按偏移回查，旧清单可回放当时的取舍。[检索回归](../../../tests/test_search_evidence_routing.py) |
| 输入、图与 Gantt | 12 月 4 日高盛图的 101 条引文均能按偏移定位，其中 3 条跨省略处，须分段回查。图、输入、检查与 Gantt 的哈希吻合，离线重绘与所存 HTML 逐字节相同，送审入口按原生状态拒绝了该 `partial`。[构建对照](../experiments/person-event-handoff-assembly.md#真实构建用到了哪些增量) |
| 收尾、修订与内容审核 | Mina Lee 合成用例走通 `partial → draft`。Codex 据冻结原文修正公开回应所指的简报日期，保存后继、重绘、自审报告，最终建议 `accept`，决定保留 `pending`。旧报告在新图上校验失败。[审核回归](../../../tests/test_person_review_skill.py) |
| 团队送审、负责人决定与撤回 | 从模拟检索和冻结材料到原生构建、绘图和 ZIP 下载已在临时目录走通。另用两个独立检出和本地 Git 远端交接一批两个事件，推送后创建 PR 中断，重试复用原分支。负责人在没有成员运行文件的机器上可逐事件收录或退修。已退修的版本可接续，负责人可采纳或改判 Codex 的建议。收录后的三条成果路径可读取，撤回后回到 `in_review`。GitHub 授权与 PR 响应使用模拟服务。[批量交接](../../../tests/test_team_delivery.py) · [审核包](../../../tests/test_person_data_page.py) · [收录与撤回](../../../tests/test_catalog_actions.py) |

2026-12-05 的合并前使用本地 Chromium 运行全量离线回归，1,858 项测试和 82 个子测试通过。包含人物图浏览器用例、旧审核包兼容、主管按版本收录和退修。可在 FinMycelium 根目录运行 `python -m pytest -q` 复跑全套，或运行下面两组重点用例。先将 `FINMY_TEST_CHROMIUM` 设为本机 Chromium 可执行文件的完整路径。

```bash
python -m pytest -q tests/test_person_research_sources.py tests/test_search_evidence_routing.py tests/test_search_semantic_coverage.py tests/test_search_context_reset.py
python -m pytest -q tests/test_person_event_workbench.py tests/test_person_data_page.py tests/test_catalog_actions.py tests/test_team_delivery.py tests/test_person_review_skill.py tests/test_person_event_rendering.py
```

另有两次独立 Search 实验分别交付 46,603 和 60,268 字符，实验记录止于材料交接。核对上述两张历史图时，应使用各自绑定的 41,707 和 89,916 字符输入。[检索交接实验](../experiments/person-event-handoff-assembly.md#latest-20261204-semantic-coverage-reflexion)
