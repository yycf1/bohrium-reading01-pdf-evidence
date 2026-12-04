# 使用 PDF 证据索引（v1.3）

运行环境为任意 Python ≥3.8（标准库实现）。首选 PyMuPDF（已验证 1.28.2）：当前解释器没有时，
`runtime.py` 会自动换用带 pymupdf 的兄弟解释器（`python3`/`python`/conda 路径），仍没有则限时
45 秒 pip 安装轮子，再不行降级 Poppler 档（`pdftotext` 词框 + `pdftohtml` 真实字号；`pdftoppm`
渲染扫描页）。`tesseract` 可选（语言包自动探测）。`jsonschema` 可选（契约为 JSON Schema 时加验）。
能力探测结果写入 result.json 的 `runtime` 段，缺什么如实降级什么。

```sh
python -B scripts/runtime.py probe --heal    # 查看当前环境档位（pymupdf | poppler | basic）
```

开发者可查阅各工具的版本与使用条件。[PyMuPDF](https://github.com/pymupdf/PyMuPDF) · [Poppler](https://poppler.freedesktop.org/) · [Tesseract](https://github.com/tesseract-ocr/tesseract) · [jsonschema](https://github.com/python-jsonschema/jsonschema)

## 最小示例

在 Skill 目录运行下列命令。示例生成器需要 PyMuPDF。

```sh
python -B examples/make_example.py demo
# ① 一条命令：索引 + 整篇导出 + 契约自动回填（本地演示用 --out/--work 指定目录）
python -B scripts/case_run.py demo/case.json --out demo/out --work demo/work
# ② 有 pending 字段时：读 demo/out/worklist.md，写 answers.json 后收口；没有则直接收口
python -B scripts/case_run.py demo/case.json --out demo/out --work demo/work --commit
# 按需细查
python -B scripts/evidence.py outline demo/work/case
python -B scripts/evidence.py cell demo/work/case --table 1 --row Wet --col Delay
```

① 产出 `result.json`（全部契约字段 + 信封，`_provenance` 标注 auto/pending/agent）、
`document.json`/`document.md`（整篇结构化导出：章节挂段落、参考文献逐条、脚注、页边、
coverage 自检）、`REPORT.md`、`evidence-draft.json`（任务点名对象的细节）。② 合并
`answers.json` 并做严格校验：坏 block_id、页码/bbox 不符、引文与索引文本不符 → 退出码 1。
`case_run.py` 递归发现 case.json 附近的 PDF（大小写不敏感、魔数校验、case.json 路径字段、
任务点名优先）；`--pdf`、`--task`、`--seconds` 可调。示例的第 2 页 `Wet` 行 `Delay (ms)` 列在
`result.json` 对应表格字段的 `cells` 里为 `7`，附页序、单元格框和 `block_id`。

## 查询与回退

| 查询 | 参数与结果 |
|---|---|
| `case_run CASE [--commit [ANSWERS]]` | 一条命令完成建索引、整篇导出、契约自动回填、worklist 与 REPORT；`--commit` 合并答案并严格校验（失败退出码 1，result.json 仍合法落盘）。 |
| `document INDEX` | 从索引重建 `document.json`/`document.md`（与 case_run ① 内部同源，可单独复核）。 |
| `outline INDEX` | 浏览文档层次、页数、作者候选和图表入口。`--pages 1,3-5` 返回这些页面的块序，`--kind heading,caption` 筛类型。 |
| `find INDEX PATTERN` | 正则和 `--kind` 同时给出时取交集。默认最多 30 条，`--case` 开启大小写匹配。 |
| `block INDEX ID` | 接受完整 ID 或 `7:12`。返回段落、题注、公式线性表示或表格。`--spans` 带字体和字框，`--full` 展开长块。 |
| `tables INDEX`、`cell INDEX` | 列目录或按 `--table 2 --row "行名" --col Test F1` 取值。重复 `--row` 可批量查询。用 `--at 4 2` 按逻辑行列查。返回的 `block_id` 可作为精确单元格证据。 |
| `pages INDEX` | 列出 PDF 页序、页面标签、印刷页码及检测到的编号问题。 |
| `crop PDF N --out IMAGE` | 渲染原页。用 `--bbox` 或 `--index INDEX --block ID` 裁图；`--index INDEX --order` 叠加读序。`--rotate 90` 或 `270` 核对侧排文字。 |
| `check CASE RESULT --index INDEX` | 独立复核：合同必填项与证据可定位性。允许空白、拉丁连字和原文行尾断词的差别。 |

`page-NNNN.json` 是轻量索引。`.spans.json` 记录字体、脚标和原文跨度，`.tables.json` 存储单元格
与续表段。默认查询有 8 KB 输出上限，分页面或类型可缩小结果。坐标使用 PDF 点，左上角为原点；
PyMuPDF 的坐标以未旋转的裁切页为准。Poppler 档坐标经 `pdftohtml` 换算，可用
`pdftoppm -f N -l N -singlefile -r 144 -cropbox -png` 复核。

## 交付前自检清单

1. `result.json` 状态为 success/partial（不能是 draft），`case_id` 与输入一致。
2. 每个契约字段要么有值且带锚点（`_provenance` 为 auto/agent），要么进了 `uncertainty`/`pending_human`。
3. `--commit` 退出码为 0（或错误已逐条处置并写入 uncertainty）。
4. needs_ocr/加密/降级等情形已如实出现在 `degradations`，没有编造文本。
5. `document.md` 末尾的 coverage 自检里 unassigned 占比与异常清单已过目。

## 已知限制

- 横线表与有线表走几何恢复；密集无框表在 pymupdf 档外只给 `table_candidate`（空白网格候选，
  Poppler 档实测在双栏论文上通常不触发，如实记录于 measurements.json）与置信度。
- 强依赖长跨行公式结构的任务需核对 `linear_quality: partial`。标题、机构映射、图和题注配对均为
  启发式候选，逐条带块锚点供复核。
- 遇到受密码保护的 PDF，使用已获授权的可读副本。扫描页可先运行 `tesseract --list-langs`，
  用 `--ocr-lang` 指定语言；`--no-ocr` 可显式关闭。多语言扫描、竖排和未知字体优先看原页。
- Poppler 档无矢量线几何：表格只到候选级，公式为尽力线性化；这些都会出现在 degradations。
- 复核已生成的索引时以当前 `index.json` 所列的页为准。发现局部缺失，应逐页记录原因并保留已核验结果。
- 维护：脚本纯标准库 + 可选 PyMuPDF；修改 `layout/tables/linear` 后先跑
  `verification/verify.py` 与基准回归（见 GitHub 仓库 `verification/`）。
