---
name: pdf-evidence-reader
description: Parse and query scientific PDFs for literature reading, table value extraction, formula review and document QA with original-page evidence. Supports multicolumn page order, ruled tables, PDF text geometry and optional OCR.
---

# 科研 PDF 阅读与证据定位

## 0. 全流程(默认走这三步)

```sh
S=/skills/weekly-skill
PY=$(command -v python3 || command -v python)

# 步骤 1:一条命令完成建索引 + 证据草稿(通常 10-60 秒)
"$PY" -B "$S/scripts/case_run.py" /input/case.json

# 步骤 2:读草稿,核对并填写
cat /app/output/result.json /app/output/evidence-draft.json

# 步骤 3:校验
"$PY" -B "$S/scripts/evidence.py" check /input/case.json /app/output/result.json --index /app/work/case
```

本地使用时以 Skill 的实际绝对目录代替 `$S`。默认路径:索引 `/app/work/case`,结果 `/app/output/`。`case_run.py` 已完成:读取 case.json 与同目录 task.md、定位 PDF、建立索引、解析任务文本点名的对象(表格、题注、章节、公式、页面)、把**每个对象连同页码、bbox、块 id、引文**写成 `result.json` 草稿(3 KB)和 `evidence-draft.json`(细节,含单元格、表头路径、章节后首词)。你的工作是**验证和填写**,不是从零搜索。

## 1. 核对与填写(多数案例到此为止)

对照 task.md 逐项核对 `evidence-draft.json`:

- **表格值**:`tables[].cells`,键 `r<行>c<列>`,每格有 `text`(原样)、`row_header`、`header_path`(多级列头,如 `["Dev","F1"]`)、`bbox`、`id`(填 sources 用)。破折号/空格原样保留,不要换成 0。
- **章节**:`sections[]`,点名的页上含 `bbox`、`next_words` 和 `next_block.first_6_words`。
- **题注**:`figures[]` 全文、`tables[].caption`。
- **读序句子**:`page_sentences[]`(按任务点名的页)。
- **公式**:`equations[]` 的 `linear`(上下标已写成 `^{}`/`_{}`)。

把答案按 case.json 的 `output_contract` 字段填进 `result.json`,每条值配一条 `sources` 条目(直接复用草稿里的 `block_id`/`bbox`/`quote`)。无法验证的写进 `uncertainty`,`status` 按实际填 success/partial/cannot_determine。

## 2. 草稿不够时(按需,一条一条)

```sh
"$PY" -B "$S/scripts/evidence.py" find /app/work/case 'lateral' --kind caption   # 搜索文本/类型
"$PY" -B "$S/scripts/evidence.py" cell /app/work/case --table 2 --row Wet --col Delay  # 单元格
"$PY" -B "$S/scripts/evidence.py" block /app/work/case 7:12                        # 单块全文
"$PY" -B "$S/scripts/evidence.py" crop "$PDF" 2 --bbox 50 90 455 216 --out /app/work/crop.png  # 原图核对
```

索引未覆盖页、任务提到其他 PDF 时:`read_pdf.py "$PDF" --out <目录> [--pages 1,3-5]`。索引状态看 `result.json` 草稿里的 `index` 字段;`needs_ocr` 页按问题清单里的裁图命令人工核对。

## 3. 输出前必做

`check` 零错误再交付。它会验证:必填字段齐全、block_id 存在、页码正确、bbox 与块相交、引文在原块文本中(容忍连字/行尾连字符)。留着 `_draft_file` 字段无妨,但正式答案各字段必须填实。

预算:900 秒 / 64 次模型请求内完成;步骤 0-3 通常 5-8 条命令。示例坐标和表名仅用于解释接口。Python 缺失 pymupdf 时自动回退 Poppler;命令名用 `python3` 或 `python`。详见[使用说明](USAGE.md)。
