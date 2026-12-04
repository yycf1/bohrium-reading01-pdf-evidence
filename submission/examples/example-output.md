# 示例输出（由 make_example.py 生成的演示 PDF 产生，非真实论文）

> 以下全部内容来自 `examples/make_example.py demo` 生成的合成案例（2 页演示 PDF + 双 PDF 输入），
> **仅为接口示例**：真实论文的规模与数字见 `references/measurements.json`。生成与复现命令：
>
> ```sh
> python -B examples/make_example.py demo
> python -B scripts/case_run.py demo/case.json --out demo/out --work demo/work
> python -B scripts/case_run.py demo/case.json --out demo/out --work demo/work --commit
> ```

## ① 首遍结束时的 stdout 摘要（agent 唯一需要先读的输出）

```json
{"case_id": "local-optics-example", "status": "partial", "tier": "pymupdf",
 "pdfs": ["optics.pdf", "mixed.pdf"], "index_seconds": 0.9,
 "auto_fields": 0, "pending_fields": ["ordered_text", "settings"],
 "verify_errors": 0, "result": ".../out/result.json",
 "next": "read worklist.md, write answers.json (values + sources), rerun with --commit answers.json"}
```

## ② REPORT.md（面向复核的一页报告）

```markdown
# Case local-optics-example — run report
- status: **partial** — 2 field(s) pending (worklist.md); 0 auto-filled and anchored
- runtime: tier `pymupdf`, python 3.13.2, pymupdf 1.28.2, self_heal available
- parse: 2 pages, 1 sections, 1 tables, 0 formulas, 0 reference entries, 0 footnotes
- contract: 0 auto-filled, 0 agent-answered, 2 pending
- verification: 0 error(s), 0/2 fields anchored
- coverage self-check: 0/288 unassigned characters; 0 extraction anomalies
- degradations: 0
- pending fields: ordered_text, settings → worklist.md
artifacts: document-mixed.json, document-mixed.md, document.json, document.md,
           evidence-draft.json, verification.json, worklist.md
re-verify: python -B evidence.py check <case.json> <out>/result.json --index <work>/doc-optics
```

## ③ result.json 里自动回填的样子（摘自 BERT 审计案例，同为示例流程）

```json
{
  "case_id": "local-bert-audit",
  "headings": [{"number": "1", "title": "Introduction", "level": 1, "page": 2,
                "block_id": "987545ffb0-p2-b1"}, "...29 个章节"],
  "table2_rows": {"label": "Table 2", "page": 7, "rows": 15, "cols": 5,
                  "cells": {"r1c1": {"text": "System", "header_path": ["System"]},
                            "r3c5": {"text": "91.0", "value": 91.0,
                                     "header_path": ["Test", "F1"], "row_header": "BERTLARGE"}}},
  "_provenance": {"headings": "auto", "table2_rows": "auto", "figure1": "auto",
                  "table1_values": "auto", "test_f1_above_91_5": "agent"},
  "status": "success",
  "status_reason": "all 5 contract field(s) filled and machine-verified (4 auto, 1 agent)",
  "sources": [{"field": "figure1", "file": "paper.pdf", "page": 6, "bbox": [73.8, 224.7, 538.2, 469.1],
               "block_id": "987545ffb0-p6-b2", "quote": "Table 1: GLUE Test results, scored by the…"}],
  "verification": {"error_count": 0, "quote_equivalence": {"exact": 10, "dehyphenated": 8},
                   "anchored_fields": 5, "contract_fields": 5}
}
```

## ④ document.md（整篇结构化导出的可读面，示例开头）

```markdown
# Methods and outcomes of the optical calibration trial
（正文段落，按读序……）
**Table 1** (p2)
| Setting | Value |
|---|---|
| Wet delay (ms) | 7 |
## Coverage self-check
extracted characters: 288; unassigned: 0 (0.0%); channels: paragraph 116, table 35, …
```

## ⑤ 坏答案被拒（--commit 退出码 1，result.json 仍合法）

```json
{"verify_errors": 2, "errors": ["unknown block_id: deadbeef00-p7-b99 (sources)",
                                 "quote not found in indexed text: 987545ffb0-p7-b1 (sources)"],
 "status": "partial"}
```
