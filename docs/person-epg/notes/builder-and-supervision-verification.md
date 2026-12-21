# Person-EPG 方案 B · 离线验收

2026-12-12 · FinMycelium 本地 `feat/person-builder-quality`，起点 `888b8f8`。数据集收录基线 `bae6c91`，本机 `64bb22b` 仅另增人物展示网页。此次检查未改动正式库或原生运行，未发起真实 Search、模型调用或远端操作。

[实施与验收计划](builder-and-supervision-plan.md) · [流程与职责](../workflow/0-overview.md) · [主管操作](../workflow/supervisor-execution.md) · [人物验收](../workflow/6-person-closeout.md)

**全量离线回归通过。** 本机 Chromium 已启用。2,035 项测试、82 个子测试通过，耗时 281 秒。SQLAlchemy 和 PyPDF2 各有一条弃用提示。两轮英文 Research 提示词与 100 行候选名单逐行一致。80 份人物与通用工作流文档的本地相对链接目标均存在。

## 正式数据与历史修订

| 检查范围 | 结果 |
| --- | --- |
| 研究目录 | 10 个人物、418 条 Event。10 份研究来源导出均与计划逐字节匹配。40 条正式收录通过，378 条仍待完成 |
| Howard Marks | 5 条 storyline，33 / 33 通过。24 条本机构建、5 条同任务成员交接、4 条跨任务原生后继。成员交接共 4 批 9 条 |
| Warren Buffett | 7 / 68 通过，其余 61 条待完成。人物验收如期返回 1 |
| 版本链 | Marks 的 30 条事件有包内修订。40 次修订全部逐文件复演，其中 16 次追加材料。3 条无包内修订。巴菲特另有 7 次修订 |
| 换机所需文件 | 对两个已含正式成果的人物关闭清理预览，跟踪验收打开的文件。1,950 个文件的内容均与数据集 `64bb22b` 对应 Git 对象一致。两个报告与开启预览时的主体完全一致 |
| 清理预览 | 上述检出未发现符合条件的本机同版候选。临时目录另验证了同版候选、持锁、版本错配和路径重定向。未删除任何资产 |

原人物分支可以打开 Marks 的正式图，但 30 条有包内修订的事件中只有 8 条可逐字节复演。此次整合了已有的本机补证、实际审核会话和跨任务映射实现。10 条涉及补证的事件与 12 条修订记录差异均已通过。检查范围从归档父稿到选中版本，不要求重新调用模型产生相同文本。

### Marks 统计口径

| 项目 | 已核验 |
| --- | --- |
| 图 | 83 个 Stage、102 个 Phase、461 个 Action、1,197 个 Context、271 条 Relation |
| 行动时间 | 379 条发生窗口、13 条持续区间、69 条时间未知 |
| 材料 | 初始 492 份样本，生效 653 份。E0010 从 9 份到 38 份，E0017 从 8 份到 33 份 |
| 来源与定位 | 571 条图内来源、506 个不同 URL、2,899 条引文逐字定位成功 |
| 复核提示 | 0 个错误、283 条警告、1,086 条提示。865 条 `TIME_NOT_VERIFIED` 属于提示。早期复盘把全部 1,369 条检查记录计为警告，现已更正 |
| 跨事件 | 37 个 URL 被多个事件使用，11 组 URL 与引文完全相同。优先抽查 E0004 / E0009 和 E0005 / E0009，保留确有不同决策或不同背景的记录 |

以上是版本、结构和引用位置的核验。内容依据沿用原审核报告与负责人决定。本轮未重新评判全部 461 个行动，也未修改历史报告。

## 归并、读取和分流

在 33 条交接中，32 份有可读原生记录，另一份 E0004 为成员草稿包。使用已留存的交接时点，含此前恢复后的结果。这里的分流描述当时的剩余工作，正式状态均已收录。

| 确认项 | 离线结果 |
| --- | --- |
| 引用排版 | 同一合成断言分别按单列与合列返回。原样保留都通过，改写且缺少决定引证都拒绝，有明确引证的改写都通过 |
| 困难组 | 321 条未决归并任务回执归为 116 组，原始回执保留。15 条事件存在候选，7 条达到集中复核的影响门槛，共 16 组、39 个行动 |
| 触发投影 | E0014、E0015、E0017、E0018、E0030 各 2 组，E0019、E0022 各 3 组。实际运行还须满足上下文与预算条件 |
| 关系读取 | 对 E0013 和 E0018 保存的请求按原图与原配置分页，分别得到 10 页、2 页，内容和顺序的指纹与历史定向恢复记录一致 |
| 交接建议 | 32 份原生交接均由审核 Skill 的 `inspect_run` 成功回读。19 条先离线收尾，8 条先查证据，4 条先核对必要的续建步骤，1 条直接审核草稿。E0026 的原成员交接指向续建，E0031 直接进入审核 |
| 主管入口 | 合成任务验证预览、范围确认、前台检索、核对冻结、同一任务续建及复用已收录材料。重复启动、范围或版本变化、未授权联网受限 |
| 客户端配置 | 使用抓取 47 秒、渠道 23 秒、向量 7 秒的区分配置。新任务模拟三个渠道均收到 23 秒，向量客户端收到 7 秒。无策略标记的旧任务仍使用 47 秒 |

### 如何复跑

在 FinMycelium 检出根目录、已安装项目依赖的环境运行。浏览器测试需要本机 Chromium 的可执行路径。

```bash
python -m pytest -q tests/test_person_builder_quality.py tests/test_person_supervisor.py tests/test_person_audit.py tests/test_person_review_skill.py
FINMY_TEST_CHROMIUM=/path/to/chromium python -m pytest -q
python -m finmy.person_epg.person_audit --dataset "$DATASET" --person PERSON-0005 --cleanup-preview
python -m finmy.person_epg.person_audit --dataset "$DATASET" --person PERSON-0001
```

复核历史归并筛选时，另需保留交接当时的原生运行目录。下面的脚本只读本地档案。对每个原生目录执行一次，可核对各组、筛选结果和分流原因。正式包本身不包含全部原生步骤。

```bash
python - "$RUN" <<'PY'
import json
import sys
from pathlib import Path
from finmy.person_epg.event.consolidation_review import shortlist
from finmy.person_epg.progress import inspect_progress, pinned

root = Path(sys.argv[1])
state = json.loads((root / "state.json").read_bytes())
progress = inspect_progress(root, state, detail=True)
checks = pinned(root, state, "checks", "checks_sha256")
facts = pinned(root, state, "facts", "facts_sha256")
print(progress["next_step"], len(progress["groups"]))
print(shortlist(checks["unresolved_tasks"], facts))
PY
```

### 发布前保留的判断

- 首轮集中复核采用可解释的限制。影响阈值为至少两组，且涉及关系端点或覆盖至少五分之一的行动。最多八个行动，共用一次调用。语义合并的采纳率、误合并率、实际总费用和审核工时须由后续获准的真实任务衡量。
- Builder 的代码与输入指纹参与恢复检查。跨版本时先保留原检出和原始输入，不能直接把新代码套到旧检查点。正式包可复演不代表本机仍有原始任务可续建。
- 不同原生任务的费用仍须按请求对账。未计价、缺少账本或只覆盖部分重试的记录单列。本次没有用历史摘要推算人物总费用。
- 本地分支尚未合并到 `main`。发布前需按当时的主线重新检查冲突、包安装及部署环境，保留已确认的个人和团队分工。
- 配套流程图沿用原生可编辑图形，新增完整人物验收页，高盛历史复测移至第 7 页。已检查压缩包、XML、部件引用、页序与文本宽度。未在 PowerPoint 客户端逐页查看。
