# 阅读01｜科研 PDF 读序与证据定位

这是玻尔「阅读01｜文献文档解析」的 Agent Skill。可安装作品在 [submission](submission)，入口为 [SKILL.md](submission/SKILL.md)。给 Agent 提供任务、输出合同与原始 PDF 后，可按页审查段落读序、表格单元格、公式符号与扫描文字，并在回答里引用原页区块。

## 查看一次读序修正

下图三栏依次是自制样页、只按纵坐标排序的提取结果、加载分栏逻辑的提取结果。中图把右栏第一句插进左栏，右图按栏读完跨栏插图上下的正文。图中红色数字为输出次序。

![双栏插图样页的原页与两种读序](verification/results/comparison.png)

同一张样页的 12 个正文段落共有 66 对先后关系。按行排序得到 60/66；分栏修正在 3 次重复运行中均得到 66/66。逐一裁切原 PDF 回读，12/12 段正文和 9/9 个表格单元格与索引吻合。此处的 60/66 是关闭分栏算法的对照。

## 独立使用与复核

按 [使用说明](submission/USAGE.md) 生成一个最小案例并调用 Skill。PyMuPDF 后端记录几何信息、字号、基线与有线表格；也支持用 Poppler 提取字框。Tesseract 可用于扫描区域。无框复杂表和低置信度字符需要按原页核对。

```sh
python -m pip install pymupdf==1.28.2 Pillow jsonschema
python -B verification/verify.py local-results
```

测试包括旋转三栏与普通单栏留出页、数字互换位置的表格、上标和公式编号、加密/缺失文件，以及混合扫描页的部分完成状态。装有 Tesseract 和英文语言数据时，脚本还会核对 OCR 是否读回原始的 `28 ms`。装有 Poppler 时，会比较其后端的段落顺序。

要复核真实文献上的抽查，可从 [ACL Anthology](https://aclanthology.org/N19-1423/) 获取 Devlin 等人的 BERT 原文，向上述命令追加 `--bert /path/to/N19-1423.pdf`。脚本处理 PDF 页序 1、3、4、5，断言首页四个地标的 6 对先后关系，并核对同一基线上的细碎字体片段是否按原页顺序拼接。论文 PDF 不随作品分发。

本地逐项实测见 [验证指标](verification/results/metrics.json)。[Agent 对照记录](verification/results/agent-comparison.json) 单列基于同一个开发任务的本地 Codex 运行。可用 `python -B verification/agent_pair.py <示例目录> <新运行目录>` 复测；这会使用本机已配置的 Codex 账户。正式案例、官方 DeepSeek Harness 和赛题分数由平台提供。
