# 阅读01｜科研 PDF 读序与证据定位

从 [SKILL.md](SKILL.md) 加载三步工作流：`case_run.py` 一条命令建索引并产出带证据的 `result.json` 草稿，Agent 核对填写，`check` 校验后交付。文本、公式、单元格都按 PDF 页序和原页坐标复核；无法核验的内容如实标注，不猜补。

## 本版本做了什么(v1.2.0)

- **`case_run.py` 复合命令**：读取 `case.json` + `task.md`，定位 PDF，建索引，解析任务点名的表格/题注/章节/公式/页面，把每个对象连同 `page`、`bbox`、`block_id`、引文写成 `result.json` 草稿(≈3 KB)和 `evidence-draft.json`(细节)。Agent 的角色从"搜索发现"变为"验证填写"，一个案例通常 5–8 条命令完成。
- **多 PDF 选择修复**：任务文本点名的 PDF 优先于字母序。
- 其余能力(横线表重建、多级表头、公式线性化、五类异常处置)同 v1.1.0，测量见 [测量摘要](references/measurements.json)。

## 按题面评分维度的证据地图

每项给：能力、数字(分子/分母)、复现方式。数字均来自本地基准(论文来源见 measurements.json `papers.*.source`，合法获取，不随作品分发)；官方 3 案例由平台运行，本地数字用于复核改进方向。

### 实际效果 40 分

| 评分点 | 证据 |
|---|---|
| 任务完成度 15 | 三案例闭环演示(BERT 表格+章节+题注、optics 读序+单元格、mixed 扫描页)：`case_run.py` 产出草稿→填写→`check` 零错误。表格见下；读序 100%/99.9%(BERT 64563/64571、NatComm 136/136 一致对)。 |
| 结果正确性 15 | BERT 6 张表非空单元格 224/224 在标注行列位置匹配；Attention 196/196(表 3 逻辑形状 21×13 与原表一致)。公式线性化 20 个金标样本字符序正确率 ≥95%(measurements.json `papers.*.formulas`)。 |
| 结果完整性 5 | `outline` 给出标题、作者候选、单位、摘要块、章节树、图表题注、参考文献入口；`pages` 给页码对照表。章节召回与题注配对数字见 measurements.json。 |
| 结果可核验性 5 | 每条证据带 `block_id`(可定位到块或单元格)、1 起页序、`bbox`、短引;`check` 校验 block 存在、页码、bbox 相交、引文在原块文本中(容忍连字/断词等价，报告匹配方式)。 |

### 使用增益 25 分

| 评分点 | 证据 |
|---|---|
| 质量增益 15 | 同一金标下与免费方案对比：BERT `find_tables` 三策略 0/224、11/224、0/224，本 Skill 224/224;读序 vs `pdftotext` +3.0pp(BERT)、+7.4pp(NatComm)、vs PyMuPDF 原始序 +3.3pp(NatComm)。 |
| 效率增益 5 | **v1.2.0 配对对照**(同 runner、同提示、隔离目录、只差是否加载 Skill,measurements.json `agent_comparison_v120`):baseline 9 命令/7.8 分钟/27 答对(1 处误判系金标自身多写一词);skill 12 命令/9.9 分钟/**27 全对、check 零错误、26/26 引文机器可验**。命令数 5–8 条是设计值,实测 +3(其中 2 条是 agent 自发的独立复核)。v1.1.0 的 6 组对照(skill 慢 6/6)如实保留,不隐藏。单组对照、小样本,结论以质量增益为主。 |
| 增益可验证性 5 | 所有分子/分母、运行目录、对照脚本(`verification/`,GitHub 仓库)可复现;`find_tables` 基线成绩同口径算出。 |

### 创新增益 15 分

| 评分点 | 证据 |
|---|---|
| 新增能力 5 | 横线表几何重建(内置策略给不出结构)、跨页表合并(依据:列边界一致+表头重复/续表题注,继承表头标注"表头为继承")、公式上下标线性化 `^{}/_{}`、任务级证据草稿 `case_run.py`。 |
| 方法改进 5 | 表格:矢量横线+文字基线联合聚类,列间距按实测标定(同列词距 ≤3.6pt、列间 ≥6.5pt,不照搬 LaTeX 12pt 默认);公式:几何判定上下标(基线偏移+字号比),不依赖 pdfTeX 不设置的上标标志位。 |
| 创新证据 5 | 与免费方案边界对照(上表);失败案例如实列出(见"未做好的地方")。 |

### 可靠体验 10 分

| 评分点 | 证据 |
|---|---|
| 调用与易用性 3 | SKILL.md 三步流程，实测约 12 条命令/案例（含按需细查）；默认输出 ≤8 KB;`usage` 示例(USAGE.md)标注为示例。 |
| 运行稳定性 4 | 三次运行逐页哈希一致(measurements.json `determinism`);6 份不同版式论文(LaTeX 双栏、出版社排版、中文、扫描、跨页长表)全部建出索引。 |
| 异常处理 3 | 加密(空密码尝试+权限报告)、无文字层(`needs_ocr`+裁图命令)、图片表(候选+置信度)、乱码字体、页码错乱(对照表+问题清单)——各有一个可演示测试(measurements.json `generated_checks`)。 |

### 生态贡献 10 分

| 评分点 | 证据 |
|---|---|
| 文档完整性 3 | SKILL.md(工作流)、USAGE.md(命令、依赖、回退、限制)、README(本文)、measurements.json(数字与口径)。 |
| 资源可复用性 4 | 纯 Python 标准库+PyMuPDF,Poppler 回退;脚本可独立运行;`make_example.py` 自造演示案例。 |
| 分享推广价值 3 | GitHub 仓库含 verification/ 全套对照脚本与金标口径说明;测量方法可迁移到其他解析题。 |

GitHub:<https://github.com/yycf1/bohrium-reading01-pdf-evidence>(tag v1.2.0,`submission/` 即本作品)

## 未做好的地方(如实)

- 旋转排版的表(BERT 附录表 8、Attention p13–15 侧排)不解析行列,只保留整块+旋转裁图命令。
- 乱码字体/图片表的 OCR 依赖 Tesseract;不可用时只报告位置,不猜内容。官方环境有无 OCR 未验证。
- Agent 对照的 skill 用时在 v1.1.0 的 6 组里全部慢于对照;v1.2.0 单组对照墙钟时间仍多约 2 分钟(9.9 vs 7.8 分钟),命令数 +3。质量(strictly better:零错误、全部引文机器可验)是本轮主要增益,效率增益未完全达成,如实记录。
- 公式多行结构(分式、大型算符上下限)标 `linear_quality: "partial"`,提示回看原页,不假装完整。
- 中文论文按现有规则处理(题注/摘要/参考文献),竖排与 RTL 明确标为不支持。

## 复现

```sh
python -B examples/make_example.py demo          # 造演示案例
python -B scripts/case_run.py demo/case.json --out demo/out --work demo/work
python -B scripts/evidence.py check demo/case.json demo/out/result.json --index demo/work/case
```

真实论文的完整基准(6 份论文、金标、对照脚本)在 GitHub 仓库 `verification/` 与 `reading01-benchmark/` 口径说明中;论文本体不随作品分发。
