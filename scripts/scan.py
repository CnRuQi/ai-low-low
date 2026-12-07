#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ai-low-low 确定性双语扫描脚本 (v2.5.0)
======================================
读取 assets/rules_zh.json 与 assets/rules_en.json（单一数据源），统计文本的
AI 写作痕迹指标（只统计、不改写），输出 PASS / WARN / FAIL、编码完整性告警、
Top-N 高风险段落索引、噪声预算诊断提示与修改建议；--compare 模式支持字数一致性、
连续重合片段（--dual-reduce）与双降分阶段守门（--stage ai-first/plagiarism-pass/full）。
零依赖：仅使用 Python 3.8+ 标准库。

用法:
    python scripts/scan.py 待检文本.txt
    python scripts/scan.py -v 待检文本.txt --mode academic --register undergrad --json
    python scripts/scan.py 待检文本.txt --mode academic --terms-file terms.txt
    python scripts/scan.py --compare before.txt after.txt --mode academic
    python scripts/scan.py --compare before.txt after.txt --mode academic --dual-reduce --stage ai-first
    python scripts/scan.py --compare before.txt after.txt --mode academic --dual-reduce --stage plagiarism-pass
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
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple


DEFAULT_RULES_DIR = Path(__file__).resolve().parent.parent / "assets"
TAG = {"PASS": "[PASS]", "WARN": "[WARN]", "FAIL": "[FAIL]"}
ABBREV_RE = re.compile(
    r"\b(?:e\.g|i\.e|et al|Dr|Mr|Ms|Mrs|Prof|Fig|Figs|Eq|Eqs|vs|No|Vol|pp|p|cf|ca|approx|Inc|Ltd|Co)\.",
    re.IGNORECASE,
)
PLACEHOLDER_RE = re.compile(
    r"[（(]\s*\[(?:待作者补充|TODO)\s*[：:][^\]]*\]\s*[)）]|\[(?:待作者补充|TODO)\s*[：:][^\]]*\]"
)

# Plain-text Word/WPS headings & captions (only applied to short lines without sentence-ending punctuation)
PLAIN_CHAPTER_RE = re.compile(r"^第[一二三四五六七八九十百\d]+[章节篇部分](?:\s+\S.*)?$")
PLAIN_DOTTED_HEADING_RE = re.compile(r"^\d+(?:\.\d+){1,4}(?:\s+|(?=[\u4e00-\u9fff]))\S.*$")
PLAIN_NUM_CHAPTER_RE = re.compile(r"^\d{1,2}\s+[\u4e00-\u9fffA-Za-z][^.\n]*(?:\s+[^.\n]+){0,4}$")
PLAIN_CAPTION_RE = re.compile(
    r"^(?:(?:图|表|代码|算法|清单)\s*\d+(?:[.-]\d+)*(?:\s+|(?=[\u4e00-\u9fff]))|(?:Fig\.?|Figure|Table|Listing|Algorithm)\s*\d+(?:[.-]\d+)*\s+)\S.*$",
    re.IGNORECASE,
)
PLAIN_STANDALONE_TITLE_RE = re.compile(
    r"^(?:摘\s*要|Abstract|目\s*录|致\s*谢|谢\s*辞|附\s*录|结\s*论|参考文献|References|Bibliography|Works Cited)\s*$",
    re.IGNORECASE,
)
BACKMATTER_HEADING_RE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:致\s*谢|谢\s*辞|附\s*录(?:\s*[A-Za-z0-9一二三四五六七八九十])?|攻读[^\n]{0,16}(?:期间|成果)|发表[^\n]{0,10}论文|作者简介|Acknowledg(?:e)?ments?|Appendix(?:\s+[A-Z0-9])?)\b",
    re.IGNORECASE,
)
BODY_CHAPTER_AFTER_REF_RE = re.compile(
    r"^\s*(?:第[一二三四五六七八九十百\d]+章(?:\s+|$)|\d+(?:\.\d+){1,3}(?:\s+|(?=[\u4e00-\u9fff]))\S|#{1,2}\s+(?!致\s*谢|谢\s*辞|附\s*录|攻读|发表|作者简介|Acknowledg|Appendix)\S)",
    re.IGNORECASE,
)
REF_ENTRY_LINE_RE = re.compile(
    r"^\s*(?:\[\d+\]|\d{1,3}[.、\s]+[\u4e00-\u9fffA-Za-z])|\[[JMCDNRSP](?:/OL)?\]|(?:19|20)\d{2}\b|https?://|10\.\d{4,9}/",
    re.IGNORECASE,
)
LIST_ITEM_RE = re.compile(r"^\s*(?:[-*+]\s+|\d+[.、)）]\s*)")
TERMINAL_PUNCT_RE = re.compile(r"[。！？.!?][\*\"”’」』)）]*\s*$")

# v2.5.0 Encoding Integrity Hygiene constants (zero-width, bidi overrides, mixed-script homoglyphs)
ZERO_WIDTH_CHARS: Set[str] = {"\u200b", "\u200c", "\u2060", "\u00ad", "\u180e"}
BIDI_OVERRIDE_CHARS: Set[str] = (
    {chr(cp) for cp in range(0x202A, 0x202F)}
    | {chr(cp) for cp in range(0x2066, 0x206A)}
    | {"\u200e", "\u200f"}
)
GREEK_CONFUSABLE: Set[str] = set("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧοιυ")
HOMOGLYPH_TOKEN_RE = re.compile(r"[A-Za-z\u0370-\u03FF\u0400-\u04FF]{2,}")
FENCED_CODE_RE = re.compile(r"```[\s\S]*?```|~~~[\s\S]*?~~~")
LATEX_BLOCK_RE = re.compile(r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]")
LATEX_INLINE_RE = re.compile(r"(?<!\\)\$[^$\n]{1,120}\$")
STANDALONE_DAN_RE = re.compile(r"(?<![不非无岂唯只])但(?!是|凡|愿|见|求|使)")
AUTHOR_CUE_RE = re.compile(r"(?:等人|团队|学者|研究组|综述)")
VERDICT_RANK: Dict[str, int] = {"PASS": 0, "WARN": 1, "FAIL": 2}
DEFAULT_NATURAL_COHESION_ZH: List[str] = [
    "因为", "所以", "由于", "因此", "因而", "但是", "不过", "然而", "虽然", "尽管",
    "如果", "假如", "要是", "只要", "只有", "除非", "即使", "哪怕", "同时", "此外",
    "另外", "并且", "而且", "或者", "而是", "其中", "于是", "从而", "进而", "可见",
    "换言之", "相比之下", "相较于", "反之", "相反",
]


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
    """Remove References / 参考文献 section without truncating on TOC entries or leaking before 致谢/附录."""
    lines = text.splitlines()
    total = len(lines)
    if total < 2:
        return text
    ref_heading = re.compile(
        r"^\s*(?:#{1,6}\s*)?(?:参考文献|References|Bibliography|Works Cited)\s*[:：]?\s*$",
        re.IGNORECASE,
    )
    for idx in range(total - 1, 0, -1):
        if not ref_heading.match(lines[idx]):
            continue
        tail_lines = lines[idx + 1 :]
        # Skip TOC entries followed by real body chapters
        if any(BODY_CHAPTER_AFTER_REF_RE.match(ln) for ln in tail_lines):
            continue
        # If backmatter (致谢/附录) follows References, strip only the References block
        end_idx = total
        for offset, ln in enumerate(tail_lines):
            if BACKMATTER_HEADING_RE.match(ln):
                end_idx = idx + 1 + offset
                break
        ref_block = [ln for ln in lines[idx + 1 : end_idx] if ln.strip()]
        # For references appearing in the first 40% (e.g., short draft + long bibliography), verify ref-like entries
        if idx < int(total * 0.40) and not any(REF_ENTRY_LINE_RE.search(ln) for ln in ref_block[:5]):
            continue
        kept = lines[:idx] + lines[end_idx:]
        return "\n".join(kept)
    return text


def _is_plain_heading_or_caption(s: str) -> bool:
    """Detect plain-text Word/WPS section headings and figure/table/code captions safely."""
    if len(s) > 45 or any(ch in s for ch in "。！？；"):
        return False
    if PLAIN_STANDALONE_TITLE_RE.match(s):
        return True
    if PLAIN_CHAPTER_RE.match(s):
        return True
    if PLAIN_DOTTED_HEADING_RE.match(s):
        return True
    if PLAIN_CAPTION_RE.match(s):
        return True
    if len(s) <= 30 and not any(ch in s for ch in "，,：:") and PLAIN_NUM_CHAPTER_RE.match(s):
        return True
    return False


def _is_emoji_zwj_neighbor(ch: str) -> bool:
    """Return True if ch is an Emoji/pictograph/variation selector legitimately joined by U+200D."""
    cp = ord(ch)
    return (
        0x1F000 <= cp <= 0x1FAFF
        or 0x2600 <= cp <= 0x27BF
        or 0x2300 <= cp <= 0x23FF
        or 0x2B00 <= cp <= 0x2BFF
        or cp in (0xFE0E, 0xFE0F, 0x20E3)
    )


def _mask_same_len(pattern: re.Pattern, text: str) -> str:
    return pattern.sub(lambda m: " " * len(m.group(0)), text)


def check_integrity_hygiene(
    raw_text: str,
    mode: str = "general",
    *,
    allow_leading_bom: bool = True,
) -> List[Dict[str, Any]]:
    """Detect zero-width chars, soft hyphens, bidi overrides, mid-text BOM, and mixed-script homoglyphs.

    Runs BEFORE strip_non_prose:
    - Skips legitimate file-start UTF-8 BOM (U+FEFF at idx == 0 when allow_leading_bom=True), flags any idx > 0.
    - U+200D (ZWJ): strict in academic mode; exempt between Emoji/VS16 chars in general mode.
    - Strips fenced code blocks and LaTeX math ($...$/$$...$$/\\[...\\]) before homoglyph checking so
      STEM Greek symbols (15 μm, 20 μL, ΔG, NF-κB, IκBα, Cronbach's α, αSyn, hν) produce 0 false positives.
    """
    if not raw_text:
        return []
    alerts: List[Dict[str, Any]] = []
    n = len(raw_text)
    for idx, ch in enumerate(raw_text):
        if ch in ZERO_WIDTH_CHARS:
            cp = f"U+{ord(ch):04X}"
            alerts.append(
                {
                    "kind": "zero_width",
                    "codepoint": cp,
                    "index": idx,
                    "token": repr(ch),
                    "detail": f"零宽/不可见字符 {cp}",
                }
            )
        elif ch == "\ufeff":
            if idx > 0 or not allow_leading_bom:
                alerts.append(
                    {
                        "kind": "mid_text_bom",
                        "codepoint": "U+FEFF",
                        "index": idx,
                        "token": repr(ch),
                        "detail": "正文残留 BOM U+FEFF",
                    }
                )
        elif ch == "\u200d":
            is_emoji_zwj = (
                mode == "general"
                and 0 < idx < n - 1
                and _is_emoji_zwj_neighbor(raw_text[idx - 1])
                and _is_emoji_zwj_neighbor(raw_text[idx + 1])
            )
            if not is_emoji_zwj:
                alerts.append(
                    {
                        "kind": "zwj",
                        "codepoint": "U+200D",
                        "index": idx,
                        "token": repr(ch),
                        "detail": "非豁免零宽连字 U+200D",
                    }
                )
        elif ch in BIDI_OVERRIDE_CHARS:
            cp = f"U+{ord(ch):04X}"
            alerts.append(
                {
                    "kind": "bidi_override",
                    "codepoint": cp,
                    "index": idx,
                    "token": repr(ch),
                    "detail": f"双向控制符 {cp}",
                }
            )

    homoglyph_src = _mask_same_len(FENCED_CODE_RE, raw_text)
    homoglyph_src = _mask_same_len(LATEX_BLOCK_RE, homoglyph_src)
    homoglyph_src = _mask_same_len(LATEX_INLINE_RE, homoglyph_src)
    for m in HOMOGLYPH_TOKEN_RE.finditer(homoglyph_src):
        tok = m.group(0)
        latin_cnt = sum(1 for c in tok if ("A" <= c <= "Z") or ("a" <= c <= "z"))
        if latin_cnt == 0:
            continue
        cyr_chars = [c for c in tok if "\u0400" <= c <= "\u04ff"]
        if cyr_chars:
            cps = ", ".join(f"U+{ord(c):04X}" for c in cyr_chars[:3])
            alerts.append(
                {
                    "kind": "homoglyph_cyrillic",
                    "codepoint": f"U+{ord(cyr_chars[0]):04X}",
                    "index": m.start(),
                    "token": tok,
                    "detail": f"拉丁词混入西里尔字符「{tok}」({cps})",
                }
            )
        greek_conf = [c for c in tok if c in GREEK_CONFUSABLE]
        if greek_conf and len(tok) >= 3 and latin_cnt >= 2:
            cps = ", ".join(f"U+{ord(c):04X}" for c in greek_conf[:3])
            alerts.append(
                {
                    "kind": "homoglyph_greek",
                    "codepoint": f"U+{ord(greek_conf[0]):04X}",
                    "index": m.start(),
                    "token": tok,
                    "detail": f"拉丁词混入希腊同形字符「{tok}」({cps})",
                }
            )
    return alerts


def _summarize_integrity_alerts(alerts: List[Dict[str, Any]], lang: str = "zh") -> str:
    if not alerts:
        return ""
    counts: Counter = Counter(a["kind"] for a in alerts)
    if lang == "zh":
        labels = {
            "zero_width": "零宽/不可见字符",
            "mid_text_bom": "正文残留BOM",
            "zwj": "零宽连字U+200D",
            "bidi_override": "双向控制符",
            "homoglyph_cyrillic": "西里尔同形字",
            "homoglyph_greek": "希腊同形字",
        }
    else:
        labels = {
            "zero_width": "zero-width/invisible",
            "mid_text_bom": "mid-text BOM",
            "zwj": "ZWJ U+200D",
            "bidi_override": "bidi override",
            "homoglyph_cyrillic": "Cyrillic homoglyph",
            "homoglyph_greek": "Greek homoglyph",
        }
    parts = [f"{labels.get(k, k)} x{counts[k]}" for k in labels if counts.get(k)]
    return ", ".join(parts)


def count_lexicon_non_overlapping(words: List[str], text: str) -> int:
    """Count longest-first non-overlapping occurrences of lexicon strings in text."""
    cleaned = sorted({w for w in words if w}, key=len, reverse=True)
    if not cleaned or not text:
        return 0
    pat = "|".join(re.escape(w) for w in cleaned)
    return len(re.findall(pat, text))


def mask_locked_terms(text: str, ignore_terms: Optional[List[str]]) -> str:
    """Replace locked domain terms with neutral placeholders before lexicon/buzzword scanning."""
    if not ignore_terms or not text:
        return text
    cleaned = sorted({t.strip() for t in ignore_terms if t and t.strip()}, key=len, reverse=True)
    if not cleaned:
        return text
    out = text
    for idx, term in enumerate(cleaned):
        out = out.replace(term, f" __LOCKEDTERM{idx}__ ")
    return out


def strip_non_prose(text: str) -> Tuple[str, str]:
    """Strip code blocks, references, tables, math, placeholders, URLs, and headings.

    Returns (prose_with_emphasis, clean_prose).
    """
    if text.startswith("\ufeff"):
        text = text[1:]
    no_code = re.sub(r"```[\s\S]*?```|~~~[\s\S]*?~~~", "\n", text)
    no_refs = strip_references_tail(no_code)
    no_math = re.sub(r"\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]", "\n", no_refs)
    no_math = re.sub(r"(?<!\\)\$[^$\n]{1,120}\$", " ", no_math)
    no_ph = PLACEHOLDER_RE.sub(" ", no_math)

    kept_lines: List[str] = []
    table_sep = re.compile(r"^\s*\|?[\s:-]+\|[\s|:-]*$")
    hr_re = re.compile(r"^\s*(?:---+|===+|\*\*\*+)\s*$")
    heading_re = re.compile(r"^\s*#{1,6}\s+.*$")
    for line in no_ph.splitlines():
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
        if _is_plain_heading_or_caption(s):
            continue
        kept_lines.append(line)

    prose = "\n".join(kept_lines)
    prose = re.sub(r"!\[[^\]]*\]\([^)]+\)", " ", prose)
    prose = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", prose)
    prose = re.sub(r"https?://[^\s)）>\u4e00-\u9fff，。；：、！？「」『』【】]+", " ", prose)
    prose = re.sub(r"`[^`\n]+`", " ", prose)
    prose = re.sub(r"[ \t]+", " ", prose)
    prose = re.sub(r"\n{3,}", "\n\n", prose).strip()

    clean = re.sub(r"\*\*([^*]+)\*\*", r"\1", prose)
    clean = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", clean)
    return prose, clean


def split_paragraphs(text: str) -> Tuple[List[str], str]:
    """Split text into paragraphs, handling blank-line, pure single-newline, and mixed Word exports."""
    blocks = [p.strip() for p in re.split(r"\n\s*\n+", text) if p.strip()]
    if len(blocks) <= 1:
        lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
        if len(lines) >= 2:
            return lines, "single_newline_fallback"
        return blocks, "blank_line"

    expanded = False
    out: List[str] = []
    for blk in blocks:
        sublines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if len(sublines) < 2:
            out.append(blk)
            continue
        # Preserve Markdown bullet / numbered list stacks as a single block
        list_count = sum(1 for ln in sublines if LIST_ITEM_RE.match(ln))
        if list_count * 2 >= len(sublines):
            out.append(blk)
            continue
        term_lines = [ln for ln in sublines if TERMINAL_PUNCT_RE.search(ln)]
        avg_term_len = statistics.mean(len(re.sub(r"\s", "", ln)) for ln in term_lines) if term_lines else 0.0
        if len(term_lines) >= 2 and (len(term_lines) / len(sublines) >= 0.6 or avg_term_len >= 30.0):
            out.extend(sublines)
            expanded = True
        else:
            out.append(blk)
    return out, ("mixed_single_newline" if expanded else "blank_line")


def split_sentences_zh(text: str) -> List[str]:
    """Split Chinese text by sentence-ending punctuation (。！？) and newlines, keeping ； inside sentences."""
    parts = re.split(r"[。！？\n]+", text)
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


def _extract_subject_token_zh(sentence: str, start_re: re.Pattern) -> str:
    s = sentence.lstrip("“\"「（( ")
    m = start_re.match(s)
    if m:
        return m.group(1)
    m2 = re.match(
        r"^([\u4e00-\u9fff]{2,4})(?:在|对|通过|采用|基于|利用|使用|为|是|将|把|可以|能够|会|由|负责|用于|支持|提供|完成|实现|处理|承接|界定|确定|刻画|覆盖|围绕)",
        s,
    )
    if m2:
        return m2.group(1)
    return ""


def count_repeated_starts_zh(sentences: List[str], start_re: re.Pattern) -> int:
    """Count clusters where 3+ consecutive sentences share the same opening subject/prefix."""
    if len(sentences) < 3:
        return 0
    keys: List[str] = []
    for s in sentences:
        tok = _extract_subject_token_zh(s, start_re)
        if tok:
            keys.append(tok)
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


def analyze_para_repeated_subjects_zh(
    paragraphs: List[str], start_re: re.Pattern
) -> Tuple[int, int, Dict[int, Tuple[str, int]]]:
    """Detect paragraphs where the same opening subject is overused (>=3 times & >=50% sentences)."""
    flagged = 0
    eligible = 0
    details: Dict[int, Tuple[str, int]] = {}
    for idx, p in enumerate(paragraphs):
        sents = split_sentences_zh(p)
        if len(sents) < 3:
            continue
        eligible += 1
        counts: Counter = Counter()
        for s in sents:
            tok = _extract_subject_token_zh(s, start_re)
            if tok:
                counts[tok] += 1
        if counts:
            top_tok, top_cnt = counts.most_common(1)[0]
            if top_cnt >= 3 and top_cnt / len(sents) >= 0.5:
                flagged += 1
                details[idx] = (top_tok, top_cnt)
    return flagged, eligible, details


PARALLEL_HEAD_NOUN_RE = re.compile(
    r"(?:链路|模块|阶段|层面|维度|方面|机制|策略|接口|页面|功能|设计|服务|角色|引擎|场景|环节|任务|路径)"
)
SYM_SEMI_HEAD_RE = re.compile(
    r"^(?:在)?[\u4e00-\u9fff]{1,4}(?:方面|层面|维度|阶段|环节|[上侧端])[，,]"
)
PARALLEL_LEAD_RE = re.compile(r"^(?:能够|可以|通过|基于|围绕|聚焦|针对|依托|借助|既|不仅)")
PARALLEL_END_HEAD_RE = re.compile(r"^[\u4e00-\u9fff]{1,4}(?:端|侧)")


def detect_parallelism_in_para_zh(para: str) -> List[str]:
    """Detect semicolon chains, symmetrical clauses, and consecutive parallel sentence structures."""
    hits: List[str] = []
    sents = split_sentences_zh(para)
    for s in sents:
        if s.count("；") >= 2:
            hits.append(f"多分号排比({s[:24]})")
        elif s.count("；") == 1:
            left, right = s.split("；", 1)
            # Match symmetrical framing heads like '方法上，……；应用上，……' at clause starts
            left_head = re.split(r"[：:]", left, maxsplit=1)[-1].strip()
            if SYM_SEMI_HEAD_RE.match(left_head) and SYM_SEMI_HEAD_RE.match(right.strip()):
                hits.append(f"分号对称({s[:24]})")
        # 3+ identical clause leads separated by commas within one sentence (e.g. 能够…，能够…，能够…)
        clauses = [c.strip() for c in re.split(r"[，,；]+", s) if len(c.strip()) >= 4]
        if len(clauses) >= 3:
            lead_counts: Counter = Counter()
            for c in clauses:
                m = PARALLEL_LEAD_RE.match(c)
                if m:
                    lead_counts[m.group(0)] += 1
            if lead_counts and lead_counts.most_common(1)[0][1] >= 3:
                tok = lead_counts.most_common(1)[0][0]
                hits.append(f"句内排比({tok}x{lead_counts[tok]})")

    if len(sents) >= 3:
        heads = [re.sub(r"^[\W_]+", "", x)[:10] for x in sents]
        matched_struct = False
        for i in range(len(heads) - 2):
            m0 = set(PARALLEL_HEAD_NOUN_RE.findall(heads[i]))
            m1 = set(PARALLEL_HEAD_NOUN_RE.findall(heads[i + 1]))
            m2 = set(PARALLEL_HEAD_NOUN_RE.findall(heads[i + 2]))
            shared = m0 & m1 & m2
            if shared:
                hits.append(f"同构排比({next(iter(shared))})")
                matched_struct = True
                break
        if not matched_struct:
            end_sufs: List[str] = []
            for x in sents:
                em = PARALLEL_END_HEAD_RE.match(x.lstrip("“\"「（( "))
                end_sufs.append(em.group(0)[-1] if em else "")
            for i in range(len(end_sufs) - 2):
                if end_sufs[i] and end_sufs[i] == end_sufs[i + 1] == end_sufs[i + 2]:
                    hits.append(f"同构排比({end_sufs[i]})")
                    break
    return hits


def analyze_overlong_paragraphs_zh(
    paragraphs: List[str], limits: Dict[str, Any]
) -> Tuple[int, int, Dict[int, int]]:
    """Identify overlong dense prose paragraphs (>240 chars; severe >=280 chars)."""
    overlong_lim = int(limits.get("overlong_para_chars", 240))
    severe_lim = int(limits.get("overlong_para_severe_chars", 280))
    overlong_n = 0
    severe_n = 0
    overlong_map: Dict[int, int] = {}
    for idx, p in enumerate(paragraphs):
        clen = len(re.sub(r"\s", "", p))
        if clen > overlong_lim:
            overlong_n += 1
            overlong_map[idx] = clen
            if clen >= severe_lim:
                severe_n += 1
    return overlong_n, severe_n, overlong_map


def detect_implicit_topic_enum_in_para_zh(
    para: str, implicit_re: re.Pattern, chapter_re: re.Pattern
) -> Tuple[bool, int]:
    """Detect non-numeral A/B/C topic-list preview openers and >=4 chapter roll-calls in one paragraph."""
    sents = split_sentences_zh(para)
    has_opener = len(sents) >= 3 and bool(implicit_re.search(sents[0]))
    distinct_chapters = len(set(chapter_re.findall(para)))
    return has_opener, distinct_chapters


def detect_lit_rollcall_in_para_zh(para: str, cit_re: re.Pattern) -> Tuple[bool, int, int]:
    """Detect dense multi-author literature roll-calls crammed into a single paragraph (v2.5)."""
    etals = para.count("等人")
    cues = len(AUTHOR_CUE_RE.findall(para))
    cit_cluster_re = re.compile(rf"(?:{cit_re.pattern})(?:\s*(?:{cit_re.pattern}))*")
    cits_total = len(cit_re.findall(para))
    clusters_total = len(cit_cluster_re.findall(para))
    single_sent_cluster_hit = any(
        (len(cit_cluster_re.findall(s)) >= 3 and len(AUTHOR_CUE_RE.findall(s)) >= 1)
        or len(cit_cluster_re.findall(s)) >= 4
        for s in split_sentences_zh(para)
    )
    is_hit = (
        etals >= 3
        or (clusters_total >= 3 and cues >= 2)
        or (cues >= 1 and cits_total >= 6)
        or single_sent_cluster_hit
    )
    return is_hit, cues, clusters_total


def is_runon_sentence_zh(sentence: str, char_limit: int = 120, comma_limit: int = 5) -> bool:
    """Detect mega run-on / comma-splice Chinese sentences (>char_limit non-space chars or >comma_limit commas)."""
    compact_len = len(re.sub(r"\s", "", sentence))
    return compact_len > char_limit or sentence.count("，") > comma_limit


def detect_stacked_hedging_zh(
    sentences: List[str],
    tier_a_re: Optional[re.Pattern],
    tier_b_re: Optional[re.Pattern],
    gap_chars: int = 18,
) -> Tuple[int, List[str]]:
    """Detect stacked hedging in individual Chinese sentences (Tier A heavy + Tier B light)."""
    if tier_a_re is None or tier_b_re is None:
        return 0, []
    hits = 0
    samples: List[str] = []
    for s in sentences:
        spans: List[Tuple[int, int, str]] = []
        for m in tier_a_re.finditer(s):
            spans.append((m.start(), m.end(), "A"))
        masked = tier_a_re.sub(lambda m: " " * len(m.group(0)), s)
        for m in tier_b_re.finditer(masked):
            spans.append((m.start(), m.end(), "B"))
        if len(spans) < 2:
            continue
        spans.sort(key=lambda x: x[0])
        is_stacked = len(spans) >= 3
        if not is_stacked:
            for i in range(len(spans) - 1):
                _, e1, t1 = spans[i]
                s2, _, t2 = spans[i + 1]
                if (t1 == "A" or t2 == "A") and (s2 - e1) <= gap_chars:
                    is_stacked = True
                    break
        if is_stacked:
            hits += 1
            samples.append(s[:32])
    return hits, samples


def count_stacked_hedging_en(
    sentences: List[str],
    pair_re: Optional[re.Pattern],
    token_re: Optional[re.Pattern],
) -> int:
    """Count English sentences with redundant adjacent hedges or >=3 hedge tokens."""
    if pair_re is None and token_re is None:
        return 0
    hits = 0
    for s in sentences:
        if (pair_re is not None and pair_re.search(s)) or (
            token_re is not None and len(token_re.findall(s)) >= 3
        ):
            hits += 1
    return hits


def analyze_overlong_paragraphs_en(
    paragraphs: List[str], limits: Dict[str, Any]
) -> Tuple[int, int, Dict[int, int]]:
    """Identify overlong dense English paragraphs (>200 words; severe >=250 words)."""
    overlong_lim = int(limits.get("overlong_para_words", 200))
    severe_lim = int(limits.get("overlong_para_severe_words", 250))
    overlong_n = 0
    severe_n = 0
    overlong_map: Dict[int, int] = {}
    for idx, p in enumerate(paragraphs):
        wlen = len(re.findall(r"[A-Za-z0-9'-]+", p))
        if wlen > overlong_lim:
            overlong_n += 1
            overlong_map[idx] = wlen
            if wlen >= severe_lim:
                severe_n += 1
    return overlong_n, severe_n, overlong_map


def _resolve_register_cfg_zh(rules: Dict[str, Any], mode: str, register: str) -> Dict[str, Any]:
    """Resolve effective Chinese academic register thresholds and limits."""
    limits = rules.get("limits", {})
    th_fw = rules["thresholds"]["function_word_ratio"]
    base = {
        "fw_min_warn": float(th_fw["warn"]),
        "fw_min_fail": float(th_fw["fail"]),
        "fw_max_warn": 0.125,
        "fw_max_fail": 0.150,
        "overlong_para_chars": int(limits.get("overlong_para_chars", 240)),
        "overlong_para_severe_chars": int(limits.get("overlong_para_severe_chars", 280)),
        "semi_colloquial_max_per_1k": 4.0,
        "semi_colloquial_in_hard_ban": False,
    }
    if mode != "academic":
        return base
    reg_map = rules.get("academic_registers", {})
    cfg = reg_map.get(register, {})
    return {
        "fw_min_warn": float(cfg.get("fw_min_warn", cfg.get("function_word_min_warn", 0.040 if register == "strict" else base["fw_min_warn"]))),
        "fw_min_fail": float(cfg.get("fw_min_fail", cfg.get("function_word_min_fail", 0.030 if register == "strict" else base["fw_min_fail"]))),
        "fw_max_warn": float(cfg.get("fw_max_warn", cfg.get("function_word_max_warn", 0.105 if register == "strict" else base["fw_max_warn"]))),
        "fw_max_fail": float(cfg.get("fw_max_fail", cfg.get("function_word_max_fail", 0.130 if register == "strict" else base["fw_max_fail"]))),
        "overlong_para_chars": int(cfg.get("overlong_para_chars", 260 if register == "strict" else base["overlong_para_chars"])),
        "overlong_para_severe_chars": int(cfg.get("overlong_para_severe_chars", 300 if register == "strict" else base["overlong_para_severe_chars"])),
        "semi_colloquial_max_per_1k": float(cfg.get("semi_colloquial_max_per_1k", 4.0)),
        "semi_colloquial_in_hard_ban": bool(cfg.get("semi_colloquial_in_hard_ban", register == "strict")),
    }


def analyze_over_sanitization_zh(
    clean: str,
    clean_lex: str,
    sentences: List[str],
    paragraphs: List[str],
    total_chars: int,
    cjk_count: int,
    per_1k: float,
    conn_count: int,
    fw_ratio: float,
    rules: Dict[str, Any],
    register: str,
    reg_cfg: Dict[str, Any],
) -> Tuple[int, List[str], float]:
    """Compute 5-signal over_sanitization_score guarding against choppy/elementary/spoken/mega-runon drift."""
    score = 0
    reasons: List[str] = []
    limits = rules.get("limits", {})

    # S1: Cohesion starvation (total_chars >= 600)
    nat_words = rules.get("natural_cohesion_words", DEFAULT_NATURAL_COHESION_ZH)
    coh_cnt = count_lexicon_non_overlapping(nat_words, clean) + len(STANDALONE_DAN_RE.findall(clean))
    coh_per_1k = coh_cnt / per_1k
    if total_chars >= 600 and conn_count == 0 and coh_per_1k < 1.8:
        score += 1
        reasons.append(f"S1逻辑衔接真空(自然衔接{coh_per_1k:.1f}/千字)")

    # S2: Choppy elementary fragmentation (len(sentences) >= 10 & total_chars >= 300)
    if len(sentences) >= 10 and total_chars >= 300:
        slens = [len(re.sub(r"\s", "", s)) for s in sentences]
        mean_sent = statistics.mean(slens)
        short_ratio = sum(1 for x in slens if x <= 15) / len(slens)
        if mean_sent < 14.0 and short_ratio > 0.60:
            score += 2
            reasons.append(f"S2重度碎短句小学生体(均长{mean_sent:.1f}字/短句{short_ratio * 100:.0f}%)")
        elif mean_sent < 18.0 and short_ratio > 0.45:
            score += 1
            reasons.append(f"S2碎短句碎片化(均长{mean_sent:.1f}字/短句{short_ratio * 100:.0f}%)")

    # S3: Function-word bloat (cjk_count >= 300)
    if cjk_count >= 300:
        if fw_ratio > reg_cfg["fw_max_fail"]:
            score += 2
            reasons.append(f"S3虚词严重过载口水化({fw_ratio * 100:.1f}%)")
        elif fw_ratio > reg_cfg["fw_max_warn"]:
            score += 1
            reasons.append(f"S3虚词偏高口水化({fw_ratio * 100:.1f}%)")

    # S4: Spoken / semi-colloquial drift (undergrad only; strict hard-bans these directly)
    if register == "undergrad" and not reg_cfg["semi_colloquial_in_hard_ban"] and total_chars >= 300:
        spoken_words = list(rules.get("academic_colloquialisms", [])) + list(
            rules.get("academic_semi_colloquialisms", [])
        )
        semi_cnt = count_lexicon_non_overlapping(spoken_words, clean_lex)
        semi_dens = semi_cnt / per_1k
        if semi_dens > reg_cfg["semi_colloquial_max_per_1k"]:
            score += 1
            reasons.append(f"S4半口语口水词漂移({semi_dens:.1f}/千字)")

    # S5: Mega single-sentence comma-splice paragraphs (len(paragraphs) >= 5)
    if len(paragraphs) >= 5:
        mega_lim = int(limits.get("mega_single_sent_para_chars", 150))
        mega_n = sum(
            1
            for p in paragraphs
            if len(split_sentences_zh(p)) == 1 and len(re.sub(r"\s", "", p)) >= mega_lim
        )
        mega_ratio = mega_n / len(paragraphs)
        if mega_ratio >= 0.35:
            score += 2
            reasons.append(f"S5重度一逗到底单句巨段({mega_n}/{len(paragraphs)}段)")
        elif mega_ratio >= 0.20:
            score += 1
            reasons.append(f"S5一逗到底单句巨段({mega_n}/{len(paragraphs)}段)")

    return score, reasons, coh_per_1k


def detect_timeline_chain_in_para_zh(
    para: str, explicit_re: re.Pattern, stage_re: re.Pattern
) -> Tuple[bool, int, int]:
    """Detect explicit timeline chains and >=3 chronological/stage sentence openers in one paragraph."""
    explicit_hits = len(explicit_re.findall(para))
    sents = split_sentences_zh(para)
    stage_cnt = sum(1 for s in sents if stage_re.match(s.lstrip("“\"「（( ")))
    return (explicit_hits > 0 or stage_cnt >= 3), explicit_hits, stage_cnt


def analyze_short_slogan_openers_zh(paragraphs: List[str]) -> Tuple[int, int, Set[int]]:
    """Detect terse declarative slogan openers (<=15 chars) starting multi-sentence body paragraphs."""
    hits = 0
    eligible = 0
    hit_indices: Set[int] = set()
    for idx, p in enumerate(paragraphs):
        sents = split_sentences_zh(p)
        if len(sents) < 2 or len(re.sub(r"\s", "", p)) < 60:
            continue
        eligible += 1
        first = sents[0].strip()
        if first.startswith(("“", "\"", "「", "『")):
            continue
        compact_len = len(re.sub(r"\s", "", first))
        if 2 <= compact_len <= 15:
            # Ensure first sentence ended with a declarative period (。)
            pos = p.find(first)
            after_pos = pos + len(first) if pos >= 0 else -1
            if 0 <= after_pos < len(p) and p[after_pos] == "。":
                hits += 1
                hit_indices.add(idx)
    return hits, eligible, hit_indices


def count_word_matches_en(words: List[str], text: str) -> int:
    """Count case-insensitive longest-first non-overlapping whole-word/phrase matches in English prose."""
    cleaned = sorted({w for w in words if w}, key=len, reverse=True)
    if not cleaned or not text:
        return 0
    pat = "|".join(rf"(?<!\w){re.escape(w)}(?!\w)" for w in cleaned)
    return len(re.findall(pat, text, re.IGNORECASE))


def score_paragraphs_zh(
    paragraphs: List[str],
    rules: Dict[str, Any],
    mode: str,
    top_n: int,
    register: str = "undergrad",
    ignore_terms: Optional[List[str]] = None,
    allow_first_leading_bom: bool = False,
) -> List[Dict[str, Any]]:
    """Score each paragraph for high-risk AI trace concentration (v1 + v2 + v2.1 + v2.5 signals) and return Top-N."""
    pats = rules["patterns"]
    limits = rules.get("limits", {})
    reg_cfg = _resolve_register_cfg_zh(rules, mode, register)
    overlong_lim = reg_cfg["overlong_para_chars"]
    severe_lim = reg_cfg["overlong_para_severe_chars"]
    runon_chars = int(limits.get("runon_sentence_chars", 120))
    runon_commas = int(limits.get("runon_sentence_commas", 5))
    two_giant_chars = int(limits.get("two_giant_para_chars", 170))

    conn_res = [re.compile(c["pattern"]) for c in rules["connectors"]]
    fw_chars = rules.get("function_words", list("的了到过会有能把"))
    llm_vocab = rules.get("llm_compressed_vocab", [])
    ex_cliches = rules.get("example_cliches", [])
    acad_cliches = rules.get("academic_cliches", [])
    abs_high_freq = rules.get("abstract_high_freq", [])
    start_re = re.compile(pats["repeated_start_token"])
    implicit_re = re.compile(pats["implicit_topic_enum"]) if "implicit_topic_enum" in pats else None
    chapter_re = re.compile(pats["chapter_rollcall"]) if "chapter_rollcall" in pats else None
    cit_re = re.compile(pats["inline_citation"]) if "inline_citation" in pats else None
    timeline_re = re.compile(pats["timeline_chain"])
    stage_re = re.compile(pats["stage_opener"]) if "stage_opener" in pats else None
    theory_re = re.compile(pats["theory_first_opener"]) if "theory_first_opener" in pats else None
    sh_a_re = re.compile(pats["stacked_hedging_tier_a"]) if "stacked_hedging_tier_a" in pats else None
    sh_b_re = re.compile(pats["stacked_hedging_tier_b"]) if "stacked_hedging_tier_b" in pats else None

    clean_paragraphs = [
        re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", re.sub(r"\*\*([^*]+)\*\*", r"\1", p))
        for p in paragraphs
    ]
    _, _, subj_flags = analyze_para_repeated_subjects_zh(clean_paragraphs, start_re)
    _, _, slogan_hits = analyze_short_slogan_openers_zh(clean_paragraphs)

    scored: List[Dict[str, Any]] = []
    for idx, (p, p_clean) in enumerate(zip(paragraphs, clean_paragraphs), start=1):
        tags: List[str] = []
        score = 0
        p_lex = mask_locked_terms(p_clean, ignore_terms)

        # -1. Encoding integrity hygiene (v2.5: +6 per alert)
        p_int = check_integrity_hygiene(
            p, mode=mode, allow_leading_bom=(allow_first_leading_bom and idx == 1)
        )
        if p_int:
            score += len(p_int) * 6
            tags.append(f"隐形字符/同形字(integrity)x{len(p_int)}")

        # 0. Overlong dense paragraph block (register-aware: 240/280 undergrad, 260/300 strict)
        compact_len = len(re.sub(r"\s", "", p_clean))
        if compact_len >= severe_lim:
            score += 3
            tags.append(f"超长高密段({compact_len}字)")
        elif compact_len > overlong_lim:
            score += 1
            tags.append(f"偏长密段({compact_len}字)")

        # 1. Local sentence length uniformity & two-giant-sentences blind-spot guard (v2.5)
        p_sents = split_sentences_zh(p_clean)
        if len(p_sents) >= 3:
            slens = [len(re.sub(r"\s", "", s)) for s in p_sents]
            smean = statistics.mean(slens)
            if smean > 0:
                lcv = statistics.pstdev(slens) / smean
                if lcv < 0.25:
                    score += 3
                    tags.append(f"句长均匀(CV={lcv:.2f})")
                elif lcv < 0.30:
                    score += 1
                    tags.append(f"句长偏均(CV={lcv:.2f})")
        elif 1 <= len(p_sents) <= 2:
            slens = [len(re.sub(r"\s", "", s)) for s in p_sents]
            is_two_giant = compact_len >= two_giant_chars or (
                len(p_sents) == 2
                and statistics.mean(slens) >= 75.0
                and max(slens) > 0
                and abs(slens[0] - slens[1]) / max(slens) < 0.15
            )
            if is_two_giant:
                score += 3
                tags.append(f"双巨句致密段({len(p_sents)}句/{compact_len}字)")

        # 1b. Mega run-on / comma-splice sentences (v2.5: +2 normal, +3 severe)
        runon_cnt = 0
        runon_pts = 0
        for s in p_sents:
            cl = len(re.sub(r"\s", "", s))
            cm = s.count("，")
            if cl >= runon_chars + 30 or cm >= runon_commas + 2:
                runon_cnt += 1
                runon_pts += 3
            elif cl > runon_chars or cm > runon_commas:
                runon_cnt += 1
                runon_pts += 2
        if runon_cnt:
            score += runon_pts
            tags.append(f"超长流水句x{runon_cnt}")

        # 2. Over-compressed telegraphic prose (low natural function-word ratio)
        cjk_n = len(re.findall(r"[\u4e00-\u9fff]", p_clean))
        if cjk_n >= 40:
            fw_n = sum(p_clean.count(c) for c in fw_chars)
            fw_ratio = fw_n / cjk_n
            if fw_ratio < 0.025 or (cjk_n >= 60 and fw_ratio < reg_cfg["fw_min_fail"]):
                score += 3
                tags.append(f"电报压缩(虚词{fw_ratio * 100:.1f}%)")
            elif cjk_n >= 60 and fw_ratio < reg_cfg["fw_min_warn"]:
                score += 1
                tags.append(f"偏压缩(虚词{fw_ratio * 100:.1f}%)")

        # 3. Connectors
        c_hits = sum(len(r.findall(p_clean)) for r in conn_res)
        if c_hits >= 2:
            score += c_hits
            tags.append(f"连接词x{c_hits}")

        # 4. Regex structural & stylistic patterns (incl. v2.5 patterns)
        pattern_specs: List[Tuple[str, Optional[str], int, str]] = [
            ("分析尾巴", pats["tails"], 3, p_clean),
            ("伪对比", pats["fake_contrast"], 3, p_clean),
            ("冒号列举", pats["colon_list"], 3, p_clean),
            ("数字预告总起", pats["numeral_preview"], 3, p_clean),
            ("模糊归因", pats["vague_attribution"], 3, p_clean),
            ("悬浮分析", pats["floating_analysis"], 2, p_clean),
            ("加粗小标题栈", pats["bold_heading_stack"], 2, p),
            ("开篇/收尾套话", pats["opening_cliches"], 2, p_clean),
            ("无地程度副词", pats["degree_adverbs_no_de"], 2, p_clean),
            ("文言压缩句", pats["compressed_syntax"], 1, p_clean),
            ("伪装过渡句首", pats.get("anti_ai_pivot_openers"), 3, p_clean),
            ("系词回避宏大中介", pats.get("copula_avoidance"), 3, p_clean),
            ("被动抽象套话", pats.get("passive_abstraction"), 2, p_clean),
        ]
        for label, pat, weight, src in pattern_specs:
            if not pat:
                continue
            n = count_regex(pat, src, re.MULTILINE)
            if n:
                score += n * weight
                tags.append(f"{label}x{n}")

        # 4b. v2.1 / v2.5 implicit topic-list preview, chapter roll-call, literature roll-call & stage timeline
        if implicit_re is not None and chapter_re is not None:
            has_imp, ch_cnt = detect_implicit_topic_enum_in_para_zh(p_clean, implicit_re, chapter_re)
            if has_imp:
                score += 3
                tags.append("隐式主题预告总起")
            if ch_cnt >= 4:
                score += 1 if has_imp else 3
                tags.append(f"章节流水罗列({ch_cnt}章)")

        if cit_re is not None:
            lit_hit, cues, clusters = detect_lit_rollcall_in_para_zh(p_clean, cit_re)
            if lit_hit:
                score += 3
                tags.append(f"文献点名罗列(作者线索x{cues}/引文簇x{clusters})")

        if stage_re is not None:
            tl_hit, tl_exp, tl_stage = detect_timeline_chain_in_para_zh(p_clean, timeline_re, stage_re)
            if tl_hit:
                tl_count = max(tl_exp, 1)
                score += tl_count * 3
                if tl_exp and tl_stage >= 3:
                    tags.append(f"时间线/阶段流水(阶段x{tl_stage})")
                elif tl_exp:
                    tags.append(f"时间线流水账x{tl_exp}")
                else:
                    tags.append(f"阶段流水账(阶段x{tl_stage})")
        else:
            tl_exp = len(timeline_re.findall(p_clean))
            if tl_exp:
                score += tl_exp * 3
                tags.append(f"时间线流水账x{tl_exp}")

        # 4c. v2.5 stacked hedging & theory-first opener
        sh_n, _ = detect_stacked_hedging_zh(p_sents, sh_a_re, sh_b_re)
        if sh_n:
            score += sh_n * 2
            tags.append(f"叠床架屋限定x{sh_n}")

        if mode == "academic" and theory_re is not None and theory_re.match(p_clean.lstrip("“\"「（( ")):
            score += 2
            tags.append("理论起笔")

        # 5. Parallelism & semicolons
        par_hits = detect_parallelism_in_para_zh(p_clean)
        if par_hits:
            score += len(par_hits) * 3
            tags.append(f"排比同构x{len(par_hits)}")
        semi_n = p_clean.count("；")
        if semi_n >= 2:
            score += semi_n
            tags.append(f"分号x{semi_n}")

        # 6. Short slogan opener (academic anti-tool-fingerprint)
        if mode == "academic" and (idx - 1) in slogan_hits:
            score += 3
            tags.append("段首短口号断言")

        # 7. Paragraph-internal repeated subject
        if (idx - 1) in subj_flags:
            tok, cnt = subj_flags[idx - 1]
            score += 2
            tags.append(f"主语重复({tok}x{cnt})")

        # 8. Triads, mixed triads & ordinals
        triad_n, _ = count_triads_zh(pats["triad_chain"], p_clean)
        if triad_n:
            score += triad_n * 2
            tags.append(f"三连x{triad_n}")
        if "mixed_triad" in pats:
            mt_n = count_regex(pats["mixed_triad"], p_clean)
            if mt_n >= 2:
                score += 2
                tags.append(f"混合多连堆叠x{mt_n}")
        if any(a in p_clean and b in p_clean for a, b in pats["ordinal_groups"]):
            score += 3
            tags.append("序数并列")

        # 9. Lexicon buckets (pre-masked locked terms + longest-first non-overlapping matching)
        llm_n = count_lexicon_non_overlapping(llm_vocab, p_lex)
        if llm_n:
            score += llm_n * 2
            tags.append(f"现代LLM压缩词x{llm_n}")
        inf_n = count_lexicon_non_overlapping(rules["inflation"] + rules["absolutes"], p_lex)
        if inf_n:
            score += inf_n * 2
            tags.append(f"拔高绝对x{inf_n}")
        buzz_n = count_lexicon_non_overlapping(rules["abstract_buzzwords"], p_lex)
        if buzz_n:
            score += buzz_n
            tags.append(f"抽象词x{buzz_n}")
        ex_n = count_lexicon_non_overlapping(ex_cliches, p_lex)
        if ex_n:
            score += ex_n
            tags.append(f"模板举例词x{ex_n}")
        ac_n = count_lexicon_non_overlapping(acad_cliches, p_lex)
        if ac_n:
            score += ac_n * 2
            tags.append(f"CNKI学术套话词x{ac_n}")

        if mode == "academic":
            ahf_n = count_lexicon_non_overlapping(abs_high_freq, p_lex)
            if ahf_n:
                score += ahf_n * 2
                tags.append(f"摘要/导语套语x{ahf_n}")

            col_words = list(rules["academic_colloquialisms"])
            if reg_cfg["semi_colloquial_in_hard_ban"]:
                col_words.extend(rules.get("academic_semi_colloquialisms", []))
            col_n = count_lexicon_non_overlapping(col_words, p_lex)
            tone_n = count_regex(pats["academic_tone_particles"], p_clean, re.MULTILINE)
            if col_n + tone_n:
                score += (col_n + tone_n) * 5
                tags.append(f"学术口语/语气词x{col_n + tone_n}")

        if score > 0:
            preview = p_clean.replace("\n", " ")[:60] + ("…" if len(p_clean) > 60 else "")
            scored.append({"paragraph": idx, "score": score, "tags": tags, "preview": preview})

    scored.sort(key=lambda x: (-x["score"], x["paragraph"]))
    return scored[: max(top_n, 0)]


def score_paragraphs_en(
    paragraphs: List[str],
    rules: Dict[str, Any],
    top_n: int,
    mode: str = "general",
    ignore_terms: Optional[List[str]] = None,
    allow_first_leading_bom: bool = False,
) -> List[Dict[str, Any]]:
    """Score English paragraphs (v2.5 parity) and return Top-N highest-risk entries."""
    pats = rules["patterns"]
    limits = rules.get("limits", {})
    overlong_w = int(limits.get("overlong_para_words", 200))
    severe_w = int(limits.get("overlong_para_severe_words", 250))
    pair_re = re.compile(pats["stacked_hedging_pair"], re.IGNORECASE) if "stacked_hedging_pair" in pats else None
    token_re = re.compile(pats["hedge_token"], re.IGNORECASE) if "hedge_token" in pats else None

    scored: List[Dict[str, Any]] = []
    for idx, p in enumerate(paragraphs, start=1):
        p_clean = re.sub(r"(?<!\*)\*([^*\n]+)\*(?!\*)", r"\1", re.sub(r"\*\*([^*]+)\*\*", r"\1", p))
        p_lex = mask_locked_terms(p_clean, ignore_terms)
        tags: List[str] = []
        score = 0

        # Integrity hygiene (+6)
        p_int = check_integrity_hygiene(
            p, mode=mode, allow_leading_bom=(allow_first_leading_bom and idx == 1)
        )
        if p_int:
            score += len(p_int) * 6
            tags.append(f"integrity x{len(p_int)}")

        # Overlong dense paragraph (+3 severe >=250w, +1 >200w)
        w_cnt = len(re.findall(r"[A-Za-z0-9'-]+", p_clean))
        if w_cnt >= severe_w:
            score += 3
            tags.append(f"overlong_para({w_cnt}w)")
        elif w_cnt > overlong_w:
            score += 1
            tags.append(f"long_para({w_cnt}w)")

        # Local sentence CV (+3 <0.25, +1 <0.30)
        p_sents = split_sentences_en(p_clean)
        if len(p_sents) >= 3:
            slens = [len(re.findall(r"[A-Za-z0-9'-]+", s)) for s in p_sents]
            smean = statistics.mean(slens)
            if smean > 0:
                lcv = statistics.pstdev(slens) / smean
                if lcv < 0.25:
                    score += 3
                    tags.append(f"local_cv({lcv:.2f})")
                elif lcv < 0.30:
                    score += 1
                    tags.append(f"low_cv({lcv:.2f})")

        lex_n = count_word_matches_en(rules["ai_lexicon"], p_lex)
        if lex_n:
            score += lex_n * 2
            tags.append(f"ai_lexicon x{lex_n}")
        conn_n = count_word_matches_en(rules["connectors"], p_clean)
        if conn_n >= 2:
            score += conn_n
            tags.append(f"connectors x{conn_n}")

        for label, pat, weight, flags, src in (
            ("-ing_tail", pats["ing_tails"], 3, re.IGNORECASE | re.MULTILINE, p_clean),
            ("neg_parallel", pats["negative_parallelism"], 3, re.IGNORECASE | re.MULTILINE, p_clean),
            ("copula_avoid", pats["copula_avoidance"], 2, re.IGNORECASE | re.MULTILINE, p_clean),
            ("rule_of_three", pats["rule_of_three"], 2, 0, p_clean),
            ("vague_attr", pats["vague_attribution"], 3, re.IGNORECASE | re.MULTILINE, p_clean),
            ("bold_heading_stack", pats["bold_heading_stack"], 2, re.MULTILINE, p),
        ):
            n = count_regex(pat, src, flags)
            if n:
                score += n * weight
                tags.append(f"{label} x{n}")

        sh_n = count_stacked_hedging_en(p_sents, pair_re, token_re)
        if sh_n:
            score += sh_n * 3
            tags.append(f"stacked_hedging x{sh_n}")

        if "formulaic_closing" in pats:
            fc_n = count_regex(pats["formulaic_closing"], p_clean, re.IGNORECASE)
            if fc_n:
                score += fc_n * 3
                tags.append(f"formulaic_closing x{fc_n}")

        if score > 0:
            preview = p_clean.replace("\n", " ")[:70] + ("…" if len(p_clean) > 70 else "")
            scored.append({"paragraph": idx, "score": score, "tags": tags, "preview": preview})
    scored.sort(key=lambda x: (-x["score"], x["paragraph"]))
    return scored[: max(top_n, 0)]


def _validate_overlap_len(value: Any) -> int:
    """Validate overlap threshold as an integer >= 2 (rejecting bools/floats/strings)."""
    if not isinstance(value, int) or isinstance(value, bool) or value < 2:
        raise ValueError(f"--overlap-len 必须为 >= 2 的整数，当前值为 {value!r}。")
    return value


def _safe_overlap_threshold(value: Any, default: int = 8) -> int:
    """Sanitize overlap threshold from report dictionaries for safe display."""
    if isinstance(value, int) and not isinstance(value, bool) and value >= 2:
        return value
    return default


def find_consecutive_cjk_overlaps(
    before_text: str,
    after_text: str,
    min_len: int = 8,
    strip: bool = True,
    ignore_terms: Optional[List[str]] = None,
) -> List[str]:
    """Find maximal consecutive CJK substrings (>= min_len) shared between before and after prose."""
    min_len = _validate_overlap_len(min_len)
    _, b_clean = strip_non_prose(before_text) if strip else (before_text, before_text)
    _, a_clean = strip_non_prose(after_text) if strip else (after_text, after_text)

    if ignore_terms:
        cleaned_terms = sorted({t.strip() for t in ignore_terms if t and t.strip()}, key=len, reverse=True)
        for term in cleaned_terms:
            b_clean = b_clean.replace(term, "|")
            a_clean = a_clean.replace(term, "|")

    # Extract CJK-only runs separated by non-CJK boundaries so terms/numbers break spans cleanly
    b_seq = re.sub(r"[^\u4e00-\u9fff]+", "|", b_clean)
    a_seq = re.sub(r"[^\u4e00-\u9fff]+", "|", a_clean)
    b_len = len(b_seq)
    a_len = len(a_seq)
    if b_len < min_len or a_len < min_len:
        return []

    index: Dict[str, List[int]] = defaultdict(list)
    for i in range(b_len - min_len + 1):
        gram = b_seq[i : i + min_len]
        if "|" not in gram:
            index[gram].append(i)

    found: List[str] = []
    seen: Set[str] = set()
    max_end = -1
    for j in range(a_len - min_len + 1):
        need = max(min_len, max_end - j + 1)
        if j + need > a_len:
            continue
        gram = a_seq[j : j + min_len]
        if "|" in gram or gram not in index:
            continue
        if "|" in a_seq[j : j + need]:
            continue
        best_len = 0
        for bi in index[gram]:
            if bi + need > b_len or b_seq[bi + need - 1] != a_seq[j + need - 1]:
                continue
            if b_seq[bi : bi + need] != a_seq[j : j + need]:
                continue
            k = need
            while (
                bi + k < b_len
                and j + k < a_len
                and b_seq[bi + k] == a_seq[j + k]
                and b_seq[bi + k] != "|"
            ):
                k += 1
            if k > best_len:
                best_len = k
        if best_len >= need:
            span = a_seq[j : j + best_len]
            if span not in seen:
                seen.add(span)
                found.append(span)
            max_end = j + best_len
    return found


def scan_zh(
    raw_text: str,
    rules: Dict[str, Any],
    mode: str,
    strip: bool,
    top_n: int,
    register: str = "undergrad",
    ignore_terms: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run all deterministic Chinese checks using rules_zh.json (v2.5.0, 51 thresholds)."""
    pats = rules["patterns"]
    th = rules["thresholds"]
    limits = rules.get("limits", {})
    reg_cfg = _resolve_register_cfg_zh(rules, mode, register)
    eff_limits = dict(limits)
    eff_limits["overlong_para_chars"] = reg_cfg["overlong_para_chars"]
    eff_limits["overlong_para_severe_chars"] = reg_cfg["overlong_para_severe_chars"]

    # L0 Encoding integrity hygiene runs BEFORE strip_non_prose
    integrity_alerts = check_integrity_hygiene(raw_text, mode=mode)

    placeholders_count = len(PLACEHOLDER_RE.findall(raw_text))
    tracking_hits = re.findall(pats["citation_tracking_params"], raw_text, re.IGNORECASE)
    doi_hits = re.findall(pats["malformed_doi"], raw_text, re.IGNORECASE)
    citation_alerts = tracking_hits + doi_hits

    prose_md, clean = strip_non_prose(raw_text) if strip else (raw_text, raw_text)
    clean_lex = mask_locked_terms(clean, ignore_terms)
    total_chars = len(re.sub(r"\s", "", clean))
    cjk_count = len(re.findall(r"[\u4e00-\u9fff]", clean))
    per_1k = max(total_chars / 1000.0, 0.05)
    short_sample = total_chars < 300
    short_density = total_chars < 1000
    short_note = "（样本 <300 字，密度仅供参考）" if short_sample else ""

    sentences = split_sentences_zh(clean)
    paragraphs, split_mode = split_paragraphs(clean)
    paragraphs_md, _ = split_paragraphs(prose_md)

    # Filter out sentence-less Word/WPS table-cell fragments so prose-level ratios are not diluted
    prose_paras = [p for p in paragraphs if re.search(r"[。！？]", p)]
    if len(prose_paras) < 3:
        prose_paras = paragraphs
    prose_txt = "\n\n".join(prose_paras)
    prose_sents = split_sentences_zh(prose_txt)
    prose_lex = mask_locked_terms(prose_txt, ignore_terms)
    prose_chars = len(re.sub(r"\s", "", prose_txt))
    prose_cjk = len(re.findall(r"[\u4e00-\u9fff]", prose_txt))
    prose_per_1k = max(prose_chars / 1000.0, 0.05)

    metrics: List[Dict[str, Any]] = []
    advisories: List[str] = []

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

    # 0. 编码完整性/隐形字符与同形字告警 (L0, 零容忍，short_sample 不降级)
    int_th = th.get("integrity_alerts_count", {"warn": 0, "fail": 0, "lower_is_better": True})
    int_summary = _summarize_integrity_alerts(integrity_alerts, lang="zh")
    add_metric(
        "integrity_alerts_count",
        "编码完整性/隐形字符与同形字告警 (L0)",
        eval_threshold(float(len(integrity_alerts)), int_th, len(integrity_alerts), False),
        float(len(integrity_alerts)),
        f"检出 {len(integrity_alerts)} 处异常" + (f"（{int_summary}）" if int_summary else ""),
        "严禁使用隐形字符或西里尔/希腊同形字绕过检测（触发 Turnitin Integrity Flags 属学术不端）；若系从 PDF/网页/公式框复制带入，请先粘贴为纯文本清理异常编码。",
        len(integrity_alerts),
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
            "CV ≥ 0.35 更自然；学术文体用 20–30 字自然中句与 50–80 字顺畅长复句交替，禁止硬插 4–14 字短口号开头刷 CV。",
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

    # 1b. 超长多逗号流水单句占比 (L2.10, v2.5 — 基于含句末标点正文句，避免 Word 表格单元碎片稀释)
    runon_chars = int(limits.get("runon_sentence_chars", 120))
    runon_commas = int(limits.get("runon_sentence_commas", 5))
    runon_n = sum(1 for s in prose_sents if is_runon_sentence_zh(s, runon_chars, runon_commas))
    runon_ratio = runon_n / max(len(prose_sents), 1) if prose_sents else 0.0
    runon_th = th.get("runon_sentence_ratio", {"warn": 0.15, "fail": 0.30, "lower_is_better": True})
    runon_v = eval_threshold(runon_ratio, runon_th, runon_n, short_sample)
    if len(prose_sents) < 5 and runon_v == "FAIL":
        runon_v = "WARN"
    add_metric(
        "runon_sentence_ratio",
        "超长多逗号流水单句占比 (L2.10)",
        runon_v,
        runon_ratio,
        f"{runon_n}/{max(len(prose_sents), 1)} 句超 {runon_chars} 字或超 {runon_commas} 个逗号（{runon_ratio * 100:.1f}%）",
        f"单句超过 {runon_chars} 字或逗号超过 {runon_commas} 个易沦为「一逗到底」巨句；按逻辑节点拆成 60–110 字舒展复句，保持逗号/句号比 2.5–4.0。",
        runon_n,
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
            "制造段落长短差异：交代过渡或单一判断时短段，核心论证展开时长段。",
        )

    # 2b. 超长高密单段占比（register-aware: 240/280 undergrad, 260/300 strict；基于正文段防表格碎片稀释）
    overlong_lim = eff_limits["overlong_para_chars"]
    severe_lim = eff_limits["overlong_para_severe_chars"]
    overlong_n, severe_n, _ = analyze_overlong_paragraphs_zh(prose_paras, eff_limits)
    overlong_ratio = overlong_n / max(len(prose_paras), 1) if prose_paras else 0.0
    overlong_v = eval_threshold(overlong_ratio, th["overlong_para_ratio"], overlong_n, short_sample)
    if len(prose_paras) < 3 and overlong_v == "FAIL":
        overlong_v = "WARN"
    add_metric(
        "overlong_para_ratio",
        "超长高密单段占比 (L3.8)",
        overlong_v,
        overlong_ratio,
        f"{overlong_n}/{max(len(prose_paras), 1)} 段超过 {overlong_lim} 字（{overlong_ratio * 100:.0f}%，其中 ≥{severe_lim} 字 {severe_n} 段）",
        f"超过 {overlong_lim} 字（尤其 ≥{severe_lim} 字）的高密单段会叠加神经网络检测置信度，高抽象纯论述段宜控制在 120–175 字、按语义拐点拆成 2–3 个不等长自然段。",
        overlong_n,
    )

    # 3. 自然虚词松弛度（register-aware 下限）
    fw_chars = rules.get("function_words", list("的了到过会有能把"))
    fw_count = sum(clean.count(c) for c in fw_chars)
    fw_ratio = fw_count / max(cjk_count, 1)
    fw_th = {
        "warn": reg_cfg["fw_min_warn"],
        "fail": reg_cfg["fw_min_fail"],
        "lower_is_better": False,
    }
    if cjk_count >= 120:
        fw_v = eval_threshold(fw_ratio, fw_th)
        add_metric(
            "function_word_ratio",
            "自然虚词松弛度 (L1.7)",
            fw_v,
            fw_ratio,
            f"虚词（的/了/到/过/会/有/能/把）{fw_count}/{cjk_count} 汉字（{fw_ratio * 100:.2f}%，建议 ≥{reg_cfg['fw_min_warn'] * 100:.1f}%）",
            "过低说明文本被压成电报体四字格；自然补回「的/了/到/过/会/有/能/把」并展开平实书面语。",
            fw_count,
        )
    else:
        add_metric(
            "function_word_ratio",
            "自然虚词松弛度 (L1.7)",
            "PASS",
            fw_ratio,
            f"虚词 {fw_count}/{max(cjk_count, 1)} 汉字（样本 <120 汉字，暂不计告警）",
            "正文达到 120 汉字以上时自动评估虚词自然度。",
            fw_count,
        )

    # 4. 连接词密度（含 Noise Budget 引导）
    conn_count = sum(len(re.findall(c["pattern"], clean)) for c in rules["connectors"])
    conn_dens = conn_count / per_1k
    conn_tip = (
        "删掉「首先/其次/最后/另外/此外/综上所述」等机械连接词；但遵守噪声预算——每千字自然保留 2–3 处规范书面过渡（如「其中/尽管/同时/然而/因此」），切勿一刀切删至 0 导致行文破碎。"
        if (mode == "academic" and register == "strict")
        else "删掉「首先/其次/最后/另外/此外/因此/综上所述」；但遵守噪声预算——每千字自然保留 2–3 处常规逻辑过渡（如「不过/其中/同时/尽管」），切勿一刀切删至 0 导致行文破碎。"
    )
    add_metric(
        "connectors_per_1k",
        "连接词密度",
        eval_threshold(conn_dens, th["connectors_per_1k"], conn_count, short_density),
        conn_dens,
        f"命中 {conn_count} 个 ｜ {conn_dens:.1f} 个/千字（合规 ≤6.0）{short_note}",
        conn_tip,
        conn_count,
    )

    # 5. 破折号密度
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

    # 6. 分号密度
    semi_count = clean.count("；")
    semi_dens = semi_count / per_1k
    add_metric(
        "semicolons_per_1k",
        "分号密链密度 (L2.7)",
        eval_threshold(semi_dens, th["semicolons_per_1k"], semi_count, short_density),
        semi_dens,
        f"共 {semi_count} 个 ｜ {semi_dens:.1f} 个/千字（合规 ≤2.0）{short_note}",
        "优先用逗号与自然衔接词连成长复句，减少连续分号制造的对仗排比链。",
        semi_count,
    )

    # 7. 三项并列
    triad_n, triad_samples = count_triads_zh(pats["triad_chain"], clean)
    triad_dens = triad_n / per_1k
    sample_txt = f"，如「{triad_samples[0][:28]}」" if triad_samples else ""
    add_metric(
        "triads_per_1k",
        "三项并列（三连）",
        eval_threshold(triad_dens, th["triads_per_1k"], triad_n, short_density),
        triad_dens,
        f"检出 {triad_n} 处 ｜ {triad_dens:.1f} 处/千字{sample_txt}{short_note}",
        "2/3/4 项混用；能合并的合并，不要每处都凑成三连。",
        triad_n,
    )

    # 8. 冒号+并列结构
    colon_n = count_regex(pats["colon_list"], clean)
    colon_dens = colon_n / per_1k
    add_metric(
        "colon_lists_per_1k",
        "冒号+并列结构",
        eval_threshold(colon_dens, th["colon_lists_per_1k"], colon_n, short_density),
        colon_dens,
        f"检出 {colon_n} 处 ｜ {colon_dens:.1f} 处/千字{short_note}",
        "删冒号，把并列项折进叙述句并拉开信息详略。",
        colon_n,
    )

    # 9. 序数并列段落
    ord_hits = sum(
        1 for p in paragraphs if any(a in p and b in p for a, b in pats["ordinal_groups"])
    )
    ord_dens = ord_hits / per_1k
    add_metric(
        "ordinal_paras_per_1k",
        "序数并列段落",
        eval_threshold(ord_dens, th["ordinal_paras_per_1k"], ord_hits, short_density),
        ord_dens,
        f"检出 {ord_hits} 段 ｜ {ord_dens:.1f} 段/千字{short_note}",
        "优先折进自然叙述段；若局部确需层次过渡，严禁堆砌「首先/其次/最后」或全篇重复「一是/二是/三是」。",
        ord_hits,
    )

    # 10. 隐式数字预告总起句
    nump_n = count_regex(pats["numeral_preview"], clean, re.MULTILINE)
    nump_dens = nump_n / per_1k
    add_metric(
        "numeral_preview_per_1k",
        "隐式数字预告总起句 (L3.7)",
        eval_threshold(nump_dens, th["numeral_preview_per_1k"], nump_n, short_density),
        nump_dens,
        f"检出 {nump_n} 处 ｜ {nump_dens:.1f} 处/千字{short_note}",
        "拆掉「以下几个方面：1…2…」「改进集中在三处」「展开五项核心工作」「三条主链路」类总分预告句，直接叙述具体内容。",
        nump_n,
    )

    # 10b. 无数字隐式主题预告与章节流水罗列
    implicit_re = re.compile(pats["implicit_topic_enum"])
    chapter_re = re.compile(pats["chapter_rollcall"])
    imp_hits = 0
    imp_ch_hits = 0
    for p in paragraphs:
        has_imp, ch_cnt = detect_implicit_topic_enum_in_para_zh(p, implicit_re, chapter_re)
        if has_imp or ch_cnt >= 4:
            imp_hits += 1
        if ch_cnt >= 4:
            imp_ch_hits += 1
    imp_dens = imp_hits / per_1k
    ch_note = f"（含章节流水罗列 {imp_ch_hits} 段）" if imp_ch_hits else ""
    add_metric(
        "implicit_topic_enum_per_1k",
        "无数字隐式主题预告/章节罗列 (L3.7b)",
        eval_threshold(imp_dens, th["implicit_topic_enum_per_1k"], imp_hits, short_density),
        imp_dens,
        f"检出 {imp_hits} 段{ch_note} ｜ {imp_dens:.1f} 段/千字{short_note}",
        "删掉段首「把 A、B 与 C 落在…/按 A、B、C 与 D 的脉络展开/在 A、B、C 和 D 几个关键点」类无数字目录式预告句，并拆分多章流水罗列段，直接按核心问题切入叙述。",
        imp_hits,
    )

    # 10c. 单段多作者文献点名罗列 (v2.5 升级：覆盖 团队/学者/研究组/综述 与单句多引文簇)
    cit_re = re.compile(pats["inline_citation"])
    lit_hits = sum(1 for p in paragraphs if detect_lit_rollcall_in_para_zh(p, cit_re)[0])
    lit_dens = lit_hits / per_1k
    add_metric(
        "lit_rollcall_per_1k",
        "单段多作者文献点名罗列 (L4.6)",
        eval_threshold(lit_dens, th["lit_rollcall_per_1k"], lit_hits, short_density),
        lit_dens,
        f"检出 {lit_hits} 段 ｜ {lit_dens:.1f} 段/千字{short_note}",
        "避免单段塞进 3 组以上「X等人/Y团队/Z学者」或单句串列多组文献流水账；按技术路线、评测瓶颈或适用边界拆成 2–3 段对比综述，并补出作者自己的局限判断。",
        lit_hits,
    )

    # 11. 排比句与对称同构链
    par_all: List[str] = []
    for p in paragraphs:
        par_all.extend(detect_parallelism_in_para_zh(p))
    par_n = len(par_all)
    par_dens = par_n / per_1k
    par_sample = f"（如 {par_all[0]}）" if par_all else ""
    add_metric(
        "parallelism_per_1k",
        "排比句与对称同构链 (L2.8)",
        eval_threshold(par_dens, th["parallelism_per_1k"], par_n, short_density),
        par_dens,
        f"检出 {par_n} 处 ｜ {par_dens:.1f} 处/千字{par_sample}{short_note}",
        "打破排比句与对称分号链（极易拉高重复词与 AI 疑似率），改用主次错落的平实长复句。",
        par_n,
    )

    # 12. 伪对比句式
    fc_n = count_regex(pats["fake_contrast"], clean)
    fc_dens = fc_n / per_1k
    add_metric(
        "fake_contrast_per_1k",
        "伪对比句式",
        eval_threshold(fc_dens, th["fake_contrast_per_1k"], fc_n, short_density),
        fc_dens,
        f"检出 {fc_n} 处 ｜ {fc_dens:.1f} 处/千字{short_note}",
        "清理「不是…而是」「并非…而是」「不仅…更是」，直接陈述正面主张。",
        fc_n,
    )

    # 13. 分析尾巴
    tails_n = count_regex(pats["tails"], clean)
    tails_dens = tails_n / per_1k
    add_metric(
        "tails_per_1k",
        "分析尾巴",
        eval_threshold(tails_dens, th["tails_per_1k"], tails_n, short_density),
        tails_dens,
        f"检出 {tails_n} 处 ｜ {tails_dens:.1f} 处/千字{short_note}",
        "剪掉句尾「体现了/体现出/彰显了/凸显了」空洞总结，或展开成带依据的独立句。",
        tails_n,
    )

    # 14. 拔高/绝对化表述（非重叠 + 锁定术语预屏蔽）
    inf_n = count_lexicon_non_overlapping(rules["inflation"], clean_lex)
    abs_n = count_lexicon_non_overlapping(rules["absolutes"], clean_lex)
    ia_dens = (inf_n + abs_n) / per_1k
    add_metric(
        "inflation_absolutes_per_1k",
        "拔高/绝对化表述",
        eval_threshold(ia_dens, th["inflation_absolutes_per_1k"], inf_n + abs_n, short_density),
        ia_dens,
        f"拔高 {inf_n} 处 ｜ 绝对化 {abs_n} 处 ｜ {ia_dens:.1f} 处/千字{short_note}",
        "删掉重要性膨胀词，换成具体结果；绝对化词改为审慎限定。",
        inf_n + abs_n,
    )

    # 15. 词库层检测（非重叠匹配 + 锁定术语预屏蔽，含 v2.5 academic_cliches）
    for key, label, words, tip in (
        ("abstract_buzzwords_per_1k", "抽象大词空转 (L1.2)", rules["abstract_buzzwords"], "把「赋能/抓手/闭环/生态」换成具体对象与动作。"),
        ("llm_compressed_vocab_per_1k", "现代LLM/反AI压缩词 (L1.6)", rules["llm_compressed_vocab"], "把「涵盖/聚焦/围绕/兜底/反哺/沉淀/痛点/缺口/底线/红线/依托/借助/硬绑定」换成平实易懂的常规书面动词与名词。"),
        ("generic_verbs_per_1k", "万能动词搭配 (L1.3)", rules["generic_verbs"], "把「进行了/开展了/实现了/旨在」换成具体动作动词。"),
        ("example_cliches_per_1k", "模板化举例/引述词 (L1.8)", rules["example_cliches"], "减少「比如/例如/比方说/据调查/研究表明」，举例改用「就……而言」「拿……来说」或直接嵌入事实主干。"),
        ("academic_cliches_per_1k", "CNKI高频学术套话词 (L1.9)", rules.get("academic_cliches", []), "替换「深刻揭示/系统梳理/提供理论支撑/综合运用/深入探讨/有机结合」等高频空话，写出具体方法步骤与实证发现。"),
        ("hedging_cliches_per_1k", "空洞限定套话", rules["hedging_cliches"], "把「在一定程度上/从某种程度上」换成具体限定条件。"),
    ):
        cnt = count_lexicon_non_overlapping(words, clean_lex)
        dens = cnt / per_1k
        cfg = th.get(key, {"warn": 2.0, "fail": 4.0, "lower_is_better": True})
        add_metric(
            key,
            label,
            eval_threshold(dens, cfg, cnt, short_density),
            dens,
            f"命中 {cnt} 处 ｜ {dens:.1f} 处/千字{short_note}",
            tip,
            cnt,
        )

    # 程度副词（含「地」非重叠 + 无「地」高频组合）
    deg_exact = count_lexicon_non_overlapping(rules["degree_adverbs"], clean_lex)
    deg_node = count_regex(pats["degree_adverbs_no_de"], clean)
    deg_cnt = deg_exact + deg_node
    deg_dens = deg_cnt / per_1k
    add_metric(
        "degree_adverbs_per_1k",
        "程度副词堆砌 (L1.4，含无「地」组合)",
        eval_threshold(deg_dens, th["degree_adverbs_per_1k"], deg_cnt, short_density),
        deg_dens,
        f"命中 {deg_cnt} 处（含「地」{deg_exact} + 无「地」{deg_node}）｜ {deg_dens:.1f} 处/千字{short_note}",
        "删除「极大地/显著提升/有效解决/明显短板」类空泛程度修饰，直接给实测数字或具体差异。",
        deg_cnt,
    )

    # 文言压缩与「以+二字动词」目的短语
    comp_cnt = count_regex(pats["compressed_syntax"], clean)
    comp_dens = comp_cnt / per_1k
    add_metric(
        "compressed_syntax_per_1k",
        "文言单字压缩与以字目的短语 (L1.7)",
        eval_threshold(comp_dens, th["compressed_syntax_per_1k"], comp_cnt, short_density),
        comp_dens,
        f"命中 {comp_cnt} 处 ｜ {comp_dens:.1f} 处/千字{short_note}",
        "把「易/若/且/须/以提升/以保证」还原为平实自然的「容易/如果/而且/需要/用来提升」。",
        comp_cnt,
    )

    # 16. 排版与列表栈
    bold_n = prose_md.count("**") // 2
    bold_dens = bold_n / per_1k
    add_metric(
        "bold_per_1k",
        "加粗标记密度",
        eval_threshold(bold_dens, th["bold_per_1k"], bold_n, short_density),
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
        eval_threshold(bstack_dens, th["bold_heading_stack_per_1k"], bstack_n, short_density),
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
        eval_threshold(inc_dens, th["inclusive_enum_per_1k"], inc_n, short_density),
        inc_dens,
        f"检出 {inc_n} 处 ｜ {inc_dens:.1f} 处/千字{short_note}",
        "避免「包括 A、B、C 等多个方面」，挑重点展开或按主次叙述。",
        inc_n,
    )

    # 17. 句首与段首结构特征
    start_re = re.compile(pats["repeated_start_token"])
    rep_n = count_repeated_starts_zh(sentences, start_re)
    rep_dens = rep_n / per_1k
    add_metric(
        "repeated_starts_per_1k",
        "连续重复句首 (L2.6)",
        eval_threshold(rep_dens, th["repeated_starts_per_1k"], rep_n, short_density),
        rep_dens,
        f"检出 {rep_n} 处（连续 3+ 句同开头）｜ {rep_dens:.1f} 处/千字",
        "合并句子、承前省略主语或换动作/结果作主语，避免连续 3 句以上同开头。",
        rep_n,
    )

    subj_n, subj_elig, _ = analyze_para_repeated_subjects_zh(paragraphs, start_re)
    subj_ratio = subj_n / max(subj_elig, 1) if subj_elig else 0.0
    subj_v = eval_threshold(subj_ratio, th["para_repeated_subject_ratio"], subj_n, short_sample)
    if subj_elig < 3 and subj_v == "FAIL":
        subj_v = "WARN"
    add_metric(
        "para_repeated_subject_ratio",
        "段内主语高频重复 (L2.6b)",
        subj_v,
        subj_ratio,
        f"{subj_n}/{subj_elig} 个多句段存在单一主语高频复用（{subj_ratio * 100:.0f}%）",
        "同一段落内避免频繁重复同一主语，优先用逗号承接省略主语或切换客体/结果视角。",
        subj_n,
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
        "改用「上段结尾概念作下段引子」的内容衔接，替代「此外/另外/然而」硬接。",
        lead_n,
    )

    # 18. 叙事与论证深层特征（含 v2.5 伪装过渡句首、系词回避、被动抽象、叠床架屋限定）
    timeline_re = re.compile(pats["timeline_chain"])
    stage_re = re.compile(pats["stage_opener"])
    tl_cnt = 0
    for p in paragraphs:
        tl_hit, tl_exp, _ = detect_timeline_chain_in_para_zh(p, timeline_re, stage_re)
        if tl_hit:
            tl_cnt += max(tl_exp, 1)
    tl_dens = tl_cnt / per_1k
    add_metric(
        "timeline_chain_per_1k",
        "时间线/阶段流水账 (L4.1)",
        eval_threshold(tl_dens, th["timeline_chain_per_1k"], tl_cnt, short_density),
        tl_dens,
        f"检出 {tl_cnt} 处 ｜ {tl_dens:.1f} 处/千字{short_note}",
        "改用结果前置、问题前置或具体事件切入，打破「首先…然后…最后」「从最初…到后面…前期…进入…等到…」类阶段流水账。",
        tl_cnt,
    )

    for key, label, pat, tip, use_raw, flags in (
        ("opening_cliches_count", "背景套话开篇 (L4.2)", pats["opening_cliches"], "删掉「近年来/随着…的发展」，直接从具体问题切入。", True, 0),
        ("ritual_bookends_per_1k", "仪式化首尾 (L4.4)", pats["ritual_bookends"], "删掉「本节将讨论…」「综上所述，希望本文…」「此案例印证了」「为后续…打下基础」等套路首尾。", False, 0),
        ("anti_ai_pivot_openers_per_1k", "第二代去AI味伪装过渡句首 (L4.7)", pats.get("anti_ai_pivot_openers", ""), "删掉「落到…里/放到…上/顺着第X章/切进…后/针对上述问题/结合…需求，本课题/按照第X章定下的/相比之下…则/至于…的情况」等伪平实过渡句首，直接由对象或问题起笔。", False, re.MULTILINE),
        ("copula_avoidance_per_1k", "系词回避宏大中介 (L5.3)", pats.get("copula_avoidance", ""), "删掉「作为…重要载体/扮演…关键角色/发挥…不可或缺的作用/构成…重要基石」，直接用「是/用于/负责」直陈关系。", False, 0),
        ("vague_attribution_per_1k", "模糊归因 (L5.4)", pats["vague_attribution"], "补出具体作者+年份+样本；查不到出处的不要写。", False, 0),
        ("formulaic_challenge_per_1k", "公式化挑战段 (L5.5)", pats["formulaic_challenge"], "把「尽管取得了成果但仍有不足」换成具体失效边界与定量代价。", False, 0),
        ("floating_analysis_per_1k", "悬浮式分析 (L5.6)", pats["floating_analysis"], "一句话别连挂 2 个以上「从而/进而」，拆开写清一步因果机制。", False, 0),
        ("false_range_per_1k", "虚假范围 (L5.8)", pats["false_range"], "删掉「从宏观到微观/从理论到实践」，换成具体例证。", False, 0),
        ("passive_abstraction_per_1k", "去主语被动抽象套话 (L5.12)", pats.get("passive_abstraction", ""), "把「该设计体现了…/上述策略基于…考量」改回具体研究者决策原因与工程约束。", False, 0),
    ):
        cnt = count_regex(pat, clean, flags) if pat else 0
        val = float(cnt) if use_raw else (cnt / per_1k)
        unit = f"检出 {cnt} 处" if use_raw else f"检出 {cnt} 处 ｜ {val:.1f} 处/千字{short_note}"
        cfg = th.get(key, {"warn": 1.0, "fail": 2.5, "lower_is_better": True})
        add_metric(key, label, eval_threshold(val, cfg, cnt, short_sample if use_raw else short_density), val, unit, tip, cnt)

    sh_a_re = re.compile(pats["stacked_hedging_tier_a"]) if "stacked_hedging_tier_a" in pats else None
    sh_b_re = re.compile(pats["stacked_hedging_tier_b"]) if "stacked_hedging_tier_b" in pats else None
    sh_cnt, sh_samples = detect_stacked_hedging_zh(sentences, sh_a_re, sh_b_re)
    sh_dens = sh_cnt / per_1k
    sh_th = th.get("stacked_hedging_per_1k", {"warn": 0.8, "fail": 2.0, "lower_is_better": True})
    sh_sample = f"（如「{sh_samples[0]}」）" if sh_samples else ""
    add_metric(
        "stacked_hedging_per_1k",
        "单句叠床架屋多重限定 (L5.13)",
        eval_threshold(sh_dens, sh_th, sh_cnt, short_density),
        sh_dens,
        f"检出 {sh_cnt} 句 ｜ {sh_dens:.1f} 句/千字{sh_sample}{short_note}",
        "遵守单句 ≤1 处审慎限定原则，清理「可能在一定程度上潜在地」「或许在很大程度上」等堆叠限定。",
        sh_cnt,
    )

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

    # 19. 学术模式专属检测（含 v2.5 理论起笔、双档位口语拦截、5信号过度清洗守卫）
    if mode == "academic":
        ban_words = list(rules["academic_colloquialisms"])
        if reg_cfg["semi_colloquial_in_hard_ban"]:
            ban_words.extend(rules.get("academic_semi_colloquialisms", []))
        col_hits = [w for w in ban_words if w in clean_lex]
        col_cnt = count_lexicon_non_overlapping(ban_words, clean_lex)
        tone_hits = re.findall(pats["academic_tone_particles"], clean, re.MULTILINE)
        total_col = col_cnt + len(tone_hits)
        hit_preview = col_hits[:4] + [f"语气词「{t}」" for t in tone_hits[:3]]
        reg_label = "硕博高严谨档含半口语" if reg_cfg["semi_colloquial_in_hard_ban"] else "口语/江湖体/语气词"
        add_metric(
            "academic_colloquialisms_count",
            f"学术语体禁词（{reg_label}）",
            eval_threshold(float(total_col), th["academic_colloquialisms_count"], total_col, False),
            float(total_col),
            f"命中 {total_col} 处" + (f"（{', '.join(hit_preview)}）" if hit_preview else ""),
            "论文场景严禁网络口语、江湖体俗语与句尾语气词（呢/吧/呀/嘛等）；strict 档同时禁用半口语口水词，应以平实规范书面语表达。",
            total_col,
        )

        slogan_n, slogan_elig, _ = analyze_short_slogan_openers_zh(paragraphs)
        slogan_ratio = slogan_n / max(slogan_elig, 1) if slogan_elig else 0.0
        slogan_v = eval_threshold(slogan_ratio, th["short_slogan_openers_ratio"], slogan_n, short_sample)
        if slogan_elig < 3 and slogan_v == "FAIL":
            slogan_v = "WARN"
        add_metric(
            "short_slogan_openers_ratio",
            "段首电报式短口号断言 (L2.9)",
            slogan_v,
            slogan_ratio,
            f"{slogan_n}/{slogan_elig} 个多句段以 ≤15 字短断言句起段（{slogan_ratio * 100:.1f}%）",
            "废除「通用大模型并不能直接搬进课堂。/改进集中在三处。」式段首短口号，直接用逗号并入首句自然展开。",
            slogan_n,
        )

        theory_re = re.compile(pats["theory_first_opener"]) if "theory_first_opener" in pats else None
        theory_n = (
            sum(1 for p in paragraphs if theory_re.match(p.lstrip("“\"「（( ")))
            if theory_re is not None
            else 0
        )
        theory_ratio = theory_n / max(len(paragraphs), 1) if paragraphs else 0.0
        theory_th = th.get("theory_first_opener_ratio", {"warn": 0.20, "fail": 0.35, "lower_is_better": True})
        theory_v = eval_threshold(theory_ratio, theory_th, theory_n, short_sample)
        if len(paragraphs) < 5 and theory_v == "FAIL":
            theory_v = "WARN"
        add_metric(
            "theory_first_opener_ratio",
            "段首理论套壳起笔占比 (L3.9)",
            theory_v,
            theory_ratio,
            f"{theory_n}/{max(len(paragraphs), 1)} 段以「依据/基于/在…理论/范式/视角下」起笔（{theory_ratio * 100:.1f}%）",
            "避免段首反复用宏大理论/范式/视角空转起笔，优先从具体现象、数据冲突或工程边界切入。",
            theory_n,
        )

        abs_cnt = count_lexicon_non_overlapping(rules["abstract_high_freq"], clean_lex)
        abs_dens = abs_cnt / per_1k
        add_metric(
            "abstract_high_freq_per_1k",
            "摘要/导语高频AI套语",
            eval_threshold(abs_dens, th["abstract_high_freq_per_1k"], abs_cnt, short_density),
            abs_dens,
            f"命中 {abs_cnt} 处 ｜ {abs_dens:.1f} 处/千字{short_note}",
            "摘要与结论须减少「本文旨在/本文基于/研究表明/据调查」堆叠；仅可在作者已完成全部事实时做零新增去模板重构并逐句核签。",
            abs_cnt,
        )

        prose_fw_ratio = sum(prose_txt.count(c) for c in fw_chars) / max(prose_cjk, 1)
        over_san_score, over_san_reasons, coh_per_1k = analyze_over_sanitization_zh(
            prose_txt,
            prose_lex,
            prose_sents,
            prose_paras,
            prose_chars,
            prose_cjk,
            prose_per_1k,
            conn_count,
            prose_fw_ratio,
            rules,
            register,
            reg_cfg,
        )
        os_th = th.get("over_sanitization_score", {"warn": 0, "fail": 1, "lower_is_better": True})
        os_v = eval_threshold(float(over_san_score), os_th, over_san_score, False)
        os_detail = (
            f"触发信号分 {over_san_score}（{'；'.join(over_san_reasons)}）｜ 自然衔接 {coh_per_1k:.1f}/千字"
            if over_san_reasons
            else f"触发信号分 0（未见过度清洗退化）｜ 自然衔接 {coh_per_1k:.1f}/千字"
        )
        add_metric(
            "over_sanitization_score",
            "过度清洗/小学生体与口水化退化守卫",
            os_v,
            float(over_san_score),
            os_detail,
            "严防「删光连接词+强拆碎短句」退化为小学生作文，或盲目口语注水/一逗到底巨段；按噪声预算每千字保留 2–3 处自然过渡与 60–110 字舒展学术复句。",
            over_san_score,
        )

    # 20. 引文健康与追踪链接预检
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

    top_paras = score_paragraphs_zh(
        paragraphs_md,
        rules,
        mode,
        top_n,
        register=register,
        ignore_terms=ignore_terms,
        allow_first_leading_bom=(not strip),
    )
    return {
        "lang": "zh",
        "mode": mode,
        "register": register if mode == "academic" else None,
        "rules_version": rules.get("version", "2.5.0"),
        "total_chars": total_chars,
        "cjk_chars": cjk_count,
        "placeholders_count": placeholders_count,
        "sentences": len(sentences),
        "paragraphs": len(paragraphs),
        "paragraph_split_mode": split_mode,
        "short_sample": short_sample,
        "integrity_alerts": integrity_alerts,
        "advisories": advisories,
        "metrics": metrics,
        "top_risk_paragraphs": top_paras,
    }


def scan_en(
    raw_text: str,
    rules: Dict[str, Any],
    mode: str,
    strip: bool,
    top_n: int,
    ignore_terms: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Run deterministic English checks using rules_en.json (v2.5.0, 17 thresholds)."""
    pats = rules["patterns"]
    th = rules["thresholds"]
    limits = rules.get("limits", {})
    noise_budget = rules.get("noise_budget", {})

    # Integrity hygiene runs BEFORE strip_non_prose
    integrity_alerts = check_integrity_hygiene(raw_text, mode=mode)

    placeholders_count = len(PLACEHOLDER_RE.findall(raw_text))
    citation_alerts = re.findall(pats["citation_tracking_params"], raw_text, re.IGNORECASE) + re.findall(
        pats["malformed_doi"], raw_text, re.IGNORECASE
    )

    prose_md, clean = strip_non_prose(raw_text) if strip else (raw_text, raw_text)
    clean_lex = mask_locked_terms(clean, ignore_terms)
    words = re.findall(r"[A-Za-z0-9'-]+", clean)
    total_words = len(words)
    per_500w = max(total_words / 500.0, 0.05)
    short_sample = total_words < 100
    short_density = total_words < 500
    short_note = " (sample <100 words; density is indicative)" if short_sample else ""

    sentences = split_sentences_en(clean)
    paragraphs, split_mode = split_paragraphs(clean)
    paragraphs_md, _ = split_paragraphs(prose_md)

    metrics: List[Dict[str, Any]] = []
    advisories: List[str] = []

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

    mean_w = 0.0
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
            "Target CV >= 0.35: alternate natural medium claims with deeper analytical sentences without choppy slogan fragments.",
        )
    else:
        if sentences:
            mean_w = statistics.mean(len(re.findall(r"[A-Za-z0-9'-]+", s)) for s in sentences)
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
            "Vary paragraph scope: concise pivots mixed with deeper analytical arguments.",
        )

    # Overlong dense paragraph ratio (v2.5: >200w, severe >=250w, <3 para FAIL->WARN guard)
    overlong_w = int(limits.get("overlong_para_words", 200))
    severe_w = int(limits.get("overlong_para_severe_words", 250))
    overlong_n, severe_n, _ = analyze_overlong_paragraphs_en(paragraphs, limits)
    overlong_ratio = overlong_n / max(len(paragraphs), 1) if paragraphs else 0.0
    overlong_th = th.get("overlong_para_ratio", {"warn": 0.25, "fail": 0.45, "lower_is_better": True})
    overlong_v = eval_threshold(overlong_ratio, overlong_th, overlong_n, short_sample)
    if len(paragraphs) < 3 and overlong_v == "FAIL":
        overlong_v = "WARN"
    add_metric(
        "overlong_para_ratio",
        "Overlong Dense Paragraph Ratio",
        overlong_v,
        overlong_ratio,
        f"{overlong_n}/{max(len(paragraphs), 1)} paras > {overlong_w}w ({overlong_ratio * 100:.0f}%, >= {severe_w}w: {severe_n})",
        f"Paragraphs exceeding {overlong_w} words (especially >= {severe_w}w) amplify neural detector confidence; split along argument pivots into uneven 90–170w paragraphs.",
        overlong_n,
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

    lex_cnt = count_word_matches_en(rules["ai_lexicon"], clean_lex)
    lex_dens = lex_cnt / per_500w
    add_metric(
        "ai_lexicon_per_500w",
        "High-Excess English AI Lexicon",
        eval_threshold(lex_dens, th["ai_lexicon_per_500w"], lex_cnt, short_density),
        lex_dens,
        f"{lex_cnt} hits | {lex_dens:.1f}/500w{short_note}",
        "Replace 'delves/underscores/showcasing/pivotal/tapestry/multifaceted' with domain-specific verbs and facts.",
        lex_cnt,
    )

    conn_cnt = count_word_matches_en(rules["connectors"], clean)
    conn_dens = conn_cnt / per_500w
    add_metric(
        "connectors_per_500w",
        "Formulaic Transition Density",
        eval_threshold(conn_dens, th["connectors_per_500w"], conn_cnt, short_density),
        conn_dens,
        f"{conn_cnt} hits | {conn_dens:.1f}/500w{short_note}",
        "Trim 'Furthermore/Moreover/In conclusion'; keep a natural Noise Budget of 1–3 transitions per 500w rather than stripping all cohesion.",
        conn_cnt,
    )

    for key, label, pat, tip, flags in (
        ("ing_tails_per_500w", "Superficial -ing Participle Tails", pats["ing_tails"], "Drop trailing ', highlighting/showcasing...' clauses or turn into evidence-backed claims.", re.IGNORECASE),
        ("negative_parallelism_per_500w", "Negative Parallelisms (not just X, but Y)", pats["negative_parallelism"], "State the positive finding directly unless correcting an explicit prior misconception.", re.IGNORECASE),
        ("copula_avoidance_per_500w", "Copula Avoidance (serve as / play a crucial role)", pats["copula_avoidance"], "Use plain 'is/are/has' or exact mechanism verbs instead of 'serve as/stand as/boast/play a crucial role'.", re.IGNORECASE),
        ("formulaic_closing_per_500w", "Formulaic Limitations/Discussion Closings", pats.get("formulaic_closing", ""), "Replace 'pave the way/lays the groundwork/valuable insights/future research should explore' with concrete next-step bounds and sample constraints.", re.IGNORECASE),
        ("rule_of_three_per_500w", "Rule-of-Three Lists (X, Y, and Z)", pats["rule_of_three"], "Vary list counts (2 or 4) or expand asymmetric items into narrative sentences.", 0),
        ("bold_heading_stack_per_500w", "Bold Lead-in List Stacks", pats["bold_heading_stack"], "Fold '**Label**: explanation' bullet stacks into uneven prose paragraphs.", re.MULTILINE),
        ("vague_attribution_per_500w", "Vague Attribution Without Citations", pats["vague_attribution"], "Name the exact authors/year/dataset or remove unverified generalizations.", re.IGNORECASE),
    ):
        source = prose_md if key == "bold_heading_stack_per_500w" else clean
        cnt = count_regex(pat, source, flags) if pat else 0
        dens = cnt / per_500w
        cfg = th.get(key, {"warn": 1.0, "fail": 2.5, "lower_is_better": True})
        add_metric(
            key,
            label,
            eval_threshold(dens, cfg, cnt, short_density),
            dens,
            f"{cnt} hits | {dens:.1f}/500w{short_note}",
            tip,
            cnt,
        )

    # Stacked hedging per 500w (v2.5)
    pair_re = re.compile(pats["stacked_hedging_pair"], re.IGNORECASE) if "stacked_hedging_pair" in pats else None
    token_re = re.compile(pats["hedge_token"], re.IGNORECASE) if "hedge_token" in pats else None
    sh_cnt = count_stacked_hedging_en(sentences, pair_re, token_re)
    sh_dens = sh_cnt / per_500w
    sh_th = th.get("stacked_hedging_per_500w", {"warn": 1.0, "fail": 2.5, "lower_is_better": True})
    add_metric(
        "stacked_hedging_per_500w",
        "Stacked Epistemic Hedging",
        eval_threshold(sh_dens, sh_th, sh_cnt, short_density),
        sh_dens,
        f"{sh_cnt} sentences | {sh_dens:.1f}/500w{short_note}",
        "Keep <= 1 epistemic hedge per sentence; cut redundant stacks like 'may potentially', 'could arguably', or >=3 hedges in one sentence.",
        sh_cnt,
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

    int_th = th.get("integrity_alerts_count", {"warn": 0, "fail": 0, "lower_is_better": True})
    int_summary = _summarize_integrity_alerts(integrity_alerts, lang="en")
    add_metric(
        "integrity_alerts_count",
        "Encoding Integrity / Invisible Char & Homoglyph Alerts",
        eval_threshold(float(len(integrity_alerts)), int_th, len(integrity_alerts), False),
        float(len(integrity_alerts)),
        f"{len(integrity_alerts)} alert(s)" + (f" ({int_summary})" if int_summary else ""),
        "Never inject zero-width characters or Cyrillic/Greek homoglyphs (triggers Turnitin Integrity Flags); if copied from PDFs/web pages, paste as plain text to clean hidden codepoints.",
        len(integrity_alerts),
    )

    # Non-FAIL diagnostic advisories (academic mode)
    min_mean_w = float(noise_budget.get("academic_min_mean_sentence_words", 11.0))
    if mode == "academic" and total_words >= 150 and len(sentences) >= 8 and mean_w < min_mean_w and conn_cnt == 0:
        advisories.append(
            f"[TIP] 检测到英文学术文本过短切碎且零过渡词（均句长 {mean_w:.1f} < {min_mean_w:.0f} 词），谨防过度清洗劣化为碎片文风；建议保留 1–3 处自然衔接并恢复完整论证复句。"
        )
    if mode == "academic" and "inline_citation_en" in pats and "critical_citation_cue" in pats:
        en_cits = count_regex(pats["inline_citation_en"], clean, 0)
        en_crit = count_regex(pats["critical_citation_cue"], clean, re.IGNORECASE)
        if en_cits >= 6 and en_crit == 0:
            advisories.append(
                f"[TIP] 检出 {en_cits} 处引文但缺少对照/批判性引文线索（EMNLP 2026 人类基线约 21% 支持 / 19% 对照批判 / 60% 中立），建议在文献综述或讨论段补入与近期细分研究的前提或结果对照。"
            )

    top_paras = score_paragraphs_en(
        paragraphs_md,
        rules,
        top_n,
        mode=mode,
        ignore_terms=ignore_terms,
        allow_first_leading_bom=(not strip),
    )
    return {
        "lang": "en",
        "mode": mode,
        "register": None,
        "rules_version": rules.get("version", "2.5.0"),
        "total_words": total_words,
        "placeholders_count": placeholders_count,
        "sentences": len(sentences),
        "paragraphs": len(paragraphs),
        "paragraph_split_mode": split_mode,
        "short_sample": short_sample,
        "integrity_alerts": integrity_alerts,
        "advisories": advisories,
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
    register: str = "undergrad",
    ignore_terms: Optional[List[str]] = None,
) -> Dict[str, Any]:
    """Unified entry point returning structured scan results."""
    if register not in ("undergrad", "strict"):
        raise ValueError(f"--register 必须为 undergrad 或 strict，当前值为 {register!r}。")
    resolved_lang = detect_language(raw_text) if lang == "auto" else lang
    rules = load_rules(rules_dir, resolved_lang)
    if resolved_lang == "zh":
        report = scan_zh(raw_text, rules, mode, strip, top_n, register=register, ignore_terms=ignore_terms)
    else:
        report = scan_en(raw_text, rules, mode, strip, top_n, ignore_terms=ignore_terms)
    return summarize_report(report)


def compare_reports(
    before_rep: Dict[str, Any],
    after_rep: Dict[str, Any],
    before_text: Optional[str] = None,
    after_text: Optional[str] = None,
    dual_reduce: bool = False,
    overlap_len: int = 8,
    strip: bool = True,
    ignore_terms: Optional[List[str]] = None,
    stage: str = "full",
) -> Dict[str, Any]:
    """Compute metric-by-metric delta, char parity, consecutive overlap, and stage-aware dual-reduce guards."""
    overlap_len = _validate_overlap_len(overlap_len)
    if stage not in ("ai-first", "plagiarism-pass", "full"):
        raise ValueError(f"--stage 必须为 ai-first / plagiarism-pass / full，当前值为 {stage!r}。")
    cleaned_ignored = sorted({t.strip() for t in (ignore_terms or []) if t and t.strip()})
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

    b_size = before_rep.get("total_chars", before_rep.get("total_words", 0))
    a_size = after_rep.get("total_chars", after_rep.get("total_words", 0))
    if b_size > 0:
        ratio = round(a_size / b_size, 3)
        delta_pct = round((a_size - b_size) / b_size * 100.0, 1)
    elif a_size == 0:
        ratio = 1.0
        delta_pct = 0.0
    else:
        ratio = round(float(a_size), 3)
        delta_pct = round(float(a_size) * 100.0, 1)
    char_parity = {
        "before": b_size,
        "after": a_size,
        "ratio": ratio,
        "delta_pct": delta_pct,
    }

    overlaps: List[str] = []
    if before_text is not None and after_text is not None and after_rep["lang"] == "zh":
        overlaps = find_consecutive_cjk_overlaps(
            before_text,
            after_text,
            min_len=overlap_len,
            strip=strip,
            ignore_terms=cleaned_ignored,
        )

    dual_reduce_result: Optional[Dict[str, Any]] = None
    if dual_reduce:
        if b_size == 0 and a_size > 0:
            parity_v = "FAIL"
        else:
            parity_deviation = abs(ratio - 1.0)
            if parity_deviation > 0.25:
                parity_v = "FAIL"
            elif parity_deviation > 0.15:
                parity_v = "WARN"
            else:
                parity_v = "PASS"

        ai_regression_guard: Optional[Dict[str, Any]] = None
        if stage == "plagiarism-pass":
            regressions: List[Dict[str, Any]] = []
            for bm in before_rep["metrics"]:
                am = after_map.get(bm["key"])
                if not am:
                    continue
                if VERDICT_RANK.get(am["verdict"], 0) > VERDICT_RANK.get(bm["verdict"], 0):
                    regressions.append(
                        {
                            "key": bm["key"],
                            "name": bm["name"],
                            "before_verdict": bm["verdict"],
                            "after_verdict": am["verdict"],
                            "before_value": bm["value"],
                            "after_value": am["value"],
                        }
                    )
            reg_v = "FAIL" if regressions else "PASS"
            ai_regression_guard = {"verdict": reg_v, "regressions": regressions}

        if after_rep["lang"] == "zh":
            if stage == "ai-first":
                overlap_v = "INFO"
                note = "阶段 1（先降 AI）：连续重合仅作信息参考；请先在唯一指定平台复测，确认 AI 率压至校内红线下 5–10 个百分点安全缓冲带，再进入阶段 2（--stage plagiarism-pass）局部降查重。"
                status = parity_v
            elif stage == "plagiarism-pass":
                overlap_v = "FAIL" if len(overlaps) > 0 else "PASS"
                reg_v = ai_regression_guard["verdict"] if ai_regression_guard else "PASS"
                note = (
                    "[FAIL] 降重阶段检测到 AI 痕迹回弹，请人工局部微调，严禁再次整段交由大模型润色。"
                    if reg_v == "FAIL"
                    else None
                )
                verdicts = (parity_v, overlap_v, reg_v)
                status = "FAIL" if "FAIL" in verdicts else ("WARN" if "WARN" in verdicts else "PASS")
            else:
                overlap_v = "FAIL" if len(overlaps) > 0 else "PASS"
                note = None
                status = (
                    "FAIL"
                    if ("FAIL" in (parity_v, overlap_v))
                    else ("WARN" if "WARN" in (parity_v, overlap_v) else "PASS")
                )
        else:
            overlap_v = "N/A"
            note = "连续中文重合检查仅适用于中文学术双降；英文 SCI 严禁同义词洗稿以防 Turnitin AI Bypasser。"
            if stage == "plagiarism-pass" and ai_regression_guard and ai_regression_guard["verdict"] == "FAIL":
                note += " [FAIL] 降重阶段检测到 AI 痕迹回弹，请人工局部微调，严禁再次整段交由大模型润色。"
                status = "FAIL"
            else:
                status = parity_v

        dual_reduce_result = {
            "enabled": True,
            "stage": stage,
            "overlap_threshold": overlap_len,
            "ignored_terms": cleaned_ignored,
            "char_parity_verdict": parity_v,
            "overlap_verdict": overlap_v,
            "overlaps": overlaps,
            "ai_regression_guard": ai_regression_guard,
            "note": note,
            "status": status,
        }

    return {
        "before_summary": before_rep["summary"],
        "after_summary": after_rep["summary"],
        "deltas": deltas,
        "char_parity": char_parity,
        "overlap_threshold": overlap_len,
        "ignored_terms": cleaned_ignored,
        "overlaps_ge_n": overlaps,
        "dual_reduce": dual_reduce_result,
        "after": after_rep,
    }


def print_text_report(report: Dict[str, Any], verbose: bool = False) -> None:
    print("=" * 66)
    reg_part = f" | register={report['register']}" if report.get("register") else ""
    print(f"ai-low-low 扫描报告（lang={report['lang']} | mode={report['mode']}{reg_part} | v{report['rules_version']}）")
    print("=" * 66)
    if report["lang"] == "zh":
        print(
            f"正文约 {report['total_chars']} 字（汉字 {report.get('cjk_chars', 0)}）｜ {report['sentences']} 句 ｜ "
            f"{report['paragraphs']} 段（分段模式: {report['paragraph_split_mode']}）"
        )
    else:
        print(
            f"Prose ~{report['total_words']} words | {report['sentences']} sentences | "
            f"{report['paragraphs']} paras ({report['paragraph_split_mode']})"
        )
    if report.get("placeholders_count"):
        print(f"提示: 已自动剥离 {report['placeholders_count']} 处 [待作者补充/TODO] 占位符，不干扰句长与词频统计。")
    if report["paragraph_split_mode"] in ("single_newline_fallback", "mixed_single_newline"):
        print(f"提示: 已自动启用单换行段落识别（{report['paragraph_split_mode']}，兼容 Word/WPS 粘贴稿）。")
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

    if report.get("advisories"):
        print("-" * 66)
        print("诊断提示（非门禁，供优化参考）:")
        for adv in report["advisories"]:
            print(f"  {adv}")

    print("-" * 66)
    s = report["summary"]
    if s["FAIL"]:
        print(f"结论: {s['FAIL']} 项 FAIL，{s['WARN']} 项 WARN —— 建议按「编码卫生 → 结构 → 句式 → 去压缩与词汇」顺序定向处理。")
    elif s["WARN"]:
        print(f"结论: 无 FAIL，{s['WARN']} 项 WARN —— 规整度基本可控，可对 WARN 项做轻量微调。")
    else:
        print("结论: 全部 PASS —— 统计规整度与确定性特征健康。")
    print(
        "提示: 本脚本仅检测确定性规则与统计特征，全部 PASS 并不代表必然通过商业神经网络 AIGC 分类器"
        "（知网/维普/万方/PaperMomo/Turnitin/GPTZero 等）；请配合 scripts/fact_diff.py 核对事实完整性，并以目标送审平台实测为准。"
    )


def print_compare_report(cmp_data: Dict[str, Any], verbose: bool = False) -> None:
    print("=" * 66)
    print("ai-low-low 改前/改后对比报告")
    print("=" * 66)
    bs, as_ = cmp_data["before_summary"], cmp_data["after_summary"]
    cp = cmp_data["char_parity"]
    print(f"改前: FAIL {bs['FAIL']} / WARN {bs['WARN']} / PASS {bs['PASS']} (约 {cp['before']} 字/词)")
    print(f"改后: FAIL {as_['FAIL']} / WARN {as_['WARN']} / PASS {as_['PASS']} (约 {cp['after']} 字/词，变化 {cp['delta_pct']:+.1f}%)")
    dr = cmp_data.get("dual_reduce")
    if dr:
        dr_threshold = _safe_overlap_threshold(dr.get("overlap_threshold", cmp_data.get("overlap_threshold")))
        stage = dr.get("stage", "full")
        stage_part = f" (stage={stage})" if stage != "full" else ""
        print(
            f"双降守门{stage_part}: [{dr['status']}] 字数一致性 [{dr['char_parity_verdict']}] (比例 {cp['ratio']:.3f}) ｜ "
            f"连续 ≥{dr_threshold} 字中文重合 [{dr['overlap_verdict']}] ({len(dr['overlaps'])} 处)"
        )
        reg_guard = dr.get("ai_regression_guard")
        if reg_guard is not None:
            print(
                f"  - AI 回弹守门: [{reg_guard['verdict']}]"
                + (f"（回弹指标 {len(reg_guard['regressions'])} 项）" if reg_guard["regressions"] else "（0 项 AI 指标回弹）")
            )
            for reg in reg_guard["regressions"][:8]:
                print(
                    f"    * [回弹] {reg['name']}: {reg['before_value']} -> {reg['after_value']} "
                    f"[{reg['before_verdict']} -> {reg['after_verdict']}]"
                )
        dr_ignored = dr.get("ignored_terms") or []
        if dr_ignored:
            suffix = " 等" if len(dr_ignored) > 8 else ""
            print(f"  - 已豁免锁定术语 ({len(dr_ignored)} 项): {', '.join(dr_ignored[:8])}{suffix}")
        if dr.get("note"):
            print(f"  - 说明: {dr['note']}")
        elif stage == "full" and cmp_data.get("after", {}).get("lang") == "zh":
            print("  - 操作顺序建议: 先降 AI 率至唯一指定平台红线下 5–10pp 安全缓冲带，再进入局部降查重（阶段 2 严禁再次整段交大模型润色）。")
        for ov in dr["overlaps"][:10]:
            print(f"  - 重合片段: 「{ov}」({len(ov)}字)")
        if len(dr["overlaps"]) > 10:
            print(f"  - ... 其余 {len(dr['overlaps']) - 10} 处重合略")
    else:
        if cmp_data.get("overlaps_ge_n"):
            ov_threshold = _safe_overlap_threshold(cmp_data.get("overlap_threshold"))
            print(
                f"信息: 检测到 {len(cmp_data['overlaps_ge_n'])} 处连续 ≥{ov_threshold} 字中文重合（若需双降请启用 --dual-reduce）。"
            )
        top_ignored = cmp_data.get("ignored_terms") or []
        if top_ignored:
            suffix = " 等" if len(top_ignored) > 8 else ""
            print(f"  - 已豁免锁定术语 ({len(top_ignored)} 项): {', '.join(top_ignored[:8])}{suffix}")
    print("-" * 66)
    for d in cmp_data["deltas"]:
        arrow = f"{d['before_verdict']} -> {d['after_verdict']}"
        print(f"  * {d['name']}: {d['before_value']} -> {d['after_value']} ({d['delta']:+.3f}) [{arrow}]")
    print_text_report(cmp_data["after"], verbose=verbose)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="scan.py",
        description="ai-low-low v2.5.0 零依赖中英双语 AI 痕迹扫描、编码卫生预检与分阶段双降对比工具",
    )
    parser.add_argument("file", nargs="?", help="待检文本路径；留空时从标准输入读取")
    parser.add_argument("-v", "--verbose", action="store_true", help="显示全部指标的改写建议（含 PASS 项）")
    parser.add_argument("--mode", choices=("general", "academic"), default="general", help="扫描模式（默认 general）")
    parser.add_argument(
        "--register",
        choices=("undergrad", "strict"),
        default="undergrad",
        help="学术语体档位（仅限 --mode academic：undergrad 本科平实通顺档[默认] / strict 硕博核心期刊高严谨档）",
    )
    parser.add_argument("--lang", choices=("auto", "zh", "en"), default="auto", help="语种选择（默认 auto 自动识别）")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    parser.add_argument("--compare", nargs=2, metavar=("BEFORE", "AFTER"), help="对比改前与改后两份文本文件")
    parser.add_argument("--dual-reduce", action="store_true", help="配合 --compare 启用本科论文双降守门（字数 ±15%% + 连续 ≥N（默认 8）字中文重合检查，可配 --stage 与 --ignore-terms）")
    parser.add_argument(
        "--stage",
        choices=("ai-first", "plagiarism-pass", "full"),
        default="full",
        help="配合 --compare --dual-reduce 的双降阶段（ai-first 先降AI / plagiarism-pass 再降查重+防AI回弹 / full 完整双降[默认]）",
    )
    parser.add_argument("--overlap-len", type=int, default=None, help="配合 --compare（含 --dual-reduce）的连续中文重合检测阈值（默认 8 字，须 >= 2）")
    parser.add_argument("--ignore-terms", action="append", default=[], help="锁定专业术语（单文件扫描预屏蔽词库误报；--compare 下同时豁免连续重合；支持逗号分隔或多次传参）")
    parser.add_argument("--terms-file", help="锁定专业术语文件路径（每行一条，支持 # 注释；单文件扫描与 --compare 均生效）")
    parser.add_argument("--top", type=int, default=5, help="输出 Top-N 高风险段落数（默认 5）")
    parser.add_argument("--no-strip", action="store_true", help="跳过代码块/表格/公式/标题/占位符/参考文献剥离（调试用）")
    parser.add_argument("--rules-dir", type=Path, default=DEFAULT_RULES_DIR, help="规则 JSON 目录路径")
    return parser


def _parse_ignore_terms(raw_items: List[str], terms_file: Optional[str]) -> List[str]:
    terms: List[str] = []
    for item in raw_items:
        for part in re.split(r"[,，;；]+", item):
            if part.strip():
                terms.append(part.strip())
    if terms_file:
        for line in read_text_safe(terms_file).splitlines():
            s = line.strip()
            if s and not s.startswith("#"):
                terms.append(s)
    return terms


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    strip = not args.no_strip

    try:
        if args.register != "undergrad" and args.mode != "academic":
            print("错误: --register 仅适用于 --mode academic（--mode general 下不支持指定非默认学术档位）。", file=sys.stderr)
            return 2

        overlap_len = 8 if args.overlap_len is None else _validate_overlap_len(args.overlap_len)
        if args.stage != "full" and not (args.compare and args.dual_reduce):
            print("错误: --stage 必须配合 --compare BEFORE AFTER --dual-reduce 使用。", file=sys.stderr)
            return 2
        if not args.compare:
            if args.dual_reduce:
                print("错误: --dual-reduce 必须配合 --compare BEFORE AFTER 使用。", file=sys.stderr)
                return 2
            if args.overlap_len is not None:
                print("错误: --overlap-len 必须配合 --compare BEFORE AFTER 使用。", file=sys.stderr)
                return 2

        ignore_terms = _parse_ignore_terms(args.ignore_terms, args.terms_file)

        if args.compare:
            if args.file is not None:
                print("错误: 使用 --compare BEFORE AFTER 时不能同时提供位置文件参数。", file=sys.stderr)
                return 2
            before_text = read_text_safe(args.compare[0])
            after_text = read_text_safe(args.compare[1])
            if not before_text.strip() or not after_text.strip():
                print("错误: --compare 输入文件不能为空。", file=sys.stderr)
                return 2
            before_rep = run_scan(
                before_text,
                args.rules_dir,
                args.mode,
                args.lang,
                strip,
                args.top,
                register=args.register,
                ignore_terms=ignore_terms,
            )
            after_rep = run_scan(
                after_text,
                args.rules_dir,
                args.mode,
                args.lang,
                strip,
                args.top,
                register=args.register,
                ignore_terms=ignore_terms,
            )
            cmp_data = compare_reports(
                before_rep,
                after_rep,
                before_text=before_text,
                after_text=after_text,
                dual_reduce=args.dual_reduce,
                overlap_len=overlap_len,
                strip=strip,
                ignore_terms=ignore_terms,
                stage=args.stage,
            )
            if args.json:
                print(json.dumps(cmp_data, ensure_ascii=False, indent=2))
            else:
                print_compare_report(cmp_data, verbose=args.verbose)
            dr_fail = bool(cmp_data.get("dual_reduce") and cmp_data["dual_reduce"]["status"] == "FAIL")
            return 1 if (after_rep["summary"]["FAIL"] > 0 or dr_fail) else 0

        if args.file is None and sys.stdin.isatty():
            parser.print_help()
            return 2

        text = read_text_safe(args.file)
        if not text.strip():
            print("错误: 输入内容为空。", file=sys.stderr)
            return 2

        report = run_scan(
            text,
            args.rules_dir,
            args.mode,
            args.lang,
            strip,
            args.top,
            register=args.register,
            ignore_terms=ignore_terms,
        )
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
