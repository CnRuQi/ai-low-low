# 人工智能工具使用合规声明模板包（国内学位论文 + 国际 SCI/SSCI 期刊）

> 用途：在高校或期刊政策允许的范围内合规使用 AI 辅助后，按对应权威口径如实披露。**本模板仅适用于合规辅助场景，严禁用于掩盖违规代写、编造文献或数据造假**（参见《中华人民共和国学位法》第三十七条）。

---

## 一、使用前必查：国内高校政策分流红线

动笔或润色前务必先核实本校最新学位办/教务处细则（2025–2026 学年国内高校 AIGC 检测合格上限多分布在 **15%–40%** 之间，且政策呈两极分化）：

| 政策类型 | 代表案例与核心红线 | 合规动作边界 |
|----------|-------------------|--------------|
| **禁止润色型** | **复旦大学**（2024 年底本科试行「六个禁止」）：明确禁止使用 AI 进行语言润色与翻译 | **立即止步于 AI 润色**，不得以事后声明替代合规禁令；仅可人工自主修改，或针对纯原创误判整理过程证据链申请复核 |
| **风险分层型** | **清华大学人工智能学院**（2026 版六级风险分层）：初稿后语法/术语/表达润色 ★★★★★ 充分使用；提纲 ★★★☆☆ 适度使用；综述归纳/实验数据分析 ★★☆☆☆ 谨慎使用；核心观点/编造文献/数据造假 ☆☆☆☆☆ 禁止使用 | 仅在允许层级内使用，并按实际介入环节、工具版本与人工验证过程如实分级披露 |

---

## 二、模板 A：国内学位论文《人工智能工具使用声明》

> 对齐 **《规范研究生学位论文与实践成果中人工智能工具使用指南》（2026-05）**（7 字段明细规范）与 **《学术出版中 AIGC 使用边界指南 4.0》（2026-12）**（不可署名、人负全责、数据最小化与去标识化）。

```markdown
## 人工智能工具使用声明

本人在学位论文《[论文完整题目]》的撰写与修改过程中，严格遵守《中华人民共和国学位法》及学校关于生成式人工智能工具使用的管理规定。现将论文准备过程中使用人工智能工具的详细情况如实声明如下：

### 1. 工具使用明细表（7 字段标准）

| 工具名称 | 版本号 | 官方网址 | 具体用途 | 具体环节（章节/范围） | 参数设置（模型/提示词范围） | 验证过程（人工核验与二次修改） |
|----------|--------|----------|----------|----------------------|----------------------------|------------------------------|
| [示例：DeepSeek / ChatGPT / Kimi] | [如：DeepSeek-V3 / GPT-4o] | [如：https://chat.deepseek.com] | [如：初稿完成后局部语法检查与长难句可读性诊断] | [如：第 2 章文献综述、第 4 章结果表述局部段落] | [如：默认温度参数；仅输入已脱敏单段文本并限定“仅诊断语病，禁止增删数据与结论”] | [如：逐句核对专业术语、实验数值与引文出处，对全部采纳建议进行人工重写，并经 scripts/fact_diff.py 与原始实验底稿交叉核验] |
| [填写工具名称] | [填写版本号] | [填写官方网址] | [填写具体用途] | [填写具体使用环节] | [填写参数设置与提示词约束] | [填写人工核验与修改过程] |

*(注：若全篇未在任何环节使用人工智能工具，可将上表替换为：“本人声明：本论文选题、文献调研、实验分析、正文撰写及语言修改全过程均未借助任何生成式人工智能工具。”)*

### 2. 合规与学术责任承诺（对齐《学术出版中 AIGC 使用边界指南 4.0》）

1. **不可署名与不作一手引文**：本文未将任何人工智能工具列为共同作者，亦未将 AI 生成内容作为一手学术文献直接引用；
2. **不替代学术判断，人负全责**：本文核心研究设计、实验数据、引文核验与学术结论均由作者独立完成，本人对论文全部内容的真实性、准确性与学术合规性承担完全责任；
3. **数据最小化与去标识化**：在使用上述工具过程中严格遵守数据最小化与去标识化原则，未向外部平台上传任何涉密资料、未公开原始数据集或含个人身份信息的受试者数据；
4. **过程留痕备查**：本人已完整归档文档修订历史、原始研究材料、文献批注与导师指导记录，随时接受学院及学位评定委员会核查。

声明人（签名）：[姓名]　　学号：[学号]　　导师审核（签名）：[导师姓名]
日期：2026 年 [X] 月 [X] 日
```

---

## 三、模板 B：国际英文期刊（SCI/SSCI）标准披露句式包

按目标出版商最新规范选用对应栏目并据实填写：

### 1. Elsevier（2026-06 口径：参考文献前独立声明段 + Methods 分流）
- **适用边界**：仅作基础拼写、语法与标点校对可免披露；涉及实质句式结构调整或可读性改写**必须披露**；若 AI 工具直接用于研究方法或数据分析，另行写入 `Methods`。
- **放置位置**：独立段落，置于 `References` 之前，标题固定如下：
```text
Declaration of generative AI and AI-assisted technologies in the manuscript preparation process

During the preparation of this work the author(s) used [TOOL NAME AND VERSION, e.g., ChatGPT (GPT-4o)] in order to [SPECIFIC PURPOSE, e.g., check grammar and refine sentence clarity in the Discussion section]. After using this tool/service, the author(s) reviewed and edited the content as needed and take(s) full responsibility for the content of the published article.
```
*(若用于研究方法本身，在 `Methods` 补充：`[TOOL NAME AND VERSION] was used as part of the research methodology for [TASK, e.g., text classification / code debugging] under parameters [PARAMS], with all outputs independently validated by the authors.`)*

### 2. Springer Nature（2026-09 风险分层口径：Methods + 文末声明）
- **适用边界**：低风险语言润色建议主动披露；涉及实质性文本整理、代码生成或分析辅助须在 `Methods` 与文末声明中同步写明工具版本、使用日期、提示词范围及人工监督程度。
- **Methods / End Statement 模板**：
```text
Use of Generative AI and AI-Assisted Technologies

We used [TOOL NAME, VERSION] on [DATE / DATE RANGE, e.g., November 2026] for [SPECIFIC TASK, e.g., language editing of author-drafted paragraphs / assisting with R plotting scripts]. Prompts were restricted to [PROMPT SCOPE, e.g., grammar and conciseness checks on de-identified draft passages without generating new scientific claims or citations]. All AI-assisted outputs were critically verified and revised under full human oversight by [AUTHOR INITIALS], who take complete responsibility for the accuracy and integrity of the manuscript.
```

### 3. Science (AAAS)（严禁隐瞒；明确 AI 翻译视同起草必须披露）
- **适用边界**：**AI 翻译（AI translation）视同文本起草（drafting），必须明确披露**；用于代码生成或数据分析的 AI 模型须写入 `Methods`（注明模型名称与版本号），其余允许的语言/翻译辅助写入 `Acknowledgments`。
- **Methods（含代码/模型用途）与 Acknowledgments 双槽位模板**：
```text
[In Methods]:
[MODEL NAME AND VERSION, e.g., Claude 3.7 Sonnet] was used to assist with [CODE GENERATION / DATA PREPROCESSING / STATISTICAL SCRIPTING] in [SECTION/ANALYSIS]; all generated code and analytical outputs were independently inspected, executed, and validated by the authors.

[In Acknowledgments]:
The authors used [TOOL NAME AND VERSION] on [DATE] solely for [ENGLISH TRANSLATION OF AUTHOR-WRITTEN DRAFTS / LANGUAGE EDITING] in [SECTIONS]. The authors thoroughly reviewed, edited, and verified the resulting text and assume full responsibility for the manuscript.
```

### 4. IEEE（写入 `Acknowledgments`）
- **适用边界**：须在致谢中明确说明所使用的 AI 系统名称、涉及章节及具体使用程度。
```text
Acknowledgments:
The authors acknowledge the use of [AI SYSTEM NAME AND VERSION] in [SPECIFIC SECTIONS, e.g., Sections II and IV] solely for [EXTENT OF USE, e.g., grammar checking and readability refinement of author-drafted text]. All technical claims, equations, experimental results, and final wording were verified and finalized by the authors.
```

### 5. ICMJE / COPE（医学及通用国际期刊：Cover Letter + 正文双轨披露）
- **适用边界**：AI 不可列为作者、不可作为一手引文；须在**投稿信（Cover Letter）**与**正文（`Methods` 或 `Acknowledgments`）**同步披露。
```text
[In Cover Letter]:
In accordance with ICMJE and COPE guidelines, we disclose that [TOOL NAME AND VERSION] was used during manuscript preparation solely for [SPECIFIC PURPOSE, e.g., language editing of the author-written draft]. No generative AI tool is listed as an author or cited as a primary source, and all authors reviewed, verified, and take full responsibility for the integrity of the work.

[In Methods or Acknowledgments]:
[TOOL NAME AND VERSION] was used solely to assist with [PURPOSE, e.g., English grammar refinement / statistical script formatting] in [SECTIONS]. All content was critically reviewed, edited, and verified by the authors, who retain full accountability for the manuscript.
```

---

## 四、提交前合规三查

1. **账实一致**：声明中的工具名、版本号、涉及章节是否与本地版本修订记录（Word/WPS/Git）完全吻合；
2. **数据脱敏**：确认操作全程符合数据最小化与去标识化，未泄露未公开数据、临床病例或受试者隐私；
3. **口径核验**：提交前再次对照本校学位办或目标期刊官网最新版投稿指南，核对栏目位置与签字栏要求。
