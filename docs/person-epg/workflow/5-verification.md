# 5 · 接通前验收记录

2026-12-05，人物分支 `person-epg-muhan`，工程基线 `d1cfc3a`。核对范围从研究计划的来源索引，到人物工作台的检索、构建、绘图、送审和收录。验收使用已有档案和临时测试目录。

| 核对项 | 实际结果 |
| --- | --- |
| 研究计划 → 目录 | 巴菲特计划的来源索引通过 `export_sources.py --check`，共 63 条。工作台能读取 7 条 storyline、68 条 Event 及全部 68 份带冻结输入的检索收录。人物进度表中 67 条 `planned`、1 条 `in_progress`，正式图为 0 份。 |
| Search → Builder | 本机新任务加载出的模型、预算、语义向量和 `reflexion` 与仓库配置相符。同一对访谈问答在额度充足时可以一起交付，预算不足时优先交付答句。用旧清单回放可复现当时的取舍。支持事实的答句逐字对应冻结样本的位置。[检索回归用例](../../../tests/test_search_evidence_routing.py) |
| 输入 → 图 → HTML | 高盛 `PERSON-0001-E0034` 的历史构建 `PBUILD-10cccd589d5d` 使用 22 份材料、41,707 字符。输入、原图、检查和 HTML 的文件哈希均吻合，当前绘图器离线重绘与已存 HTML 逐字节一致。101 条引文均可按样本偏移取回，其中 3 条跨省略处，内容审核仍须分段回查。该次运行有 0 个结构错误、23 项警告、13 项未决任务，结果为 `partial`，实际送审校验拒绝接收。[同输入构建对照](../experiments/person-event-handoff-assembly.md#真实构建用到了哪些增量) |
| 草稿 → 外部审核 → 收录 | 在临时人物目录贯通计划导出、范围确认、模拟来源检索、材料收录、原生 Builder 与绘图、送审和 ZIP 下载。用测试审核记录完成收录后，三条登记路径均能打开，撤回后回到 `in_review`。此例使用模拟模型回答和审核结论。[构建入口用例](../../../tests/test_person_event_workbench.py) · [送审与审核包用例](../../../tests/test_person_data_page.py) · [收录及撤回用例](../../../tests/test_catalog_actions.py) |

跨机器交接用两个独立的数据集检出和本地 Git 远端验收。成员批量提交两个事件，模拟推送后创建 PR 中断，重试复用同一分支。负责人在空运行目录中收录一个事件并退回另一个，篡改输入会被拒绝。GitHub 的账号授权和 PR 响应在该用例中模拟。[批量交接回归](../../../tests/test_team_delivery.py)

**接通前仍需完成的工作。** 专用的建图后 Codex 内容审核 Skill 待实现。工作台已能交付审核包和接收外部审核记录，仍需用真实完整草稿走完首次内容审核和正式收录。最近两份独立高盛 Search 交接分别交付 46,603 和 60,268 字符，目前实验记录到材料交接，成图质量尚待验证。[最新检索实验](../experiments/person-event-handoff-assembly.md#latest-20261204-semantic-coverage-reflexion)

接通前基线有 1,832 项常规测试通过。加入成员工作台后的离线回归有 1,838 项通过，另有 82 个子测试通过。常规运行跳过的 8 项人物图浏览器用例已用本地 Chromium 单独通过。工作台桌面与手机尺寸的 16 项操作检查也已通过。可在 FinMycelium 根目录运行以下关键用例。人物图浏览器验收通过 `FINMY_TEST_CHROMIUM` 指定本地 Chromium。

```bash
python -m pytest -q tests/test_person_research_sources.py tests/test_search_evidence_routing.py tests/test_search_semantic_coverage.py tests/test_search_context_reset.py
python -m pytest -q tests/test_person_event_workbench.py tests/test_person_data_page.py tests/test_catalog_actions.py tests/test_team_delivery.py tests/test_person_event_rendering.py
```
