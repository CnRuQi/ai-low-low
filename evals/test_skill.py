#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Automated verification and regression suite for the ai-low-low skill."""

from __future__ import annotations

import json
import re
import statistics
import subprocess
import sys
import unittest
from pathlib import Path


SKILL_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = SKILL_DIR / "scripts"
ASSETS_DIR = SKILL_DIR / "assets"
REFS_DIR = SKILL_DIR / "references"
FIXTURES_DIR = SKILL_DIR / "evals" / "fixtures"

sys.path.insert(0, str(SCRIPTS_DIR))
import fact_diff  # noqa: E402
import scan  # noqa: E402


def run_cli(*args: str, input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, *args],
        input=input_bytes,
        capture_output=True,
        check=False,
    )


class TestSkillCompliance(unittest.TestCase):
    def test_skill_md_frontmatter_and_structure(self) -> None:
        text = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        lines = text.splitlines()
        self.assertLess(len(lines), 350, f"SKILL.md too long: {len(lines)} lines")
        self.assertTrue(text.startswith("---\n"))
        fm_end = text.index("\n---\n", 4)
        fm = text[4:fm_end]

        name_m = re.search(r"^name:\s*(.+)$", fm, re.MULTILINE)
        self.assertIsNotNone(name_m)
        name = name_m.group(1).strip().strip('"')
        self.assertRegex(name, r"^[a-z0-9]+(-[a-z0-9]+)*$")
        self.assertEqual(name, SKILL_DIR.name)

        desc_m = re.search(r'^description:\s*"(.+)"$', fm, re.MULTILINE)
        self.assertIsNotNone(desc_m)
        desc = desc_m.group(1)
        self.assertTrue(desc.startswith("Use when"))
        self.assertIn("Do NOT use for", desc)
        self.assertLessEqual(len(desc), 1024)

        self.assertIn("compatibility:", fm)
        self.assertIn("metadata:", fm)
        self.assertNotIn("agent_created: true\n---", fm)

        # Cross-reference bug fix check: Step 1 references 第 4 节, not 第五节
        self.assertIn("第 4 节", text)
        self.assertNotIn("按第五节五层清单", text)
        self.assertIn("《中华人民共和国学位法》", text)
        self.assertIn("《人工智能生成合成内容标识办法》", text)
        self.assertIn("Untrusted Data", text)

        # Verify all referenced files exist and use forward slashes
        self.assertNotIn("scripts\\", text)
        self.assertNotIn("references\\", text)
        for rel in re.findall(r"(?:references|scripts|assets)/[A-Za-z0-9_./-]+\.(?:md|py|json)", text):
            self.assertTrue((SKILL_DIR / rel).is_file(), f"Missing referenced file: {rel}")

    def test_long_references_have_toc(self) -> None:
        for md_path in sorted(REFS_DIR.glob("*.md")):
            lines = md_path.read_text(encoding="utf-8").splitlines()
            if len(lines) > 100:
                top = "\n".join(lines[:25])
                self.assertIn("## 目录", top, f"{md_path.name} (>100 lines) missing top TOC")

    def test_cheat_sheet_rules_single_source_sync(self) -> None:
        rules = json.loads((ASSETS_DIR / "rules_zh.json").read_text(encoding="utf-8"))
        cs = (REFS_DIR / "cheat-sheet.md").read_text(encoding="utf-8")

        all_zh_items = set()
        for c in rules["connectors"]:
            all_zh_items.add(c["label"])
        for bucket in (
            "abstract_buzzwords",
            "generic_verbs",
            "degree_adverbs",
            "inflation",
            "absolutes",
            "hedging_cliches",
        ):
            all_zh_items.update(rules[bucket])

        # Every lexicon entry in rules_zh.json must be represented in cheat-sheet Table A
        table_a = cs.split("## B.")[0]
        for token in sorted(all_zh_items):
            self.assertIn(token, table_a, f"rules_zh.json item missing from cheat-sheet Table A: {token}")

        # Verify key fixed pairs from cheat-sheet are matched in rules_zh.json
        self.assertNotIn("众所周知", [c["label"] for c in rules["connectors"]])
        self.assertIn("众所周知", rules["absolutes"])
        self.assertRegex("体现出", rules["patterns"]["tails"].replace("[，,]\\s*", ""))

    def test_eval_datasets_valid(self) -> None:
        trig = json.loads((SKILL_DIR / "evals" / "trigger_evals.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(trig["positive_queries"]), 12)
        self.assertGreaterEqual(len(trig["negative_queries"]), 12)

        beh = json.loads((SKILL_DIR / "evals" / "rewrite_evals.json").read_text(encoding="utf-8"))
        self.assertGreaterEqual(len(beh["behavioral_evals"]), 7)


class TestScanAndFactDiff(unittest.TestCase):
    def test_b01_verdict_boundaries_and_inversion_fix(self) -> None:
        # Correct caller args: warn=0.35, fail=0.25
        self.assertEqual(scan.verdict(0.30, 0.35, 0.25, lower_is_better=False), "WARN")
        self.assertEqual(scan.verdict(0.20, 0.35, 0.25, lower_is_better=False), "FAIL")
        self.assertEqual(scan.verdict(0.35, 0.35, 0.25, lower_is_better=False), "PASS")
        # B-06 strict <= warn is PASS
        self.assertEqual(scan.verdict(6.0, 6.0, 9.0, lower_is_better=True), "PASS")
        self.assertEqual(scan.verdict(1.0, 1.0, 2.0, lower_is_better=True), "PASS")
        self.assertEqual(scan.verdict(6.1, 6.0, 9.0, lower_is_better=True), "WARN")
        with self.assertRaises(ValueError):
            scan.verdict(0.30, 0.25, 0.35, lower_is_better=False)

    def test_b02_cli_verbose_file_and_stdin(self) -> None:
        utf8_file = str(FIXTURES_DIR / "zh_high_ai_utf8.txt")
        res_file = run_cli(str(SCRIPTS_DIR / "scan.py"), "-v", utf8_file, "--json")
        self.assertIn(res_file.returncode, (0, 1), res_file.stderr.decode("utf-8", "replace"))
        data = json.loads(res_file.stdout.decode("utf-8"))
        self.assertEqual(data["lang"], "zh")
        self.assertTrue(len(data["top_risk_paragraphs"]) >= 1)

        raw = (FIXTURES_DIR / "zh_high_ai_utf8.txt").read_bytes()
        res_pipe = run_cli(str(SCRIPTS_DIR / "scan.py"), "-v", "--json", input_bytes=raw)
        self.assertEqual(res_pipe.returncode, res_file.returncode)

    def test_b03_gb18030_matches_utf8_exactly(self) -> None:
        r_utf8 = run_cli(str(SCRIPTS_DIR / "scan.py"), str(FIXTURES_DIR / "zh_high_ai_utf8.txt"), "--json")
        r_gbk = run_cli(str(SCRIPTS_DIR / "scan.py"), str(FIXTURES_DIR / "zh_high_ai_gb18030.txt"), "--json")
        self.assertEqual(r_utf8.returncode, 1)
        self.assertEqual(r_gbk.returncode, 1)
        j1 = json.loads(r_utf8.stdout.decode("utf-8"))
        j2 = json.loads(r_gbk.stdout.decode("utf-8"))
        self.assertEqual(j1["total_chars"], j2["total_chars"])
        self.assertEqual(j1["summary"], j2["summary"])
        self.assertEqual(j1["metrics"], j2["metrics"])

    def test_b04_single_newline_paragraph_fallback(self) -> None:
        rep = scan.run_scan((FIXTURES_DIR / "zh_single_newline.txt").read_text(encoding="utf-8"))
        self.assertEqual(rep["paragraphs"], 6)
        self.assertEqual(rep["paragraph_split_mode"], "single_newline_fallback")
        dash = [m for m in rep["metrics"] if m["key"] == "dash_per_para"][0]
        self.assertEqual(dash["value"], 1.0)
        self.assertEqual(dash["verdict"], "PASS")

    def test_b05_normalization_short_and_long_samples(self) -> None:
        short_rep = scan.run_scan((FIXTURES_DIR / "zh_short_ai.txt").read_text(encoding="utf-8"))
        self.assertGreaterEqual(short_rep["summary"]["FAIL"], 3)

        long_rep = scan.run_scan((FIXTURES_DIR / "zh_long_human.txt").read_text(encoding="utf-8"))
        by_key = {m["key"]: m for m in long_rep["metrics"]}
        for k in ("triads_per_1k", "colon_lists_per_1k", "fake_contrast_per_1k", "connectors_per_1k"):
            self.assertEqual(by_key[k]["verdict"], "PASS", f"False trigger on long human prose: {by_key[k]}")

    def test_b07_b08_regex_precision_and_markdown_stripping(self) -> None:
        rules = scan.load_rules(ASSETS_DIR, "zh")
        # False-positive exclusions
        clean_sample = "自然而然地，基因此前已经表达，最后一公里问题及此外部干扰都在预期之中。"
        rep_clean = scan.run_scan(clean_sample, mode="general")
        conn = [m for m in rep_clean["metrics"] if m["key"] == "connectors_per_1k"][0]
        self.assertEqual(conn["raw_count"], 0)

        # Triads: single char, English/digits, 6-item non-triad
        tri_sample = "支持增、删、改操作，兼容 Python、Java、C++ 以及 GPT-4、Claude 3、Gemini，而不包括甲、乙、丙、丁、戊、己。"
        n_tri, hits = scan.count_triads_zh(rules["patterns"]["triad_chain"], tri_sample)
        self.assertEqual(n_tri, 3, f"Unexpected triad hits: {hits}")

        # Fake contrast & tails & ordinals
        fc_sample = "这并非巧合，而是必然选择。第一、先清洗，第二、再校验，体现出明显差异。"
        rep_fc = scan.run_scan(fc_sample)
        m_map = {m["key"]: m for m in rep_fc["metrics"]}
        self.assertGreaterEqual(m_map["fake_contrast_per_1k"]["raw_count"], 1)
        self.assertGreaterEqual(m_map["tails_per_1k"]["raw_count"], 1)
        self.assertGreaterEqual(m_map["ordinal_paras_per_1k"]["raw_count"], 1)

        # Markdown stripping prevents code/table/math/URL/References false positives
        md_rep = scan.run_scan((FIXTURES_DIR / "zh_markdown_mixed.md").read_text(encoding="utf-8"))
        md_map = {m["key"]: m for m in md_rep["metrics"]}
        self.assertEqual(md_map["connectors_per_1k"]["raw_count"], 0)
        self.assertEqual(md_map["colon_lists_per_1k"]["raw_count"], 0)
        self.assertEqual(md_map["inflation_absolutes_per_1k"]["raw_count"], 0)

    def test_b09_english_mode_and_compare_cli(self) -> None:
        en_rep = scan.run_scan(
            (FIXTURES_DIR / "en_sci_ai.txt").read_text(encoding="utf-8"),
            mode="academic",
            lang="auto",
        )
        self.assertEqual(en_rep["lang"], "en")
        en_map = {m["key"]: m for m in en_rep["metrics"]}
        self.assertGreaterEqual(en_map["ai_lexicon_per_500w"]["raw_count"], 4)
        self.assertGreaterEqual(en_map["ing_tails_per_500w"]["raw_count"], 1)
        self.assertGreaterEqual(en_map["negative_parallelism_per_500w"]["raw_count"], 1)
        self.assertGreaterEqual(en_map["copula_avoidance_per_500w"]["raw_count"], 1)
        self.assertGreaterEqual(en_map["rule_of_three_per_500w"]["raw_count"], 1)
        self.assertGreaterEqual(en_map["vague_attribution_per_500w"]["raw_count"], 1)
        self.assertGreaterEqual(en_map["citation_alerts_count"]["raw_count"], 2)

        # Compare mode CLI
        cmp_res = run_cli(
            str(SCRIPTS_DIR / "scan.py"),
            "--compare",
            str(FIXTURES_DIR / "zh_high_ai_utf8.txt"),
            str(FIXTURES_DIR / "zh_long_human.txt"),
            "--json",
        )
        self.assertEqual(cmp_res.returncode, 0)
        cmp_json = json.loads(cmp_res.stdout.decode("utf-8"))
        self.assertGreater(cmp_json["before_summary"]["FAIL"], cmp_json["after_summary"]["FAIL"])

    def test_b10_fact_diff_catches_mutations_and_allows_placeholders(self) -> None:
        b = (FIXTURES_DIR / "fact_before.txt").read_text(encoding="utf-8")
        a = (FIXTURES_DIR / "fact_after_mutated.txt").read_text(encoding="utf-8")
        res = fact_diff.compare_facts(b, a, strict=False)
        self.assertEqual(res["status"], "FAIL")
        self.assertIn("91.2%", res["diffs"]["numbers_units"]["missing"])
        self.assertIn("94.0%", res["diffs"]["numbers_units"]["added"])
        self.assertIn("Smith等人(2022)", res["diffs"]["citations"]["missing"])
        self.assertIn("30家", res["diffs"]["numbers_units"]["added"])
        self.assertEqual(res["placeholders_count"], 1)
        self.assertTrue(any("因果方向" in w for w in res["warnings"]))

        # Same text + only placeholder must PASS when strict=False, FAIL when strict=True
        with_ph = b + "\n[待作者补充：填入补充说明 100 条]"
        res_ok = fact_diff.compare_facts(b, with_ph, strict=False)
        self.assertEqual(res_ok["status"], "PASS")
        res_strict = fact_diff.compare_facts(b, with_ph, strict=True)
        self.assertEqual(res_strict["status"], "FAIL")


class TestPlaybookSelfConsistency(unittest.TestCase):
    def test_playbook_examples_pass_all_gates(self) -> None:
        pb = (REFS_DIR / "rewrite-playbook.md").read_text(encoding="utf-8")

        def extract_block(heading_prefix: str, marker: str) -> str:
            sec = pb.split(heading_prefix, 1)[1]
            sub = sec.split(marker, 1)[1]
            for line in sub.splitlines():
                if line.startswith("> "):
                    return line[2:].strip()
            raise AssertionError(f"Could not extract quote block after {heading_prefix} / {marker}")

        examples = [
            ("A", "### 示例 A", "**改前（典型 AI 味）**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("B", "### 示例 B", "**改前**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("C", "### 示例 C", "**改前**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("D", "### 示例 D", "**改前**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("E", "### 示例 E", "**改前**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("T3", "## 第四部分：三级台阶", "**原始（AI 味最重）**", "**第二级（版本 1", "**第三级（版本 2"),
        ]

        v1_list, v2_list = [], []
        for label, head, m0, m1, m2 in examples:
            b = extract_block(head, m0)
            v1 = extract_block(head, m1)
            v2 = extract_block(head, m2)
            v1_list.append(v1)
            v2_list.append(v2)

            fd = fact_diff.compare_facts(b, v1)
            self.assertEqual(fd["status"], "PASS", f"Example {label} V1 failed fact_diff: {fd}")

            if label in ("A", "B", "C"):
                for ver, txt in (("V1", v1), ("V2", v2)):
                    rep = scan.run_scan(txt, mode="academic")
                    col = [m for m in rep["metrics"] if m["key"] == "academic_colloquialisms_count"][0]
                    self.assertEqual(col["raw_count"], 0, f"Example {label} {ver} has colloquialisms: {col}")

            # Verify stated sentence lengths in playbook match scan.py output
            lens1 = [len(re.sub(r"\s", "", s)) for s in scan.split_sentences_zh(v1)]
            lens2 = [len(re.sub(r"\s", "", s)) for s in scan.split_sentences_zh(v2)]
            expected_l1 = " / ".join(str(x) for x in lens1)
            expected_l2 = " / ".join(str(x) for x in lens2)
            self.assertIn(expected_l1, pb, f"Example {label} V1 sentence lengths mismatch: {expected_l1}")
            self.assertIn(expected_l2, pb, f"Example {label} V2 sentence lengths mismatch: {expected_l2}")

        merged_v1 = scan.run_scan("\n\n".join(v1_list), mode="general")
        merged_v2 = scan.run_scan("\n\n".join(v2_list), mode="general")
        self.assertEqual(merged_v1["summary"]["FAIL"], 0, f"Merged V1 FAILs: {merged_v1['metrics']}")
        self.assertEqual(merged_v2["summary"]["FAIL"], 0, f"Merged V2 FAILs: {merged_v2['metrics']}")
        self.assertLessEqual(sum(1 for x in v1_list if "——" in x), 2)
        self.assertLessEqual(sum(1 for x in v2_list if "——" in x), 2)


if __name__ == "__main__":
    scan.configure_stdio()
    unittest.main()
