#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Automated verification and regression suite for the ai-low-low skill (v2.5.0)."""

from __future__ import annotations

import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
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

        self.assertIn("第 4 节", text)
        self.assertNotIn("按第五节五层清单", text)
        self.assertIn("《中华人民共和国学位法》", text)
        self.assertIn("《人工智能生成合成内容标识办法》", text)
        self.assertIn("Untrusted Data", text)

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
            "llm_compressed_vocab",
            "generic_verbs",
            "degree_adverbs",
            "example_cliches",
            "academic_cliches",
            "inflation",
            "absolutes",
            "hedging_cliches",
        ):
            all_zh_items.update(rules[bucket])

        table_a = cs.split("## B.")[0]
        for token in sorted(all_zh_items):
            self.assertIn(token, table_a, f"rules_zh.json item missing from cheat-sheet Table A: {token}")

        self.assertNotIn("众所周知", [c["label"] for c in rules["connectors"]])
        self.assertIn("另外", [c["label"] for c in rules["connectors"]])
        self.assertIn("众所周知", rules["absolutes"])
        self.assertNotIn("本文", rules["abstract_high_freq"])
        self.assertRegex("体现出", rules["patterns"]["tails"].replace("[，,]\\s*", ""))

    def test_eval_datasets_valid(self) -> None:
        trig = json.loads((SKILL_DIR / "evals" / "trigger_evals.json").read_text(encoding="utf-8"))
        self.assertEqual(trig["version"], "2.5.0")
        self.assertGreaterEqual(len(trig["positive_queries"]), 18)
        self.assertGreaterEqual(len(trig["negative_queries"]), 15)
        for item in trig["positive_queries"]:
            route = item["expected_route"]
            self.assertTrue((SKILL_DIR / route).is_file(), f"Missing expected_route target: {route} ({item['id']})")

        beh = json.loads((SKILL_DIR / "evals" / "rewrite_evals.json").read_text(encoding="utf-8"))
        self.assertEqual(beh["version"], "2.5.0")
        self.assertGreaterEqual(len(beh["behavioral_evals"]), 15)

    def test_v25_cross_doc_version_and_template_sync(self) -> None:
        skill_md = (SKILL_DIR / "SKILL.md").read_text(encoding="utf-8")
        readme_md = (SKILL_DIR / "README.md").read_text(encoding="utf-8")
        rules_zh = json.loads((ASSETS_DIR / "rules_zh.json").read_text(encoding="utf-8"))
        rules_en = json.loads((ASSETS_DIR / "rules_en.json").read_text(encoding="utf-8"))
        rew_evals = json.loads((SKILL_DIR / "evals" / "rewrite_evals.json").read_text(encoding="utf-8"))
        trig_evals = json.loads((SKILL_DIR / "evals" / "trigger_evals.json").read_text(encoding="utf-8"))

        # Strict v2.5.0 version sync across all 6 core manifests
        self.assertRegex(skill_md, r'version:\s*"2\.5\.0"')
        self.assertIn("v2.5.0", readme_md)
        self.assertEqual(rules_zh["version"], "2.5.0")
        self.assertEqual(rules_en["version"], "2.5.0")
        self.assertEqual(rew_evals["version"], "2.5.0")
        self.assertEqual(trig_evals["version"], "2.5.0")

        # All 5 templates must exist and be referenced in both SKILL.md and README.md
        templates_dir = ASSETS_DIR / "templates"
        expected_templates = (
            "ai-disclosure.md",
            "appeal-letter.md",
            "audit-report.md",
            "hitl-interview.md",
            "voice-profile.md",
        )
        for name in expected_templates:
            self.assertTrue((templates_dir / name).is_file(), f"Missing template: assets/templates/{name}")
            self.assertIn(f"assets/templates/{name}", skill_md, f"SKILL.md missing template reference: {name}")
            self.assertIn(name, readme_md, f"README.md missing template reference: {name}")

        # Key statutory, domain-verification, and publisher clauses in appeal-letter.md & ai-disclosure.md
        appeal_md = (templates_dir / "appeal-letter.md").read_text(encoding="utf-8")
        for clause in (
            "第三十七条",
            "第三十九条",
            "第四十一条",
            "30 日",
            "cx.cnki.net",
            "vpcs.fanyu.com",
            "vpcs.qkcnki.com",
            "wencha.wanfangdata.com.cn",
        ):
            self.assertIn(clause, appeal_md, f"appeal-letter.md missing key clause: {clause}")

        disclosure_md = (templates_dir / "ai-disclosure.md").read_text(encoding="utf-8")
        for clause in (
            "2026-05",
            "4.0",
            "复旦",
            "清华",
            "Elsevier",
            "Springer Nature",
            "Science",
            "IEEE",
            "ICMJE",
            "COPE",
        ):
            self.assertIn(clause, disclosure_md, f"ai-disclosure.md missing key clause: {clause}")

        # Exact threshold counts (51 ZH / 17 EN) emitted completely by scan_zh / scan_en
        self.assertEqual(len(rules_zh["thresholds"]), 51)
        self.assertEqual(len(rules_en["thresholds"]), 17)

        zh_human = (FIXTURES_DIR / "zh_academic_human_plain.txt").read_text(encoding="utf-8")
        zh_rep = scan.run_scan(zh_human, mode="academic", lang="zh")
        self.assertEqual(set(rules_zh["thresholds"].keys()), {m["key"] for m in zh_rep["metrics"]})

        en_clean = (FIXTURES_DIR / "en_sci_human_clean.txt").read_text(encoding="utf-8")
        en_rep = scan.run_scan(en_clean, mode="academic", lang="en")
        self.assertEqual(set(rules_en["thresholds"].keys()), {m["key"] for m in en_rep["metrics"]})

        # English patterns doc synced with v2.5.0 new rules & 2023-2026 empirical pillars
        en_patterns = (REFS_DIR / "english-patterns.md").read_text(encoding="utf-8")
        for marker in (
            "v2.5.0",
            "integrity_alerts_count",
            "overlong_para_ratio",
            "stacked_hedging_per_500w",
            "formulaic_closing_per_500w",
            "Kobak",
            "COLM 2024",
            "EMNLP 2026",
            "She",
            "Turnitin",
            "GPTZero",
        ):
            self.assertIn(marker, en_patterns, f"english-patterns.md missing v2.5 marker: {marker}")


class TestScanAndFactDiff(unittest.TestCase):
    def test_b01_verdict_boundaries_and_inversion_fix(self) -> None:
        self.assertEqual(scan.verdict(0.30, 0.35, 0.25, lower_is_better=False), "WARN")
        self.assertEqual(scan.verdict(0.20, 0.35, 0.25, lower_is_better=False), "FAIL")
        self.assertEqual(scan.verdict(0.35, 0.35, 0.25, lower_is_better=False), "PASS")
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

        long_text = (FIXTURES_DIR / "zh_long_human.txt").read_text(encoding="utf-8")
        # Ensure zh_long_human fixture is genuinely non-duplicated
        paras = [p.strip() for p in re.split(r"\n\s*\n+", long_text) if p.strip()]
        self.assertEqual(len(paras), len(set(paras)), "zh_long_human.txt must not contain duplicated paragraphs")

        long_rep = scan.run_scan(long_text)
        self.assertEqual(long_rep["summary"]["FAIL"], 0, f"False FAIL on long human prose: {long_rep['metrics']}")
        by_key = {m["key"]: m for m in long_rep["metrics"]}
        for k in ("triads_per_1k", "colon_lists_per_1k", "fake_contrast_per_1k", "connectors_per_1k", "function_word_ratio"):
            self.assertEqual(by_key[k]["verdict"], "PASS", f"False trigger on long human prose: {by_key[k]}")

    def test_b07_b08_regex_precision_and_markdown_stripping(self) -> None:
        rules = scan.load_rules(ASSETS_DIR, "zh")
        clean_sample = "自然而然地，基因此前已经表达，最后一公里问题及此外部干扰都在预期之中。"
        rep_clean = scan.run_scan(clean_sample, mode="general")
        conn = [m for m in rep_clean["metrics"] if m["key"] == "connectors_per_1k"][0]
        self.assertEqual(conn["raw_count"], 0)

        tri_sample = "支持增、删、改操作，兼容 Python、Java、C++ 以及 GPT-4、Claude 3、Gemini，而不包括甲、乙、丙、丁、戊、己。"
        n_tri, hits = scan.count_triads_zh(rules["patterns"]["triad_chain"], tri_sample)
        self.assertEqual(n_tri, 3, f"Unexpected triad hits: {hits}")

        fc_sample = "这并非巧合，而是必然选择。第一、先清洗，第二、再校验，体现出明显差异。"
        rep_fc = scan.run_scan(fc_sample)
        m_map = {m["key"]: m for m in rep_fc["metrics"]}
        self.assertGreaterEqual(m_map["fake_contrast_per_1k"]["raw_count"], 1)
        self.assertGreaterEqual(m_map["tails_per_1k"]["raw_count"], 1)
        self.assertGreaterEqual(m_map["ordinal_paras_per_1k"]["raw_count"], 1)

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

        with_ph = b + "\n[待作者补充：填入补充说明 100 条]"
        res_ok = fact_diff.compare_facts(b, with_ph, strict=False)
        self.assertEqual(res_ok["status"], "PASS")
        res_strict = fact_diff.compare_facts(b, with_ph, strict=True)
        self.assertEqual(res_strict["status"], "FAIL")

    def test_v2_toc_plain_headings_placeholders_and_mixed_word_split(self) -> None:
        raw = (FIXTURES_DIR / "zh_toc_with_refs.txt").read_text(encoding="utf-8")
        rep = scan.run_scan(raw, mode="academic")
        # TOC '参考文献' must NOT truncate body; trailing '参考文献' MUST be stripped
        self.assertEqual(rep["paragraphs"], 5, f"Expected 5 prose paragraphs, got {rep['paragraphs']} ({rep['paragraph_split_mode']})")
        self.assertEqual(rep["paragraph_split_mode"], "mixed_single_newline")
        self.assertEqual(rep["placeholders_count"], 1)
        by_key = {m["key"]: m for m in rep["metrics"]}
        self.assertEqual(by_key["connectors_per_1k"]["raw_count"], 0)
        self.assertEqual(by_key["abstract_buzzwords_per_1k"]["raw_count"], 0)
        # Ensure placeholder text did not leak into clean prose
        _, clean = scan.strip_non_prose(raw)
        self.assertNotIn("待作者补充", clean)
        self.assertNotIn("图1.1", clean)
        self.assertNotIn("代码1.1", clean)
        self.assertNotIn("1.1 研究背景", clean)

    def test_v2_modern_llm_academic_ai_vs_plain_human_academic(self) -> None:
        ai_txt = (FIXTURES_DIR / "zh_modern_llm_academic_ai.txt").read_text(encoding="utf-8")
        ai_rep = scan.run_scan(ai_txt, mode="academic", top_n=10)
        ai_map = {m["key"]: m for m in ai_rep["metrics"]}
        self.assertGreaterEqual(ai_rep["summary"]["FAIL"], 4, f"Modern LLM AI sample under-flagged: {ai_rep['metrics']}")
        self.assertEqual(ai_map["function_word_ratio"]["verdict"], "FAIL")
        self.assertEqual(ai_map["llm_compressed_vocab_per_1k"]["verdict"], "FAIL")
        self.assertEqual(ai_map["short_slogan_openers_ratio"]["verdict"], "FAIL")
        self.assertGreaterEqual(ai_map["numeral_preview_per_1k"]["raw_count"], 4)
        self.assertGreaterEqual(ai_map["parallelism_per_1k"]["raw_count"], 2)
        # Every single one of the 5 AI paragraphs should be scored > 0
        self.assertEqual(len(ai_rep["top_risk_paragraphs"]), 5)

        human_txt = (FIXTURES_DIR / "zh_academic_human_plain.txt").read_text(encoding="utf-8")
        human_rep = scan.run_scan(human_txt, mode="academic")
        human_map = {m["key"]: m for m in human_rep["metrics"]}
        self.assertEqual(human_rep["summary"]["FAIL"], 0, f"Plain academic human prose false FAIL: {human_rep['metrics']}")
        self.assertEqual(human_rep["summary"]["WARN"], 0, f"Plain academic human prose false WARN: {[m for m in human_rep['metrics'] if m['verdict'] != 'PASS']}")
        self.assertEqual(human_map["function_word_ratio"]["verdict"], "PASS")
        self.assertEqual(human_map["short_slogan_openers_ratio"]["raw_count"], 0)
        self.assertEqual(human_map["academic_colloquialisms_count"]["raw_count"], 0)

    def test_v2_abstract_high_freq_no_double_count_and_tone_particles(self) -> None:
        # Standalone '本文' should NOT trigger abstract_high_freq_per_1k; '本文旨在' counts once
        s1 = "本文整理了课程日志，并记录了检索表现。"
        rep1 = scan.run_scan(s1, mode="academic")
        m1 = {m["key"]: m for m in rep1["metrics"]}
        self.assertEqual(m1["abstract_high_freq_per_1k"]["raw_count"], 0)

        s2 = "本文旨在说明检索边界。"
        rep2 = scan.run_scan(s2, mode="academic")
        m2 = {m["key"]: m for m in rep2["metrics"]}
        self.assertEqual(m2["abstract_high_freq_per_1k"]["raw_count"], 1)

        # Sentence-final tone particles must fail academic mode, while nouns like '酒吧' must not
        s_tone = "这套做法效果很稳呀，大家用起来挺顺手的呢。"
        rep_tone = scan.run_scan(s_tone, mode="academic")
        mt = {m["key"]: m for m in rep_tone["metrics"]}
        self.assertEqual(mt["academic_colloquialisms_count"]["verdict"], "FAIL")
        self.assertGreaterEqual(mt["academic_colloquialisms_count"]["raw_count"], 2)

        s_noun = "调研覆盖了城区的咖啡馆与酒吧噪声样本，并记录了分贝均值。"
        rep_noun = scan.run_scan(s_noun, mode="academic")
        mn = {m["key"]: m for m in rep_noun["metrics"]}
        self.assertEqual(mn["academic_colloquialisms_count"]["raw_count"], 0)

    def test_v2_fact_diff_author_facts_repeated_terms_and_folded_lists(self) -> None:
        before = "1. 系统采用 RAG 架构，准确率为 80%。\n2. 响应时间为 2.1 秒。\n（1）测试覆盖 3 门课。"
        # Fold list markers into prose, repeat RAG twice, add author-supplied 94% and 420条
        after = "系统采用 RAG 架构开展课程问答，这套 RAG 机制把原来的 80% 准确率提升到 94%，共验证 420 条提问并覆盖 3 门课，响应时间保持在 2.1 秒。"
        author_notes = "实测共验证 420 条提问，准确率提升到 94%。"

        # Without author notes -> must FAIL (94% and 420条 unauthorized)
        res_no_auth = fact_diff.compare_facts(before, after, strict=True)
        self.assertEqual(res_no_auth["status"], "FAIL")
        self.assertEqual(res_no_auth["diffs"]["terms_acronyms"]["added"], [])
        self.assertEqual(res_no_auth["diffs"]["numbers_units"]["missing"], [])
        self.assertIn("94%", res_no_auth["diffs"]["numbers_units"]["added"])

        # With author notes -> must PASS, authorized additions recorded
        res_auth = fact_diff.compare_facts(before, after, strict=True, author_facts_text=author_notes)
        self.assertEqual(res_auth["status"], "PASS", f"Expected PASS with author facts: {res_auth}")
        self.assertIn("94%", res_auth["authorized_additions"]["numbers_units"])

        # Adding an unauthorized extra number even with author_notes must still FAIL
        after_fab = after + "并发支持 500 人。"
        res_fab = fact_diff.compare_facts(before, after_fab, strict=True, author_facts_text=author_notes)
        self.assertEqual(res_fab["status"], "FAIL")
        self.assertIn("500人", res_fab["diffs"]["numbers_units"]["added"])

        # CLI --author-facts end-to-end check
        with tempfile.TemporaryDirectory() as tmp:
            p_b = Path(tmp) / "b.txt"
            p_a = Path(tmp) / "a.txt"
            p_f = Path(tmp) / "f.txt"
            p_b.write_text(before, encoding="utf-8")
            p_a.write_text(after, encoding="utf-8")
            p_f.write_text(author_notes, encoding="utf-8")
            cli = run_cli(
                str(SCRIPTS_DIR / "fact_diff.py"),
                str(p_b),
                str(p_a),
                "--author-facts",
                str(p_f),
                "--strict",
                "--json",
            )
            self.assertEqual(cli.returncode, 0, cli.stderr.decode("utf-8", "replace"))

    def test_v2_compare_dual_reduce_parity_and_overlap(self) -> None:
        before = "本文旨在设计并实现一个基于大语言模型的课程智能体平台，通过整合检索增强生成技术有效提升了课程问答的准确性和响应效率。"
        # Bad rewrite: keeps >=8 consecutive chars ('课程智能体平台') -> wait 7 chars, let's keep 10 chars ('课程问答的准确性和响')
        bad_after = "本研究搭建了一个面向高校教学的智能助教工具，靠接入本地检索机制把课程问答的准确性和响应效率一起拉了上去。"
        rb = scan.run_scan(before, mode="academic")
        ra_bad = scan.run_scan(bad_after, mode="academic")
        cmp_bad = scan.compare_reports(rb, ra_bad, before_text=before, after_text=bad_after, dual_reduce=True, overlap_len=8)
        self.assertEqual(cmp_bad["dual_reduce"]["overlap_verdict"], "FAIL")
        self.assertEqual(cmp_bad["dual_reduce"]["status"], "FAIL")

        # Good rewrite: similar length, 0 consecutive >=8-char overlaps
        good_after = "本研究把检索增强机制接入了大语言模型，搭起一套服务高校教学的课程助教软件，答复质量与回复速度都有改善。"
        ra_good = scan.run_scan(good_after, mode="academic")
        cmp_good = scan.compare_reports(rb, ra_good, before_text=before, after_text=good_after, dual_reduce=True, overlap_len=8)
        self.assertEqual(cmp_good["dual_reduce"]["overlap_verdict"], "PASS", cmp_good["dual_reduce"])
        self.assertEqual(cmp_good["dual_reduce"]["char_parity_verdict"], "PASS", cmp_good["char_parity"])
        self.assertEqual(cmp_good["dual_reduce"]["status"], "PASS")

    def test_v2_ref_stripping_backmatter_and_short_body_long_refs(self) -> None:
        # Markdown ## 致谢 after ## 参考文献 must NOT cause bibliography leakage
        doc_ack = (
            "第1章 绪论\n"
            + "\n".join(f"这是第{i}段正常平实的中文论文正文内容，用来模拟常规篇幅。" for i in range(12))
            + "\n## 参考文献\n[1] 张三. 综上所述赋能闭环研究[J]. 2024.\n[2] 李四. 值得注意的是[M]. 2025.\n\n## 致谢\n感谢导师指导。"
        )
        _, clean_ack = scan.strip_non_prose(doc_ack)
        self.assertNotIn("综上所述", clean_ack)
        self.assertIn("感谢导师指导", clean_ack)

        # Short draft followed by long references list must still strip bibliography
        doc_short = "第一段正文记录了课程测试结果。\n第二段正文说明了参数设置。\n参考文献\n" + "\n".join(
            f"[{i}] 作者{i}. 综上所述赋能测试[J]. 2024." for i in range(1, 20)
        )
        _, clean_short = scan.strip_non_prose(doc_short)
        self.assertNotIn("综上所述", clean_short)
        self.assertIn("第一段正文", clean_short)

        # Plain headings/captions without spaces (2.1.1标题 / 图1.1标题) must be stripped
        doc_nospace = "2.1.1系统智能问答设计\n图1.1总体架构图\n这是真正保留下来的平实正文段落。"
        _, clean_ns = scan.strip_non_prose(doc_nospace)
        self.assertNotIn("2.1.1", clean_ns)
        self.assertNotIn("图1.1", clean_ns)
        self.assertIn("真正保留", clean_ns)

    def test_v2_regex_precision_false_positive_and_bold_sync_guards(self) -> None:
        # Normal Chinese academic prose must NOT trigger compressed_syntax, numeral_preview, parallelism, fake_contrast, or tone particles
        safe_prose = (
            "在实验的第3阶段工作里，本研究收集了若干组城区的咖啡馆、网吧与酒吧，并测试了羊毛呢，共核对 12 项核心指标与 38 处切片问题。"
            "系统上线以后第一周收到了二十条反馈；用户界面上的按钮布局也按老师意见调整过，测试了界面易用性以及在网易新闻等不易察觉场景里的稳定性。"
            "如果输出结果不是预期值，是否需要重新运行校验流程呢？"
        )
        # Note: trailing '呢？' IS a real tone particle; test without it first for 0 false positives
        safe_no_tone = safe_prose.replace("校验流程呢？", "校验流程？")
        rep_safe = scan.run_scan(safe_no_tone, mode="academic")
        m_safe = {m["key"]: m for m in rep_safe["metrics"]}
        self.assertEqual(m_safe["compressed_syntax_per_1k"]["raw_count"], 0, m_safe["compressed_syntax_per_1k"])
        self.assertEqual(m_safe["numeral_preview_per_1k"]["raw_count"], 0, m_safe["numeral_preview_per_1k"])
        self.assertEqual(m_safe["parallelism_per_1k"]["raw_count"], 0, m_safe["parallelism_per_1k"])
        self.assertEqual(m_safe["fake_contrast_per_1k"]["raw_count"], 0, m_safe["fake_contrast_per_1k"])
        self.assertEqual(m_safe["academic_colloquialisms_count"]["raw_count"], 0, m_safe["academic_colloquialisms_count"])

        # Tone particles before semicolon or closing quotes MUST be caught
        rep_tone = scan.run_scan("这套做法效果很稳呀；大家也常说“挺顺手的呢”。", mode="academic")
        m_tone = {m["key"]: m for m in rep_tone["metrics"]}
        self.assertEqual(m_tone["academic_colloquialisms_count"]["raw_count"], 2)
        self.assertEqual(m_tone["academic_colloquialisms_count"]["verdict"], "FAIL")

        # Bold-wrapped repeated subjects and short slogans must be caught identically in paragraph scoring
        bold_subj = "**本文**分析了一组样本。**本文**比对了三套方案。**本文**整理了最终记录。"
        rep_bs = scan.run_scan(bold_subj, mode="academic")
        self.assertTrue(any("主语重复" in t for p in rep_bs["top_risk_paragraphs"] for t in p["tags"]), rep_bs["top_risk_paragraphs"])

        bold_slogan = "**通用大模型并不能直接搬进课堂。**面对专业课提问，开放模型在缺少课程材料约束的时候很容易出现偏差，因此需要结合本地讲义做约束和校验。"
        rep_sl = scan.run_scan(bold_slogan, mode="academic")
        self.assertTrue(any("段首短口号断言" in t for p in rep_sl["top_risk_paragraphs"] for t in p["tags"]), rep_sl["top_risk_paragraphs"])

    def test_v2_single_hit_density_guard_on_mid_length_excerpt(self) -> None:
        # ~330-char academic excerpt with a SINGLE allowed occurrence must WARN, not FAIL
        excerpt = (
            "在高校专业课的日常教学过程里，直接把通用大语言模型拿来当课堂助教往往会碰到不少实际困难，开放模型在缺少课程材料约束的时候很容易顺着语感编出和教材推导对不上的答复，学生拿到答案以后也没办法去核对来源是否准确。"
            "一是不同模型厂商在接口规范和版本更新节奏上的差别本来就不小，要是业务代码一开始就把调用逻辑固定在单一平台上，等到后面需要更换模型的时候，改造成本就会变得很高。"
            "二是光提供一个聊天窗口并没有办法把随堂练习和学习情况记录连在一起，比如学生答疑里暴露出来的薄弱知识点，往往散落在各自的对话历史里，很难真正用来调整后面的复习安排。"
            "很多一线教师在试用过通用工具以后还是会回到传统的线下答疑方式，这套现象不是工具不够强，而是教学流程本身缺少有效的承接和追踪机制。"
        )
        rep = scan.run_scan(excerpt, mode="academic")
        self.assertGreater(rep["total_chars"], 300)
        self.assertEqual(rep["summary"]["FAIL"], 0, [m for m in rep["metrics"] if m["verdict"] == "FAIL"])

    def test_v2_dual_reduce_ignore_terms_and_cli_guards(self) -> None:
        b = "本研究基于检索增强生成技术构建了面向专业课的问答辅助软件，能够按章节讲义定位答复来源。"
        a = "课题把检索增强生成技术应用到了专业课答疑工具的开发里，答复时能够按讲义章节找回出处。"
        rb = scan.run_scan(b, mode="academic")
        ra = scan.run_scan(a, mode="academic")

        # Without ignore_terms -> 8-char locked term triggers FAIL
        c_fail = scan.compare_reports(rb, ra, before_text=b, after_text=a, dual_reduce=True, overlap_len=8)
        self.assertEqual(c_fail["dual_reduce"]["status"], "FAIL")
        self.assertIn("检索增强生成技术", c_fail["dual_reduce"]["overlaps"])

        # With ignore_terms -> PASS
        c_pass = scan.compare_reports(
            rb, ra, before_text=b, after_text=a, dual_reduce=True, overlap_len=8, ignore_terms=["检索增强生成技术"]
        )
        self.assertEqual(c_pass["dual_reduce"]["status"], "PASS", c_pass["dual_reduce"])

        # English --dual-reduce reports N/A instead of fake PASS
        en_txt = (FIXTURES_DIR / "en_sci_ai.txt").read_text(encoding="utf-8")
        r_en = scan.run_scan(en_txt, mode="academic", lang="en")
        c_en = scan.compare_reports(r_en, r_en, before_text=en_txt, after_text=en_txt, dual_reduce=True)
        self.assertEqual(c_en["dual_reduce"]["overlap_verdict"], "N/A")

        # Invalid CLI combinations must exit 2 (never hang or silently ignore)
        r_zero = run_cli(str(SCRIPTS_DIR / "scan.py"), "--overlap-len", "0", str(FIXTURES_DIR / "zh_short_ai.txt"))
        self.assertEqual(r_zero.returncode, 2)
        r_nocomp = run_cli(str(SCRIPTS_DIR / "scan.py"), "--dual-reduce", str(FIXTURES_DIR / "zh_short_ai.txt"))
        self.assertEqual(r_nocomp.returncode, 2)

        # CLI --ignore-terms and --terms-file end-to-end
        with tempfile.TemporaryDirectory() as tmp:
            p_b, p_a, p_t = Path(tmp) / "b.txt", Path(tmp) / "a.txt", Path(tmp) / "terms.txt"
            p_b.write_text(b, encoding="utf-8")
            p_a.write_text(a, encoding="utf-8")
            p_t.write_text("# locked domain terms\n检索增强生成技术\n", encoding="utf-8")
            r_cli = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_a),
                "--mode", "academic", "--dual-reduce", "--terms-file", str(p_t), "--json",
            )
            self.assertEqual(r_cli.returncode, 0, r_cli.stderr.decode("utf-8", "replace"))
            data = json.loads(r_cli.stdout.decode("utf-8"))
            self.assertEqual(data["dual_reduce"]["status"], "PASS")

    def test_v2_fact_diff_cjk_adjacent_terms_ranges_urls_parens_and_citations(self) -> None:
        # CJK-adjacent terms (no spaces) must still be caught on substitution
        r_swap = fact_diff.compare_facts("系统基于RAG技术搭建并接入SQLite数据库。", "系统基于BERT技术搭建并接入MySQL数据库。")
        self.assertEqual(r_swap["status"], "FAIL")
        self.assertIn("RAG", r_swap["diffs"]["terms_acronyms"]["missing"])
        self.assertIn("SQLite", r_swap["diffs"]["terms_acronyms"]["missing"])
        self.assertIn("BERT", r_swap["diffs"]["terms_acronyms"]["added"])
        self.assertIn("MySQL", r_swap["diffs"]["terms_acronyms"]["added"])

        # ASCII hyphen ranges must not be parsed as negative numbers
        r_rng = fact_diff.compare_facts("准确率区间为15%-20%，耗时3-5秒。", "准确率区间为15%到20%，耗时3到5秒。")
        self.assertEqual(r_rng["status"], "PASS", r_rng["diffs"])

        # URLs before Chinese punctuation must normalize cleanly
        r_url = fact_diff.compare_facts("参考文档见 https://example.com/a。", "参考文档见 https://example.com/a，可供查阅。")
        self.assertEqual(r_url["status"], "PASS", r_url["diffs"])

        # Chinese numbered list without space (1、) folded into prose must PASS
        r_lst = fact_diff.compare_facts("1、系统准确率为80%。\n2、延迟为2秒。", "系统准确率为80%，延迟为2秒。")
        self.assertEqual(r_lst["status"], "PASS", r_lst["diffs"])

        # Parenthesized real data and formula refs must NOT be silently stripped
        r_par = fact_diff.compare_facts("对照组（15）与实验组（20）由式（1）计算。", "对照组（50）与实验组（90）由式（3）计算。")
        self.assertEqual(r_par["status"], "FAIL")
        self.assertIn("15", r_par["diffs"]["numbers_units"]["missing"])
        self.assertIn("50", r_par["diffs"]["numbers_units"]["added"])

        # CJK-adjacent malformed DOI must be flagged without swallowing Chinese text
        r_doi = fact_diff.compare_facts("详见DOI：abc-invalid与链接。", "详见DOI：abc-invalid与链接。")
        self.assertEqual(r_doi["status"], "FAIL")
        self.assertEqual(len(r_doi["after_citation_alerts"]), 1)
        self.assertNotIn("与链接", r_doi["after_citation_alerts"][0])

        # Re-anchoring an existing citation twice during refactoring must not false-fail
        r_cit = fact_diff.compare_facts("Smith等人（2022）验证了方案[1]。", "Smith等人（2022）先提出了思路[1]，随后Smith等人（2022）补充了实验[1]。")
        self.assertEqual(r_cit["status"], "PASS", r_cit["diffs"])

    def test_v2_compare_overlap_threshold_and_neural_caveat_report(self) -> None:
        before = "本研究记录了课程问答效果与检索延迟，整体表现平稳。"
        after_6 = "课题组复核其课程问答效果并对比响应耗时，实际结果稳定。"
        after_10 = "课题组复核其课程问答效果与检索延迟并补充耗时观察，实际结果稳定。"

        rb = scan.run_scan(before, mode="academic")
        ra6 = scan.run_scan(after_6, mode="academic")

        # Direct API: stores overlap_threshold even without --dual-reduce
        cmp6 = scan.compare_reports(rb, ra6, before_text=before, after_text=after_6, dual_reduce=False, overlap_len=6)
        self.assertEqual(cmp6["overlap_threshold"], 6)
        self.assertIsNone(cmp6["dual_reduce"])
        self.assertEqual(cmp6["overlaps_ge_n"], ["课程问答效果"])

        cmp8 = scan.compare_reports(rb, ra6, before_text=before, after_text=after_6, dual_reduce=False, overlap_len=8)
        self.assertEqual(cmp8["overlap_threshold"], 8)
        self.assertEqual(cmp8["overlaps_ge_n"], [])

        with self.assertRaises(ValueError):
            scan.compare_reports(rb, ra6, before_text=before, after_text=after_6, dual_reduce=False, overlap_len=1)

        # Backward compatibility: legacy cmp_data missing overlap_threshold defaults to 8
        legacy_cmp = dict(cmp6)
        legacy_cmp.pop("overlap_threshold")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            scan.print_compare_report(legacy_cmp)
        self.assertIn("连续 ≥8 字中文重合", buf.getvalue())

        # CLI end-to-end: --compare WITHOUT --dual-reduce respects custom --overlap-len in text & JSON
        with tempfile.TemporaryDirectory() as tmp:
            p_b = Path(tmp) / "before.txt"
            p_a6 = Path(tmp) / "after6.txt"
            p_a10 = Path(tmp) / "after10.txt"
            p_b.write_text(before, encoding="utf-8")
            p_a6.write_text(after_6, encoding="utf-8")
            p_a10.write_text(after_10, encoding="utf-8")

            r_txt6 = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_a6),
                "--mode", "academic", "--overlap-len", "6",
            )
            self.assertIn(r_txt6.returncode, (0, 1), r_txt6.stderr.decode("utf-8", "replace"))
            out_txt6 = r_txt6.stdout.decode("utf-8")
            self.assertIn("检测到 1 处连续 ≥6 字中文重合", out_txt6)
            self.assertNotIn("连续 ≥8 字中文重合", out_txt6)
            self.assertIn("并不代表必然通过商业神经网络 AIGC 分类器", out_txt6)
            self.assertIn("知网/维普/万方/PaperMomo", out_txt6)

            r_json6 = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_a6),
                "--mode", "academic", "--overlap-len", "6", "--json",
            )
            self.assertIn(r_json6.returncode, (0, 1), r_json6.stderr.decode("utf-8", "replace"))
            data6 = json.loads(r_json6.stdout.decode("utf-8"))
            self.assertEqual(data6["overlap_threshold"], 6)
            self.assertIsNone(data6["dual_reduce"])
            self.assertEqual(data6["overlaps_ge_n"], ["课程问答效果"])

            r_txt10 = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_a10),
                "--mode", "academic", "--overlap-len", "10",
            )
            self.assertIn(r_txt10.returncode, (0, 1), r_txt10.stderr.decode("utf-8", "replace"))
            out_txt10 = r_txt10.stdout.decode("utf-8")
            self.assertIn("检测到 1 处连续 ≥10 字中文重合", out_txt10)
            self.assertNotIn("连续 ≥8 字中文重合", out_txt10)

            r_bad_ov = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_a6),
                "--overlap-len", "1",
            )
            self.assertEqual(r_bad_ov.returncode, 2)

        # Standalone text report on an all-PASS sample still prints explicit neural classifier caveat
        r_pass = run_cli(
            str(SCRIPTS_DIR / "scan.py"),
            str(FIXTURES_DIR / "zh_academic_human_plain.txt"),
            "--mode", "academic",
        )
        self.assertEqual(r_pass.returncode, 0, r_pass.stderr.decode("utf-8", "replace"))
        out_pass = r_pass.stdout.decode("utf-8")
        self.assertIn("全部 PASS", out_pass)
        self.assertIn("并不代表必然通过商业神经网络 AIGC 分类器", out_pass)
        self.assertIn("知网/维普/万方/PaperMomo", out_pass)
        self.assertIn("scripts/fact_diff.py", out_pass)

    def test_v2_compare_robustness_edge_cases(self) -> None:
        before = "本研究记录了课程问答效果与检索延迟，整体表现平稳。"
        after_6 = "课题组复核其课程问答效果并对比响应耗时，实际结果稳定。"
        rb = scan.run_scan(before, mode="academic")
        ra6 = scan.run_scan(after_6, mode="academic")

        # Non-int / bool / float overlap_len must raise ValueError cleanly (never TypeError)
        for bad in (True, False, 2.5, "6", 0, -4):
            with self.assertRaises(ValueError, msg=f"compare_reports should reject {bad!r}"):
                scan.compare_reports(rb, ra6, before_text=before, after_text=after_6, overlap_len=bad)  # type: ignore[arg-type]
            with self.assertRaises(ValueError, msg=f"find_consecutive_cjk_overlaps should reject {bad!r}"):
                scan.find_consecutive_cjk_overlaps(before, after_6, min_len=bad)  # type: ignore[arg-type]

        # print_compare_report must sanitize malformed overlap_threshold in both non-dual-reduce & dual-reduce dicts
        cmp6 = scan.compare_reports(rb, ra6, before_text=before, after_text=after_6, dual_reduce=False, overlap_len=6)
        for bad in (None, 0, 1, -3, True, "bad"):
            malformed = dict(cmp6)
            malformed["overlap_threshold"] = bad
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                scan.print_compare_report(malformed)
            self.assertIn("连续 ≥8 字中文重合", buf.getvalue(), f"Failed to sanitize {bad!r}")

        # Staggered overlaps across two source spans must both be caught without sub-span duplicates
        b_stag = "第一段包含一二三四五六七八，第二段包含七八九十甲乙丙丁。"
        a_stag = "改写后合并成一二三四五六七八九十甲乙丙丁的结果。"
        self.assertEqual(
            scan.find_consecutive_cjk_overlaps(b_stag, a_stag, min_len=8),
            ["一二三四五六七八", "七八九十甲乙丙丁"],
        )
        same_long = "这是一段完全没有改动且长度超过十六个汉字的连续中文段落。"
        self.assertEqual(
            scan.find_consecutive_cjk_overlaps(same_long, same_long, min_len=8),
            ["这是一段完全没有改动且长度超过十六个汉字的连续中文段落"],
        )

        # Zero-prose before vs non-empty after must NEVER get false char_parity PASS
        code_only = "```python\nprint(1)\n```"
        r_code = scan.run_scan(code_only, mode="academic", lang="zh")
        self.assertEqual(r_code["total_chars"], 0)
        cmp_zero = scan.compare_reports(r_code, ra6, before_text=code_only, after_text=after_6, dual_reduce=True)
        self.assertGreater(cmp_zero["char_parity"]["ratio"], 1.0)
        self.assertEqual(cmp_zero["dual_reduce"]["char_parity_verdict"], "FAIL")
        self.assertEqual(cmp_zero["dual_reduce"]["status"], "FAIL")

        # Truncation hints when ignored_terms > 8 and overlaps > 10 in dual_reduce report
        cmp_dr = scan.compare_reports(rb, ra6, before_text=before, after_text=after_6, dual_reduce=True, overlap_len=6)
        cmp_dr["dual_reduce"]["ignored_terms"] = [f"专业锁定术语{i}" for i in range(10)]
        cmp_dr["dual_reduce"]["overlaps"] = [f"重复测试片段{i:02d}" for i in range(12)]
        buf_trunc = io.StringIO()
        with contextlib.redirect_stdout(buf_trunc):
            scan.print_compare_report(cmp_dr)
        out_trunc = buf_trunc.getvalue()
        self.assertIn("已豁免锁定术语 (10 项):", out_trunc)
        self.assertIn(" 等", out_trunc)
        self.assertIn("其余 2 处重合略", out_trunc)

        # CLI --compare without --dual-reduce with --ignore-terms, English --overlap-len, and CLI misuse guards
        with tempfile.TemporaryDirectory() as tmp:
            p_b = Path(tmp) / "b.txt"
            p_a = Path(tmp) / "a.txt"
            p_b.write_text(before, encoding="utf-8")
            p_a.write_text(after_6, encoding="utf-8")

            r_ign_txt = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_a),
                "--mode", "academic", "--overlap-len", "6", "--ignore-terms", "课程问答效果",
            )
            self.assertIn(r_ign_txt.returncode, (0, 1), r_ign_txt.stderr.decode("utf-8", "replace"))
            out_ign = r_ign_txt.stdout.decode("utf-8")
            self.assertNotIn("中文重合", out_ign)
            self.assertIn("已豁免锁定术语 (1 项): 课程问答效果", out_ign)

            r_ign_json = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_a),
                "--mode", "academic", "--overlap-len", "6", "--ignore-terms", "课程问答效果", "--json",
            )
            self.assertIn(r_ign_json.returncode, (0, 1), r_ign_json.stderr.decode("utf-8", "replace"))
            data_ign = json.loads(r_ign_json.stdout.decode("utf-8"))
            self.assertEqual(data_ign["ignored_terms"], ["课程问答效果"])
            self.assertEqual(data_ign["overlaps_ge_n"], [])

            # English --compare --lang en --overlap-len 6 without --dual-reduce
            en_file = str(FIXTURES_DIR / "en_sci_ai.txt")
            r_en_cmp = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", en_file, en_file, "--lang", "en", "--overlap-len", "6", "--json",
            )
            self.assertIn(r_en_cmp.returncode, (0, 1), r_en_cmp.stderr.decode("utf-8", "replace"))
            data_en = json.loads(r_en_cmp.stdout.decode("utf-8"))
            self.assertEqual(data_en["overlap_threshold"], 6)
            self.assertEqual(data_en["overlaps_ge_n"], [])

            # Misused compare-only flags without --compare, missing --terms-file, & extra positional file with --compare must exit 2
            short_f = str(FIXTURES_DIR / "zh_short_ai.txt")
            for bad_argv in (
                ["--terms-file", str(Path(tmp) / "missing.txt"), short_f],
                ["--overlap-len", "6", short_f],
                [short_f, "--compare", str(p_b), str(p_a)],
            ):
                r_bad = run_cli(str(SCRIPTS_DIR / "scan.py"), *bad_argv)
                self.assertEqual(r_bad.returncode, 2, f"Expected exit 2 for {bad_argv}, got {r_bad.returncode}")

    def test_v21_overlong_dense_paragraphs_and_short_doc_guard(self) -> None:
        # 4 paragraphs: 3 overlong (290, 255, 295 chars) + 1 normal (140 chars) -> 0.75 > 0.45 FAIL
        p_severe_1 = "授课教师上传课件后后台会依次校验文件头类型与体积限制，接着提取纯文本并按空行切分自然段。" * 7
        p_mild = "学生发起课内提问以后后台会先核验登录令牌与课程状态，再调本地向量索引检索对应切片并过滤低分结果。" * 5 + "检索完毕后统一核对角标。"
        p_severe_2 = "系统压测阶段把检索并发与学情汇总并发拆开记录，观察了不同阈值下的首字响应延迟与错误分布情况。" * 7
        p_normal = "日常维护时如果发现单份课件的排版出现了跨页公式截断的情况，教师可以在切片列表里把错位的片段手动合并到一起，改完以后后台会按这份资源把向量重新刷新一遍，不会影响到其他已经建好的索引。"
        doc = "\n\n".join([p_severe_1, p_mild, p_severe_2, p_normal])
        rep = scan.run_scan(doc, mode="academic", top_n=10)
        by_key = {m["key"]: m for m in rep["metrics"]}
        self.assertEqual(by_key["overlong_para_ratio"]["verdict"], "FAIL")
        self.assertEqual(by_key["overlong_para_ratio"]["raw_count"], 3)
        by_para = {p["paragraph"]: p for p in rep["top_risk_paragraphs"]}
        self.assertTrue(any(t.startswith("超长高密段") for t in by_para[1]["tags"]), by_para[1])
        self.assertTrue(any(t.startswith("偏长密段") for t in by_para[2]["tags"]), by_para[2])
        self.assertTrue(any(t.startswith("超长高密段") for t in by_para[3]["tags"]), by_para[3])
        self.assertNotIn(4, by_para)

        # Short-doc guard (<3 paragraphs): single 300-char paragraph downgrades FAIL -> WARN
        rep_single = scan.run_scan(p_severe_1, mode="academic")
        sm = {m["key"]: m for m in rep_single["metrics"]}
        self.assertEqual(sm["overlong_para_ratio"]["verdict"], "WARN")

        # Human plain academic baseline (1/5 = 20% > 240 chars) MUST remain 0 FAIL / 0 WARN
        human_txt = (FIXTURES_DIR / "zh_academic_human_plain.txt").read_text(encoding="utf-8")
        human_rep = scan.run_scan(human_txt, mode="academic")
        hm = {m["key"]: m for m in human_rep["metrics"]}
        self.assertEqual(hm["overlong_para_ratio"]["verdict"], "PASS")
        self.assertEqual(human_rep["summary"]["FAIL"], 0)
        self.assertEqual(human_rep["summary"]["WARN"], 0)

    def test_v21_implicit_topic_enum_lit_rollcall_and_timeline_stage(self) -> None:
        v21_txt = (FIXTURES_DIR / "zh_v21_residual_ai.txt").read_text(encoding="utf-8")
        rep = scan.run_scan(v21_txt, mode="academic", top_n=10)
        by_key = {m["key"]: m for m in rep["metrics"]}
        self.assertEqual(rep["rules_version"], "2.5.0")
        self.assertEqual(by_key["overlong_para_ratio"]["verdict"], "FAIL")
        self.assertEqual(by_key["overlong_para_ratio"]["raw_count"], 3)
        self.assertEqual(by_key["implicit_topic_enum_per_1k"]["verdict"], "FAIL")
        self.assertEqual(by_key["implicit_topic_enum_per_1k"]["raw_count"], 3)
        self.assertEqual(by_key["lit_rollcall_per_1k"]["raw_count"], 1)
        self.assertEqual(by_key["lit_rollcall_per_1k"]["verdict"], "WARN")
        self.assertEqual(by_key["parallelism_per_1k"]["raw_count"], 1)
        self.assertEqual(by_key["timeline_chain_per_1k"]["raw_count"], 1)
        self.assertEqual(by_key["fake_contrast_per_1k"]["raw_count"], 1)

        # All 5 paragraphs should be flagged with their exact v2.1 tags
        self.assertEqual(len(rep["top_risk_paragraphs"]), 5)
        by_para = {p["paragraph"]: p["tags"] for p in rep["top_risk_paragraphs"]}
        self.assertTrue(any("文献点名罗列" in t for t in by_para[1]), by_para[1])
        self.assertTrue(any("超长高密段" in t for t in by_para[1]), by_para[1])
        self.assertTrue(any("隐式主题预告总起" in t for t in by_para[2]), by_para[2])
        self.assertTrue(any("排比同构" in t for t in by_para[2]), by_para[2])
        self.assertTrue(any("隐式主题预告总起" in t for t in by_para[3]), by_para[3])
        self.assertTrue(any("章节流水罗列" in t for t in by_para[3]), by_para[3])
        self.assertTrue(any("时间线/阶段流水" in t for t in by_para[4]), by_para[4])
        self.assertTrue(any("隐式主题预告总起" in t for t in by_para[5]), by_para[5])
        self.assertTrue(any("伪对比" in t for t in by_para[5]), by_para[5])

        # Dense 2-paragraph lit review roll-call triggers lit_rollcall_per_1k FAIL
        lit_pair = (
            "早期研究多围绕固定题型展开，Vaswani 等人提出注意力架构[2]，Lewis 等人结合外部检索降低幻觉[3]，Yao 等人打通工具调用[4]。\n\n"
            "国内课堂应用也在推进，陈斌杰等人用工作流串联备课出题[12]，潘耀宗等人搭建实验问答助手[13]，郭倩等人构建成绩预测模型[14]。"
        )
        rep_lit = scan.run_scan(lit_pair, mode="academic")
        lm = {m["key"]: m for m in rep_lit["metrics"]}
        self.assertEqual(lm["lit_rollcall_per_1k"]["raw_count"], 2)
        self.assertEqual(lm["lit_rollcall_per_1k"]["verdict"], "FAIL")

    def test_v21_false_positive_guards_and_rules_version(self) -> None:
        rules = scan.load_rules(ASSETS_DIR, "zh")
        self.assertEqual(rules["version"], "2.5.0")
        self.assertEqual(len(rules["thresholds"]), 51)
        self.assertEqual(rules["limits"]["overlong_para_chars"], 240)
        self.assertEqual(rules["limits"]["overlong_para_severe_chars"], 280)

        rules_en = scan.load_rules(ASSETS_DIR, "en")
        self.assertEqual(rules_en["version"], "2.5.0")
        self.assertEqual(len(rules_en["thresholds"]), 17)

        # Verify every threshold key in rules_zh.json is actively reported by scan_zh(mode='academic')
        human_txt = (FIXTURES_DIR / "zh_academic_human_plain.txt").read_text(encoding="utf-8")
        rep_h = scan.run_scan(human_txt, mode="academic")
        reported_keys = {m["key"] for m in rep_h["metrics"]}
        self.assertEqual(set(rules["thresholds"].keys()), reported_keys)

        # Tricky false-positive guards: 上下文, comma-separated clause, 常规做法, 0-etal tech cites, 2-author split lit review
        safe_v21 = (
            "程序执行时会将用户编号、身份角色和课程号强制写入上下文，防止模型传入虚假参数。后端还会读取当前课程的最近历史记录。最终把工具结果一并存回数据库。\n\n"
            "起初我总觉得，只要把架构文档写得滴水不漏，前端、后端、算法三拨人就能各自按接口并行推进。实际联调时却发现边界约定仍然存在遗漏。后来改为每周固定核对录屏才把问题理顺。\n\n"
            "按照实体建表、一对多挂外键以及把多对多拆成中间表的常规做法，前面梳理的十个实体落成了十二张表。每张表都保留了单一自增主键。外键和复合索引也在脚本里同步建好。\n\n"
            "搭建平台所用的开源组件都比较成熟，主流模型接口均支持函数调用[7][9][10]，按滑动窗口切分讲义并计算余弦相似度在知识库工程里也很常见[5][6]，后端框架文档齐全[12]。\n\n"
            "国外早期研究以规则引擎为主，换课后迁移成本偏高。预训练模型普及后，Vaswani 等人提出的注意力结构提升了长距离建模效率[2]，Lewis 等人则把外部检索引入生成流程来压低事实偏差[3]。"
        )
        rep_safe = scan.run_scan(safe_v21, mode="academic")
        sm = {m["key"]: m for m in rep_safe["metrics"]}
        self.assertEqual(sm["overlong_para_ratio"]["raw_count"], 0, sm["overlong_para_ratio"])
        self.assertEqual(sm["implicit_topic_enum_per_1k"]["raw_count"], 0, sm["implicit_topic_enum_per_1k"])
        self.assertEqual(sm["lit_rollcall_per_1k"]["raw_count"], 0, sm["lit_rollcall_per_1k"])
        self.assertEqual(sm["timeline_chain_per_1k"]["raw_count"], 0, sm["timeline_chain_per_1k"])
        self.assertEqual(sm["parallelism_per_1k"]["raw_count"], 0, sm["parallelism_per_1k"])
        self.assertEqual(sm["fake_contrast_per_1k"]["raw_count"], 0, sm["fake_contrast_per_1k"])

    def test_v25_integrity_hidden_chars_and_homoglyphs(self) -> None:
        dirty = (FIXTURES_DIR / "integrity_hidden_homoglyph.txt").read_text(encoding="utf-8")

        # Must FAIL integrity_alerts_count in both ZH & EN and both general & academic modes
        for lang in ("zh", "en"):
            for mode in ("general", "academic"):
                rep = scan.run_scan(dirty, mode=mode, lang=lang, top_n=10)
                m_map = {m["key"]: m for m in rep["metrics"]}
                self.assertEqual(
                    m_map["integrity_alerts_count"]["verdict"],
                    "FAIL",
                    f"Expected integrity FAIL for lang={lang} mode={mode}: {m_map['integrity_alerts_count']}",
                )
                self.assertGreaterEqual(m_map["integrity_alerts_count"]["raw_count"], 5)
                self.assertGreaterEqual(len(rep.get("integrity_alerts", [])), 5)
                self.assertTrue(
                    any(
                        "integrity" in t.lower() or "隐形" in t
                        for p in rep["top_risk_paragraphs"]
                        for t in p["tags"]
                    ),
                    f"Expected integrity paragraph tag for lang={lang} mode={mode}: {rep['top_risk_paragraphs']}",
                )

        # UTF-8-SIG file-start BOM must produce 0 false positives via CLI
        clean_zh = "本研究在两门本科专业课里完成了问答检索试点，响应时间稳定在 1.8 秒以内。"
        with tempfile.TemporaryDirectory() as tmp:
            bom_path = Path(tmp) / "bom_clean.txt"
            bom_path.write_bytes(b"\xef\xbb\xbf" + clean_zh.encode("utf-8"))
            r_bom = run_cli(str(SCRIPTS_DIR / "scan.py"), str(bom_path), "--mode", "academic", "--json")
            self.assertIn(r_bom.returncode, (0, 1), r_bom.stderr.decode("utf-8", "replace"))
            d_bom = json.loads(r_bom.stdout.decode("utf-8"))
            bom_int = {m["key"]: m for m in d_bom["metrics"]}["integrity_alerts_count"]
            self.assertEqual(bom_int["raw_count"], 0, f"File-start BOM false positive: {d_bom.get('integrity_alerts')}")
            self.assertEqual(bom_int["verdict"], "PASS")

        # Direct-string leading BOM is ignored, while mid-text U+FEFF MUST be flagged
        rep_mid_bom = scan.run_scan("正常正文内容\ufeff继续撰写后续实验说明。", mode="academic", lang="zh")
        mid_int = {m["key"]: m for m in rep_mid_bom["metrics"]}["integrity_alerts_count"]
        self.assertEqual(mid_int["verdict"], "FAIL")
        self.assertGreaterEqual(mid_int["raw_count"], 1)

        # STEM Greek symbols, pure Russian/Greek proper nouns, and general-mode emoji ZWJ must have 0 FP
        stem_sample = (
            "In 15 μm slices perfused with 20 μL buffer, ΔG = -4.2 kJ/mol, NF-κB and IκBα remained stable "
            "(Cronbach's α = 0.87, αSyn aggregation, hν = 3.1 eV). "
            "Исследование проверено в Москве; ανάλυση στην Αθήνα."
        )
        for lang in ("en", "zh"):
            rep_stem = scan.run_scan(stem_sample, mode="academic", lang=lang)
            stem_int = {m["key"]: m for m in rep_stem["metrics"]}["integrity_alerts_count"]
            self.assertEqual(stem_int["raw_count"], 0, f"STEM/proper-noun FP ({lang}): {rep_stem.get('integrity_alerts')}")
            self.assertEqual(stem_int["verdict"], "PASS")

        emoji_text = "团队开发者 👩‍💻 完成了页面联调并整理了更新记录，后续排期照旧推进。"
        rep_emoji = scan.run_scan(emoji_text, mode="general", lang="zh")
        emoji_int = {m["key"]: m for m in rep_emoji["metrics"]}["integrity_alerts_count"]
        self.assertEqual(emoji_int["raw_count"], 0, f"General-mode emoji ZWJ FP: {rep_emoji.get('integrity_alerts')}")

        # U+200D embedded inside Latin or Chinese words MUST be caught in both general & academic modes
        for sneaky, lang in (("re\u200dsearch notes on model drift.", "en"), ("人工\u200d智能检索流程记录。", "zh")):
            for mode in ("general", "academic"):
                rep_zwj = scan.run_scan(sneaky, mode=mode, lang=lang)
                zwj_int = {m["key"]: m for m in rep_zwj["metrics"]}["integrity_alerts_count"]
                self.assertEqual(zwj_int["verdict"], "FAIL", f"Missed ZWJ in {sneaky!r} ({mode}/{lang})")
                self.assertGreaterEqual(zwj_int["raw_count"], 1)

    def test_v25_zh_deep_rules_and_terms_masking(self) -> None:
        deep_txt = (FIXTURES_DIR / "zh_v25_deep_ai.txt").read_text(encoding="utf-8")
        rep = scan.run_scan(deep_txt, mode="academic", lang="zh", top_n=10)
        by_key = {m["key"]: m for m in rep["metrics"]}

        for key in (
            "anti_ai_pivot_openers_per_1k",
            "runon_sentence_ratio",
            "theory_first_opener_ratio",
            "copula_avoidance_per_1k",
            "passive_abstraction_per_1k",
            "academic_cliches_per_1k",
            "stacked_hedging_per_1k",
        ):
            self.assertEqual(by_key[key]["verdict"], "FAIL", f"Expected FAIL on {key}: {by_key[key]}")
            self.assertGreaterEqual(by_key[key]["raw_count"], 2, f"Too few hits on {key}: {by_key[key]}")

        self.assertGreaterEqual(by_key["degree_adverbs_per_1k"]["raw_count"], 1)
        self.assertGreaterEqual(by_key["inflation_absolutes_per_1k"]["raw_count"], 2)
        self.assertGreaterEqual(
            by_key["ritual_bookends_per_1k"]["raw_count"] + by_key["single_sentence_closer"]["raw_count"],
            1,
        )
        self.assertEqual(len(rep["top_risk_paragraphs"]), 5)

        # Clean human Chinese baselines must stay 0 FAIL / 0 WARN across all 51 thresholds
        human_acad = (FIXTURES_DIR / "zh_academic_human_plain.txt").read_text(encoding="utf-8")
        rep_ha = scan.run_scan(human_acad, mode="academic", lang="zh")
        self.assertEqual(rep_ha["summary"]["FAIL"], 0, [m for m in rep_ha["metrics"] if m["verdict"] != "PASS"])
        self.assertEqual(rep_ha["summary"]["WARN"], 0, [m for m in rep_ha["metrics"] if m["verdict"] != "PASS"])

        human_long = (FIXTURES_DIR / "zh_long_human.txt").read_text(encoding="utf-8")
        rep_hl = scan.run_scan(human_long, mode="general", lang="zh")
        self.assertEqual(rep_hl["summary"]["FAIL"], 0, [m for m in rep_hl["metrics"] if m["verdict"] != "PASS"])
        self.assertEqual(rep_hl["summary"]["WARN"], 0, [m for m in rep_hl["metrics"] if m["verdict"] != "PASS"])

        # Pre-masking locked terms via ignore_terms & CLI --terms-file prevents false hits on 关键词覆盖率 / 计算机体系结构
        term_sample = (
            "在计算机体系结构课程的试点评测里，后台同时记录了主观题的关键词覆盖率与检索首位命中率。"
            "教研组随后对照课堂作业复核了关键词覆盖率的波动区间，并按计算机体系结构章节重新整理了测试集。"
        )
        rep_unmasked = scan.run_scan(term_sample, mode="academic", lang="zh")
        um = {m["key"]: m for m in rep_unmasked["metrics"]}
        self.assertGreaterEqual(um["llm_compressed_vocab_per_1k"]["raw_count"], 2)
        self.assertGreaterEqual(um["abstract_buzzwords_per_1k"]["raw_count"], 2)

        rep_masked = scan.run_scan(
            term_sample,
            mode="academic",
            lang="zh",
            ignore_terms=["关键词覆盖率", "计算机体系结构"],
        )
        mm = {m["key"]: m for m in rep_masked["metrics"]}
        self.assertEqual(mm["llm_compressed_vocab_per_1k"]["raw_count"], 0, mm["llm_compressed_vocab_per_1k"])
        self.assertEqual(mm["abstract_buzzwords_per_1k"]["raw_count"], 0, mm["abstract_buzzwords_per_1k"])

        with tempfile.TemporaryDirectory() as tmp:
            p_doc = Path(tmp) / "doc.txt"
            p_terms = Path(tmp) / "terms.txt"
            p_doc.write_text(term_sample, encoding="utf-8")
            p_terms.write_text("# locked domain terms\n关键词覆盖率\n计算机体系结构\n", encoding="utf-8")
            r_cli = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                str(p_doc),
                "--mode", "academic",
                "--terms-file", str(p_terms),
                "--json",
            )
            self.assertIn(r_cli.returncode, (0, 1), r_cli.stderr.decode("utf-8", "replace"))
            d_cli = json.loads(r_cli.stdout.decode("utf-8"))
            cm = {m["key"]: m for m in d_cli["metrics"]}
            self.assertEqual(cm["llm_compressed_vocab_per_1k"]["raw_count"], 0)
            self.assertEqual(cm["abstract_buzzwords_per_1k"]["raw_count"], 0)

        # Non-'等人' multi-citation cluster detection (v7 #59 & #12/#13 patterns) without regressing v2.1 0-cue tech cites
        rules_zh = scan.load_rules(ASSETS_DIR, "zh")
        cit_re = re.compile(rules_zh["patterns"]["inline_citation"])
        p_single_sent_review = "相关综述分别比较了早期路由策略[4]、上下文压缩方案[12]与多轮规划机制[23][24]，并汇总了延迟代价。"
        p_teams_rollcall = "陈斌杰团队用工作流串联备课出题[12]，曹冰玉团队搭建实验问答助手[13]，多位学者还探索了成绩预测模型[14]。"
        p_safe_tech = "主流模型接口均支持函数调用[7][9][10]，按滑动窗口切分讲义并计算余弦相似度很常见[5][6]，后端框架文档齐全[12]。"
        self.assertTrue(scan.detect_lit_rollcall_in_para_zh(p_single_sent_review, cit_re)[0])
        self.assertTrue(scan.detect_lit_rollcall_in_para_zh(p_teams_rollcall, cit_re)[0])
        self.assertFalse(scan.detect_lit_rollcall_in_para_zh(p_safe_tech, cit_re)[0])

    def test_v25_over_sanitized_register_and_stage_guards(self) -> None:
        # 1. Over-sanitized elementary prose MUST fail over_sanitization_score
        elem_txt = (FIXTURES_DIR / "zh_over_sanitized_elementary.txt").read_text(encoding="utf-8")
        rep_elem = scan.run_scan(elem_txt, mode="academic", lang="zh", register="undergrad")
        em = {m["key"]: m for m in rep_elem["metrics"]}
        self.assertEqual(em["connectors_per_1k"]["raw_count"], 0)
        self.assertEqual(em["over_sanitization_score"]["verdict"], "FAIL", em["over_sanitization_score"])
        self.assertGreaterEqual(em["over_sanitization_score"]["value"], 2)

        # 2. Register tiers: undergrad tolerates single '省心' (1.24/1k), strict catches it as hard ban
        human_acad = (FIXTURES_DIR / "zh_academic_human_plain.txt").read_text(encoding="utf-8")
        rep_ug = scan.run_scan(human_acad, mode="academic", lang="zh", register="undergrad")
        rep_st = scan.run_scan(human_acad, mode="academic", lang="zh", register="strict")
        self.assertEqual(rep_ug["register"], "undergrad")
        self.assertEqual(rep_st["register"], "strict")
        self.assertEqual(
            {m["key"]: m for m in rep_ug["metrics"]}["academic_colloquialisms_count"]["raw_count"],
            0,
        )
        st_colloq = {m["key"]: m for m in rep_st["metrics"]}["academic_colloquialisms_count"]
        self.assertEqual(st_colloq["verdict"], "FAIL", st_colloq)
        self.assertGreaterEqual(st_colloq["raw_count"], 1)

        # --register strict with --mode general must exit 2
        r_bad_reg = run_cli(
            str(SCRIPTS_DIR / "scan.py"),
            str(FIXTURES_DIR / "zh_academic_human_plain.txt"),
            "--mode", "general",
            "--register", "strict",
        )
        self.assertEqual(r_bad_reg.returncode, 2)

        # 3. Two-stage dual-reduce guards: --stage ai-first vs --stage plagiarism-pass
        stage1_before = (
            "本研究把检索增强生成机制接进了高校专业课的讲义材料里，授课教师上传课件和习题以后，后台会按章节结构做切片并建立本地向量索引。"
            "在两门本科课程的试点测试里，回答直接回溯到原讲义段落的比例从 61% 提升到了 94%，平均响应耗时控制在 1.8 秒以内。"
        )
        # Same text keeps >=8-char overlap, which ai-first demotes to INFO instead of FAIL
        stage1_after_overlap = (
            "课题把检索增强生成机制接进了高校专业课的讲义材料里，教师导入课件与习题之后，系统会按章节结构做切片并建立本地向量索引。"
            "两门本科课程的试点记录显示，答复能够回溯原讲义段落的比例从 61% 升到了 94%，平均响应耗时稳定在 1.8 秒以内。"
        )
        # Stage 2 AI-rebound anti-example: 0 overlap, but stuffed with connectors/buzzwords/compressed vocab
        stage2_rebounded = (
            "综上所述，此外，另外，值得注意的是，该系统聚焦教学痛点并涵盖全流程闭环赋能，旨在依托核心抓手沉淀数据反哺生态格局。"
            "首先，系统实现了精准映射；其次，平台开展了多维度演进；最后，方案在 61% 至 94% 区间与 1.8 秒内展现了显著优势。"
        )
        # Stage 2 clean local plagiarism edit: 0 overlap and no AI regression
        stage2_clean = (
            "课题组将外部资料检索模块接入专业课教学讲义，教师导入课件与随堂习题后，后台按章节划分片段并生成本地索引库。"
            "两门本科试点课的跟踪数据表明，回复可核对原段落的占比由 61% 升至 94%，单次查询均值维持在 1.8 秒上下。"
        )

        with tempfile.TemporaryDirectory() as tmp:
            p_b = Path(tmp) / "b.txt"
            p_ov = Path(tmp) / "ov.txt"
            p_reb = Path(tmp) / "reb.txt"
            p_cln = Path(tmp) / "cln.txt"
            p_b.write_text(stage1_before, encoding="utf-8")
            p_ov.write_text(stage1_after_overlap, encoding="utf-8")
            p_reb.write_text(stage2_rebounded, encoding="utf-8")
            p_cln.write_text(stage2_clean, encoding="utf-8")

            r_s1 = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_ov),
                "--mode", "academic", "--dual-reduce", "--stage", "ai-first", "--json",
            )
            self.assertEqual(r_s1.returncode, 0, r_s1.stderr.decode("utf-8", "replace"))
            d_s1 = json.loads(r_s1.stdout.decode("utf-8"))
            self.assertEqual(d_s1["dual_reduce"]["stage"], "ai-first")
            self.assertEqual(d_s1["dual_reduce"]["overlap_verdict"], "INFO")
            self.assertNotEqual(d_s1["dual_reduce"]["status"], "FAIL")

            r_s2_fail = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_reb),
                "--mode", "academic", "--dual-reduce", "--stage", "plagiarism-pass", "--json",
            )
            self.assertEqual(r_s2_fail.returncode, 1)
            d_s2_fail = json.loads(r_s2_fail.stdout.decode("utf-8"))
            self.assertEqual(d_s2_fail["dual_reduce"]["stage"], "plagiarism-pass")
            self.assertEqual(d_s2_fail["dual_reduce"]["ai_regression_guard"]["verdict"], "FAIL")
            self.assertGreaterEqual(len(d_s2_fail["dual_reduce"]["ai_regression_guard"]["regressions"]), 1)
            self.assertEqual(d_s2_fail["dual_reduce"]["status"], "FAIL")

            r_s2_ok = run_cli(
                str(SCRIPTS_DIR / "scan.py"),
                "--compare", str(p_b), str(p_cln),
                "--mode", "academic", "--dual-reduce", "--stage", "plagiarism-pass", "--json",
            )
            self.assertEqual(r_s2_ok.returncode, 0, r_s2_ok.stderr.decode("utf-8", "replace"))
            d_s2_ok = json.loads(r_s2_ok.stdout.decode("utf-8"))
            self.assertEqual(d_s2_ok["dual_reduce"]["ai_regression_guard"]["verdict"], "PASS")
            self.assertEqual(d_s2_ok["dual_reduce"]["status"], "PASS")

    def test_v25_fact_diff_locked_terms_integrity_and_unit_fix(self) -> None:
        # 1. --locked-terms & --terms-file guard Chinese multi-char terminology
        b_terms = "课题围绕检索增强生成技术与师范生教学设计能力开展对照实验，覆盖 3 门课程，筛选阈值设为 0.5 门槛。"
        a_mutated = "课题把外部检索方案用于师范生写教学设计的本事评测，覆盖 3 门课程，当分数低于 0.5 的门槛时予以过滤。"
        a_clean = "实验按检索增强生成技术评估了师范生教学设计能力，共覆盖 3 门课程，低于 0.5 的筛选门槛记录均予过滤。"

        res_miss = fact_diff.compare_facts(
            b_terms, a_mutated, locked_terms=["检索增强生成技术", "师范生教学设计能力"]
        )
        self.assertEqual(res_miss["status"], "FAIL")
        self.assertIn("检索增强生成技术", res_miss["diffs"]["locked_terms_zh"]["missing"])
        self.assertIn("师范生教学设计能力", res_miss["diffs"]["locked_terms_zh"]["missing"])

        # 2. NUMBER_UNIT_RE fix: '0.5 门槛' must NOT parse as '0.5门', while '3 门课程' stays '3门'
        b_nums = fact_diff.extract_facts(b_terms)["categories"]["numbers_units"]
        self.assertNotIn("0.5门", b_nums)
        self.assertIn("0.5", b_nums)
        self.assertIn("3门", b_nums)

        res_ok = fact_diff.compare_facts(
            b_terms, a_clean, locked_terms=["检索增强生成技术", "师范生教学设计能力"]
        )
        self.assertEqual(res_ok["status"], "PASS", res_ok)
        self.assertEqual(res_ok["diffs"]["locked_terms_zh"]["missing"], [])

        # 3. Embedded check_integrity_hygiene in fact_diff: after-dirty => FAIL, before-only dirty => WARN, STEM => PASS
        dirty_after = a_clean + " 补充说明含隐形\u200b空格与 m\u043edel。"
        res_dirty_after = fact_diff.compare_facts(b_terms, dirty_after)
        self.assertEqual(res_dirty_after["status"], "FAIL")
        self.assertGreaterEqual(len(res_dirty_after["integrity_alerts"]["after"]), 2)

        dirty_before = b_terms + "\u200b"
        res_dirty_before = fact_diff.compare_facts(dirty_before, a_clean)
        self.assertEqual(res_dirty_before["status"], "WARN", res_dirty_before)
        self.assertGreaterEqual(len(res_dirty_before["integrity_alerts"]["before"]), 1)
        self.assertEqual(res_dirty_before["integrity_alerts"]["after"], [])

        stem_txt = "Slices of 15 μm used 20 μL buffer with ΔG = -4.2 kJ/mol, NF-κB, IκBα, Cronbach's α = 0.87, and hν."
        res_stem = fact_diff.compare_facts(stem_txt, stem_txt)
        self.assertEqual(res_stem["status"], "PASS", res_stem)
        self.assertEqual(res_stem["integrity_alerts"]["after"], [])

        # CLI end-to-end check for --locked-terms and --terms-file
        with tempfile.TemporaryDirectory() as tmp:
            pb = Path(tmp) / "b.txt"
            pa_ok = Path(tmp) / "a_ok.txt"
            pa_bad = Path(tmp) / "a_bad.txt"
            pt = Path(tmp) / "locked.txt"
            pb.write_text(b_terms, encoding="utf-8")
            pa_ok.write_text(a_clean, encoding="utf-8")
            pa_bad.write_text(a_mutated, encoding="utf-8")
            pt.write_text("# locked terms\n检索增强生成技术\n师范生教学设计能力\n", encoding="utf-8")

            r_ok = run_cli(str(SCRIPTS_DIR / "fact_diff.py"), str(pb), str(pa_ok), "--terms-file", str(pt), "--json")
            self.assertEqual(r_ok.returncode, 0, r_ok.stderr.decode("utf-8", "replace"))
            r_bad = run_cli(
                str(SCRIPTS_DIR / "fact_diff.py"),
                str(pb), str(pa_bad),
                "--locked-terms", "检索增强生成技术,师范生教学设计能力",
                "--json",
            )
            self.assertEqual(r_bad.returncode, 1)

    def test_v25_en_2025_2026_excess_vocab_and_human_baseline(self) -> None:
        # 1. 2025-2026 English AI sample must FAIL new & upgraded EN metrics and score 3/3 paragraphs
        en_ai = (FIXTURES_DIR / "en_2025_excess_ai.txt").read_text(encoding="utf-8")
        rep_ai = scan.run_scan(en_ai, mode="academic", lang="en", top_n=10)
        am = {m["key"]: m for m in rep_ai["metrics"]}
        self.assertEqual(rep_ai["rules_version"], "2.5.0")
        for key in (
            "ai_lexicon_per_500w",
            "copula_avoidance_per_500w",
            "stacked_hedging_per_500w",
            "formulaic_closing_per_500w",
        ):
            self.assertEqual(am[key]["verdict"], "FAIL", f"Expected EN FAIL on {key}: {am[key]}")
        self.assertIn(am["overlong_para_ratio"]["verdict"], ("WARN", "FAIL"))
        self.assertEqual(am["overlong_para_ratio"]["raw_count"], 1)
        self.assertEqual(len(rep_ai["top_risk_paragraphs"]), 3)

        # 2. Clean human SCI baseline MUST pass all 17/17 thresholds with 0 FAIL / 0 WARN and 0 advisories
        en_clean = (FIXTURES_DIR / "en_sci_human_clean.txt").read_text(encoding="utf-8")
        rep_cl = scan.run_scan(en_clean, mode="academic", lang="en")
        self.assertEqual(len(rep_cl["metrics"]), 17)
        self.assertEqual(rep_cl["summary"]["FAIL"], 0, [m for m in rep_cl["metrics"] if m["verdict"] != "PASS"])
        self.assertEqual(rep_cl["summary"]["WARN"], 0, [m for m in rep_cl["metrics"] if m["verdict"] != "PASS"])
        self.assertEqual(rep_cl["summary"]["PASS"], 17)
        cm = {m["key"]: m for m in rep_cl["metrics"]}
        self.assertEqual(cm["integrity_alerts_count"]["raw_count"], 0)
        self.assertEqual(cm["ai_lexicon_per_500w"]["raw_count"], 0)
        self.assertEqual(cm["stacked_hedging_per_500w"]["raw_count"], 0)
        self.assertEqual(cm["formulaic_closing_per_500w"]["raw_count"], 0)
        self.assertEqual(rep_cl.get("advisories", []), [])

        # 3. EN choppy (<11w mean + 0 connectors) academic advisory vs general mode silence
        choppy_sents = [
            "We tested the sensor array today.",
            "Voltage drifted under cold air.",
            "Heat changed the baseline reading.",
            "Water entered the outer seal.",
            "Salt rusted two metal pins.",
            "Our team dried the circuit board.",
            "New epoxy sealed the small gap.",
            "Lab tests ran for six hours.",
            "Noise stayed low during dry runs.",
            "Signal dropped near high humidity.",
            "Battery life lasted twelve hours.",
            "Three boards failed the drop test.",
            "We replaced each cracked housing.",
            "Data logging worked without loss.",
            "Charts showed steady hourly curves.",
            "Calibration held across five days.",
            "Field trials began next Monday.",
            "Wind shook the tripod mount.",
            "Heavy rain slowed manual checks.",
            "Daily logs tracked peak output.",
            "Cold nights lowered gain slightly.",
            "Warm mornings restored full range.",
            "Each unit passed final checks.",
            "Packing foam stopped transit damage.",
            "Crew members stored spare cables.",
            "Final numbers matched bench runs.",
            "Local teams signed off quickly.",
            "Next batches will test salt fog.",
            "Final reports reached every site lead.",
            "Winter deployments start early next quarter.",
        ]
        choppy_text = " ".join(choppy_sents)
        rep_ch_acad = scan.run_scan(choppy_text, mode="academic", lang="en")
        rep_ch_gen = scan.run_scan(choppy_text, mode="general", lang="en")
        self.assertTrue(
            any("11" in adv or "碎片" in adv or "过短" in adv for adv in rep_ch_acad.get("advisories", [])),
            f"Expected EN choppy academic advisory, got: {rep_ch_acad.get('advisories')}",
        )
        self.assertFalse(
            any("11" in adv or "碎片" in adv or "过短" in adv for adv in rep_ch_gen.get("advisories", [])),
            f"General mode should not emit academic choppy advisory: {rep_ch_gen.get('advisories')}",
        )

        # 4. EMNLP 2026 critical-citation advisory (>=6 citations, 0 contrast cues vs with contrasting cue)
        cite_only = (
            "Earlier clinical cohorts tracked blood pressure variability across regional outpatient clinics (Adams et al., 2019). "
            "Follow-up registries documented comparable variance in metropolitan cardiology wards (Baker et al., 2020). "
            "Subsequent validation studies measured overnight ambulatory readings in elderly cohorts (Clark et al., 2021). "
            "Large administrative reviews compiled five-year medication adherence records (Davis et al., 2022). "
            "Multi-hospital databases aggregated systolic recovery trajectories after discharge (Evans et al., 2023). "
            "Recent wearable sensor trials recorded continuous pulse transit intervals in community adults (Foster et al., 2024)."
        )
        rep_cite_warn = scan.run_scan(cite_only, mode="academic", lang="en")
        self.assertTrue(
            any("EMNLP" in adv or "批判" in adv or "对照" in adv for adv in rep_cite_warn.get("advisories", [])),
            f"Expected EMNLP 2026 citation advisory, got: {rep_cite_warn.get('advisories')}",
        )
        cite_with_contrast = (
            cite_only
            + " Unlike Chen et al. (2024), who pooled resting and ambulatory readings without stratification, "
            "our protocol separated nocturnal dips from daytime spikes."
        )
        rep_cite_ok = scan.run_scan(cite_with_contrast, mode="academic", lang="en")
        self.assertFalse(
            any("EMNLP" in adv or "批判" in adv or "对照" in adv for adv in rep_cite_ok.get("advisories", [])),
            f"Unexpected EMNLP 2026 advisory despite contrast cue: {rep_cite_ok.get('advisories')}",
        )


class TestPlaybookSelfConsistency(unittest.TestCase):
    def test_playbook_examples_pass_all_gates(self) -> None:
        pb = (REFS_DIR / "rewrite-playbook.md").read_text(encoding="utf-8")

        def extract_block(heading_prefix: str, marker: str) -> str:
            sec = pb.split(heading_prefix, 1)[1]
            sub = sec.split(marker, 1)[1]
            paras: list[str] = []
            buf: list[str] = []
            started = False
            for line in sub.splitlines():
                if line.startswith(">"):
                    started = True
                    body = line[1:].strip()
                    if body:
                        buf.append(body)
                    elif buf:
                        paras.append(" ".join(buf))
                        buf = []
                elif started:
                    break
            if buf:
                paras.append(" ".join(buf))
            if paras:
                return "\n\n".join(paras)
            raise AssertionError(f"Could not extract quote block after {heading_prefix} / {marker}")

        def extract_author_facts(heading_prefix: str, marker: str) -> str:
            sec = pb.split(heading_prefix, 1)[1]
            sub = sec.split(marker, 1)[1]
            for line in sub.splitlines():
                if line.startswith("- *作者前置"):
                    return line
            raise AssertionError(f"Could not extract author facts after {heading_prefix} / {marker}")

        examples = [
            ("A", "academic", "### 示例 A", "**改前（典型 AI 味）**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("B", "academic", "### 示例 B", "**改前**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("C", "academic", "### 示例 C", "**改前**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("D", "general", "### 示例 D", "**改前**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("E", "general", "### 示例 E", "**改前**", "**版本 1 · 纯文本零新增改写", "**版本 2 · 人机协同回填终稿"),
            ("F", "academic", "### 示例 F", "**改前（典型现代 LLM", "**版本 1 · 纯文本零新增双降改写", "**版本 2 · 人机协同回填双降终稿"),
            ("G", "academic", "### 示例 G", "**改前（", "**版本 1 · 纯文本零新增拆段改写", "**版本 2 · 人机协同回填拆段终稿"),
            ("T3", "academic", "## 第五部分：三级台阶", "**原始（AI 味最重）**", "**第二级（版本 1", "**第三级（版本 2"),
        ]

        v1_all, v2_all = [], []
        v1_acad, v2_acad = [], []
        for label, mode, head, m0, m1, m2 in examples:
            b = extract_block(head, m0)
            v1 = extract_block(head, m1)
            v2 = extract_block(head, m2)
            af = extract_author_facts(head, m2)
            v1_all.append(v1)
            v2_all.append(v2)
            if mode == "academic":
                v1_acad.append(v1)
                v2_acad.append(v2)

            # Both V1 and V2 MUST pass fact_diff (V2 with author_facts + strict=True!)
            fd1 = fact_diff.compare_facts(b, v1, strict=False)
            self.assertEqual(fd1["status"], "PASS", f"Example {label} V1 failed fact_diff: {fd1}")
            fd2 = fact_diff.compare_facts(b, v2, strict=True, author_facts_text=af)
            self.assertEqual(fd2["status"], "PASS", f"Example {label} V2 failed fact_diff(--author-facts --strict): {fd2}")

            if mode == "academic":
                for ver, txt in (("V1", v1), ("V2", v2)):
                    rep = scan.run_scan(txt, mode="academic")
                    m_map = {m["key"]: m for m in rep["metrics"]}
                    self.assertEqual(m_map["academic_colloquialisms_count"]["raw_count"], 0, f"{label} {ver} colloquialism")
                    self.assertEqual(m_map["short_slogan_openers_ratio"]["raw_count"], 0, f"{label} {ver} short slogan opener")
                    self.assertEqual(rep["top_risk_paragraphs"], [], f"{label} {ver} unexpected risk flags: {rep['top_risk_paragraphs']}")

            # Verify Example F passes dual-reduce (word parity + zero >=8-char overlaps) AND full academic scan with 0 WARN/FAIL
            if label == "F":
                rb = scan.run_scan(b, mode="academic")
                self.assertGreaterEqual(rb["summary"]["FAIL"], 2, "Example F 'before' should fail academic scan")
                for ver, txt in (("V1", v1), ("V2", v2)):
                    r_after = scan.run_scan(txt, mode="academic")
                    self.assertEqual(r_after["summary"]["FAIL"], 0, f"Example F {ver} academic FAIL")
                    self.assertEqual(r_after["summary"]["WARN"], 0, f"Example F {ver} academic WARN: {[m for m in r_after['metrics'] if m['verdict'] != 'PASS']}")
                    cmp_dr = scan.compare_reports(rb, r_after, before_text=b, after_text=txt, dual_reduce=True, overlap_len=8)
                    self.assertEqual(cmp_dr["dual_reduce"]["status"], "PASS", f"Example F {ver} failed dual_reduce: {cmp_dr['dual_reduce']}")

            # Verify Example G catches v2.1 overlong/roll-call/implicit-preview before and splits into >=2 clean paragraphs (<=240 chars each)
            if label == "G":
                rb = scan.run_scan(b, mode="academic")
                self.assertGreaterEqual(rb["summary"]["FAIL"] + rb["summary"]["WARN"], 1, "Example G 'before' should trigger v2.1 checks")
                self.assertTrue(len(rb["top_risk_paragraphs"]) >= 1, "Example G 'before' must be scored in top_risk_paragraphs")
                for ver, txt in (("V1", v1), ("V2", v2)):
                    r_after = scan.run_scan(txt, mode="academic")
                    self.assertGreaterEqual(r_after["paragraphs"], 2, f"Example G {ver} must split into >=2 uneven paragraphs")
                    by_k = {m["key"]: m for m in r_after["metrics"]}
                    self.assertEqual(by_k["overlong_para_ratio"]["raw_count"], 0, f"Example G {ver} still has >240-char paragraph")
                    self.assertEqual(r_after["summary"]["FAIL"], 0, f"Example G {ver} academic FAIL: {[m for m in r_after['metrics'] if m['verdict'] == 'FAIL']}")
                    self.assertEqual(r_after["summary"]["WARN"], 0, f"Example G {ver} academic WARN: {[m for m in r_after['metrics'] if m['verdict'] != 'PASS']}")

            # Verify stated sentence lengths in playbook match scan.py after placeholder stripping
            _, clean1 = scan.strip_non_prose(v1)
            _, clean2 = scan.strip_non_prose(v2)
            lens1 = [len(re.sub(r"\s", "", s)) for s in scan.split_sentences_zh(clean1)]
            lens2 = [len(re.sub(r"\s", "", s)) for s in scan.split_sentences_zh(clean2)]
            expected_l1 = " / ".join(str(x) for x in lens1)
            expected_l2 = " / ".join(str(x) for x in lens2)
            self.assertIn(expected_l1, pb, f"Example {label} V1 sentence lengths mismatch: {expected_l1}")
            self.assertIn(expected_l2, pb, f"Example {label} V2 sentence lengths mismatch: {expected_l2}")

        merged_acad_v1 = scan.run_scan("\n\n".join(v1_acad), mode="academic")
        merged_acad_v2 = scan.run_scan("\n\n".join(v2_acad), mode="academic")
        self.assertEqual(merged_acad_v1["summary"]["FAIL"], 0, f"Merged Academic V1 FAILs: {merged_acad_v1['metrics']}")
        self.assertEqual(merged_acad_v2["summary"]["FAIL"], 0, f"Merged Academic V2 FAILs: {merged_acad_v2['metrics']}")

        merged_v1 = scan.run_scan("\n\n".join(v1_all), mode="general")
        merged_v2 = scan.run_scan("\n\n".join(v2_all), mode="general")
        self.assertEqual(merged_v1["summary"]["FAIL"], 0, f"Merged V1 FAILs: {merged_v1['metrics']}")
        self.assertEqual(merged_v2["summary"]["FAIL"], 0, f"Merged V2 FAILs: {merged_v2['metrics']}")
        self.assertLessEqual(sum(1 for x in v1_all if "——" in x), 2)
        self.assertLessEqual(sum(1 for x in v2_all if "——" in x), 2)

        # v2.5 Example H (Tier B author-drafted abstract/conclusion zero-addition de-templating)
        if "### 示例 H" in pb:
            sec_h = pb.split("### 示例 H", 1)[1].split("\n## ", 1)[0]
            h_before = extract_block("### 示例 H", "**改前")
            rb_h = scan.run_scan(h_before, mode="academic")
            self.assertGreaterEqual(
                rb_h["summary"]["FAIL"] + rb_h["summary"]["WARN"],
                1,
                "Example H 'before' should trigger academic AI warnings/failures",
            )
            if "**版本 1" in sec_h and "**版本 2" in sec_h:
                h_v1 = extract_block("### 示例 H", "**版本 1")
                h_v2 = extract_block("### 示例 H", "**版本 2")
                self.assertEqual(
                    fact_diff.compare_facts(h_before, h_v1, strict=False)["status"],
                    "PASS",
                    "Example H V1 failed fact_diff",
                )
                h_af = extract_author_facts("### 示例 H", "**版本 2") if "- *作者前置" in sec_h else None
                self.assertEqual(
                    fact_diff.compare_facts(h_before, h_v2, strict=True, author_facts_text=h_af)["status"],
                    "PASS",
                    "Example H V2 failed strict fact_diff",
                )
                for ver, txt in (("V1", h_v1), ("V2", h_v2)):
                    r_h = scan.run_scan(txt, mode="academic")
                    self.assertEqual(r_h["summary"]["FAIL"], 0, f"Example H {ver} FAIL: {r_h['metrics']}")
                    self.assertEqual(r_h["summary"]["WARN"], 0, f"Example H {ver} WARN: {r_h['metrics']}")
                    self.assertEqual(r_h["top_risk_paragraphs"], [], f"Example H {ver} risk tags: {r_h['top_risk_paragraphs']}")
                    _, clean_h = scan.strip_non_prose(txt)
                    lens_h = [len(re.sub(r"\s", "", s)) for s in scan.split_sentences_zh(clean_h)]
                    expected_lh = " / ".join(str(x) for x in lens_h)
                    self.assertIn(expected_lh, sec_h, f"Example H {ver} sentence lengths mismatch: {expected_lh}")
            elif "**改后" in sec_h:
                h_after = extract_block("### 示例 H", "**改后")
                self.assertEqual(
                    fact_diff.compare_facts(h_before, h_after, strict=True)["status"],
                    "PASS",
                    "Example H Tier B 'after' failed strict fact_diff",
                )
                r_h = scan.run_scan(h_after, mode="academic")
                self.assertEqual(r_h["summary"]["FAIL"], 0, f"Example H FAIL: {r_h['metrics']}")
                self.assertEqual(r_h["summary"]["WARN"], 0, f"Example H WARN: {r_h['metrics']}")
                self.assertEqual(r_h["top_risk_paragraphs"], [], f"Example H risk tags: {r_h['top_risk_paragraphs']}")

    def test_v25_english_patterns_examples_pass_all_gates(self) -> None:
        ep = (REFS_DIR / "english-patterns.md").read_text(encoding="utf-8")

        def extract_en_quote(section_heading: str, marker: str) -> str:
            sec = ep.split(section_heading, 1)[1]
            sub = sec.split(marker, 1)[1]
            paras: list[str] = []
            buf: list[str] = []
            started = False
            for line in sub.splitlines():
                if line.startswith(">"):
                    started = True
                    body = line[1:].strip()
                    if body:
                        buf.append(body)
                    elif buf:
                        paras.append(" ".join(buf))
                        buf = []
                elif started:
                    break
            if buf:
                paras.append(" ".join(buf))
            if paras:
                return "\n\n".join(paras)
            raise AssertionError(f"Could not extract EN quote block after {section_heading} / {marker}")

        def extract_en_author_facts(section_heading: str, marker: str) -> str:
            sec = ep.split(section_heading, 1)[1]
            sub = sec.split(marker, 1)[1]
            for line in sub.splitlines():
                if line.startswith("**作者前置提供的真实素材**"):
                    return line
            raise AssertionError(f"Could not extract EN author facts after {section_heading} / {marker}")

        en_examples = (
            ("EX1-Abstract", "### 示例 1", "**改前（", "**版本 1 ·", "**版本 2 ·"),
            ("EX2-Limitations", "### 示例 2", "**改前（", "**版本 1 ·", "**版本 2 ·"),
        )
        for label, head, m0, m1, m2 in en_examples:
            b = extract_en_quote(head, m0)
            v1 = extract_en_quote(head, m1)
            v2 = extract_en_quote(head, m2)
            af = extract_en_author_facts(head, m2)

            rb = scan.run_scan(b, mode="academic", lang="en")
            self.assertGreaterEqual(rb["summary"]["FAIL"], 2, f"{label} 'before' should FAIL scan_en: {rb['metrics']}")

            fd1 = fact_diff.compare_facts(b, v1, strict=False)
            self.assertEqual(fd1["status"], "PASS", f"{label} V1 failed fact_diff: {fd1}")
            r1 = scan.run_scan(v1, mode="academic", lang="en")
            self.assertEqual(r1["summary"]["FAIL"], 0, f"{label} V1 scan_en FAIL: {[m for m in r1['metrics'] if m['verdict'] != 'PASS']}")
            self.assertEqual(r1["summary"]["WARN"], 0, f"{label} V1 scan_en WARN: {[m for m in r1['metrics'] if m['verdict'] != 'PASS']}")

            fd2 = fact_diff.compare_facts(b, v2, strict=True, author_facts_text=af)
            self.assertEqual(fd2["status"], "PASS", f"{label} V2 failed fact_diff(--author-facts --strict): {fd2}")
            r2 = scan.run_scan(v2, mode="academic", lang="en")
            self.assertEqual(r2["summary"]["FAIL"], 0, f"{label} V2 scan_en FAIL: {[m for m in r2['metrics'] if m['verdict'] != 'PASS']}")
            self.assertEqual(r2["summary"]["WARN"], 0, f"{label} V2 scan_en WARN: {[m for m in r2['metrics'] if m['verdict'] != 'PASS']}")


if __name__ == "__main__":
    scan.configure_stdio()
    unittest.main()
