# 定位种子原文

定位值来自主表该事件的 `source_hints`。原始文件按 URL 记录和内容哈希保存。提取正文带页码、工作表名或行号，定位不会生成新的供应商查询词。

- **PDF。** 对包含 `#page=N` 的种子，抓取文件后只提取明确指定的物理页，页码从 1 起算。同一个种子列出多页时合并指定页。PDF 页越界、缺少可提取文本或返回内容类型不符时记录缺口。若主表关键词明确给出受影响户数，指定页要能找到该数字，找不到时保留页正文及待复核标记。带页码的种子以公开文件原文为依据，搜索服务的无页码片段只保留作线索。
- **DOE `.xls`。** 读取紧跟种子 URL 的 `Annual worksheet row N`。在工作簿中寻找表头和指定行，校验日期与主表起始日一致，并核对地区或受影响户数。主表和工作簿都有明确户数时，两者须一致。多个工作表通过校验时保留歧义记录。缺少解析器、行验证不通过或没有原件时登记缺口。表头和原始值用于组包，时间单元格按时分秒保留。
- **来源档案。** 现有数据集整理档案含 `drive-energy.jsonl` 时，可用 `--workbook-archive` 复用已保存的工作簿原件。按主表种子 URL、收据文件名和长度校验，再验证工作簿行。输出记录档案来源、收据哈希和原件内容哈希。对应原件或解析器变化时，仅相关工作簿事件的输入版本受该配置影响。

在当前 WSL 环境中，如需独立安装 XLS 解析器，可用以下命令。第二条命令默认预览，实际搜索在末尾加 `--execute`。可重复传 `--event-id`，或用 `--all-events` 替代事件参数。

```powershell
wsl.exe -d Ubuntu -- /home/dua/miniconda3/envs/finmycelium/bin/python -m pip install -r skills/build-event-epg/scripts/requirements-workbook.txt --target output/event-epg-deps
wsl.exe -d Ubuntu -- env PYTHONPATH=output/event-epg-deps /home/dua/miniconda3/envs/finmycelium/bin/python -B skills/build-event-epg/scripts/run_search.py --event-id event9460 --workbook-archive ../EPG-dataset/output/curation/.next-originals --output-dir output/event-epg-search
```

核对交接清单 `seed_status` 中的 `locator_status`、`source_origin` 和 `in_handoff`。源文件解析成功但指定定位未实际进入交接时，事件仍为待复核。缺少可验证行号的其他工作簿，以及扫描版 PDF 的图像文字提取，需要针对对应资料另做验证。
