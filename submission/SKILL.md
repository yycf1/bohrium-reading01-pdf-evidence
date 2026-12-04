---
name: pdf-evidence-reader
description: "科研 PDF 文献文档解析：整篇结构化导出 + 逐字证据定位。多栏阅读顺序、章节层级、表格单元格（横线表/跨页表）、公式线性化、题注、参考文献逐条、页眉页脚脚注，全部带页码/bbox/block_id 锚点；自动回填 output_contract 并机器校验引文，支持扫描件 OCR 与 Poppler 降级。Parse scientific PDFs into structured documents with per-block evidence anchors (reading order, sections, tables, formulas, references); auto-fills output contracts with machine-verified quotes."
---

# 科研 PDF 阅读与证据定位（v1.3）

## 0. 全流程（默认就这三步）

```sh
S=/skills/weekly-skill          # 按 <skill_resources> 给出的基目录解析；本地用实际绝对路径
PY=$(command -v python3 || command -v python)   # 任意 ≥3.8 的 Python 即可，脚本会自选带 pymupdf 的解释器

# ① 一条命令：索引 + 整篇导出 + 契约自动回填（10–60 秒，输出 JSON 摘要）
"$PY" -B "$S/scripts/case_run.py" /input/case.json

# ② 仅当摘要里有 pending_fields：读 /app/output/worklist.md，写 answers.json（≤3 KB）后收口；
#    没有 pending 就直接收口（复核 result.json 后）
"$PY" -B "$S/scripts/case_run.py" /input/case.json --commit [/app/output/answers.json]
```

① 写出的 `/app/output/result.json` 已含全部契约字段（`_provenance` 标 auto/pending）与信封
（status/status_reason/sources/uncertainty/changes/pending_human/limitations/errors/degradations/runtime/artifacts/verification），
`document.json`/`document.md` 是整篇结构化导出，`REPORT.md` 是面向复核的一页报告。② 会做
**严格校验**：block_id 不存在、页码/bbox 不符、引文与索引文本不符都会报错并以退出码 1 拒绝。

### answers.json 格式（只有需要人工判断的字段才写）

```json
{"<字段名>": <值>,
 "sources": [{"field": "<字段名>", "block_id": "<result.json 里复制的块 id>", "quote": "块内原文 ≤120 字"}],
 "uncertainty": [{"field": "<字段名>", "note": "为什么给不出"}]}
```

块 id 可从 `result.json` 的 auto 值、`document.json` 或 `evidence-draft.json` 里复制；value 里
内嵌 block_id 也可以（脚本会解析锚点）。

## 1. 边界与禁止事项

- **禁止**自己用 pymupdf/pdftotext 重抽 PDF、整读 59 KB 的 `evidence-draft.json`、手写整个 result.json——脚本已把每个对象连同锚点放好，你的工作是**判断与核对**，不是重新发现。
- 单元格文本由矢量横线+文字基线联合重建，`--commit` 会机器校验引文：**直接采用脚本值即可**；只有“一行多义（同值多格）、任务语义对应、table_candidate（图片/空白表）”需要人工判断。
- needs_ocr 页（无文字层且 OCR 不可用）：在 `uncertainty` 写明页码与原因，status 用 partial；**绝不编造读不出的文本**。
- 预算：900 秒 / 64 次请求。三步流程通常 3–5 条命令；脚本耗时计入秒数但不占请求数。

## 2. 需要细查时（一条一条，按需）

```sh
"$PY" -B "$S/scripts/evidence.py" find /app/work/case 'regex' --kind caption
"$PY" -B "$S/scripts/evidence.py" cell /app/work/case --table 2 --row Wet --col Delay
"$PY" -B "$S/scripts/evidence.py" block /app/work/case 7:12
"$PY" -B "$S/scripts/evidence.py" crop "$PDF" 2 --bbox 50 90 455 216 --out /app/work/crop.png
```

## 3. 失败处置（已内建，照常走 ①②，脚本会如实标注）

| 情形 | 行为 |
|---|---|
| 无 pymupdf | 自动换用带 pymupdf 的兄弟解释器；再不行 pip 装轮子（≤45 s）；再不行 Poppler 档（pdftohtml 真实字号，表格/公式降级并写入 degradations） |
| 连 pdftotext 都没有 | basic 档：result.json 如实报 cannot_determine/partial，不编造 |
| 加密 PDF | extraction failed 写入 degradations，status=partial |
| 扫描页 | needs_ocr + 裁图命令；OCR 可用则自动跑（tesseract 语言包自动选） |
| 多份 PDF | 全部索引；任务点名的优先，其余在 `documents[]` 与 document-*.json |
| 材料在子目录 / .PDF 大写 / case.json 里点名 | 递归+魔数发现，任务点名优先 |
| 超时 | 索引按预算分摊；未完成页写入 index.errors 并如实呈现 |

复核入口：`REPORT.md`（一页摘要）；重跑校验：`"$PY" -B "$S/scripts/evidence.py" check /input/case.json /app/output/result.json --index /app/work/case`。
本地开发：`--out`/`--work` 可指定输出与索引目录（默认 `/app/output`、`/app/work`）。详见 [USAGE.md](USAGE.md)。
