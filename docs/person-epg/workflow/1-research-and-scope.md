# 1 · 研究人物，确认一条 Event

## 按模拟用途复核人物

先固定用途、决策单位和所需证据。第一轮广泛发现事件后，围绕同一角色和行为，分别查找相似条件下的不同选择、不同条件下的相同选择。第二轮逐一核对当时信息、真实备选、个人行动和来源。记录未找到对照的方向和查过的来源。把机构执行与个人建议分开。

只有能说明适用者、时段和受限选项的证据才能标为硬约束。信息不确定性、偏好、行动代价分别记录。按[计划模板](../../../skills/plan-person-research/assets/research-plan-template.md)填写可选标注。默认初筛要求硬约束。若用途本身无需硬约束，在研究前用 `simulation_required` 明确列出所需字段并说明原因。

运行 `python skills/plan-person-research/scripts/review_decisions.py "PLAN" --simulation --json`，或在工作台选择用途。逐项查看候选缺口、独立过程和待复核对照。重复叙述沿用情境 ID，同一过程不同阶段共用 episode。人工核对比较编码、来源和混杂因素后，在计划第五节分用途写明适用范围。用途外行为另提问题供确认。初筛不改变研究路由，也不授权训练。

## 两轮研究

1. **主管分配，Codex 分两轮研究。** 从 `EPG-dataset/person-epg/people.csv` 核对姓名、别名和编号。已有计划沿用原 `person_id` 和 `research_plan` 路径。新人物由主管核对现有计划与在途任务，在本机预留编号和目录。按[研究启动模板](../../../skills/plan-person-research/references/launch-template.md)填入人物、拟观察的行为、范围和计划路径。每人一个 `gpt-6.2-sol`、`high`、联网窗口，仅写本人目录。计划默认用英文，来源标题和引文保留原文。

   - **第一轮，明确用途并查阅原文。** 按[研究 Skill](../../../skills/plan-person-research/SKILL.md)和[计划模板](../../../skills/plan-person-research/assets/research-plan-template.md)编写计划。若要模拟个人选择，在第 1 节用一个 `person-goals-v1` 块写清每种用途研究什么选择、怎样算一次、接受哪些行为类型、必须观察到什么（至少含本人或明确共同参与的行动）。按 storyline 编组，在第 4 节各 Event 的 Further research 下用一个 `person-targets-v2` 块区分具体行为。每题标注行为类型和情境 ID，分别列出当时信息、可选项、约束、实际行动和本人陈述的理由。未知写 `null`，沉默不能证明主动观望。已读证据与待查线索分列，来源统一登记到第 6 节。
   - **第二轮，在同一窗口复核归属和可比性。** 隐去头衔、机构结果和事后盈亏，核对原文还能支持谁的哪一步行为。区分共同决定、委托执行、投票异议和事后解释。针对归属与必要观察项的缺口写出能查证或推翻判断的 `core_questions`。在第 5 节列出各 storyline 的可比事件 ID，按用途核对跨事件的独立情境，说明哪些条件有变化、哪些比较仍缺材料。

   同一人物的同一次选择沿用同一 `situation_id`，即使出现在多个事件里。一次事件中不同选择应拆分。按每种用途单独去重，有研究候选的情境只计入 `candidate_situations`，仅有待补证目标的计入 `verify_situations`。同一情境里的查证题仍逐项列在 `routes`。只有一个情境也可以研究，跨情境推断仍待验证。

   首轮先在用户指定的范围内找事件。同一个事件里，提出方案、选择方案、签署文件和解释结果可能由不同的人完成。核对之前计划及正式审核记录中有依据的具体选择，包括失败、拒绝和暂缓。查找同类条件下的不同选择，也查相似选择是否出现在不同约束下。不要因现有用途不匹配而删去有据可查的行为。

   复核时优先追查会改变判断的缺口。例如知道某次投票有两个提案后，还要查当时的议事规则、本人是否有权投票，以及可否弃权。对可能的约束查时间、权限和资源的原始记录。仅因某种选择理论上可行，不能写成当时的备选项。把查过的材料、结果、未知原因和下一条有价值的线索写到第 5 节。

   从 FinMycelium 根目录对 Markdown 计划运行以下只读检查。尚未登记或没有 CSV 也可以。没有旧计划时省略 `--baseline-plan`，加 `--json` 可以查看逐题结果。

   ```bash
   python skills/plan-person-research/scripts/review_decisions.py "research-plan.md" --baseline-plan "previous-plan.md"
   ```

   - `unknown` 表示没有填写该项。`unlinked` 表示有文字但还没有给该字段单独标注已读依据。可在 v2 的 `observation_sources` 中按字段列出本目标 `evidence` 里的来源 ID。未读线索不能作证。
   - 每个目标只计一次。按用途统计时，同一情境去重。`filled_comparison_situations` 要求该情境至少有一个候选写明当时信息、行动、可选项、约束和用途必需项。`linked_comparison_situations` 还要求该候选有逐项来源。同场不同题不能互补凑齐。仍须人工核对证据内容、行为人、时间和情境可比性。
   - `unmatched` 列出所有既定用途都未覆盖的行为。先核对类型标注，再单列新用途供负责人选择。比较旧计划时核对缺失的事件、目标和变空的观察项。`changed_choices` 列出同一目标 ID 下行为描述或行动文本的变化，包括文字修订。旧计划只有自然语言时，按 `compare_manually` 逐题核对，避免同名事件遮住已经遗漏的行动。
   - 在 `core_questions` 中保留至少一个共用问题，在 `questions_by_goal` 中按匹配的用途 ID 写附加题。只有选中用途的附加题会进入本次必答题和确认指纹。参见 [E0006 的三种用途](research-target-cases.md)。旧版计划无需补填新字段。

2. **主管验收并登记。** 核对 `research-plan.md`、`events.csv`、`sources.csv`、人物 README 和各 `<storyline>/<event>/` 目录。检查三层 ID，未登记人物先用临时主表离线读取各事件。在 FinMycelium 根目录校验[来源导出](../../../skills/plan-person-research/scripts/export_sources.py)。

   ```bash
   python skills/plan-person-research/scripts/export_sources.py --check "/path/to/person/research-plan.md"
   ```

   `Public-source support` 只说明事件、人物联系和研究边界有依据。逐题回读证据位置，核对其他可能的行动者，记录分歧和能改变判断的证据。能定位本人或明确共同参与的，建议优先核实（`priority`）。归属未明但有具体线索的，建议定向查证（`verify`）。只有职务、机构结果或其他行为且缺乏可区分线索的，仅作背景（`background`），保留事件，暂不派发该题。

   再按模拟用途核对每题去向。仅作背景的题保持 `background`。行为类型与用途所列类型均不相符的另题保留（`other`），本次不能选。类型匹配时，归属待查或任一必需项未知的列为待补证（`verify`），可确认后定向查证。其余列为研究候选（`candidate`）。切换用途可以改变去向，原证据与归属判断保持不变。研究候选仍需核实，不能直接作为训练样本。

   两轮完成后，可用[六个选题对照案例及 E0006 用途切换示例](research-target-cases.md)检查归属、时间边界和每种用途的证据缺口。先写出自己的判断，再对照建议。

   依据人物长期承担的专业职责，从 EPG-dataset 的 `person-epg/README.md` 选一组 `domain` 和 `subdomain`。分类只用于人物分组，不限制事件范围。验收后写入唯一人物主表 `people.csv`，计划路径相对 `person-epg/`，新登记状态为 `planned`。更新人物导航，从数据集根目录运行 `python3 scripts/validate_tables.py`，回读人物和事件，再将本批用量登记到 `person-epg-metrics/`。修订时沿用原分工、进度、成果路径和范围确认记录。

3. **负责人逐事件确认。** 每条已评估的 Event 明确选择一种模拟用途和一个可派发的行为目标，或选择通用事件研究。批量确认也要逐条绑定。第 7 节记录实际确认的 Event ID、用途和选择单位、目标、去向和缺口、时期、纳入与排除范围、必答题和确认依据。未评估用途的 `person-targets-v1` 仍可单选行为目标。缺目标块的旧计划沿用通用研究。两者都不计入用途覆盖。历史决定按任务快照查证，未知信息留空。进度与分工仍以 `events.csv` 为准。

   例如，核实马克斯是否参与决定 2002 年 IVb 的买入节奏，2006 年的回忆可作线索，撰写备忘录本身不能回答当年谁授权买入。核实默文·金在 2013 年 6 月的购债投票，要看具名票，主持会议与多数决议均不能代替个人立场。

4. **在工作台保存任务。** 进入「数据集 → 人物事件」，选人物、筛 storyline、选 Event。打开「准备检索」或「重新检索」。有新版目标时先选「本次模拟用途」，查看独立情境和待补证项目，再选「本次研究目标」。选择「通用事件研究」时不绑定用途和行为目标。核对时期、归属、证据能支持的范围、缺口、必答题与排除项，勾选「确认本次研究范围与保存目录」后保存。核对三层 ID、范围和[目录快照](../../../finmy/dataset.py)。所选目标的 `core_questions` 逐项必答，缺证时保留缺口，其他目标不能顶替。原文能否支持答案仍需人工核实。

主管直接启动时，先用 [`plan`](supervisor-execution.md) 查看可选用途。在 E0006 新版示例中，用 `--goal-id trade plan` 查看各题去向和情境覆盖，再用 `--goal-id trade --target-id pace plan` 预览。将同一组选项放在 `prepare-search` 子命令前，用本次预览返回的 `scope_sha256` 确认。旧版行为目标只用 `--target-id <目标 ID>`，通用研究单独用 `--target-id general`。同用途、同题、同范围补证沿用原确认。改变其中任一项须核对差异并重新确认，保留原记录。历史材料缺少目标凭据时不补写。下一步用这条 Event 的具体问题[追查原文](2-search-and-handoff.md)。
