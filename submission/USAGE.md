# 使用 PDF 证据索引

运行环境为 Python 3.10+。首选 PyMuPDF，已验证 1.28.2。缺少该库时使用预装的 `pdfinfo` 和 `pdftotext`。Poppler 提供字框，表格矢量线与数学基线可改用 PyMuPDF 或对照原页。扫描页可用 Tesseract 5 和已安装的语种包。Poppler 路径需要 `pdftoppm` 渲染扫描页。可选的 `jsonschema` 用于验证 JSON Schema。运行命令里的 `python` 可根据环境改用 `python3`。

开发者可查阅各工具的版本与使用条件。[PyMuPDF](https://github.com/pymupdf/PyMuPDF) · [Poppler](https://poppler.freedesktop.org/) · [Tesseract](https://github.com/tesseract-ocr/tesseract) · [jsonschema](https://github.com/python-jsonschema/jsonschema)

## 最小示例

在 Skill 目录运行下列命令。示例生成器需要 PyMuPDF。

```sh
python -B examples/make_example.py demo
python -B scripts/read_pdf.py demo/optics.pdf --out demo/index
python -B scripts/evidence.py outline demo/index
python -B scripts/evidence.py find demo/index 'calibration' --kind caption
python -B scripts/evidence.py cell demo/index --table 1 --row Wet --col Delay
python -B scripts/evidence.py crop demo/optics.pdf 2 --bbox 50 90 455 216 --out demo/table.png
```

示例的第 2 页 `Wet` 行 `Delay (ms)` 列返回原文 `7`，并附 PDF 页序、单元格框和 `block_id`。可将 `demo/case.json`、`demo/task.md` 和 `demo/optics.pdf` 交给加载本 Skill 的 Agent。Agent 写出 `demo/result.json` 后运行 `python -B scripts/evidence.py check demo/case.json demo/result.json --index demo/index`。

## 查询与回退

| 查询 | 参数与结果 |
|---|---|
| `outline INDEX` | 浏览文档层次、页数、作者候选和图表入口。`--pages 1,3-5` 返回这些页面的块序，`--kind heading,caption` 筛类型。 |
| `find INDEX PATTERN` | 正则和 `--kind` 同时给出时取交集。默认最多 30 条，`--case` 开启大小写匹配。 |
| `block INDEX ID` | 接受完整 ID 或 `7:12`。返回段落、题注、公式线性表示或表格。`--spans` 带字体和字框，`--full` 展开长块。 |
| `tables INDEX`、`cell INDEX` | 列目录或按 `--table 2 --row "行名" --col Test F1` 取值。重复 `--row` 可批量查询。用 `--at 4 2` 按逻辑行列查。返回的 `block_id` 可作为精确单元格证据。 |
| `pages INDEX` | 列出 PDF 页序、页面标签、印刷页码及检测到的编号问题。 |
| `crop PDF N --out IMAGE` | 渲染原页。用 `--bbox` 或 `--index INDEX --block ID` 裁图；`--index INDEX --order` 叠加读序。`--rotate 90` 或 `270` 核对侧排文字。 |
| `check CASE RESULT --index INDEX` | 校验合同必填项与证据可定位性。允许空白、拉丁连字和原文行尾断词的差别。相邻单元格仍须查看行、列归属。 |

`page-NNNN.json` 是轻量索引。`.spans.json` 记录字体、脚标和原文跨度，`.tables.json` 存储单元格与续表段。默认查询有 8 KB 输出上限，分页面或类型可缩小结果。坐标使用 PDF 点，左上角为原点；PyMuPDF 的坐标以未旋转的裁切页为准。Poppler 可用 `pdftoppm -f N -l N -singlefile -r 144 -cropbox -png` 复核。

## 已知限制

- 横线表与有线表走几何恢复，普通文字行距、密集无框或图片表可能仍需裁图。图片表只给候选和识别置信度。跨页要求相邻页边缘、列的横向一致性以及重复表头。
- 强依赖长跨行公式结构的任务需核对 `linear_quality: partial`。原始跨度供核对，不能确定的重音或符号照实标注。标题、机构映射、图和题注配对均为候选。
- 遇到受密码保护的 PDF，使用已获授权的可读副本。扫描页可先运行 `tesseract --list-langs`，用 `--ocr-lang` 指定语言。`--no-ocr` 可显式关闭。多语言扫描、竖排和未知字体优先看原页。
- 复核已生成的索引时以当前 `index.json` 所列的页为准。发现局部缺失，应逐页记录原因并保留已核验结果。
