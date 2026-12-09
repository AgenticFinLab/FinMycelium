# 3 · 构建草稿，核对图和引文

1. **保存并启动。** 从已检查的交接「保存人物构建任务」，或在人物 Event 页「用已收录材料创建构建」。核对 Event、来源、输入版本、模型与预算。在构建任务勾选「允许本次构建调用模型接口」，点击「开始人物构建」。[构建操作](../builder/usage.md)
2. **按原生流程建图。** 逐来源抽取 → 全交接正文补读至多一次 → 归并事实 → 组织 Stage 和 Phase → 审查行动关系与背景 → 组装 `person-event-1.0` 图并检查。全文请求超限时记录跳过原因。每条行动、背景与关系的字段应有可定位的引文、明确的推断依据或缺口。[构建流程](../builder/3-construction-flow.md) · [图协议](../builder/2-graph-contract.md)

   | 工作台新建 Ark Kimi K3.1 Pro 任务 | 默认与可选项 |
   | --- | --- |
   | 生成与审查 | 提示词约定 JSON，抽取 low，全文补读及后续 high。按 Phase 审查，允许跨 Phase 有据连边。可改按容量分批，也可为该模型显式启用 API JSON |
   | 常规额度 | 累计最多 200 次模型调用。每次最多 360,000 上下文字符，输出最多 65,536 tokens。按 12,000 字符抽取，局部读取累计 60 次、160,000 字符。最终定向修正最多一轮 |
   | 证据缺口补搜 | 默认关闭。显式启用后至多一轮，先查冻结正文和原检索缓存，必要时检索。Kimi 工作台总额度为 240 次构建模型调用、80 次局部读取、200,000 个局部读取字符。新增材料绑定到实际输入 |

   `model_calls` 表示累计次数用尽，可用创建任务时的代码版本，在原任务提高调用上限并恢复。遇到 `model_context_chars`，查看单次上下文字符上限。新任务在保存前可调，旧任务的设置与检查点绑定。[额度与恢复](../builder/4-execution-and-recovery.md)

3. **按尚缺的工作交接。** 分别看 `state.json` 的执行、结果和绘图状态，再查 `checks.json` 的具体待办。已有稳定图的 `partial` 和完整 `draft` 都可通过「任务中心 → 批量送审」提交到同一个 PR。主管直接审核完整草稿。对 `partial`，原文和已有回执足以解决的事项由 Codex 离线收尾。必要抽取或关系审查中断、尚无可用结果时，从原任务的可用检查点续建。两类并存时，先保留原任务的恢复条件，在独立副本准备修订。只差 Gantt 时可离线重绘。[原生检查](../builder/5-validation-and-output.md) · [Builder 恢复条件](../builder/4-execution-and-recovery.md) · [Codex 收尾方法](../../../skills/review-person-epg/references/partial-closeout.md) · [真实样例](5-verification.md)
4. **读同一版 Gantt。** 在「交互式人物事件图」按 Stage 进入 Phase，选 Action、Context 或关系，点字段 → Evidence → Source，核对说话者、日期、范围及原文。也可离线从保存的图和输入导出。重新绘图后，送审须绑定实际 HTML。[图例](../visualization/4-visual-legend.md) · [导出命令](../visualization/usage.md#export-from-a-saved-json-file) · [送审与收录](4-review-and-collection.md)
