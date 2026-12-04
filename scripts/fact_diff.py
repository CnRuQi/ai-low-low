#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ai-low-low 确定性事实守卫核对脚本
==================================
自动抽取并逐项比对改写前后的数字/单位、日期/年份/版本号、引文编号/作者年份、
DOI/URL、LaTeX 公式与英文/符号专有名词，同时检测因果降级与 AI 追踪参数/占位 DOI，
防止“为了降 AI 味而丢失事实或偷偷编造数据”。
零依赖：仅使用 Python 3.8+ 标准库。

用法:
    python scripts/fact_diff.py before.txt after.txt
    python scripts/fact_diff.py before.txt after.txt --json

退出码: 0 = 事实无丢失且无未授权新增（可含 [待作者补充：...] 占位符）;
        1 = 存在丢失事实、未授权新增事实或高危引文告警;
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
    r"\b10\.(?:9999|0000|xxxx)/[^\s)）]+|\bDOI\s*[:：]\s*(?:10\.(?:9999|0000|xxxx)/[^\s)）]+|[^1\s][^\s)）]{3,})",
    re.IGNORECASE,
)

FORMULA_RE = re.compile(r"\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|(?<!\\)\$[^$\n]{1,120}\$")
URL_RE = re.compile(r"https?://[^\s)）>]+")
DOI_RE = re.compile(r"\b10\.\d{4,9}/[-._;()/:A-Za-z0-9]+")

CITATION_PATTERNS = [
    re.compile(r"\[\s*\d+(?:\s*[-–,，]\s*\d+)*\s*\]"),
    re.compile(
        r"(?:[A-Z][A-Za-z-]+(?:\s+et\s+al\.)?|[\u4e00-\u9fff]{2,4})(?:\s*等人)?\s*[（(]\s*\d{4}[a-z]?\s*[)）]"
    ),
    re.compile(r"\(\s*[A-Z][A-Za-z-]+(?:\s+et\s+al\.)?,\s*\d{4}[a-z]?\s*\)"),
]

DATE_VERSION_PATTERNS = [
    re.compile(r"\b\d{4}[-/]\d{1,2}(?:[-/]\d{1,2})?\b"),
    re.compile(r"\d{4}\s*年(?:\s*\d{1,2}\s*月(?:\s*\d{1,2}\s*[日号])?)?"),
    re.compile(r"\b(?:v|V)\d+(?:\.\d+){1,2}\b"),
    re.compile(r"\b(?:GB|ISO|IEEE|RFC)[-\s]*\d+(?:-\d+)?\b"),
]

NUMBER_UNIT_RE = re.compile(
    r"[±+\-]?\d+(?:\.\d+)?(?:\s*(?:%|‰|万|亿|千|百|个|条|篇|家|次|轮|项|岁|天|日|小时|分钟|秒|毫秒|字|词|倍|门|组|例|批|份|ms|s|Hz|kHz|MB|GB|TB|km|cm|mm|kg|mg))?"
    r"|(?<![A-Za-z0-9])[pP]\s*[<>=≤≥]\s*0?\.\d+"
    r"|千分之[一二三四五六七八九十百\d]+|百分之[一二三四五六七八九十百\d]+"
)

TERM_RE = re.compile(
    r"\b(?:[A-Z][A-Z0-9+.#/-]{1,}|[A-Z][a-z]+[A-Z][A-Za-z0-9]*|[a-z]+-\d+|[a-z]+-[a-z]|[a-z]-[a-z]{2,})\b"
    r"|Cronbach's\s*α|C\+\+|C#"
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


def mask_spans(text: str, regex: re.Pattern) -> Tuple[str, Counter]:
    """Extract all matches into a Counter and replace spans with spaces to prevent double extraction."""
    found: Counter = Counter()
    chars = list(text)
    for m in regex.finditer(text):
        found[normalize_token(m.group(0))] += 1
        for i in range(m.start(), m.end()):
            chars[i] = " "
    return "".join(chars), found


def extract_facts(raw_text: str) -> Dict[str, Any]:
    """Extract categorized factual anchors from text with span masking to avoid overlaps."""
    placeholders = [m.group(0) for m in PLACEHOLDER_RE.finditer(raw_text)]
    cleaned = PLACEHOLDER_RE.sub(" ", raw_text)

    alerts = TRACKING_RE.findall(cleaned) + MALFORMED_DOI_RE.findall(cleaned)

    work, formulas = mask_spans(cleaned, FORMULA_RE)
    work, urls = mask_spans(work, URL_RE)
    work, dois = mask_spans(work, DOI_RE)
    dois_urls = urls + dois

    citations: Counter = Counter()
    for pat in CITATION_PATTERNS:
        work, c = mask_spans(work, pat)
        citations += c

    dates_versions: Counter = Counter()
    for pat in DATE_VERSION_PATTERNS:
        work, d = mask_spans(work, pat)
        dates_versions += d

    # Standalone 4-digit years like 2024 not covered above
    work, standalone_years = mask_spans(work, re.compile(r"\b(?:19|20)\d{2}\b"))
    dates_versions += standalone_years

    # Extract technical acronyms before numbers so GPT-4 / RAG-2 stay as terms, not loose '4'
    terms: Counter = Counter()
    for m in TERM_RE.finditer(work):
        tok = m.group(0)
        if tok in {"DOI", "URL", "AI", "AIGC"} and len(tok) <= 4:
            # Keep AI/AIGC/DOI/URL only if not purely label-like? Keeping all acronyms consistently is fine!
            pass
        terms[tok] += 1
    work_no_terms = TERM_RE.sub(" ", work)

    numbers_units: Counter = Counter()
    for m in NUMBER_UNIT_RE.finditer(work_no_terms):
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


def diff_counters(before: Counter, after: Counter) -> Tuple[List[str], List[str]]:
    missing: List[str] = []
    added: List[str] = []
    for k, cnt in before.items():
        diff = cnt - after.get(k, 0)
        if diff > 0:
            missing.extend([k] * diff)
    for k, cnt in after.items():
        diff = cnt - before.get(k, 0)
        if diff > 0:
            added.extend([k] * diff)
    return sorted(missing), sorted(added)


def compare_facts(before_text: str, after_text: str, strict: bool = False) -> Dict[str, Any]:
    """Compare extracted facts between before and after texts."""
    b = extract_facts(before_text)
    a = extract_facts(after_text)

    diffs: Dict[str, Dict[str, List[str]]] = {}
    total_missing = 0
    total_added = 0
    for cat in b["categories"]:
        missing, added = diff_counters(b["categories"][cat], a["categories"][cat])
        diffs[cat] = {"missing": missing, "added": added}
        total_missing += len(missing)
        total_added += len(added)

    warnings: List[str] = []
    if a["causal_strong_count"] < b["causal_strong_count"] and a["causal_weak_count"] > b["causal_weak_count"]:
        warnings.append(
            f"检测到潜在因果方向弱化：强因果词 {b['causal_strong_count']}->{a['causal_strong_count']}，"
            f"仅相关表述 {b['causal_weak_count']}->{a['causal_weak_count']}，请人工核对因果方向是否被篡改。"
        )
    if b["citation_alerts"]:
        warnings.append(f"原文包含可疑引文/追踪参数（建议提交前核验或清除）：{', '.join(b['citation_alerts'])}")
    if strict and a["placeholders"]:
        warnings.append(f"--strict 模式：改后仍存在 {len(a['placeholders'])} 处未回填的 [待作者补充：...] 占位符。")

    has_fail = (
        total_missing > 0
        or total_added > 0
        or len(a["citation_alerts"]) > 0
        or (strict and len(a["placeholders"]) > 0)
    )

    return {
        "status": "FAIL" if has_fail else ("WARN" if warnings else "PASS"),
        "total_missing": total_missing,
        "total_added": total_added,
        "after_citation_alerts": a["citation_alerts"],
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
        if not d["missing"] and not d["added"]:
            print(f"[PASS] {title}: 全部保留，无未授权新增")
        else:
            print(f"[FAIL] {title}:")
            if d["missing"]:
                print(f"       丢失/被改写: {', '.join(d['missing'])}")
            if d["added"]:
                print(f"       疑似新增(未在原文出现): {', '.join(d['added'])}")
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
        description="ai-low-low 改前/改后事实锚点自动化比对工具",
    )
    parser.add_argument("before", help="改前文本路径")
    parser.add_argument("after", help="改后文本路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式")
    parser.add_argument("--strict", action="store_true", help="严格验收模式：若仍残留未替换的 [待作者补充：...] 也判 FAIL")
    args = parser.parse_args(argv)

    try:
        before_text = read_text_safe(args.before)
        after_text = read_text_safe(args.after)
        res = compare_facts(before_text, after_text, strict=args.strict)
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
