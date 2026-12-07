#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ai-low-low 确定性事实守卫与编码卫生核对脚本 (v2.5.0)
==================================================
自动抽取并逐项比对改写前后的数字/单位、日期/年份/版本号、引文编号/作者年份、
DOI/URL、LaTeX 公式、英文/符号专有名词与自定义中文锁定术语，同时执行零容忍
编码完整性卫生检查（隐形字符/双向控制符/同形异义字）、因果降级告警及
AI 追踪参数/占位 DOI 排查，防止“为了降 AI 味而丢失事实、篡改术语或混入异常编码”。
v2.5 新增 check_integrity_hygiene() 隐形字符/同形字检查、--locked-terms / --terms-file
中文多字术语锁定核验，以及 NUMBER_UNIT_RE 单位误匹配边界修复。
零依赖：仅使用 Python 3.8+ 标准库。

用法:
    python scripts/fact_diff.py before.txt after.txt
    python scripts/fact_diff.py before.txt after.txt --author-facts notes.txt --strict
    python scripts/fact_diff.py before.txt after.txt --locked-terms "检索增强生成技术,课程智能体平台"
    python scripts/fact_diff.py before.txt after.txt --terms-file locked_terms.txt --json

退出码: 0 = 事实与锁定术语无丢失、无未授权新增且改后无编码/引文高危告警（可含 [待作者补充：...]，除非 --strict）;
        1 = 存在丢失事实/锁定术语、未授权新增事实、改后隐形字符/同形字异常或高危引文告警;
        2 = 参数或读取错误
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple


PLACEHOLDER_RE = re.compile(r"\[(?:待作者补充|TODO)\s*[：:]\s*([^\]]+)\]")
TRACKING_RE = re.compile(r"(?:utm_source=|utm_medium=|utm_campaign=|oaicite|contentReference)", re.IGNORECASE)
MALFORMED_DOI_RE = re.compile(
    r"(?<![A-Za-z0-9])10\.(?:9999|0000|xxxx)/[A-Za-z0-9._;()/:+-]+"
    r"|(?<![A-Za-z0-9])DOI\s*[:：]\s*(?:10\.(?:9999|0000|xxxx)/[A-Za-z0-9._;()/:+-]+|(?!10\.\d{4,9}/)[A-Za-z0-9._;()/:+-]{3,})",
    re.IGNORECASE,
)

FORMULA_RE = re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|(?<!\\)\$[^$\n]{1,120}\$")
URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")
DOI_RE = re.compile(r"(?<![A-Za-z0-9])10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")

CITATION_PATTERNS = [
    re.compile(r"\[\s*\d+(?:\s*[-–,，]\s*\d+)*\s*\]"),
    re.compile(
        r"(?:[A-Z][A-Za-z-]+(?:\s+et\s+al\.)?|[\u4e00-\u9fff]{2,4})(?:\s*等人)?\s*[（(]\s*\d{4}[a-z]?\s*[)）]"
    ),
    re.compile(r"\(\s*[A-Z][A-Za-z-]+(?:\s+et\s+al\.)?,\s*\d{4}[a-z]?\s*\)"),
]

DATE_VERSION_PATTERNS = [
    re.compile(r"(?<![A-Za-z0-9])\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?(?![A-Za-z0-9])"),
    re.compile(r"\d{4}\s*年(?:\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*[日号])?)?"),
    re.compile(r"(?<![A-Za-z0-9])(?:v|V)\d+(?:\.\d+){1,2}(?![A-Za-z0-9])"),
    re.compile(r"(?<![A-Za-z0-9])(?:GB|ISO|IEEE|RFC)[-\s]*\d+(?:-\d+)?(?![A-Za-z0-9])"),
]

LIST_INDEX_LINE_RE = re.compile(r"(?m)^\s*\d{1,2}(?:\.\s+|[、)）]\s*)")
INLINE_LIST_INDEX_RE = re.compile(r"(?:(?<=^)|(?<=[\n。！？；：]))\s*[（(]\s*\d{1,2}\s*[)）]")

NUMBER_UNIT_RE = re.compile(
    r"(?:(?<![0-9%‰])[±+\-])?\d+(?:\.\d+)?(?:\s*(?:"
    r"(?:万|亿)\s*(?:个|条(?!件)|篇|家|次|轮|项|人|名(?!称)|位|字|词|例|批|份)?"
    r"|%|‰|万|亿|千|百"
    r"|个|条(?!件)|篇|家|次|轮|项|人|名(?!称)|位|周|岁|天|日|小时|分钟|秒|毫秒|字|词|倍|门(?![槛类户面路道口禁])|组|例|批|份"
    r"|(?:ms|s|Hz|kHz|MB|GB|TB|km|cm|mm|kg|mg)(?![A-Za-z])"
    r"))?"
    r"|(?<![A-Za-z0-9])[pP]\s*[<>=≤≥]\s*0?\.\d+"
    r"|千分之[一二三四五六七八九十百\d]+|百分之[一二三四五六七八九十百\d]+"
)

FENCED_CODE_RE = re.compile(r"```[\s\S]*?```")
INTEGRITY_MATH_RE = re.compile(
    r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([^\n]+?\\\)|(?<!\\)\$(?!\s)[^$\n]{1,200}(?<!\s)\$"
)
ZERO_WIDTH_CHARS: Dict[str, str] = {
    "\u200b": "ZERO WIDTH SPACE",
    "\u200c": "ZERO WIDTH NON-JOINER",
    "\u2060": "WORD JOINER",
    "\u00ad": "SOFT HYPHEN",
    "\u180e": "MONGOLIAN VOWEL SEPARATOR",
}
BIDI_OVERRIDE_CHARS = frozenset(
    chr(cp) for cp in (*range(0x202A, 0x202F), *range(0x2066, 0x206A))
)
GREEK_CONFUSABLE = frozenset("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧοιυ")
MIXED_SCRIPT_WORD_RE = re.compile(r"[A-Za-z\u0370-\u03FF\u0400-\u04FF]{2,}")

TERM_RE = re.compile(
    r"(?<![A-Za-z0-9])(?:[A-Z][A-Z0-9+.#/-]*[A-Z0-9+#]|[A-Z]{2,}[a-z][A-Za-z0-9]*|[A-Z][a-z]+[A-Z][A-Za-z0-9]*|[a-z]+-\d+|[a-z]+-[a-z]|[a-z]-[a-z]{2,})(?![A-Za-z0-9])"
    r"|Cronbach's\s*α|(?<![A-Za-z0-9])C\+\+|(?<![A-Za-z0-9])C#"
)

CAUSAL_STRONG_RE = re.compile(r"导致|引起|致使|使得|促使|造成|caused|leads to|results in|drives", re.IGNORECASE)
CAUSAL_WEAK_RE = re.compile(r"相关|有关|associated with|correlated with|linked to", re.IGNORECASE)


def configure_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def decode_bytes(raw: bytes) -> str:
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    raise UnicodeDecodeError("utf-8/gb18030", raw, 0, 1, "无法按 UTF-8 或 GB18030 解码文件。")


def read_text_safe(path: str) -> str:
    return decode_bytes(Path(path).read_bytes())


def normalize_token(token: str) -> str:
    return re.sub(r"\s+", "", token).replace("（", "(").replace("）", ")")


def _is_emoji_or_vs16(ch: str) -> bool:
    cp = ord(ch)
    return (0x1F000 <= cp <= 0x1FAFF) or (0x2600 <= cp <= 0x27BF) or cp == 0xFE0F


def _mask_with_spaces(text: str, regex: re.Pattern) -> str:
    """Replace matched spans with spaces while preserving newlines and character offsets."""
    return regex.sub(
        lambda m: "".join("\n" if c == "\n" else " " for c in m.group(0)),
        text,
    )


def _format_char_snippet(text: str, idx: int, radius: int = 8) -> str:
    start = max(0, idx - radius)
    end = min(len(text), idx + radius + 1)
    before = text[start:idx].replace("\n", "\\n")
    after = text[idx + 1 : end].replace("\n", "\\n")
    return f"{before}[U+{ord(text[idx]):04X}]{after}"


def check_integrity_hygiene(raw_text: str, mode: str = "academic") -> List[Dict[str, Any]]:
    """Detect zero-width chars, mid-text BOM, ZWJ, bidi overrides, and mixed-script homoglyphs.

    Zero-dependency implementation matching ai-low-low v2.5.0 contract:
    - Skips valid file-start UTF-8-SIG BOM (U+FEFF at idx == 0); flags any U+FEFF at idx > 0.
    - Strips fenced code blocks before scanning; strips LaTeX math before homoglyph check.
    - U+200D (ZWJ): strictly flagged in academic mode; exempt in general mode only when
      immediately flanked on both sides by Emoji/VS16 characters.
    - Mixed-script homoglyphs: any ASCII Latin + Cyrillic word is flagged; strict Greek
      confusables (ΑΒΕΖΗΙΚΜΝΟΡΤΥΧοιυ) are flagged only in >=3-char words containing >=2
      ASCII Latin letters (0 FP on 15 μm, 20 μL, ΔG, NF-κB, IκBα, Cronbach's α, αSyn, hν).
    """
    if not raw_text:
        return []

    alerts: List[Dict[str, Any]] = []
    prose = _mask_with_spaces(raw_text, FENCED_CODE_RE)

    for idx, ch in enumerate(prose):
        if ch in ZERO_WIDTH_CHARS:
            line_no = raw_text.count("\n", 0, idx) + 1
            cp_str = f"U+{ord(ch):04X}"
            alerts.append(
                {
                    "kind": "zero_width",
                    "codepoint": cp_str,
                    "line": line_no,
                    "offset": idx,
                    "snippet": _format_char_snippet(raw_text, idx),
                    "detail": f"检测到不可见/零宽控制符 {cp_str} ({ZERO_WIDTH_CHARS[ch]}, 第 {line_no} 行)",
                }
            )
        elif ch == "\ufeff":
            if idx > 0:
                line_no = raw_text.count("\n", 0, idx) + 1
                alerts.append(
                    {
                        "kind": "mid_text_bom",
                        "codepoint": "U+FEFF",
                        "line": line_no,
                        "offset": idx,
                        "snippet": _format_char_snippet(raw_text, idx),
                        "detail": f"检测到正文内部异常 BOM/零宽无断空格 U+FEFF (第 {line_no} 行)",
                    }
                )
        elif ch == "\u200d":
            emoji_exempt = (
                mode == "general"
                and idx > 0
                and idx + 1 < len(prose)
                and _is_emoji_or_vs16(prose[idx - 1])
                and _is_emoji_or_vs16(prose[idx + 1])
            )
            if not emoji_exempt:
                line_no = raw_text.count("\n", 0, idx) + 1
                alerts.append(
                    {
                        "kind": "zwj",
                        "codepoint": "U+200D",
                        "line": line_no,
                        "offset": idx,
                        "snippet": _format_char_snippet(raw_text, idx),
                        "detail": f"检测到零宽连字 U+200D (第 {line_no} 行)",
                    }
                )
        elif ch in BIDI_OVERRIDE_CHARS:
            line_no = raw_text.count("\n", 0, idx) + 1
            cp_str = f"U+{ord(ch):04X}"
            alerts.append(
                {
                    "kind": "bidi_override",
                    "codepoint": cp_str,
                    "line": line_no,
                    "offset": idx,
                    "snippet": _format_char_snippet(raw_text, idx),
                    "detail": f"检测到双向文本覆写控制符 {cp_str} (第 {line_no} 行)",
                }
            )

    homoglyph_surface = _mask_with_spaces(prose, INTEGRITY_MATH_RE)
    for m in MIXED_SCRIPT_WORD_RE.finditer(homoglyph_surface):
        word = m.group(0)
        ascii_count = sum(1 for c in word if ("A" <= c <= "Z") or ("a" <= c <= "z"))
        if ascii_count == 0:
            continue

        cyrillic_chars = [c for c in word if 0x0400 <= ord(c) <= 0x04FF]
        if cyrillic_chars:
            line_no = raw_text.count("\n", 0, m.start()) + 1
            cps = ",".join(dict.fromkeys(f"U+{ord(c):04X}" for c in cyrillic_chars))
            alerts.append(
                {
                    "kind": "homoglyph_cyrillic",
                    "codepoint": cps,
                    "line": line_no,
                    "offset": m.start(),
                    "token": word,
                    "snippet": word,
                    "detail": f"检测到拉丁词混排西里尔同形异义字「{word}」({cps}, 第 {line_no} 行)",
                }
            )
            continue

        greek_conf = [c for c in word if c in GREEK_CONFUSABLE]
        if greek_conf and len(word) >= 3 and ascii_count >= 2:
            line_no = raw_text.count("\n", 0, m.start()) + 1
            cps = ",".join(dict.fromkeys(f"U+{ord(c):04X}" for c in greek_conf))
            alerts.append(
                {
                    "kind": "homoglyph_greek",
                    "codepoint": cps,
                    "line": line_no,
                    "offset": m.start(),
                    "token": word,
                    "snippet": word,
                    "detail": f"检测到拉丁词混排希腊同形异义字「{word}」({cps}, 第 {line_no} 行)",
                }
            )

    return alerts


def parse_locked_terms(
    raw_items: Optional[List[str]] = None,
    terms_file: Optional[str] = None,
) -> List[str]:
    """Parse locked terms from comma-separated CLI strings and/or a UTF-8 terms file."""
    terms: List[str] = []
    for item in raw_items or []:
        for part in re.split(r"[,，;；]+", item):
            cleaned = part.strip()
            if cleaned:
                terms.append(cleaned)
    if terms_file:
        for line in read_text_safe(terms_file).splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                terms.append(s)
    return list(dict.fromkeys(terms))


def _term_present(term: str, text: str, text_ws_collapsed: str, text_no_ws: str) -> bool:
    if term in text:
        return True
    collapsed_term = re.sub(r"\s+", " ", term).strip()
    if collapsed_term and collapsed_term in text_ws_collapsed:
        return True
    if re.search(r"[\u4e00-\u9fff]", term):
        compact_term = re.sub(r"\s+", "", term)
        if compact_term and compact_term in text_no_ws:
            return True
    return False


def mask_spans(text: str, regex: re.Pattern, strip_trailing_punct: str = "") -> Tuple[str, Counter]:
    """Extract all matches into a Counter and replace spans with spaces to prevent double extraction."""
    found: Counter = Counter()
    chars = list(text)
    for m in regex.finditer(text):
        raw_tok = m.group(0)
        end = m.end()
        if strip_trailing_punct:
            trimmed = raw_tok.rstrip(strip_trailing_punct)
            end -= len(raw_tok) - len(trimmed)
            raw_tok = trimmed
        if not raw_tok:
            continue
        found[normalize_token(raw_tok)] += 1
        for i in range(m.start(), end):
            chars[i] = " "
    return "".join(chars), found


def extract_facts(raw_text: str) -> Dict[str, Any]:
    """Extract categorized factual anchors from text with span masking to avoid overlaps."""
    text = raw_text[1:] if raw_text.startswith("\ufeff") else raw_text
    placeholders = [m.group(0) for m in PLACEHOLDER_RE.finditer(text)]
    cleaned = PLACEHOLDER_RE.sub(" ", text)

    alerts = TRACKING_RE.findall(cleaned) + MALFORMED_DOI_RE.findall(cleaned)

    work, formulas = mask_spans(cleaned, FORMULA_RE)
    work, urls = mask_spans(work, URL_RE, strip_trailing_punct=".,;:!?)")
    work, dois = mask_spans(work, DOI_RE, strip_trailing_punct=".,;:!?)")
    dois_urls = urls + dois

    citations: Counter = Counter()
    for pat in CITATION_PATTERNS:
        work, c = mask_spans(work, pat)
        citations += c

    dates_versions: Counter = Counter()
    for pat in DATE_VERSION_PATTERNS:
        work, d = mask_spans(work, pat)
        dates_versions += d

    # Standalone 4-digit years like 2024 not covered above (ASCII digit boundaries for CJK adjacency)
    work, standalone_years = mask_spans(work, re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)"))
    dates_versions += standalone_years

    # Extract technical acronyms before numbers so GPT-4 / RAG-2 stay as terms, not loose '4'
    terms: Counter = Counter()
    for m in TERM_RE.finditer(work):
        terms[m.group(0)] += 1
    work_no_terms = TERM_RE.sub(" ", work)

    # Strip pure structural list indices (e.g., '1. ', '2、', '（1）') before extracting factual numbers
    work_no_list = LIST_INDEX_LINE_RE.sub(" ", work_no_terms)
    work_no_list = INLINE_LIST_INDEX_RE.sub(" ", work_no_list)

    numbers_units: Counter = Counter()
    for m in NUMBER_UNIT_RE.finditer(work_no_list):
        numbers_units[normalize_token(m.group(0))] += 1

    return {
        "placeholders": placeholders,
        "citation_alerts": alerts,
        "categories": {
            "numbers_units": numbers_units,
            "dates_versions": dates_versions,
            "citations": citations,
            "dois_urls": dois_urls,
            "formulas": formulas,
            "terms_acronyms": terms,
        },
        "causal_strong_count": len(CAUSAL_STRONG_RE.findall(cleaned)),
        "causal_weak_count": len(CAUSAL_WEAK_RE.findall(cleaned)),
    }


def diff_counters(
    before: Counter,
    after: Counter,
    author: Optional[Counter] = None,
    set_based: bool = False,
) -> Tuple[List[str], List[str], List[str]]:
    """Diff fact counters returning (missing, unauthorized_added, authorized_added)."""
    missing: List[str] = []
    unauthorized_added: List[str] = []
    authorized_added: List[str] = []
    author_c = author or Counter()

    if set_based:
        b_keys = set(before.keys())
        a_keys = set(after.keys())
        af_keys = set(author_c.keys())
        missing = sorted(b_keys - a_keys)
        new_keys = a_keys - b_keys
        authorized_added = sorted(new_keys & af_keys)
        unauthorized_added = sorted(new_keys - af_keys)
        return missing, unauthorized_added, authorized_added

    for k, cnt in before.items():
        diff = cnt - after.get(k, 0)
        if diff > 0:
            missing.extend([k] * diff)

    for k, cnt in after.items():
        excess = cnt - before.get(k, 0)
        if excess > 0:
            allowed_extra = author_c.get(k, 0)
            auth_n = min(excess, allowed_extra)
            unauth_n = excess - auth_n
            if auth_n > 0:
                authorized_added.extend([k] * auth_n)
            if unauth_n > 0:
                unauthorized_added.extend([k] * unauth_n)

    return sorted(missing), sorted(unauthorized_added), sorted(authorized_added)


def compare_facts(
    before_text: str,
    after_text: str,
    strict: bool = False,
    author_facts_text: Optional[str] = None,
    locked_terms: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Compare extracted facts, integrity hygiene, and locked terms between before and after texts."""
    before_integrity = check_integrity_hygiene(before_text, mode="academic")
    after_integrity = check_integrity_hygiene(after_text, mode="academic")

    b = extract_facts(before_text)
    a = extract_facts(after_text)
    af = extract_facts(author_facts_text) if author_facts_text else None

    diffs: Dict[str, Dict[str, Any]] = {}
    authorized_additions: Dict[str, List[str]] = {}
    total_missing = 0
    total_added = 0
    total_authorized = 0

    for cat in b["categories"]:
        use_set = cat in ("terms_acronyms", "citations")
        af_cat = af["categories"][cat] if af else None
        missing, added, auth_added = diff_counters(
            b["categories"][cat], a["categories"][cat], author=af_cat, set_based=use_set
        )
        diffs[cat] = {"missing": missing, "added": added}
        if auth_added:
            authorized_additions[cat] = auth_added
        total_missing += len(missing)
        total_added += len(added)
        total_authorized += len(auth_added)

    normalized_locked = list(dict.fromkeys(t.strip() for t in (locked_terms or []) if t and t.strip()))
    locked_in_before: List[str] = []
    locked_matched: List[str] = []
    locked_missing: List[str] = []
    if normalized_locked:
        b_src = before_text[1:] if before_text.startswith("\ufeff") else before_text
        a_src = after_text[1:] if after_text.startswith("\ufeff") else after_text
        b_clean = PLACEHOLDER_RE.sub(" ", b_src)
        a_clean = PLACEHOLDER_RE.sub(" ", a_src)
        b_ws = re.sub(r"\s+", " ", b_clean)
        a_ws = re.sub(r"\s+", " ", a_clean)
        b_compact = re.sub(r"\s+", "", b_clean)
        a_compact = re.sub(r"\s+", "", a_clean)
        for term in normalized_locked:
            if _term_present(term, b_clean, b_ws, b_compact):
                locked_in_before.append(term)
                if _term_present(term, a_clean, a_ws, a_compact):
                    locked_matched.append(term)
                else:
                    locked_missing.append(term)
        locked_missing.sort()
        total_missing += len(locked_missing)

    diffs["locked_terms_zh"] = {
        "missing": locked_missing,
        "added": [],
        "checked": len(locked_in_before),
        "matched": len(locked_matched),
    }

    warnings: List[str] = []
    if a["causal_strong_count"] < b["causal_strong_count"] and a["causal_weak_count"] > b["causal_weak_count"]:
        warnings.append(
            f"检测到潜在因果方向弱化：强因果词 {b['causal_strong_count']}->{a['causal_strong_count']}，"
            f"仅相关表述 {b['causal_weak_count']}->{a['causal_weak_count']}，请人工核对因果方向是否被篡改。"
        )
    if b["citation_alerts"]:
        warnings.append(f"原文包含可疑引文/追踪参数（建议提交前核验或清除）：{', '.join(b['citation_alerts'])}")
    if before_integrity and not after_integrity:
        warnings.append(
            f"原稿检测到 {len(before_integrity)} 处隐形字符/同形异义字异常（改后已清零），"
            "建议先将原稿粘贴为纯文本清理隐藏字符，避免残留异常编码污染送审文件。"
        )
    if strict and a["placeholders"]:
        warnings.append(f"--strict 模式：改后仍存在 {len(a['placeholders'])} 处未回填的 [待作者补充：...] 占位符。")

    has_fail = (
        total_missing > 0
        or total_added > 0
        or len(a["citation_alerts"]) > 0
        or len(after_integrity) > 0
        or (strict and len(a["placeholders"]) > 0)
    )

    return {
        "status": "FAIL" if has_fail else ("WARN" if warnings else "PASS"),
        "total_missing": total_missing,
        "total_added": total_added,
        "total_authorized_added": total_authorized,
        "authorized_additions": authorized_additions,
        "after_citation_alerts": a["citation_alerts"],
        "integrity_alerts": {
            "before": before_integrity,
            "after": after_integrity,
        },
        "locked_terms_summary": {
            "provided": len(normalized_locked),
            "checked": len(locked_in_before),
            "matched": len(locked_matched),
            "missing": len(locked_missing),
        },
        "placeholders_count": len(a["placeholders"]),
        "placeholders": a["placeholders"],
        "diffs": diffs,
        "warnings": warnings,
    }


def print_text_diff(res: Dict[str, Any]) -> None:
    labels = {
        "numbers_units": "数字与单位",
        "dates_versions": "日期/年份/版本",
        "citations": "引文标注",
        "dois_urls": "DOI 与 URL",
        "formulas": "数学公式",
        "terms_acronyms": "英文术语与缩写",
    }
    print("=" * 64)
    print(f"ai-low-low 确定性事实守卫核对结果: [{res['status']}]")
    print("=" * 64)
    for cat, title in labels.items():
        d = res["diffs"][cat]
        auth = res.get("authorized_additions", {}).get(cat, [])
        if not d["missing"] and not d["added"]:
            suffix = f"（含授权回填: {', '.join(auth)}）" if auth else ""
            print(f"[PASS] {title}: 全部保留，无未授权新增{suffix}")
        else:
            print(f"[FAIL] {title}:")
            if d["missing"]:
                print(f"       丢失/被改写: {', '.join(d['missing'])}")
            if d["added"]:
                print(f"       疑似未授权新增: {', '.join(d['added'])}")
            if auth:
                print(f"       已授权回填: {', '.join(auth)}")

    lt_sum = res.get("locked_terms_summary") or {}
    lt_diff = res["diffs"].get("locked_terms_zh") or {"missing": [], "added": []}
    if lt_sum.get("provided", 0) > 0 or lt_diff.get("missing"):
        checked = lt_sum.get("checked", lt_diff.get("checked", 0))
        matched = lt_sum.get("matched", lt_diff.get("matched", 0))
        provided = lt_sum.get("provided", checked)
        if not lt_diff.get("missing"):
            if checked == 0:
                print(f"[PASS] 锁定术语 (中文/自定义): 原稿未命中待锁定术语（共提供 {provided} 项，核验 0 项）")
            else:
                print(f"[PASS] 锁定术语 (中文/自定义): 全部保留（匹配 {matched}/{checked} 项，共提供 {provided} 项）")
        else:
            print(f"[FAIL] 锁定术语 (中文/自定义): 匹配 {matched}/{checked} 项（共提供 {provided} 项）")
            print(f"       丢失/被改写: {', '.join(lt_diff['missing'])}")

    ia = res.get("integrity_alerts") or {"before": [], "after": []}
    ia_before = ia.get("before") or []
    ia_after = ia.get("after") or []
    if ia_after:
        print(
            f"[FAIL] 完整性卫生检查 (隐形字符/同形异义字): 改后检测到 {len(ia_after)} 处异常"
            "（严禁用于绕过检测，亦须排查 PDF/网页复制带入的隐藏编码）:"
        )
        for item in ia_after[:10]:
            print(f"       - {item['detail']} | 片段: {item.get('snippet', '')}")
        if len(ia_after) > 10:
            print(f"       - ... 其余 {len(ia_after) - 10} 处略")
        if ia_before:
            print(f"       [INFO] 原稿同时包含 {len(ia_before)} 处隐藏字符/同形字，请先转为纯文本清理。")
    elif ia_before:
        print(
            f"[WARN] 完整性卫生检查 (隐形字符/同形异义字): 改后干净，原稿检测到 {len(ia_before)} 处异常"
            "（建议先粘贴为纯文本清理原稿隐藏字符）:"
        )
        for item in ia_before[:5]:
            print(f"       - {item['detail']} | 片段: {item.get('snippet', '')}")
        if len(ia_before) > 5:
            print(f"       - ... 其余 {len(ia_before) - 5} 处略")
    else:
        print("[PASS] 完整性卫生检查 (隐形字符/同形异义字): 改前/改后均未检出异常编码")

    if res["after_citation_alerts"]:
        print(f"[FAIL] 改后仍含可疑引文/追踪参数: {', '.join(res['after_citation_alerts'])}")
    if res["placeholders_count"]:
        print(f"[INFO] 检测到 {res['placeholders_count']} 处 [待作者补充：...] 占位符（定稿前须由作者回填）：")
        for ph in res["placeholders"]:
            print(f"       - {ph}")
    for w in res["warnings"]:
        print(f"[WARN] {w}")
    print("-" * 64)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="fact_diff.py",
        description="ai-low-low v2.5 改前/改后事实锚点、锁定术语与编码卫生自动化比对工具",
    )
    parser.add_argument("before", help="改前文本路径")
    parser.add_argument("after", help="改后文本路径")
    parser.add_argument("--author-facts", help="作者前置提供的真实素材文本路径（用于核验人机协同回填事实）")
    parser.add_argument(
        "--locked-terms",
        action="append",
        default=[],
        help="需锁定的中文/自定义专业术语（支持逗号分隔或多次传参，如 --locked-terms 检索增强生成技术,课程智能体平台）",
    )
    parser.add_argument(
        "--terms-file",
        help="需锁定的专业术语文件路径（UTF-8，每行一条，支持 # 注释与空行）",
    )
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式")
    parser.add_argument("--strict", action="store_true", help="严格验收模式：若仍残留未替换的 [待作者补充：...] 也判 FAIL")
    args = parser.parse_args(argv)

    try:
        before_text = read_text_safe(args.before)
        after_text = read_text_safe(args.after)
        author_text = read_text_safe(args.author_facts) if args.author_facts else None
        locked_terms = parse_locked_terms(args.locked_terms, args.terms_file)
        res = compare_facts(
            before_text,
            after_text,
            strict=args.strict,
            author_facts_text=author_text,
            locked_terms=locked_terms,
        )
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        else:
            print_text_diff(res)
        return 1 if res["status"] == "FAIL" else 0
    except (OSError, UnicodeDecodeError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    configure_stdio()
    sys.exit(main())
