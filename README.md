# 阅读01｜科研 PDF 读序与证据定位

Skill 入口是 [submission/SKILL.md](submission/SKILL.md)。[使用说明](submission/USAGE.md) 给出了安装、最小示例和查询方法。[提交版说明](submission/README.md) 将功能对应到题面评分维度。

本地优化使横线表的列归属、多级表头和格级证据可以直接查询。轻量页索引与字体跨度分开存放。图注、脚注、章节和公式都能按原页位置复核。[本地测量摘要](submission/references/measurements.json)

## 复现

```sh
python -m pip install pymupdf==1.28.2 jsonschema
python -B verification/verify.py local-results/generated
```

装有 Tesseract 5 和英文语言包时，追加 `--tesseract eng` 验证纯扫描页、混合扫描页和图片表。脚本还覆盖加密文件、两个输出合同、错位页号、中文样例、旋转表、逐格引文和三次读序一致性。图中展示的是初版的自制双栏样页与读序对照。[自制样页对照图](verification/results/comparison.png)

对公开论文运行基准时，需要准备原始材料和本地标注。PDF 分别放在 `papers/bert/N19-1423.pdf`、`papers/attention/1706.03762.pdf`、`papers/natcomm/s41467-022-32483-x.pdf`。标注目录使用 `tables_bert.json`、`tables_attention.json`、`structure.json`、`formulas.json`。本工作区已有这些文件。公开来源为 [ACL Anthology](https://aclanthology.org/N19-1423/)、[arXiv](https://arxiv.org/abs/1706.03762) 和 [Nature Communications](https://doi.org/10.1038/s41467-022-32483-x)。

```sh
python -B verification/benchmark.py --skill submission/scripts --papers ../reading01-benchmark/papers --gold ../reading01-benchmark/gold --out local-results/benchmark.json
```

指标按参考表与参考行计算，输入包含用于开发的样本。原始论文、标注、Agent 测试答案和运行日志保存在验证目录，提交版只含可运行的 Skill 及测量摘要。首轮 Agent 对照见 [历史运行记录](verification/results/agent-comparison.json)。
