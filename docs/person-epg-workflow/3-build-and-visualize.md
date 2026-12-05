# 3 · 构建草稿，核对图和引文

1. **保存并启动。** 从已检查的交接「保存人物构建任务」，或在人物 Event 页「用已收录材料创建构建」。核对 Event、来源、输入版本、模型与预算。在构建任务勾选「允许本次构建调用模型接口」，点击「开始人物构建」。[构建操作](../workflows/person-event-build.md)
2. **按原生流程建图。** 逐来源抽取 → 全交接正文补读至多一次 → 归并事实 → 组织 Stage 和 Phase → 审查行动关系与背景 → 组装 `person-event-1.0` 图并检查。全文请求超限时记录跳过原因。每条行动、背景与关系的字段应有可定位的引文、明确的推断依据或缺口。[构建流程](../person-event-builder/3-construction-flow.md) · [图协议](../person-event-builder/2-graph-contract.md)

   | 工作台新建 Ark Kimi K3.1 Pro 任务 | 默认与可选项 |
   | --- | --- |
   | 生成与审查 | 提示词约定 JSON，抽取 low，全文补读及后续 high。按 Phase 审查，允许跨 Phase 有据连边。可改按容量分批，也可为该模型显式启用 API JSON |
   | 常规额度 | 60 次模型调用，每次 65,536 输出 tokens、240,000 上下文字符。按 12,000 字符抽取，局部读取累计 60 次、160,000 字符。最终定向修正最多一轮 |
   | 证据缺口补搜 | 默认关闭。显式启用后至多一轮，先查冻结正文和原检索缓存，必要时检索。Kimi 工作台上限变为 120 次模型调用、80 次局部读取、200,000 字符。新增材料绑定到实际输入 |

   以上是工作台预设。直接调用 Python、切换模型或恢复旧任务时，查看相应配置及运行记录。[额度与恢复](../person-event-builder/4-execution-and-recovery.md)

3. **判断是草稿还是部分图。** 对照 `state.json`、`checks.json` 及尚未完成的具体任务。`partial` 可查看或绘图。先在「检查与收尾」处置该界面支持的事项，或按待办补材料、恢复或重建。离线处置留下后继修订。只有满足完整性检查的 `draft` 才能送审，有据的未知和冲突可保留供审核。[检查与结果](../person-event-builder/5-validation-and-output.md) · [高盛部分图实查](5-verification.md)
4. **读同一版 Gantt。** 在「交互式人物事件图」按 Stage 进入 Phase，选 Action、Context 或关系，点字段 → Evidence → Source，核对说话者、日期、范围及原文。也可离线从保存的图和输入导出。重新绘图后，送审须绑定实际 HTML。[图例](../person-event-visualization/4-visual-legend.md) · [导出命令](../workflows/person-event-visualization.md#export-from-a-saved-json-file) · [送审与收录](4-review-and-collection.md)
