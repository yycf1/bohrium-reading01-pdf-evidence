---
name: pdf-evidence-reader
description: Parse scientific PDFs into ordered passages, tables, formula and figure locations. Use for literature reading, parameter extraction, translation or document QA when claims must point to the original page and region.
---

# 科研 PDF 阅读与证据定位

## 1. 按当前案例建立输出

读取实际的 `case.json`、`task.md`、`output_contract` 和列出的材料。先确定任务动词、所需字段、证据范围和指定文件。若有多份 PDF，给每份独立索引目录。确认页数与 PDF 页序，印刷页码另记。检查 `environment/resources.yaml`（如提供）的预装工具和路径。在 Harbor 中从 `/skills/weekly-skill` 定位本 Skill，在 `/app/work` 工作，正式产物写入 `/app/output`。本地可用任意等价路径。

尽早创建符合当前合同的 `result.json` 部分结果，保留原始 `case_id` 和所有指定字段。标出尚待解析的项；字段类型、枚举、证据和文件名以本案为准。每完成一段有用工作，临时文件写完后原子替换结果。脚本只对 PDF 建索引，最终回答需由你按合同写出。

## 2. 建立索引，定位关键区域

```bash
S=/skills/weekly-skill
python -B "$S/scripts/read_pdf.py" "$PDF" --out /app/work/paper
python -B "$S/scripts/evidence.py" find /app/work/paper 'Table 2|表\s*2|calibration'
```

用 `--pages 1,3-5` 可先取任务点名的页。未指定页时读取全文；大文档先用 `pdftotext -layout` 搜索候选位置，再精读原页，记录未检查范围。`index.json` 给出文件摘要、逐页文件和失败原因。`page-NNNN.json` 里的 `blocks` 已按建议读序排列，含块 ID、类型、原文、坐标，文字含行和跨度，检测到的有线表格含行、列和单元格坐标。用简短查询读取目标块，避免将整本的几何数据送入模型上下文。

- **双栏/跨栏**。算法寻找左右同时有文字的栏间空隙，跨栏对象划分上下区域，每区先读完左栏再读右栏。将边注、页码、重复页眉页脚与正文分别保留。遇到倾斜、竖排、RTL、注释密集或栏数在同一页改变时，先看原页对照。跨页续段保留两页引用。
- **章节/全文**。依据原文编号、字号、粗体与上下文组织标题树。保留标题、作者映射、单位、摘要、题注、脚注及参考文献区。`heading_candidate` 是候选；一个标题或人名可能跨行。按任务需要交付层级或逐段正文。
- **表格/参数**。对每个数值回溯完整列头（含多级表头）、行名、实验条件、单位和脚注。引用表号、页与单元格。合并格保留锚格及覆盖范围；空格、破折号和零分别处理。无框表可能只得到文字块，按原页的列坐标和行基线重建再抽查。跨页续表只在表号/单位/表头与前表一致且有连续性依据时合并，保留每段来源。
- **公式/图**。保留原始符号、编号和位置。相邻的指数或脚注在平面文本中可能被连写。查看行内 `spans` 的 `script`、字号和基线，通过裁图确认。对正文引用与实际题注分别定位。图片与矢量检测框只是候选；按题意提取图号、图题或公式，不从示意图猜数值。
- **扫描/乱码**。先查 `tesseract --list-langs`，选实际安装并对应材料的语种，例如追加 `--ocr-lang chi_sim+eng`。PyMuPDF 后端支持空文字页及混合页内缺少原生文字的大图片；如已有少量乱码文字覆盖图片、图块很小或 Poppler 只返回页眉，手动渲染目标区，核对 OCR 的小数点、负号与希腊字母。记录文字来源、OCR 低置信项和未能识别的位置。

## 3. 原页复核后完成当前案例

```bash
python -B "$S/scripts/evidence.py" crop "$PDF" 3 --bbox 40 80 295 170 --out /app/work/source.png
python -B "$S/scripts/evidence.py" crop "$PDF" 3 --index /app/work/paper --out /app/work/order.png
python -B "$S/scripts/evidence.py" check /input/case.json /app/output/result.json --index /app/work/paper
```

以上坐标仅示意，执行时替换成索引中的坐标。PyMuPDF 坐标为左上角原点、未旋转裁切页的 PDF 点；裁图脚本统一使用此坐标系。若使用 Poppler，按其 bbox 页面与 `pdftoppm -cropbox` 的同一渲染核对旋转页。若缺少 PyMuPDF，用 `pdftoppm -f N -l N -singlefile -r 144 -cropbox -png` 渲染指定页，每点对应 2 像素。

按照问题要求产出答案、翻译、字段或全文。尽量给关键值附文件、从 1 起的页序、原文短引和范围更小的区块或单元格。若合同允许，证据对象使用 `block_id`、`page`、`bbox`、`quote`，校验器可检查页号、交集和原句；其他证据格式按合同手工核验。对同页相邻单元格，单纯相交不足以证明归属，按表头裁切原图对照。最终引用的附属文件须位于输出目录并可实际打开。

区分原文未报告、材料缺失、字迹不清、两处冲突和工具失败。冲突列出双方来源；保留已确认部分并报告下一处可人工复核的位置。按合同设置成功、部分完成、无法判断或拒答及原因，记录本次采用的回退和修订。若只缺可选的图像核查，结合实际任务判断整体状态。运行预算为 900 秒和 64 次模型请求，优先完成关键问题，留时间复查与写盘。

安装依赖、可重复的本地示例和接口见 [使用说明](USAGE.md)。
