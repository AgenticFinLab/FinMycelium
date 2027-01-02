# Search scope, recovery and delivery

New confirmed `person_event` searches open two required questions. One covers the
event's central action or decision. The other covers the focal person's own action
or statement. Each needs a separate assessment tied to an inspected original
passage that actually reaches the Builder input. Both may cite the same passage
when its wording supports both claims. Details from `research_scope.include`
guide additional questions. Unresolved details stay in the handoff's gaps.

The agent sees core questions first in `core_scope` and receives normal
`next_research_steps`. Questions may be refined using the existing `replaces`
history. Each required question keeps its own assessment through a rename. The model must judge the
claim and actor from original text. The deterministic gate verifies inspected
source/version/coordinates, selected ranges and the actual delivered text. It
does not infer a personal donation from trustee totals or interpret membership
as a particular investment decision.

Task creators can additionally specify `core_questions`, a list of strings or
objects such as `{"question":"What does the named archive's page establish?",
"target":{"url":"https://example.org/archive.pdf","page":156}}`. A pinned
target requires that document URL and PDF page. Use this only when the question
specifically concerns that document; general factual questions may use alternative
originals. PDF pages are one-based parser pages, not printed page labels. Normal
seed fragments remain navigation clues. Compare archive number, reporting year,
title and target passage before recording support.

## Question scheduling

In question-driven v2 searches, each original confirmed requirement has a hard
limit of eight executed actions per run. A search and a read each cost one.
Provider requests, model calls and distinct sources retain their own limits.
Renames, alternate paths, new direction IDs, gains, recovery and checkpoint
resumes keep the original count. Rejected proposals and deferred operations
do not consume a slot. Only the executed choice counts when using a fallback.

Start with uncovered, untried questions. One immediate read of a search result
may stay with the same question. Use the original question or its fact ID for
each action and put narrower intent in the query or gap. After this first pass
the agent can choose among remaining gaps. A passage can support several
questions while its acquisition is charged once. The final read still receives
evidence review. Even the last open question cannot receive a ninth action.

An untried secondary question may use the same bounded recovery window as a
core gap. Its delivery status remains optional.

## One recovery path

The existing question-linked `source_recovery` ledger is shared by normal finish
and soft stagnation. It offers unfinished local OCR, unread cached sections or
seed originals, then one targeted alternative-original search. A finished prefix
does not mean a PDF is fully parsed. These are the ordinary `read_source` and
`search` actions; there is no second search loop or automatic evidence approval.

Reading a candidate records an attempt. Only valid located support resolves its
linked question. New source versions invalidate old cursors; reading advances
within the new version. Hard budget/context limits and user pause still win.
The six-call window, per-case search/read counts, pending judgments and unresolved
gaps survive restart. Newly discovered questions can join the same active window;
they do not restart it. Exhaustion retains the missing evidence and its reason.

### 补救窗口如何消耗

模型申请结束或程序发现[研究停滞](search-substantive-gain.md#两种进展如何影响收尾)时，先检查是否还有可执行的补救步骤。补救沿用原有研究循环，继续使用同一份证据账本和剩余额度。

```mermaid
flowchart TD
    A["准备下一轮"] --> B{"已到收尾预留或上下文超限？"}
    B -->|是| F["检查收尾条件"]
    B -->|否| C{"申请结束或触发软停滞？"}
    C -->|否| R["常规研究与证据判断"]
    C -->|是| D{"还有可执行的补救或复核？"}
    D -->|有| R
    R --> A
    D -->|无| F
    F --> G{"还能完成收尾请求？"}
    G -->|能| H["核对选材、交付与缺口"]
    G -->|不能| E["按中断原因检查应急交接条件"]
    H -->|可修正且有额度| F
    H -->|已完成核查| P["保存材料与未解决项"]
    E -->|符合条件| P
    E -->|不符合条件| X["保留断点与停止原因"]
    classDef ink fill:#203B89,stroke:#13285D,color:#FFFFFF
    classDef sun fill:#FFDA65,stroke:#B37A13,color:#17254B
    classDef sky fill:#E8EFFF,stroke:#5574B4,color:#152D64
    class A,R,F,P ink
    class B,C,D,G sun
    class E,H,X sky
```

图中展示正常研究与收尾的主路径。用户暂停、权限和配置错误另按[中断与恢复规则](../person-epg/search/4-execution-and-workbench.md#出错后从哪里继续)处理。程序按模型调用总额度预留一至两次收尾机会，默认预留两次。补救不能借用这部分额度。

**窗口按模型调用消耗，尝试按关联动作登记。** 从 `source_recovery.started_call` 起，累计模型调用数增加六次后不再提供这批补救步骤。窗口内新增问题或恢复任务都不会重新计时。每项缺口最多登记一次替代搜索和三次阅读。

排查时先对比模型实际收到的 `source_recovery.next_steps` 与执行结果，再查对应条目的 `search_attempts`、`read_attempts`。程序通过缺口原文或关联问题识别动作。模型改查其他问题、动作被暂缓，都可能消耗窗口却没有相应的补救记录。因此，窗口耗尽不能证明所有线索都已查过。

### 结束研究后如何判断交付

1. **看停止原因。** 主动结束、实质停滞、路径受阻和额度耗尽分别记录。低收益只说明继续查找的价值下降，不能证明某项行动没有发生。
2. **看交付方式。** 实质增益策略开启时，模型额度耗尽、收尾视图仍超限或收尾输出被截断等情况可触发应急交接。程序只组装已展示、已保留且通过原件校验的区间。核对 `handoff_mode`、`research_complete` 和遗漏记录。原件完整性校验失败时应先修复归档。
3. **看构建资格。** 核对实际进入样本的原文和 `scope_coverage`。检索状态为 `finished` 也不能代替本次交付的覆盖检查与人工确认。

[补救记录](../../finmy/search/source_recovery.py) · [应急交接](../../finmy/search/finalization.py) · [补救与恢复测试](../../tests/test_search_source_recovery.py)

## Freeze and compatibility

Core citations are allocated before other citations and gain-marked passages.
If a core citation does not fit the material budget, the handoff is `insufficient`
and `scope_coverage` identifies what is missing. The original research fact ledger
is retained so reassembly can use the same established evidence at a larger
budget. The delivered assessment belongs to that handoff version.

`freeze_search_input()` recomputes coverage against the selected immutable source
versions and actual samples. Confirmation of an incomplete input no longer bypasses
a missing core requirement. Supplement the research or explicitly adjust and
reconfirm the scope in a new task. Unresolved non-core details may remain gaps.
Simple collection and emergency handoffs can deliver original text before the
two assessments exist. Such material still requires evidence review for a new
build. A legacy handoff can be replayed byte-for-byte when a saved build
confirmation or dataset receipt matches the task ID, revision and input hash.
A legacy handoff with no such record needs a reviewed successor. An unfinished
legacy agent search adopts the questions when it runs again, keeping its source
versions, earlier calls and budget. Opening an old result preserves its checkpoint.

This patch also includes the cached PDF OCR continuation described in
[PDF OCR](search-pdf-ocr.md): completed pages are retained and only unfinished
pages are retried. Installing OCR dependencies and increasing a timeout does not
turn uninspected text into selected evidence.

## Offline verification

Install the project's test dependencies and run from the repository root:

```console
python -m pytest -q tests/test_search_scope_contract.py tests/test_search_substantive_gain.py tests/test_search_semantic_memory.py tests/test_search_source_recovery.py tests/test_search_source_recovery_v2.py tests/test_search_recovery_completion.py tests/test_search_pdf_ocr.py tests/test_search_pdf_ocr_resume.py tests/test_search_materials.py tests/test_search_handoff_context.py
```

Expected: all tests pass without a search provider, paid model call or network
fetch. `tests/fixtures/search_scope_failures.json` records the supplied five-event
archive hash, each original input hash, scope text, the actual E0005 wrong-archive
excerpt and all five E0026 frozen samples. Positive completion/page transitions
use explicitly synthetic tool fixtures. Tests cover:

- Scope questions start missing for all five events; planning is not evidence.
- E0005's 30484915 cover cannot satisfy a pinned 30484412/page-156 question.
- E0026 membership and aggregate donations leave fees/payments unresolved.
- Fully read prefixes can still enter OCR continuation and bounded recovery.
- Pending comparisons do not count as no gain; valid later judgments can earn gain.
- Core evidence survives selection or blocks freeze; forged ready flags and
  payloads missing the cited text cannot bypass the gate.

The uploaded archive contains frozen inputs, not raw PDF caches or provider
checkpoints. These tests reproduce their delivery failures; they do not claim a
new live search recovered all missing historical evidence.
