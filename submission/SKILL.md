---
name: pdf-evidence-reader
description: Parse and query scientific PDFs for literature reading, table value extraction, formula review and document QA with original-page evidence. Supports multicolumn page order, ruled tables, PDF text geometry and optional OCR.
---

# 科研 PDF 阅读与证据定位

## 1. 读取任务并定位证据

在 Harbor 读取 `/input/case.json`、`task.md` 和实际材料。以实际 `output_contract` 为准，原样保留 `case_id`，在 `/app/output/result.json` 尽早保存可用结果及待核实项。中间索引写入 `/app/work`；多份 PDF 分开建索引。按任务指定的页序工作，涉及全文的任务需覆盖相关范围。

```sh
S=/skills/weekly-skill
PY=$(command -v python3 || command -v python)
P=/app/work/paper
"$PY" -B "$S/scripts/read_pdf.py" "$PDF" --out "$P"
"$PY" -B "$S/scripts/evidence.py" outline "$P"
```

本地用 Skill 的实际绝对目录代替 `S`。只需局部时加 `--pages 1,3-5`。查看 `index.json` 的状态及出错页，优先使用查询命令，全文行框与字体跨度分开存放。PyMuPDF 缺失时可切换到 Poppler。实际工具和语言包以评测环境为准，详见[使用说明](USAGE.md)。

## 2. 查询目标字段

```sh
"$PY" -B "$S/scripts/evidence.py" find "$P" 'Figure 1|calibration' --kind caption
"$PY" -B "$S/scripts/evidence.py" tables "$P"
"$PY" -B "$S/scripts/evidence.py" cell "$P" --table 1 --row Wet --col Delay
```

- 章节定位用 `outline`；单页块序用 `outline --pages N`；指定段落、题注或公式用 `block INDEX ID`。公式检查 `linear`、`text_linear` 和 `block --spans`。分式等多行结构遇到 `linear_quality: partial` 时回看原页。
- 表格按任务指定的行名、完整列头路径和单位引用。同一张表的多行可在一次调用中重复 `--row`，按需增加 `--limit`。多级列头可写 `--col Test F1`，单个含空格的表头请用引号。匹配多个结果时核对每个候选的行、页与坐标。OCR 表、未确认候选、空白和破折号保留原样；需要时裁图复核。续表链接保留实际来源页。
- 引文优先保留 `text`，阅读可用 `text_flow`。剪裁原图核实旋转、乱码和低置信度 OCR。用实际安装的语种运行 `--ocr-lang`；不可读区域在结果中标出位置与原因。

## 3. 核对原页并输出

```sh
"$PY" -B "$S/scripts/evidence.py" crop "$PDF" 2 --bbox 50 90 455 216 --out /app/work/source.png
"$PY" -B "$S/scripts/evidence.py" check /input/case.json /app/output/result.json --index "$P"
```

示例坐标和表名仅用于解释接口。按当前案例合同填写答案和证据。若合同允许，使用 `block_id`、从 1 起的 PDF 页序 `page`、`bbox` 和短引 `quote`。`cell` 返回的 `block_id` 可定位到单元格并校验原值。印刷页码和页面标签由 `pages` 单独列出。索引坐标系为左上角 PDF 点，PyMuPDF 使用未旋转的裁切页。按任务要求报告未报告、材料缺失、字迹不清、冲突或工具失败，并为部分结果列出可接续的位置。

脚本负责索引和校验。Agent 负责证据选择、合同适配与最终 `result.json`。在 900 秒和 64 次模型请求内先完成关键问题。示例、工具回退与局限见[使用说明](USAGE.md)。
