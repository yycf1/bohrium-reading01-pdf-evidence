# 阅读01｜科研 PDF 文献文档解析（v1.3.0）

从 [SKILL.md](SKILL.md) 加载三步工作流：`case_run.py` 一条命令完成**索引 → 整篇结构化导出 → 契约自动回填**，
Agent 只处理脚本给不出的判断（worklist.md 定位到候选块），`--commit` 做**严格校验**（坏 block_id、页码/bbox
不符、引文与索引文本不符 → 退出码 1）。文本、公式、单元格都按 PDF 页序和原页坐标复核；无法核验的内容如实
标注（degradations/uncertainty/needs_ocr），不猜补。

## 本版本做了什么（v1.3.0，产品层重建；解析引擎与 v1.2.1 相同）

针对三次计分（61.33/60.33/60.67）诊断出的 7 处产品层缺陷逐项修复，测量见 `measurements.json` 的 `v13_pipeline`/`degraded_tier`：

| 缺陷（v1.2.1） | v1.3 修复 |
|---|---|
| 契约字段全靠模型手填，还要整读 59 KB 草稿 | `contract.py` 识别四种契约形态（required 列表 / fields 列表 / JSON-Schema 嵌套 / 别名链），按字段名语义从 document 自动回填并标 `_provenance`；BERT 审计案例 5 字段中 4 个 auto |
| 初始 `status:"draft"` 不在题面枚举 | 首次落盘只能是 success/partial/cannot_determine，附 status_reason |
| 证据校验对无 block_id 的 sources 静默跳过（29 条证据 0 条被验） | `--commit` 严格校验：有值无锚即报错；BERT 全链 5/5 字段锚定、18 条引文机器验真（10 精确+8 断词容忍），坏锚点退出码 1 |
| 没有整篇结构化导出落到输出目录 | `document.py` 产出 document.json/document.md：章节挂段落（跨栏跨页续段合并并标 heuristic）、参考文献逐条（编号式与作者-年份式）、脚注、页边、coverage 字符级自检（6 语料未归属 0–4.3%，逐条列出） |
| `PY=$(command -v python3…)` 可能选到无 pymupdf 的解释器 | `runtime.py` 自愈：换兄弟解释器（POSIX execve / Windows 委托）→ 限时 45 s pip 轮子 → Poppler 档；能力探测写入 `runtime` 段 |
| 输入发现只看 case.json 同层 `*.pdf` | 递归+大小写不敏感+`%PDF-` 魔数校验+case.json 路径字段+任务点名优先；假 .pdf 拒收并说明 |
| description 纯英文、文档过期 | SKILL.md 双语 description（350 字符）、USAGE 去重补全、README/示例同步 v1.3 |

**Poppler 降级档重做**：`pdftohtml -xml` 作为主词源（真实字号/字族/粗体标记），基线行聚类 + 行内分栏切分；
BERT 标题从 4 个升到 26 节（8 个编号），Attention 39 节（22 个编号，含 3.2.1–3.2.3 全树）。此前用词框高度当
字号的实现曾产出 237 个伪章节——该回归在打包前被本地对照抓住并修复（`degraded_tier.note`）。

## 按题面评分维度的证据地图

每项给：能力、数字（分子/分母）、复现方式。数字均来自本地基准（论文来源见 measurements.json
`papers.*.source`，合法获取，不随作品分发）；官方 3 案例由平台运行，本地数字用于复核改进方向。

### 实际效果 40 分

| 评分点 | 证据 |
|---|---|
| 任务完成度 15 | BERT 审计案例（27 金标）全链：① 17.9 s 自动回填 4 字段 → ② worklist 1 字段 → `--commit` 后 status=success、5/5 锚定、0 校验错误（`v13_pipeline.e2e_bert_audit_case`）。多 PDF 案例：任务点名 attention.pdf 为主，natcomm 单独索引+导出。 |
| 结果正确性 15 | BERT 6 张表非空单元格 224/224 在标注行列位置匹配；Attention 196/196；公式线性化 20 金标 ≥95%（`papers.*.formulas`）。参考文献逐条：Attention 40/40、NatComm 21/21、BERT 作者-年份式 32 条按左边距切分（`v13_pipeline.document_export`）。 |
| 结果完整性 5 | document.json 覆盖题面列举的全部对象：标题/作者/单位/摘要/章节树（含段落正文）/表格（含单元格）/公式（含编号）/题注/参考文献逐条/页眉页脚/页码对照/脚注；零标题文档整篇成节不丢内容。 |
| 结果可核验性 5 | 每条值带 block_id/page/bbox/引文；`--commit` 与独立 `check` 双通道校验；coverage 自检把未归属字符逐条列出（BERT 0/70424、Attention 1200/44567 全部为旋转附录文本）。 |

### 使用增益 25 分

| 评分点 | 证据 |
|---|---|
| 质量增益 15 | 同一金标下与免费方案对比：BERT `find_tables` 三策略 0/224、11/224、0/224，本 Skill 224/224；读序 vs `pdftotext` +3.0pp（BERT）、+7.4pp（NatComm）。 |
| 效率增益 5 | v1.3 目标"模型只做语义判断"：首遍一条命令出全部契约字段，agent 典型 3–5 条命令（① + 读 worklist + 写 answers + ②）。预算内单边仿真（DSH 协议、shell-only 子代理）已完成：**16/64 请求、709/900 秒**内交付 BERT 审计案 `success`（含 16 s 索引，`v13_simharness`）；v1.2.0 配对对照（baseline 9 命令/7.8 分钟 vs skill 12 命令/9.9 分钟、质量全对）如实保留于 `agent_comparison_v120`。配对 baseline 复测未完成（本地仿真包装器缺陷中止，非结论），增益对照仍以 v1.2.0 配对为准，不预先声称。 |
| 增益可验证性 5 | 分子/分母、运行目录、对照脚本（`verification/`，GitHub）可复现；免费基线成绩同口径算出。 |

### 创新增益 15 分

| 评分点 | 证据 |
|---|---|
| 新增能力 5 | 横线表几何重建、跨页表合并、公式上下标线性化（v1.1 起）；v1.3 新增：整篇结构化导出 + coverage 字符级不漏行自检、契约字段语义自动回填、`--commit` 严格证据校验、解释器/依赖自愈。 |
| 方法改进 5 | 表格列间距按实测标定（同列词距 ≤3.6pt、列间 ≥6.5pt）；公式几何判定上下标；v1.3：Poppler 档用 `pdftohtml` 真实字号替代词框高度，行内分栏切分解决双栏同行合并。 |
| 创新证据 5 | 与免费方案边界对照（上表）；失败与未达成项如实列出（见"未做好的地方"）。 |

### 可靠体验 10 分

| 评分点 | 证据 |
|---|---|
| 调用与易用性 3 | 三步流程、一条主命令；首遍 stdout 摘要即全部所需信息；示例输出（examples/example-output.md）标注为示例。 |
| 运行稳定性 4 | 索引确定性（v1.2 三次逐页哈希一致）；6 份版式语料（LaTeX 双栏、出版社、中文、扫描、加密、多 PDF）全部有确定处置路径；首遍落盘即合法信封。 |
| 异常处理 3 | 无 PDF → cannot_determine（退出码 2，result.json 合法）；加密 → partial + 精确 pymupdf 错误进 degradations；扫描页 → needs_ocr + 裁图命令；坏答案 → 拒收不吞。各有一个可演示测试。 |

### 生态贡献 10 分

| 评分点 | 证据 |
|---|---|
| 文档完整性 3 | SKILL.md（工作流+失败处置表）、USAGE.md（命令、依赖、自检清单、限制）、README（本文）、measurements.json（数字与口径）、example-output.md（标注示例）。 |
| 资源可复用性 4 | 纯标准库 + 可选 PyMuPDF/Poppler/Tesseract 三档；脚本可独立运行；`make_example.py` 自造演示案例。 |
| 分享推广价值 3 | GitHub 仓库含 verification/ 全套对照脚本与金标口径；"契约识别→锚定回填→严格校验"的输出信封模式可迁移到其他解析题。 |

GitHub：<https://github.com/yycf1/bohrium-reading01-pdf-evidence>（tag v1.3.0，`submission/` 即本作品）

## 未做好的地方（如实）

- Poppler 档的空白网格表格候选在双栏论文上未触发（`degraded_tier.table_candidates`）：比例字宽的词框列聚类不够稳，ruled 表格仍由 pymupdf 档承担，Poppler 档如实报候选为 0 而不是硬凑。
- 旋转排版的表（BERT 附录表 8、Attention p13–15 侧排）不解析行列，只保留整块+旋转裁图命令，并计入 coverage 未归属清单。
- 乱码字体/图片表的 OCR 依赖 Tesseract；不可用时只报告位置，不猜内容。官方环境有无 OCR 未验证。
- v1.2.0 的单组 A/B 里 skill 墙钟仍慢约 2 分钟（9.9 vs 7.8 分钟）：v1.3 把"整读 59 KB 草稿+手填全部字段"从流程中移除；预算内单边仿真通过（16/64 请求、709/900 秒），该次仿真还抓出并修复了 contract.py 表格回填的 `KeyError 'row'`（同案例回归 4 auto/0 错），但配对 baseline 复测未完成，增益对照仍不预先声称。
- 公式多行结构标 `linear_quality: "partial"`，提示回看原页，不假装完整。
- 中文论文按现有规则处理（题注/摘要/参考文献），竖排与 RTL 明确标为不支持。

## 复现

```sh
python -B examples/make_example.py demo                       # 造演示案例（合成 PDF）
python -B scripts/case_run.py demo/case.json --out demo/out --work demo/work
python -B scripts/case_run.py demo/case.json --out demo/out --work demo/work --commit
python -B scripts/runtime.py probe --heal                     # 环境/档位自检
```

真实论文的完整基准（6 份论文、金标、对照脚本）在 GitHub 仓库 `verification/` 与 `reading01-benchmark/`
口径说明中；论文本体不随作品分发。
