# 从事件范围到个人行为 · 六个复核案例

每例都沿用原人物、故事线和事件 ID。先在 EPG-dataset 对应人物的 `research-plan.md` 第 4 节查看事件，按第 6 节的来源 ID 核对原文。先写自己的结论，再看下表。若对谁做了什么有分歧，记录双方引用位置、解释及尚需的材料。

以下为选题练习。马克斯和巴菲特两例还对照了已收录的原文片段和正式审核。其余四例依据计划所列位置提出待核查的判断，采用前须回读原件。这些建议不更改原计划、进度或既有确认。

| 人物与事件 | 事件原范围 | 拟核实的个人行为 | 复核建议与依据 |
| --- | --- | --- | --- |
| Howard Marks · PERSON-0005-E0006 | Fund IVb 募集、部署、收益 | 2002 年 5–12 月，谁决定或改变买入节奏？马克斯是否参与，承担哪一步？ | `verify`。SRC-10 第 8 页是 2006 年对团队部署的回顾。查当年的职责分配与具名指令。只有回顾且找不到可区分职责的线索时降为 `background`。 |
| Mervyn King · PERSON-0099-E0007 | 2009–2013 年购债计划 | 2013 年 6 月 5–6 日，金本人支持哪个规模？ | `priority`。核对 SRC-013 第 29–30 段及出席名单。分开记录主持、个人票和集体结果。计划记载金支持增加至 4,000 亿英镑，多数维持 3,750 亿。个人理由另查。 |
| Warren Buffett · PERSON-0001-E0002 | Cities Service 的买入、持有、出售和事后回忆 | 1942 年谁提出买入，谁代为执行？ | 原计划 SRC-03 第 1 章印刷页 6–7 支持共同投资，先列 `verify`。已收录的回忆片段 S12 和 S23 区分了本人请求与父亲执行。核读并另登记原件后可升为 `priority`。同一回忆的转载只计一次，保留回忆时间。 |
| Howard Schultz · PERSON-0046-E0046 | DreamWorks 董事会与委员会任职 | 哪项薪酬议案能定位到他的建议、表决或异议？ | `background`。核读 SRC-112 的董事介绍、SRC-113 的委员会成员名单及 SRC-114 的 Item 5.02。提名、任职、离任均无法单独确定具体意见。获得具名议案记录后重评。 |
| Ratan Tata · PERSON-0037-E0014 | Tetley 收购与融资 | 谁谈判融资条款？塔塔本人是否参与其中某一步？ | `verify`。SRC-05 第 1 页 2000 年条目和 SRC-21 的收购条目可核对集团方向、买方。另查 Tata Tea 交易文件和英国公司档案，区分谈判人、授权人与签字身份。 |
| Ratan Tata · PERSON-0037-E0017 | 捷豹路虎评估、交割与承诺 | 截至 2008 年 6 月，哪些评估步骤可归给塔塔本人？ | `priority`。按 SRC-05 第 1 页 2008 年条目与 SRC-02 印刷页 22–23 核对具名参与。员工承诺另题核实。不可直接沿用 Tetley 的归属判断。 |

## 同一事件，切换模拟用途

以马克斯 E0006 为例。仅在计划副本试填，保留共享概述、人物联系和第 6 节的 SRC-10。活动时期分别覆盖 2002 年部署和 2006 年解释。以下均为待确认的提案。

第一轮先在第 1 节人物表后写清用途。即使同样要模拟业绩沟通，研究“选了哪些指标”和研究“为何选择这些指标”需要的材料也不同。

```person-goals-v1
{
  "person_id": "PERSON-0005",
  "goals": [
    {
      "id": "trade",
      "choice": "When did Marks decide to accelerate or slow purchases, if at all?",
      "unit": "One decision on the pace of purchases for a specified portfolio",
      "behavior_types": ["purchase-pace"],
      "required": ["information", "action"]
    },
    {
      "id": "report",
      "choice": "Which measures did Marks use when explaining fund performance?",
      "unit": "One client explanation of a specified fund's performance",
      "behavior_types": ["performance-explanation"],
      "required": ["information", "action"]
    },
    {
      "id": "report-why",
      "choice": "What reasons did Marks give for choosing those measures for that audience?",
      "unit": "One client explanation of a specified fund's performance",
      "behavior_types": ["performance-explanation"],
      "required": ["information", "action", "rationale"]
    }
  ]
}
```

在第 4 节 E0006 的 `#### Further research` 下放一个目标块。若已有旧版目标块，核实字段后替换，保留目标 ID。

```person-targets-v2
{
  "event_id": "PERSON-0005-E0006",
  "targets": [
    {
      "id": "pace",
      "behavior_type": "purchase-pace",
      "situation_id": "ivb-2002-deployment",
      "observation": {
        "information": null,
        "alternatives": null,
        "constraints": null,
        "action": null,
        "rationale": null
      },
      "behavior": "Participation in setting the pace of Fund IVb purchases",
      "period": "May–December 2002",
      "context": "The fund was deploying capital in a credit downturn. What Marks personally knew at each decision remains open.",
      "attribution": "Check the allocation of authority between Marks and the portfolio managers against dated purchase instructions.",
      "limits": "The later team account cannot establish who proposed, approved or executed a purchase. Preserve an unknown role if no further evidence is available.",
      "priority": "verify",
      "evidence": [
        {"source_id": "SRC-10", "locator": "p. 8, Real-Life Example #2", "support": "Retrospective description of team deployment."}
      ],
      "core_questions": [
        "Who determined or adjusted the pace of Fund IVb purchases in 2002, and what role, if any, did Howard Marks personally or jointly play?",
        "What dated evidence identifies the information Marks had when any such decision was made?"
      ],
      "exclude": "Later performance as advance information, and the separate act of explaining results in 2006."
    },
    {
      "id": "explain",
      "behavior_type": "performance-explanation",
      "situation_id": "ivb-2006-client-memo",
      "observation": {
        "information": "The author had the 2002 investment schedule and period returns when writing in 2006.",
        "alternatives": null,
        "constraints": null,
        "action": "Marks presented a comparison of time-weighted returns and dollar profits for Fund IVb.",
        "rationale": null
      },
      "behavior": "Explaining Fund IVb performance in a memorandum",
      "observation_sources": {
        "information": ["SRC-10"],
        "action": ["SRC-10"]
      },
      "period": "July 2006",
      "context": "The author compared performance measures after the deployment.",
      "attribution": "Distinguish the author's explanation from the investment team's actions.",
      "limits": "The comparison alone cannot establish why he chose these measures for this audience or who authorized the earlier purchases.",
      "priority": "priority",
      "evidence": [
        {"source_id": "SRC-10", "locator": "p. 8, Real-Life Example #2", "support": "The author's performance comparison."}
      ],
      "core_questions": [
        "How did Howard Marks explain the different measures of Fund IVb performance in July 2006?"
      ],
      "questions_by_goal": {
        "report": ["Which deployment intervals and capital amounts did he use in the comparison?"],
        "report-why": ["What reasons, if any, did he explicitly give for choosing this comparison for his clients?"]
      },
      "exclude": "Establishing who authorized purchases in 2002."
    }
  ]
}
```

第二轮核对 [SRC-10 第 8 页](https://www.oaktreecapital.com/docs/default-source/memos/2006-07-12-you-cant-eat-irr.pdf#page=8)。基金的资金调用和持仓变化不直接说明谁下了指令。对解释指标的理由，本例暂留未知，需再定位本人对这次选用指标的明确说明。

| 用途 | `pace` · 归属 `verify` | `explain` · 归属 `priority` |
| --- | --- | --- |
| `trade` · 买入节奏 | `verify` · 查当时信息和本人指令 | `other` · 另题保留 |
| `report` · 指标选择 | `other` · 另题保留 | `candidate` · 可核实沟通行为 |
| `report-why` · 选用理由 | `other` · 另题保留 | `verify` · 缺少 `rationale` |

用 [主管命令](supervisor-execution.md) 分别预览 `--goal-id trade --target-id pace plan`、`--goal-id report --target-id explain plan` 和 `--goal-id report-why --target-id explain plan`。最后两次使用同一个行为目标、原始归属建议和共用题。前者追加投入区间与金额，后者追加选用理由。附加题、用途、去向和确认指纹随之改变。通用研究使用 `--target-id general plan`。已收录事件只预览，不重复启动。
