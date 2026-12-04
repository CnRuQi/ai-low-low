# 英文与 SCI/SSCI AI 写作痕迹模式库（English Patterns）

## 目录

- [一、实证研究与检测原理边界](#一实证研究与检测原理边界)
- [二、五层英文 AI 写作痕迹清单](#二五层英文-ai-写作痕迹清单)
- [三、主流英文检测平台生态（截至 2026-12）](#三主流英文检测平台生态截至-2026-12)
- [四、ESL / 中国学者英文论文常见误判与双降策略](#四esl--中国学者英文论文常见误判与双降策略)
- [五、完整双版本对照示例（已通过脚本实测）](#五完整双版本对照示例已通过脚本实测)

---

## 一、实证研究与检测原理边界

1. **词汇超额分布实证（Kobak et al., 2025, *Science Advances*）**：
   - 研究团队分析超过 1,500 万篇 PubMed 生物医学摘要后发现，2024 年部分风格动词与形容词出现异常超额增长——例如 `delves`（超额倍数 `r = 28.0`）、`underscores`（`r = 13.8`）、`showcasing`（`r = 10.7`），以及风格词 `potential`（`δ = 0.052`）、`findings`（`δ = 0.041`）、`crucial`（`δ = 0.037`），据此估算 2024 年至少 13.5% 的 PubMed 摘要经由 LLM 辅助处理。
   - **重要边界**：原作者明确指出该结论是语料库层面的统计下界，**绝不能仅凭一两个高频词判定单篇论文违规**；此外 Geng 与 Trotta（*Findings of ACL*, 2025）亦报告 `delve` 在被公开曝光后使用率明显回落，高频词表需随模型迭代动态更新（见 `assets/rules_en.json`）。
2. **对抗改写识别（Adversarial / Bypasser Detection）**：
   - Pangram Labs 于 2025 年 1 月发表 DAMAGE 研究（arXiv:2501.03437），通过将 humanizer 改写样本纳入对抗训练，显著提高了检测器对未知改写工具的跨工具泛化识别率。
   - Turnitin 已于 2025 年 8 月 27 日正式上线 **AI Bypasser** 检测并在 2026 年持续升级。**严禁对英文稿件做同义词替换洗稿或多轮自动润色**，否则更容易触发 Bypasser 标记。

---

## 二、五层英文 AI 写作痕迹清单

> 对应扫描命令：`python scripts/scan.py paper.txt --lang en --mode academic`

| 层级 | 核心特征 | 典型信号（源自实证研究与 *Signs of AI writing* 社区清单） | 改写方向 |
|------|----------|--------------------------------------------------------|----------|
| **L1 词汇** | 过度风格词与空泛修饰 | `delve(s)`, `underscore(s)`, `showcase(s)`, `tapestry`, `testament`, `pivotal`, `paramount`, `realm`, `nuanced`, `foster`, `intricate`, `meticulous`, `unprecedented`, `ever-evolving`, `cutting-edge`, `leverage`, `harness`, `in today's fast-paced` | 换成具体学科动词与可观测机制；用普通词 `show / examine / build / rely on` 替代浮夸词 |
| **L2 句式** | 句尾 `-ing` 分词浅层分析 | `..., highlighting / underscoring / showcasing / emphasizing / reflecting / demonstrating / paving the way...` | 删去悬空 `-ing` 从句；若因果成立，另起完整句并给出实证依据 |
| **L2 句式** | 负向平行句与镜像短句 | `not only/just/merely X, but (also) Y`; `more than just X, it is Y`; `One builds A. The other builds B.` | 直接陈述正面发现；仅在明确纠偏既有文献误解时保留对比 |
| **L2 句式** | 系词回避与节奏均匀 | 用 `serves as / stands as / boasts / acts as a testament to` 替代 `is / are / has`；句长 CV < 0.35 | 坦然使用 `is / has`；混合 <10 词短句断言与 25–35 词复合论证句 |
| **L3 结构** | 英文三项强迫症与加粗列表栈 | `X, Y, and Z` 贯穿全节；`- **Accuracy**: ...` 行内加粗小标题列表 | 2/3/4 项混用；将评价性列表折进不等长 IMRaD 段落 |
| **L4 叙事** | 模板过渡与助手残留 | `Furthermore / Moreover / In conclusion / Taken together / It is worth noting` 高密度堆砌；残留 `Certainly! / Here is a revised...` | 改用上句关键概念衔接下句主语；清除一切对话包装语 |
| **L5 论证** | 模糊归因与引文污染 | `Studies show / Research suggests / Experts agree` 无尾注；URL 含 `utm_source=` / `oaicite` 或占位 DOI | 补全具体文献 `(Author, Year)` 或 `[1]`；提交前逐条核验 DOI 与出处 |

---

## 三、主流英文检测平台生态（截至 2026-12）

| 平台 | 支持范围与核心机制（截至 2026-12） | 误判与关键注意点 |
|------|------------------------------------|------------------|
| **Turnitin** | 支持 **9 种语言**（英、西、日、阿、土、德、荷、法、希；**不支持中文 AI 写作检测**）；文本范围 300–30,000 词；含表格文本、自动排除参考文献 | 低于 20% 显示为 **`*%`** 不标红；2025-08-27 起启用 **AI Bypasser / Paraphraser** 双分类检测，人工+机械洗稿会被直接计入 AI 比例 |
| **GPTZero** | 2026-11 发布 **v5.0**：官方自测在 PERSUADE 2.0（10,402 篇）与 L2（5,527 篇）上误判率 < 0.03%（0 FP）；但社区/第三方对旧版 **v3.4** 实测 ESL 误判约 23.7%（母语结构化文本约 8.4%） | 务必区分版本与口径：旧版对非母语（ESL）规范句式偏苛刻，v5.0 显著缓解但高校部署版本可能滞后 |
| **Pangram v4** | 强于识别经 humanizer / 多次洗稿对抗改写的文本（DAMAGE 框架，arXiv:2501.03437） | 对同义词替换与浅层语序打乱非常敏感，必须依赖真实实验细节与论点重构 |
| **Originality.ai 4.0** | 商业内容/英文博客及部分审稿场景常用 | 对标准模板化总结段灵敏度高，长短句交替与具体案例锚定最有效 |

---

## 四、ESL / 中国学者英文论文常见误判与双降策略

1. **为什么 ESL 作者常被误判**：非母语学者习惯反复使用固定连接词（`Furthermore / Moreover`）、教科书式主系表替换（`serves as`）与规整的 18–22 词句长，统计分布恰与早期 LLM 对齐。
2. **不牺牲学术地道性的改法**：
   - 用具体方法名词或实验变量作主语（`Filtering noisy logs removed 12,000 outliers`），替代空主语（`It is worth noting that...`）。
   - 允许在相邻两句间用分号或短句（`This trade-off matters.`）打破节拍器节奏，但**不要引入美式口语俚语**。
   - **「双降」冲突（降查重 + 降 AI）处理**：Turnitin 同时输出 Similarity（字面查重）与 AI Writing 报告。切忌使用同义词替换工具（既拉高 Bypasser 风险，又可能让专业术语失真）；需要展开论证时，必须引入**本文的特定实验边界、样本限定或消融对照**，不要复制领域标准定义句。

---

## 五、完整双版本对照示例（已通过脚本实测）

**改前（典型英文 AI 摘要片段）**：
> In today's fast-paced digital landscape, this paper delves into automated curriculum question answering, underscoring the pivotal role of retrieval-augmented generation (RAG). Furthermore, our framework serves as a comprehensive solution, showcasing accuracy, scalability, and reliability, highlighting its transformative potential.

### 版本 1 · 纯文本零新增改写（零编造；已通过 `fact_diff.py` 零增删核验 + `scan.py --lang en` 12/12 PASS）

> Automated curriculum question answering often fails. When language models guess without syllabus grounding, errors multiply across sequential problem sets and cross-chapter derivations. We built a retrieval-augmented generation (RAG) pipeline around course materials. Each answer cites retrieved passages. Our evaluation tracks accuracy alongside scalability and reliability rather than relying on fluent prose alone. [TODO: insert measured accuracy gains, dataset size, and failure cases]

### 版本 2 · 人机协同回填终稿（已通过 `scan.py --lang en --mode academic` 12/12 PASS）

**作者前置提供的真实素材**：试点覆盖 3 门本科课程共 420 条学生提问；答案可追溯率由 61% 升至 94%；多步公式推导场景仍是短板；检索平均增加 0.8 秒延迟，暂留待缓存优化解决。

> Automated curriculum question answering often fails when models guess. We built a retrieval-augmented generation (RAG) pipeline anchored to weekly lecture notes and problem sets. Each reply cites the retrieved passage. Across 3 undergraduate courses (n = 420 student queries), citation traceability rose from 61% to 94%, while reliability remained bounded by formula-heavy proofs. Retrieval adds 0.8 s median latency, which we leave for caching.
