#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ai-low-low 确定性双语扫描脚本
==============================
读取 assets/rules_zh.json 与 assets/rules_en.json（单一数据源），统计文本的
AI 写作痕迹指标（只统计、不改写），输出 PASS / WARN / FAIL、Top-N 高风险段落
索引与修改建议。零依赖：仅使用 Python 3.8+ 标准库。

用法:
    python scripts/scan.py 待检文本.txt
    python scripts/scan.py -v 待检文本.txt --mode academic --json
    python scripts/scan.py --compare before.txt after.txt
    type 文本.txt | python scripts/scan.py -v          (Windows)
    cat 文本.txt | python scripts/scan.py --lang en    (macOS/Linux)

退出码: 0 = 无 FAIL（全部 PASS/WARN）; 1 = 存在 FAIL; 2 = 用法或读取错误
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


DEFAULT_RULES_DIR = Path(__file__).resolve().parent.parent / "assets"
TAG = {"PASS": "[PASS]", "WARN": "[WARN]", "FAIL": "[FAIL]"}
ABBREV_RE = re.compile(
    r"\b(?:e\.g|i\.e|et al|Dr|Mr|Ms|Mrs|Prof|Fig|Figs|Eq|Eqs|vs|No|Vol|pp|p|cf|ca|approx|Inc|Ltd|Co)\.",
    re.IGNORECASE,
)


def configure_stdio() -> None:
    """Configure UTF-8 console output without crashing on restricted streams."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def decode_bytes(raw: bytes) -> str:
    """Decode bytes using UTF-16 BOM -> UTF-8-SIG -> GB18030 without silent char loss."""
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError(
        "utf-8/gb18030",
        raw,
        0,
        min(len(raw), 1),
        "无法按 UTF-8 或 GB18030 解码输入字节，请检查文件编码。",
    )


def read_text_safe(file_path: Optional[str]) -> str:
    """Read raw bytes from file or stdin and decode safely."""
    if file_path is not None:
        raw = Path(file_path).read_bytes()
    else:
        raw = sys.stdin.buffer.read()
    return decode_bytes(raw)


def load_rules(rules_dir: Path, lang: str) -> Dict[str, Any]:
    """Load rules_zh.json or rules_en.json from the rules directory."""
    filename = "rules_zh.json" if lang == "zh" else "rules_en.json"
    path = rules_dir / filename
    if not path.is_file():
        raise FileNotFoundError(f"找不到规则文件: {path}")
    return json.loads(path.read_text(encoding="utf-8"))


def detect_language(text: str) -> str:
    """Auto-detect Chinese ('zh') vs English ('en') from character distribution."""
    cjk = len(re.findall(r"[\u4e00-\u9fff]", text))
    ascii_words = len(re.findall(r"[A-Za-z]+", text))
    if cjk >= 20 or cjk * 2 >= max(ascii_words, 1):
        return "zh"
    return "en"


def strip_references_tail(text: str) -> str:
    """Remove trailing References / 参考文献 section to prevent false positives."""
    lines = text.splitlines()
    total = len(lines)
    if total < 2:
        return text
    ref_heading = re.compile(
        r"^\s*(?:#{1,6}\s*)?(?:参考文献|References|Bibliography|Works Cited)\s*[:：]?\s*$",
        re.IGNORECASE,
    )
    for idx, line in enumerate(lines):
        if ref_heading.match(line):
            if idx >= max(1, int(total * 0.15)) or idx + 1 < total:
                return "\n".join(lines[:idx])
    return text


def strip_non_prose(text: str) -> Tuple[str, str]:
    """Strip code blocks, references, tables, math, URLs, and headings.

    Returns (prose_with_emphasis, clean_prose).
    """
    no_code = re.sub(r"```[\s\S]*?```|~~~[\s\S]*?~~~", "\n", text)
    no_refs = strip_references_tail(no_code)
    no_math = re.sub(r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]", "\n", no_refs)
    no_math = re.sub(r"(?<!\\)\$[^$\n]{1,120}\$", " ", no_math)

    kept_lines: List[str] = []
    table_sep = re.compile(r"^\s*\|?[\s:-]+\|[\s|:-]*$")
    hr_re = re.compile(r"^\s*(?:---+|===+|\*\*\*+)\s*$")
    heading_re = re.compile(r"^\s*#{1,6}\s+.*$")
    for line in no_math.splitlines():
        s = line.strip()
        if not s:
            kept_lines.append("")
            continue
        if table_sep.match(s):
            continue
        if s.startswith("|") and s.count("|") >= 2:
            continue
        if hr_re.match(s) or heading_re.match(s):
            continue
        kept_lines.append(line)

    prose = "\n".join(kept_lines)
    prose = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", prose)
    prose = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", prose)
    prose = re.sub(r"https?://[^\s)）>]+", " ", prose)
    prose = re.sub(r"`[^`\n]+`", " ", prose)
    prose = re.sub(r"\n{3,}", "\n\n", prose).strip()

    clean = re.sub(r"\*\*([^*]+)\*\*", r"\1", prose)
    clean = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", clean)
    return prose, clean


def split_paragraphs(text: str) -> Tuple[List[str], str]:
    """Split text into paragraphs; fallback to single-newline when no blank lines exist."""
    blocks = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    if len(blocks) <= 1:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if len(lines) >= 2:
            return lines, "single_newline_fallback"
    return blocks, "blank_line"


def split_sentences_zh(text: str) -> List[str]:
    """Split Chinese text by sentence-ending punctuation and newlines."""
    parts = re.split(r"[。！？；\n]+", text)
    return [p.strip() for p in parts if len(p.strip()) >= 2]


def split_sentences_en(text: str) -> List[str]:
    """Split English text while protecting abbreviations and decimal numbers."""
    protected = ABBREV_RE.sub(lambda m: m.group(0).replace(".", "<DOT>"), text)
    protected = re.sub(r"(\d)\.(\d)", r"\1<DOT>\2", protected)
    parts = re.split(r"[.!?\n]+", protected)
    out: List[str] = []
    for p in parts:
        restored = p.replace("<DOT>", ".").strip()
        if len(re.findall(r"[A-Za-z0-9'-]+", restored)) >= 2:
            out.append(restored)
    return out


def verdict(value: float, warn: float, fail: float, lower_is_better: bool = True) -> str:
    """Evaluate PASS / WARN / FAIL using strict boundary semantics (<= warn is PASS)."""
    if lower_is_better:
        if warn > fail:
            raise ValueError(f"Invalid thresholds (lower_is_better=True): warn={warn} > fail={fail}")
        if value > fail:
            return "FAIL"
        if value > warn:
            return "WARN"
        return "PASS"
    if warn < fail:
        raise ValueError(f"Invalid thresholds (lower_is_better=False): warn={warn} < fail={fail}")
    if value < fail:
        return "FAIL"
    if value < warn:
        return "WARN"
    return "PASS"


def eval_threshold(
    value: float,
    cfg: Dict[str, Any],
    raw_count: Optional[int] = None,
    short_sample: bool = False,
) -> str:
    """Evaluate a rule threshold with optional single-hit short-sample downgrade."""
    v = verdict(value, cfg["warn"], cfg["fail"], cfg.get("lower_is_better", True))
    is_zero_tolerance = cfg.get("lower_is_better", True) and cfg["fail"] == 0
    if short_sample and not is_zero_tolerance and raw_count == 1 and v == "FAIL":
        return "WARN"
    return v


def count_regex(pattern: str, text: str, flags: int = 0) -> int:
    return len(re.findall(pattern, text, flags))


def count_triads_zh(pattern: str, text: str) -> Tuple[int, List[str]]:
    """Count exact 3-item pause-mark lists without double-counting 4+ item lists."""
    hits: List[str] = []
    for m in re.finditer(pattern, text):
        chain = m.group(0)
        items = [it.strip() for it in chain.split("、") if it.strip()]
        if len(items) == 3:
            hits.append(chain)
    return len(hits), hits


def count_repeated_starts_zh(sentences: List[str], start_re: re.Pattern) -> int:
    """Count clusters where 3+ consecutive sentences share the same opening subject/prefix."""
    if len(sentences) < 3:
        return 0
    keys: List[str] = []
    for s in sentences:
        m = start_re.match(s.lstrip("“\"「（("))
        if m:
            keys.append(m.group(1))
        else:
            prefix = re.sub(r"^[\W_]+", "", s)[:2]
            keys.append(prefix if len(prefix) == 2 and re.match(r"[\u4e00-\u9fff]{2}", prefix) else "")
    clusters = 0
    i = 0
    while i < len(keys) - 2:
        if keys[i] and keys[i] == keys[i + 1] == keys[i + 2]:
            clusters += 1
            j = i + 3
            while j < len(keys) and keys[j] == keys[i]:
                j += 1
            i = j
        else:
            i += 1
    return clusters


def count_word_matches_en(words: List[str], text: str) -> int:
    """Count case-insensitive whole-word/phrase matches in English prose."""
    total = 0
    for w in words:
        total += len(re.findall(rf"(?<!\w){re.escape(w)}(?!\w)", text, re.IGNORECASE))
    return total


def score_paragraphs_zh(
    paragraphs: List[str], rules: Dict[str, Any], mode: str, top_n: int
) -> List[Dict[str, Any]]:
    """Score each paragraph for high-risk AI trace concentration and return Top-N."""
    pats = rules["patterns"]
    conn_res = [re.compile(c["pattern"]) for c in rules["connectors"]]
    scored: List[Dict[str, Any]] = []
    for idx, p in enumerate(paragraphs, start=1):
        tags: List[str] = []
        score = 0
        c_hits = sum(len(r.findall(p)) for r in conn_res)
        if c_hits >= 2:
            score += c_hits
            tags.append(f"连接词x{c_hits}")
        for label, pat, weight in (
            ("分析尾巴", pats["tails"], 3),
            ("伪对比", pats["fake_contrast"], 3),
            ("冒号列举", pats["colon_list"], 3),
            ("模糊归因", pats["vague_attribution"], 3),
            ("时间线流水账", pats["timeline_chain"], 3),
            ("悬浮分析", pats["floating_analysis"], 2),
            ("加粗小标题栈", pats["bold_heading_stack"], 2),
            ("开篇/收尾套话", pats["opening_cliches"], 2),
        ):
            n = count_regex(pat, p, re.MULTILINE)
            if n:
                score += n * weight
                tags.append(f"{label}x{n}")
        triad_n, _ = count_triads_zh(pats["triad_chain"], p)
        if triad_n:
            score += triad_n * 2
            tags.append(f"三连x{triad_n}")
        if any(a in p and b in p for a, b in pats["ordinal_groups"]):
            score += 3
            tags.append("序数并列")
        inf_n = sum(p.count(w) for w in rules["inflation"] + rules["absolutes"])
        if inf_n:
            score += inf_n * 2
            tags.append(f"拔高绝对x{inf_n}")
        buzz_n = sum(p.count(w) for w in rules["abstract_buzzwords"])
        if buzz_n:
            score += buzz_n
            tags.append(f"抽象词x{buzz_n}")
        if mode == "academic":
            col_n = sum(p.count(w) for w in rules["academic_colloquialisms"])
            if col_n:
                score += col_n * 5
                tags.append(f"学术口语禁词x{col_n}")
        if score > 0:
            preview = p.replace("\n", " ")[:60] + ("…" if len(p) > 60 else "")
            scored.append({"paragraph": idx, "score": score, "tags": tags, "preview": preview})
    scored.sort(key=lambda x: (-x["score"], x["paragraph"]))
    return scored[: max(top_n, 0)]


def score_paragraphs_en(paragraphs: List[str], rules: Dict[str, Any], top_n: int) -> List[Dict[str, Any]]:
    """Score English paragraphs and return Top-N highest-risk entries."""
    pats = rules["patterns"]
    scored: List[Dict[str, Any]] = []
    for idx, p in enumerate(paragraphs, start=1):
        tags: List[str] = []
        score = 0
        lex_n = count_word_matches_en(rules["ai_lexicon"], p)
        if lex_n:
            score += lex_n * 2
            tags.append(f"ai_lexicon x{lex_n}")
        conn_n = count_word_matches_en(rules["connectors"], p)
        if conn_n >= 2:
            score += conn_n
            tags.append(f"connectors x{conn_n}")
        for label, pat, weight in (
            ("-ing_tail", pats["ing_tails"], 3),
            ("neg_parallel", pats["negative_parallelism"], 3),
            ("copula_avoid", pats["copula_avoidance"], 2),
            ("rule_of_three", pats["rule_of_three"], 2),
            ("vague_attr", pats["vague_attribution"], 3),
        ):
            n = count_regex(pat, p, re.IGNORECASE | re.MULTILINE)
            if n:
                score += n * weight
                tags.append(f"{label} x{n}")
        if score > 0:
            preview = p.replace("\n", " ")[:70] + ("…" if len(p) > 70 else "")
            scored.append({"paragraph": idx, "score": score, "tags": tags, "preview": preview})
    scored.sort(key=lambda x: (-x["score"], x["paragraph"]))
    return scored[: max(top_n, 0)]


def scan_zh(raw_text: str, rules: Dict[str, Any], mode: str, strip: bool, top_n: int) -> Dict[str, Any]:
    """Run all deterministic Chinese checks using rules_zh.json."""
    pats = rules["patterns"]
    th = rules["thresholds"]

    tracking_hits = re.findall(pats["citation_tracking_params"], raw_text, re.IGNORECASE)
    doi_hits = re.findall(pats["malformed_doi"], raw_text, re.IGNORECASE)
    citation_alerts = tracking_hits + doi_hits

    prose_md, clean = strip_non_prose(raw_text) if strip else (raw_text, raw_text)
    total_chars = len(re.sub(r"\s", "", clean))
    per_1k = max(total_chars / 1000.0, 0.05)
    short_sample = total_chars < 300
    short_note = "（样本 <300 字，密度仅供参考）" if short_sample else ""

    sentences = split_sentences_zh(clean)
    paragraphs, split_mode = split_paragraphs(clean)
    paragraphs_md, _ = split_paragraphs(prose_md)

    metrics: List[Dict[str, Any]] = []

    def add_metric(
        key: str,
        name: str,
        v: str,
        value: float,
        detail: str,
        tip: str,
        raw_count: Optional[int] = None,
    ) -> None:
        metrics.append(
            {
                "key": key,
                "name": name,
                "verdict": v,
                "value": round(value, 3),
                "raw_count": raw_count,
                "detail": detail,
                "tip": tip,
            }
        )

    # 1. 句长均匀度
    if len(sentences) >= 5:
        lens = [len(re.sub(r"\s", "", s)) for s in sentences]
        mean_len = statistics.mean(lens)
        stdev = statistics.pstdev(lens)
        cv = stdev / mean_len if mean_len else 0.0
        v = eval_threshold(cv, th["sentence_cv"])
        add_metric(
            "sentence_cv",
            "句长均匀度",
            v,
            cv,
            f"句数 {len(lens)} ｜ 平均 {mean_len:.1f} 字 ｜ 标准差 {stdev:.1f} ｜ CV {cv:.2f}",
            "CV ≥ 0.35 更自然；挑 2 句拆成 10 字内短句，挑 1 句扩到 35 字以上。",
        )
    else:
        add_metric(
            "sentence_cv",
            "句长均匀度",
            "WARN",
            0.0,
            f"有效句数 {len(sentences)}（不足 5 句），暂无法计算离散度",
            "建议至少提供 5 句以上文本进行节奏诊断。",
        )

    # 2. 段落长度差异
    if len(paragraphs) >= 3:
        plens = [len(re.sub(r"\s", "", p)) for p in paragraphs]
        pm, ps = statistics.mean(plens), statistics.pstdev(plens)
        pcv = ps / pm if pm else 0.0
        v = eval_threshold(pcv, th["paragraph_cv"])
        pnote = ""
        if len(paragraphs) < 5:
            pnote = "（段数 <5，仅供参考）"
            if v == "FAIL":
                v = "WARN"
        add_metric(
            "paragraph_cv",
            "段落长度差异",
            v,
            pcv,
            f"段数 {len(paragraphs)}（{split_mode}）｜ 平均 {pm:.0f} 字 ｜ CV {pcv:.2f}{pnote}",
            "制造段落长短差异：关键处 1–2 句成段，展开处 6–9 句。",
        )

    # 3. 连接词密度（带词界保护）
    conn_count = sum(len(re.findall(c["pattern"], clean)) for c in rules["connectors"])
    conn_dens = conn_count / per_1k
    add_metric(
        "connectors_per_1k",
        "连接词密度",
        eval_threshold(conn_dens, th["connectors_per_1k"], conn_count, short_sample),
        conn_dens,
        f"命中 {conn_count} 个 ｜ {conn_dens:.1f} 个/千字（合规 ≤6.0）{short_note}",
        "总结类（综上所述/由此可见）直接删；顺序类打散；转折类精简至每千字 2–6 个。",
        conn_count,
    )

    # 4. 破折号密度
    dash_count = clean.count("——")
    dash_per_para = dash_count / max(len(paragraphs), 1)
    add_metric(
        "dash_per_para",
        "破折号密度",
        eval_threshold(dash_per_para, th["dash_per_para"], dash_count, short_sample),
        dash_per_para,
        f"共 {dash_count} 个 ｜ 每段 {dash_per_para:.2f} 个（合规 ≤1.0）",
        "每段保留 ≤1 个；其余替换为逗号、句号或括号，避免变成新指纹。",
        dash_count,
    )

    # 5. 三项并列（含单字与英文术语，不重复计6项）
    triad_n, triad_samples = count_triads_zh(pats["triad_chain"], clean)
    triad_dens = triad_n / per_1k
    sample_txt = f"，如「{triad_samples[0][:28]}」" if triad_samples else ""
    add_metric(
        "triads_per_1k",
        "三项并列（三连）",
        eval_threshold(triad_dens, th["triads_per_1k"], triad_n, short_sample),
        triad_dens,
        f"检出 {triad_n} 处 ｜ {triad_dens:.1f} 处/千字{sample_txt}{short_note}",
        "2/3/4 项混用；能合并的合并，不要每处都凑成三连。",
        triad_n,
    )

    # 6. 冒号+并列结构（排除 URL/时间）
    colon_n = count_regex(pats["colon_list"], clean)
    colon_dens = colon_n / per_1k
    add_metric(
        "colon_lists_per_1k",
        "冒号+并列结构",
        eval_threshold(colon_dens, th["colon_lists_per_1k"], colon_n, short_sample),
        colon_dens,
        f"检出 {colon_n} 处 ｜ {colon_dens:.1f} 处/千字{short_note}",
        "删冒号，把并列项折进叙述句并拉开信息详略。",
        colon_n,
    )

    # 7. 序数并列段落
    ord_hits = sum(
        1 for p in paragraphs if any(a in p and b in p for a, b in pats["ordinal_groups"])
    )
    ord_dens = ord_hits / per_1k
    add_metric(
        "ordinal_paras_per_1k",
        "序数并列段落",
        eval_threshold(ord_dens, th["ordinal_paras_per_1k"], ord_hits, short_sample),
        ord_dens,
        f"检出 {ord_hits} 段 ｜ {ord_dens:.1f} 段/千字{short_note}",
        "打散「首先/其次」「第一/第二」「一是/二是」「1./2.」，改用内容衔接。",
        ord_hits,
    )

    # 8. 伪对比句式
    fc_n = count_regex(pats["fake_contrast"], clean)
    fc_dens = fc_n / per_1k
    add_metric(
        "fake_contrast_per_1k",
        "伪对比句式",
        eval_threshold(fc_dens, th["fake_contrast_per_1k"], fc_n, short_sample),
        fc_dens,
        f"检出 {fc_n} 处 ｜ {fc_dens:.1f} 处/千字{short_note}",
        "清理「不是…而是」「并非…而是」「不仅…更是」，直接陈述正面主张。",
        fc_n,
    )

    # 9. 分析尾巴
    tails_n = count_regex(pats["tails"], clean)
    tails_dens = tails_n / per_1k
    add_metric(
        "tails_per_1k",
        "分析尾巴",
        eval_threshold(tails_dens, th["tails_per_1k"], tails_n, short_sample),
        tails_dens,
        f"检出 {tails_n} 处 ｜ {tails_dens:.1f} 处/千字{short_note}",
        "剪掉句尾「体现了/体现出/彰显了/凸显了」空洞总结，或展开成带依据的独立句。",
        tails_n,
    )

    # 10. 拔高/绝对化表述
    inf_n = sum(clean.count(w) for w in rules["inflation"])
    abs_n = sum(clean.count(w) for w in rules["absolutes"])
    ia_dens = (inf_n + abs_n) / per_1k
    add_metric(
        "inflation_absolutes_per_1k",
        "拔高/绝对化表述",
        eval_threshold(ia_dens, th["inflation_absolutes_per_1k"], inf_n + abs_n, short_sample),
        ia_dens,
        f"拔高 {inf_n} 处 ｜ 绝对化 {abs_n} 处 ｜ {ia_dens:.1f} 处/千字{short_note}",
        "删掉重要性膨胀词，换成具体结果；绝对化词改为审慎限定。",
        inf_n + abs_n,
    )

    # 11. 抽象大词、万能动词、程度副词、限定套话（补全 L1.2/L1.3/L1.4 & 速查表缺失项）
    for key, label, words, tip in (
        ("abstract_buzzwords_per_1k", "抽象大词空转 (L1.2)", rules["abstract_buzzwords"], "把「赋能/抓手/闭环/生态」换成具体对象与动作。"),
        ("generic_verbs_per_1k", "万能动词搭配 (L1.3)", rules["generic_verbs"], "把「进行了/开展了/实现了/旨在」换成具体动作动词。"),
        ("degree_adverbs_per_1k", "程度副词堆砌 (L1.4)", rules["degree_adverbs"], "删除「极大地/显著地/有效地」，直接给数字或差异。"),
        ("hedging_cliches_per_1k", "空洞限定套话", rules["hedging_cliches"], "把「在一定程度上/从某种程度上」换成具体限定条件。"),
    ):
        cnt = sum(clean.count(w) for w in words)
        dens = cnt / per_1k
        add_metric(
            key,
            label,
            eval_threshold(dens, th[key], cnt, short_sample),
            dens,
            f"命中 {cnt} 处 ｜ {dens:.1f} 处/千字{short_note}",
            tip,
            cnt,
        )

    # 12. 排版与列表栈（加粗标记、加粗小标题栈、包括式罗列）
    bold_n = prose_md.count("**") // 2
    bold_dens = bold_n / per_1k
    add_metric(
        "bold_per_1k",
        "加粗标记密度",
        eval_threshold(bold_dens, th["bold_per_1k"], bold_n, short_sample),
        bold_dens,
        f"检出 {bold_n} 处 ｜ {bold_dens:.1f} 处/千字{short_note}",
        "加粗只留真正的强调，避免满篇关键词加粗。",
        bold_n,
    )

    bstack_n = count_regex(pats["bold_heading_stack"], prose_md, re.MULTILINE)
    bstack_dens = bstack_n / per_1k
    add_metric(
        "bold_heading_stack_per_1k",
        "加粗小标题栈 (L3.1b)",
        eval_threshold(bstack_dens, th["bold_heading_stack_per_1k"], bstack_n, short_sample),
        bstack_dens,
        f"检出 {bstack_n} 处 ｜ {bstack_dens:.1f} 处/千字{short_note}",
        "打破「**关键词**：解释」三件套列表，折进不等长叙述段落。",
        bstack_n,
    )

    inc_n = count_regex(pats["inclusive_enum"], clean)
    inc_dens = inc_n / per_1k
    add_metric(
        "inclusive_enum_per_1k",
        "包括式罗列 (L3.1e)",
        eval_threshold(inc_dens, th["inclusive_enum_per_1k"], inc_n, short_sample),
        inc_dens,
        f"检出 {inc_n} 处 ｜ {inc_dens:.1f} 处/千字{short_note}",
        "避免「包括 A、B、C 等多个方面」，挑重点展开或按主次叙述。",
        inc_n,
    )

    # 13. 句首与段首结构特征（L2.6 重复句首 / L3.4 段首连接词）
    rep_n = count_repeated_starts_zh(sentences, re.compile(pats["repeated_start_token"]))
    rep_dens = rep_n / per_1k
    add_metric(
        "repeated_starts_per_1k",
        "连续重复句首 (L2.6)",
        eval_threshold(rep_dens, th["repeated_starts_per_1k"], rep_n, short_sample),
        rep_dens,
        f"检出 {rep_n} 处（连续 3+ 句同开头）｜ {rep_dens:.1f} 处/千字",
        "合并句子或换主语，避免连续 3 句以上「本文…」「该系统…」。",
        rep_n,
    )

    lead_re = re.compile(pats["para_lead_connectors"])
    lead_n = sum(1 for p in paragraphs if lead_re.match(p))
    lead_ratio = lead_n / max(len(paragraphs), 1)
    lead_v = eval_threshold(lead_ratio, th["para_lead_connectors_ratio"], lead_n, short_sample)
    if len(paragraphs) < 3 and lead_v == "FAIL":
        lead_v = "WARN"
    add_metric(
        "para_lead_connectors_ratio",
        "段首连接词占比 (L3.4)",
        lead_v,
        lead_ratio,
        f"{lead_n}/{max(len(paragraphs), 1)} 段以连接词起段（{lead_ratio * 100:.0f}%）",
        "改用「上段结尾概念作下段引子」的内容衔接，替代「此外/然而」硬接。",
        lead_n,
    )

    # 14. 叙事与论证深层特征（L4.1/L4.2/L4.4/L5.4/L5.5/L5.6/L5.8 + 单句收尾段）
    for key, label, pat, tip, use_raw in (
        ("timeline_chain_per_1k", "时间线流水账 (L4.1)", pats["timeline_chain"], "改用结果前置或问题前置，写为什么做与卡点，不按流水账推进。", False),
        ("opening_cliches_count", "背景套话开篇 (L4.2)", pats["opening_cliches"], "删掉「近年来/随着…的发展」，直接从具体问题切入。", True),
        ("ritual_bookends_per_1k", "仪式化首尾 (L4.4)", pats["ritual_bookends"], "删掉「本节将讨论…」「综上所述，希望本文…」。", False),
        ("vague_attribution_per_1k", "模糊归因 (L5.4)", pats["vague_attribution"], "补出具体作者+年份+样本；查不到出处的不要写。", False),
        ("formulaic_challenge_per_1k", "公式化挑战段 (L5.5)", pats["formulaic_challenge"], "把「尽管取得了成果但仍有不足」换成具体失效边界与定量代价。", False),
        ("floating_analysis_per_1k", "悬浮式分析 (L5.6)", pats["floating_analysis"], "一句话别连挂 2 个以上「从而/进而」，拆开写清一步因果机制。", False),
        ("false_range_per_1k", "虚假范围 (L5.8)", pats["false_range"], "删掉「从宏观到微观/从理论到实践」，换成具体例证。", False),
    ):
        cnt = count_regex(pat, clean)
        val = float(cnt) if use_raw else (cnt / per_1k)
        unit = f"检出 {cnt} 处" if use_raw else f"检出 {cnt} 处 ｜ {val:.1f} 处/千字{short_note}"
        add_metric(key, label, eval_threshold(val, th[key], cnt, short_sample), val, unit, tip, cnt)

    closer_re = re.compile(pats["single_sentence_closer"])
    closer_n = 0
    for p in paragraphs:
        p_sents = split_sentences_zh(p)
        if len(p_sents) == 1 and len(p) <= 60 and closer_re.search(p):
            closer_n += 1
    add_metric(
        "single_sentence_closer",
        "单句套话收尾段 (L3.6)",
        eval_threshold(float(closer_n), th["single_sentence_closer"], closer_n, short_sample),
        float(closer_n),
        f"检出 {closer_n} 段单句空洞收尾",
        "删掉空洞单句金句/总结收尾，落在具体事实或下一步动作上。",
        closer_n,
    )

    # 15. 学术模式专属检测
    if mode == "academic":
        col_hits = [w for w in rules["academic_colloquialisms"] if w in clean]
        col_cnt = sum(clean.count(w) for w in rules["academic_colloquialisms"])
        add_metric(
            "academic_colloquialisms_count",
            "学术语体禁词（口语/网语）",
            eval_threshold(float(col_cnt), th["academic_colloquialisms_count"], col_cnt, False),
            float(col_cnt),
            f"命中 {col_cnt} 处" + (f"（{', '.join(col_hits[:5])}）" if col_hits else ""),
            "论文场景严禁口语化或自媒体表达，命中即改回规范书面语。",
            col_cnt,
        )

        abs_cnt = sum(clean.count(w) for w in rules["abstract_high_freq"])
        abs_dens = abs_cnt / per_1k
        add_metric(
            "abstract_high_freq_per_1k",
            "摘要/导语高频AI词",
            eval_threshold(abs_dens, th["abstract_high_freq_per_1k"], abs_cnt, short_sample),
            abs_dens,
            f"命中 {abs_cnt} 处 ｜ {abs_dens:.1f} 处/千字{short_note}",
            "摘要与结论须减少「本文旨在/本文基于/研究表明」堆叠，并交由作者本人主导合稿。",
            abs_cnt,
        )

    # 16. 引文健康与追踪链接预检
    add_metric(
        "citation_alerts_count",
        "引文追踪参数/畸形DOI告警",
        eval_threshold(float(len(citation_alerts)), th["citation_alerts_count"], len(citation_alerts), False),
        float(len(citation_alerts)),
        f"检出 {len(citation_alerts)} 处可疑标记"
        + (f"（{', '.join(citation_alerts[:3])}）" if citation_alerts else ""),
        "清理 utm_source= 等 AI 追踪参数，并逐一人工核验疑似幻觉或占位 DOI。",
        len(citation_alerts),
    )

    top_paras = score_paragraphs_zh(paragraphs_md, rules, mode, top_n)
    return {
        "lang": "zh",
        "mode": mode,
        "rules_version": rules.get("version", "1.0.0"),
        "total_chars": total_chars,
        "sentences": len(sentences),
        "paragraphs": len(paragraphs),
        "paragraph_split_mode": split_mode,
        "short_sample": short_sample,
        "metrics": metrics,
        "top_risk_paragraphs": top_paras,
    }


def scan_en(raw_text: str, rules: Dict[str, Any], mode: str, strip: bool, top_n: int) -> Dict[str, Any]:
    """Run deterministic English checks using rules_en.json."""
    pats = rules["patterns"]
    th = rules["thresholds"]

    citation_alerts = re.findall(pats["citation_tracking_params"], raw_text, re.IGNORECASE) + re.findall(
        pats["malformed_doi"], raw_text, re.IGNORECASE
    )

    prose_md, clean = strip_non_prose(raw_text) if strip else (raw_text, raw_text)
    words = re.findall(r"[A-Za-z0-9'-]+", clean)
    total_words = len(words)
    per_500w = max(total_words / 500.0, 0.05)
    short_sample = total_words < 100
    short_note = " (sample <100 words; density is indicative)" if short_sample else ""

    sentences = split_sentences_en(clean)
    paragraphs, split_mode = split_paragraphs(clean)
    paragraphs_md, _ = split_paragraphs(prose_md)

    metrics: List[Dict[str, Any]] = []

    def add_metric(
        key: str, name: str, v: str, value: float, detail: str, tip: str, raw_count: Optional[int] = None
    ) -> None:
        metrics.append(
            {
                "key": key,
                "name": name,
                "verdict": v,
                "value": round(value, 3),
                "raw_count": raw_count,
                "detail": detail,
                "tip": tip,
            }
        )

    if len(sentences) >= 5:
        slens = [len(re.findall(r"[A-Za-z0-9'-]+", s)) for s in sentences]
        mean_w = statistics.mean(slens)
        stdev_w = statistics.pstdev(slens)
        cv = stdev_w / mean_w if mean_w else 0.0
        add_metric(
            "sentence_cv",
            "Sentence Burstiness (CV)",
            eval_threshold(cv, th["sentence_cv"]),
            cv,
            f"{len(slens)} sentences | mean {mean_w:.1f} words | stdev {stdev_w:.1f} | CV {cv:.2f}",
            "Target CV >= 0.35: alternate crisp <10-word claims with 28+ word analytical sentences.",
        )
    else:
        add_metric(
            "sentence_cv",
            "Sentence Burstiness (CV)",
            "WARN",
            0.0,
            f"Only {len(sentences)} sentences (<5); CV skipped",
            "Provide at least 5 sentences for burstiness scoring.",
        )

    if len(paragraphs) >= 3:
        plens = [len(re.findall(r"[A-Za-z0-9'-]+", p)) for p in paragraphs]
        pm, ps = statistics.mean(plens), statistics.pstdev(plens)
        pcv = ps / pm if pm else 0.0
        v = eval_threshold(pcv, th["paragraph_cv"])
        if len(paragraphs) < 5 and v == "FAIL":
            v = "WARN"
        add_metric(
            "paragraph_cv",
            "Paragraph Length Variance",
            v,
            pcv,
            f"{len(paragraphs)} paras ({split_mode}) | mean {pm:.0f} words | CV {pcv:.2f}",
            "Vary paragraph scope: short 1-2 sentence pivots mixed with deeper 5-8 sentence arguments.",
        )

    dash_cnt = clean.count("—") + clean.count("--")
    dash_pp = dash_cnt / max(len(paragraphs), 1)
    add_metric(
        "dash_per_para",
        "Em-dash Density",
        eval_threshold(dash_pp, th["dash_per_para"], dash_cnt, short_sample),
        dash_pp,
        f"{dash_cnt} em-dashes | {dash_pp:.2f}/para (limit <= 1.0)",
        "Keep <= 1 em-dash per paragraph; replace excess with commas, parentheses, or split sentences.",
        dash_cnt,
    )

    lex_cnt = count_word_matches_en(rules["ai_lexicon"], clean)
    lex_dens = lex_cnt / per_500w
    add_metric(
        "ai_lexicon_per_500w",
        "High-Excess English AI Lexicon",
        eval_threshold(lex_dens, th["ai_lexicon_per_500w"], lex_cnt, short_sample),
        lex_dens,
        f"{lex_cnt} hits | {lex_dens:.1f}/500w{short_note}",
        "Replace 'delves/underscores/showcasing/pivotal/tapestry' with domain-specific verbs and facts.",
        lex_cnt,
    )

    conn_cnt = count_word_matches_en(rules["connectors"], clean)
    conn_dens = conn_cnt / per_500w
    add_metric(
        "connectors_per_500w",
        "Formulaic Transition Density",
        eval_threshold(conn_dens, th["connectors_per_500w"], conn_cnt, short_sample),
        conn_dens,
        f"{conn_cnt} hits | {conn_dens:.1f}/500w{short_note}",
        "Trim 'Furthermore/Moreover/In conclusion'; link paragraphs by substantive concept carry-over.",
        conn_cnt,
    )

    for key, label, pat, tip, flags in (
        ("ing_tails_per_500w", "Superficial -ing Participle Tails", pats["ing_tails"], "Drop trailing ', highlighting/showcasing...' clauses or turn into evidence-backed claims.", re.IGNORECASE),
        ("negative_parallelism_per_500w", "Negative Parallelisms (not just X, but Y)", pats["negative_parallelism"], "State the positive finding directly unless correcting an explicit prior misconception.", re.IGNORECASE),
        ("copula_avoidance_per_500w", "Copula Avoidance (serves as / boasts)", pats["copula_avoidance"], "Use plain 'is/are/has' or exact mechanism verbs instead of 'serves as/stands as/boasts'.", re.IGNORECASE),
        ("rule_of_three_per_500w", "Rule-of-Three Lists (X, Y, and Z)", pats["rule_of_three"], "Vary list counts (2 or 4) or expand asymmetric items into narrative sentences.", 0),
        ("bold_heading_stack_per_500w", "Bold Lead-in List Stacks", pats["bold_heading_stack"], "Fold '**Label**: explanation' bullet stacks into uneven prose paragraphs.", re.MULTILINE),
        ("vague_attribution_per_500w", "Vague Attribution Without Citations", pats["vague_attribution"], "Name the exact authors/year/dataset or remove unverified generalizations.", re.IGNORECASE),
    ):
        source = prose_md if key == "bold_heading_stack_per_500w" else clean
        cnt = count_regex(pat, source, flags)
        dens = cnt / per_500w
        add_metric(
            key,
            label,
            eval_threshold(dens, th[key], cnt, short_sample),
            dens,
            f"{cnt} hits | {dens:.1f}/500w{short_note}",
            tip,
            cnt,
        )

    chat_cnt = count_regex(pats["chat_artifacts"], raw_text, re.IGNORECASE | re.MULTILINE)
    add_metric(
        "chat_artifacts_count",
        "Residual LLM Chat Artifacts",
        eval_threshold(float(chat_cnt), th["chat_artifacts_count"], chat_cnt, False),
        float(chat_cnt),
        f"{chat_cnt} hits",
        "Remove leftover assistant boilerplate ('Certainly!', 'Here is a revised...').",
        chat_cnt,
    )

    add_metric(
        "citation_alerts_count",
        "Citation Tracking / Malformed DOI Alerts",
        eval_threshold(float(len(citation_alerts)), th["citation_alerts_count"], len(citation_alerts), False),
        float(len(citation_alerts)),
        f"{len(citation_alerts)} alert(s)" + (f" ({', '.join(citation_alerts[:3])})" if citation_alerts else ""),
        "Strip utm_source=/oaicite tracking params and verify suspicious DOIs before submission.",
        len(citation_alerts),
    )

    top_paras = score_paragraphs_en(paragraphs_md, rules, top_n)
    return {
        "lang": "en",
        "mode": mode,
        "rules_version": rules.get("version", "1.0.0"),
        "total_words": total_words,
        "sentences": len(sentences),
        "paragraphs": len(paragraphs),
        "paragraph_split_mode": split_mode,
        "short_sample": short_sample,
        "metrics": metrics,
        "top_risk_paragraphs": top_paras,
    }


def summarize_report(report: Dict[str, Any]) -> Dict[str, Any]:
    counts = {"PASS": 0, "WARN": 0, "FAIL": 0}
    for m in report["metrics"]:
        counts[m["verdict"]] += 1
    report["summary"] = counts
    return report


def run_scan(
    raw_text: str,
    rules_dir: Path = DEFAULT_RULES_DIR,
    mode: str = "general",
    lang: str = "auto",
    strip: bool = True,
    top_n: int = 5,
) -> Dict[str, Any]:
    """Unified entry point returning structured scan results."""
    resolved_lang = detect_language(raw_text) if lang == "auto" else lang
    rules = load_rules(rules_dir, resolved_lang)
    if resolved_lang == "zh":
        report = scan_zh(raw_text, rules, mode, strip, top_n)
    else:
        report = scan_en(raw_text, rules, mode, strip, top_n)
    return summarize_report(report)


def compare_reports(before_rep: Dict[str, Any], after_rep: Dict[str, Any]) -> Dict[str, Any]:
    """Compute metric-by-metric delta between before and after scan reports."""
    after_map = {m["key"]: m for m in after_rep["metrics"]}
    deltas: List[Dict[str, Any]] = []
    for bm in before_rep["metrics"]:
        am = after_map.get(bm["key"])
        if not am:
            continue
        if bm["verdict"] != am["verdict"] or bm["value"] != am["value"]:
            deltas.append(
                {
                    "key": bm["key"],
                    "name": bm["name"],
                    "before_verdict": bm["verdict"],
                    "after_verdict": am["verdict"],
                    "before_value": bm["value"],
                    "after_value": am["value"],
                    "delta": round(am["value"] - bm["value"], 3),
                }
            )
    return {
        "before_summary": before_rep["summary"],
        "after_summary": after_rep["summary"],
        "deltas": deltas,
        "after": after_rep,
    }


def print_text_report(report: Dict[str, Any], verbose: bool = False) -> None:
    print("=" * 66)
    print(f"ai-low-low 扫描报告（lang={report['lang']} | mode={report['mode']} | v{report['rules_version']}）")
    print("=" * 66)
    if report["lang"] == "zh":
        print(
            f"正文约 {report['total_chars']} 字 ｜ {report['sentences']} 句 ｜ "
            f"{report['paragraphs']} 段（分段模式: {report['paragraph_split_mode']}）"
        )
    else:
        print(
            f"Prose ~{report['total_words']} words | {report['sentences']} sentences | "
            f"{report['paragraphs']} paras ({report['paragraph_split_mode']})"
        )
    if report["paragraph_split_mode"] == "single_newline_fallback":
        print("提示: 未检测到空行，已自动按单换行回退切分段落（兼容 Word/WPS 粘贴稿）。")
    if report["short_sample"]:
        print("提示: 当前样本较短，单项偶发命中已降级保护，建议结合全文判断。")
    print("-" * 66)

    for m in report["metrics"]:
        print(f"{TAG[m['verdict']]} {m['name']}")
        print(f"       {m['detail']}")
        if m["verdict"] != "PASS" or verbose:
            print(f"       建议: {m['tip']}")

    if report["top_risk_paragraphs"]:
        print("-" * 66)
        print("高风险段落定位（Top-%d，按风险分排序）:" % len(report["top_risk_paragraphs"]))
        for item in report["top_risk_paragraphs"]:
            tags_str = " / ".join(item["tags"])
            print(f"  - 第 {item['paragraph']} 段 [分值 {item['score']}] ({tags_str})")
            print(f"    预览: {item['preview']}")

    print("-" * 66)
    s = report["summary"]
    if s["FAIL"]:
        print(f"结论: {s['FAIL']} 项 FAIL，{s['WARN']} 项 WARN —— 建议按「结构 → 句式 → 词汇」顺序定向处理。")
    elif s["WARN"]:
        print(f"结论: 无 FAIL，{s['WARN']} 项 WARN —— 规整度基本可控，可对 WARN 项做轻量微调。")
    else:
        print("结论: 全部 PASS —— 统计规整度与确定性特征健康。")
    print("提示: 本脚本仅检测确定性规则与统计特征，请配合 scripts/fact_diff.py 核对事实完整性。")


def print_compare_report(cmp_data: Dict[str, Any], verbose: bool = False) -> None:
    print("=" * 66)
    print("ai-low-low 改前/改后对比报告")
    print("=" * 66)
    bs, as_ = cmp_data["before_summary"], cmp_data["after_summary"]
    print(f"改前: FAIL {bs['FAIL']} / WARN {bs['WARN']} / PASS {bs['PASS']}")
    print(f"改后: FAIL {as_['FAIL']} / WARN {as_['WARN']} / PASS {as_['PASS']}")
    print("-" * 66)
    for d in cmp_data["deltas"]:
        arrow = f"{d['before_verdict']} -> {d['after_verdict']}"
        print(f"  * {d['name']}: {d['before_value']} -> {d['after_value']} ({d['delta']:+.3f}) [{arrow}]")
    print_text_report(cmp_data["after"], verbose=verbose)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scan.py",
        description="ai-low-low 零依赖中英双语 AI 痕迹扫描与对比工具",
    )
    parser.add_argument("file", nargs="?", help="待检文本路径；留空时从标准输入读取")
    parser.add_argument("-v", "--verbose", action="store_true", help="显示全部指标的改写建议（含 PASS 项）")
    parser.add_argument("--mode", choices=("general", "academic"), default="general", help="扫描模式（默认 general）")
    parser.add_argument("--lang", choices=("auto", "zh", "en"), default="auto", help="语种选择（默认 auto 自动识别）")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    parser.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"), help="对比改前与改后两份文本文件")
    parser.add_argument("--top", type=int, default=5, help="输出 Top-N 高风险段落数（默认 5）")
    parser.add_argument("--no-strip", action="store_true", help="跳过代码块/表格/公式/参考文献剥离（调试用）")
    parser.add_argument("--rules-dir", type=Path, default=DEFAULT_RULES_DIR, help="规则 JSON 目录路径")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    strip = not args.no_strip

    try:
        if args.compare:
            before_text = read_text_safe(args.compare[0])
            after_text = read_text_safe(args.compare[1])
            if not before_text.strip() or not after_text.strip():
                print("错误: --compare 输入文件不能为空。", file=sys.stderr)
                return 2
            before_rep = run_scan(before_text, args.rules_dir, args.mode, args.lang, strip, args.top)
            after_rep = run_scan(after_text, args.rules_dir, args.mode, args.lang, strip, args.top)
            cmp_data = compare_reports(before_rep, after_rep)
            if args.json:
                print(json.dumps(cmp_data, ensure_ascii=False, indent=2))
            else:
                print_compare_report(cmp_data, verbose=args.verbose)
            return 1 if after_rep["summary"]["FAIL"] > 0 else 0

        if args.file is None and sys.stdin.isatty():
            parser.print_help()
            return 2

        text = read_text_safe(args.file)
        if not text.strip():
            print("错误: 输入内容为空。", file=sys.stderr)
            return 2

        report = run_scan(text, args.rules_dir, args.mode, args.lang, strip, args.top)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print_text_report(report, verbose=args.verbose)
        return 1 if report["summary"]["FAIL"] > 0 else 0
    except (OSError, UnicodeDecodeError, FileNotFoundError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    configure_stdio()
    sys.exit(main())
