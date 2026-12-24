"""Unit and live Lean 4 integration tests for mek-lean-hygiene."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import json
import os
import pathlib
import subprocess
import tempfile
import unittest

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from mek_lean_hygiene.kernel_check import audit_project, discover_lean_toolchain
from mek_lean_hygiene.lexer import (
    classify_axiom_tier,
    evaluate_axiom_audit_status,
    scan_lean_lexical_sorry_admit,
    scan_lean_path,
)


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    cli_path = REPO_ROOT / "bin" / "mek-lean-hygiene"
    flags = ["-O", "-I", "-B"] if sys.flags.optimize else ["-I", "-B"]
    return subprocess.run(
        [sys.executable, *flags, str(cli_path), *args],
        cwd=str(REPO_ROOT),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180,
    )


class TestLeanHygieneLexer(unittest.TestCase):
    def test_comments_nested_strings_and_boundaries(self) -> None:
        source = """
-- sorry admit in line comment
/- outer block comment sorry
   /- nested block comment admit sorry -/
   still inside outer comment: sorry
-/
def msg : String := "sorry and \\"admit\\" inside string"
def ch : Char := 's'
def sorryHelper : Nat := 1
def Foo.sorry : Nat := 2
theorem real_one : True := by
  sorry
theorem real_two : True := by
  admit
"""
        s_cnt, a_cnt = scan_lean_lexical_sorry_admit(source)
        self.assertEqual(s_cnt, 1)
        self.assertEqual(a_cnt, 1)

    def test_catches_all_24_interp_raw_lex_unicode_vectors_with_zero_fp(self) -> None:
        adversarial = [
            ("INTERP_s_sorry", 'def x : String := s!"ok {sorry}"'),
            ("INTERP_m_admit", 'def x : String := m!"ok {admit}"'),
            ("INTERP_f_sorry", 'def x : String := f!"ok {sorry}"'),
            ("INTERP_space_gap", 'def x : String := s! "ok {sorry}"'),
            ("INTERP_comment_gap", 'def x : String := s! /- c -/ "ok {sorry}"'),
            ("INTERP_nested_braces", 'def x : String := s!"a { let y := { a := sorry }; y } b"'),
            ("INTERP_nested_interp_tail", 'def x : String := s!"outer { s!"a" } {sorry}"'),
            ("INTERP_multi_holes", 'def x : String := s!"a {1} b {sorry}"'),
            ("RAW_str_embedded_quote", 'def x := r#"a"b"#\ntheorem t : True := by sorry'),
            ("RAW_str_embedded_block", 'def x := r#"a"/-"#\ntheorem t : True := by sorry'),
            ("LEX_guillemet_comment_desync", 'def \u00ab/-\u00bb := 1\ntheorem t : True := by sorry'),
            ("LEX_guillemet_quote_desync", 'def \u00ab"\u00bb := 1\ntheorem t : True := by sorry'),
            ("LEX_guillemet_line_desync", 'def \u00ab--\u00bb := by sorry'),
            ("LEX_unclosed_block_comment", '/- unclosed comment\ntheorem t : True := trivial'),
            ("LEX_unclosed_string", 'def s := "unclosed'),
            ("LEX_unclosed_guillemet", 'def \u00abunclosed := trivial'),
            ("UNI_U3164_hangul_filler", 'theorem t : True := by s\u3164orry'),
            ("UNI_U200B_zwsp", 'theorem t : True := by sor\u200bry'),
            ("UNI_U202E_bidi_rlo", '-- \u202e hidden\ntheorem t : True := trivial'),
            ("UNI_U00AD_soft_hyphen", 'theorem t : True := by so\u00adrry'),
            ("UNI_U2800_braille_blank", 'theorem t : True := by s\u2800orry'),
            ("UNI_UFEFF_bom_mid_ident", 'theorem t : True := by sor\ufeffry'),
            ("UNI_U043E_cyrillic_o", 'theorem t : True := by s\u043erry'),
            ("UNI_UE0001_unicode_tag", 'theorem t : True := trivial -- \U000e0001'),
        ]
        self.assertEqual(len(adversarial), 24)
        for vid, src in adversarial:
            s_cnt, a_cnt = scan_lean_lexical_sorry_admit(src)
            self.assertGreater(s_cnt + a_cnt, 0, msg=f"Vector {vid} bypassed scanner")

        benign_sources = [
            "theorem t {\u03b1 : Type} (\u03b5 : Nat) : \u2200 x : \u03b1, x = x := fun _ => rfl\n",
            'def raw := r##"sorry "# admit /-"##\ndef msg := s!"count = {1 + 2} \\{sorry}"\n',
            "def Foo.sorry : Nat := 1\ndef x' : Char := 's'\n",
        ]
        for src in benign_sources:
            self.assertEqual(scan_lean_lexical_sorry_admit(src), (0, 0), msg=f"False positive on: {src!r}")

    def test_invalid_utf8_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            proj = pathlib.Path(td) / "bad_utf8"
            proj.mkdir()
            (proj / "Bad.lean").write_bytes(b"theorem t : True := trivial\n\xc0\x80\n")
            report = scan_lean_path(proj)
            self.assertEqual(report["failed_files"], 1)
            self.assertFalse(report["complete_scope"])
            self.assertFalse(report["clean"])

            res = _run_cli(["scan", str(proj), "--json"])
            self.assertEqual(res.returncode, 2)
            parsed = json.loads(res.stdout)
            self.assertFalse(parsed["clean"])

    def test_axiom_tier_and_choice_free_policy(self) -> None:
        self.assertEqual(classify_axiom_tier([]), "NO_REPORTED_AXIOMS")
        self.assertEqual(classify_axiom_tier(["propext", "Quot.sound"]), "APPROVED_FOUNDATIONS")
        self.assertEqual(classify_axiom_tier(["propext", "Classical.choice"]), "ADDITIONAL_AXIOMS")
        self.assertEqual(classify_axiom_tier(["sorryAx"]), "UNCLASSIFIED")

        st_ok, blks_ok = evaluate_axiom_audit_status(
            audit_ok=True,
            sorry_cnt=0,
            admit_cnt=0,
            reported_axioms=["propext", "Quot.sound"],
            require_choice_free=True,
        )
        self.assertEqual(st_ok, "VERIFIED")
        self.assertEqual(blks_ok, [])

        st_cf, blks_cf = evaluate_axiom_audit_status(
            audit_ok=True,
            sorry_cnt=0,
            admit_cnt=0,
            reported_axioms=["propext", "Classical.choice", "Quot.sound"],
            require_choice_free=True,
        )
        self.assertEqual(st_cf, "FAILED")
        self.assertTrue(any("Classical.choice" in b for b in blks_cf))

        for bad_kwargs in (
            {"audit_ok": False, "sorry_cnt": 0, "admit_cnt": 0, "reported_axioms": ["propext"]},
            {"audit_ok": True, "sorry_cnt": 1, "admit_cnt": 0, "reported_axioms": ["propext"]},
            {"audit_ok": True, "sorry_cnt": 0, "admit_cnt": 1, "reported_axioms": ["propext"]},
            {"audit_ok": True, "sorry_cnt": 0, "admit_cnt": 0, "reported_axioms": ["propext", "sorryAx"]},
            {"audit_ok": True, "sorry_cnt": 0, "admit_cnt": 0, "reported_axioms": ["Lean.ofReduceBool"]},
            {"audit_ok": True, "sorry_cnt": 0, "admit_cnt": 0, "reported_axioms": ["Lean.trustCompiler"]},
            {"audit_ok": True, "sorry_cnt": 0, "admit_cnt": 0, "reported_axioms": ["Custom.magic"]},
        ):
            st_bad, blks_bad = evaluate_axiom_audit_status(**bad_kwargs)
            self.assertEqual(st_bad, "FAILED", msg=f"Expected FAILED for {bad_kwargs}")
            self.assertGreater(len(blks_bad), 0)


class TestLeanKernelIntegration(unittest.TestCase):
    def test_real_lean_positive_sorry_classical_and_custom_axiom(self) -> None:
        tc = discover_lean_toolchain()
        if (
            tc["tools"]["lean"]["state"] != "AVAILABLE"
            or tc["tools"]["leanchecker"]["state"] != "AVAILABLE"
        ):
            if os.environ.get("MEK_REQUIRE_LEAN") == "1":
                self.fail("Expected real lean and leanchecker binaries when MEK_REQUIRE_LEAN=1")
            self.skipTest("Lean toolchain (lean/leanchecker) not installed on this host")

        # 1. Positive constructive theorem (passes both default and --require-choice-free)
        with tempfile.TemporaryDirectory() as td:
            proj = pathlib.Path(td) / "good_proj"
            proj.mkdir()
            (proj / "Good.lean").write_text(
                "theorem add_zero_right (n : Nat) : n + 0 = n := Nat.add_zero n\n",
                encoding="utf-8",
            )
            res = _run_cli(["audit", str(proj), "--require-choice-free", "--kernels", "lean,leanchecker", "--json"])
            self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["status"], "VERIFIED")
            self.assertEqual(data["kernels"]["lean"]["status"], "PASS")
            self.assertEqual(data["kernels"]["leanchecker"]["status"], "PASS")
            self.assertNotIn("Classical.choice", data["reported_axioms"])
            self.assertIn(data["axiom_tier"], ("NO_REPORTED_AXIOMS", "APPROVED_FOUNDATIONS"))

        # 2. Negative sorryAx project (rejected even by kernel axiom audit)
        with tempfile.TemporaryDirectory() as td:
            proj = pathlib.Path(td) / "sorry_proj"
            proj.mkdir()
            (proj / "BadSorry.lean").write_text(
                "theorem bad_thm : False := by sorry\n",
                encoding="utf-8",
            )
            res = _run_cli(["audit", str(proj), "--kernels", "lean,leanchecker", "--json"])
            self.assertEqual(res.returncode, 2, msg=res.stdout + res.stderr)
            data = json.loads(res.stdout)
            self.assertEqual(data["status"], "FAILED")
            self.assertIn("sorryAx", data["reported_axioms"])

        # 3. Classical.choice project: allowed by default, rejected under --require-choice-free
        with tempfile.TemporaryDirectory() as td:
            proj = pathlib.Path(td) / "classical_proj"
            proj.mkdir()
            (proj / "ClassicalThm.lean").write_text(
                "theorem cls_em (P : Prop) : P ∨ ¬ P := Classical.em P\n",
                encoding="utf-8",
            )
            res_default = _run_cli(["audit", str(proj), "--kernels", "lean,leanchecker", "--json"])
            self.assertEqual(res_default.returncode, 0, msg=res_default.stdout + res_default.stderr)
            data_def = json.loads(res_default.stdout)
            self.assertEqual(data_def["axiom_tier"], "ADDITIONAL_AXIOMS")
            self.assertIn("Classical.choice", data_def["reported_axioms"])

            res_cf = _run_cli(
                ["audit", str(proj), "--require-choice-free", "--kernels", "lean,leanchecker", "--json"]
            )
            self.assertEqual(res_cf.returncode, 2, msg=res_cf.stdout + res_cf.stderr)
            data_cf = json.loads(res_cf.stdout)
            self.assertEqual(data_cf["status"], "FAILED")
            self.assertTrue(any("Classical.choice" in b for b in data_cf["blockers"]))

        # 4. Custom axiom declaration rejected fail-closed
        with tempfile.TemporaryDirectory() as td:
            proj = pathlib.Path(td) / "custom_ax_proj"
            proj.mkdir()
            (proj / "CustomAx.lean").write_text(
                "axiom magic : False\ntheorem nope : False := magic\n",
                encoding="utf-8",
            )
            res_ax = _run_cli(["audit", str(proj), "--kernels", "lean,leanchecker", "--json"])
            self.assertEqual(res_ax.returncode, 2, msg=res_ax.stdout + res_ax.stderr)
            data_ax = json.loads(res_ax.stdout)
            self.assertEqual(data_ax["status"], "FAILED")
            self.assertIn("magic", data_ax["reported_axioms"])

        # 5. native_decide has 0 lexical sorry/admit, caught at kernel axiom layer
        with tempfile.TemporaryDirectory() as td:
            proj = pathlib.Path(td) / "native_dec_proj"
            proj.mkdir()
            (proj / "NativeDec.lean").write_text(
                "theorem nat_dec : 1 + 1 = 2 := by native_decide\n",
                encoding="utf-8",
            )
            lex = scan_lean_path(proj)
            self.assertTrue(lex["clean"])
            res_nd = _run_cli(["audit", str(proj), "--kernels", "lean,leanchecker", "--json"])
            self.assertEqual(res_nd.returncode, 2, msg=res_nd.stdout + res_nd.stderr)
            data_nd = json.loads(res_nd.stdout)
            self.assertEqual(data_nd["status"], "FAILED")
            self.assertEqual(data_nd["axiom_tier"], "UNCLASSIFIED")
            self.assertTrue(
                any(
                    ax in ("Lean.ofReduceBool", "Lean.trustCompiler") or "native_decide" in ax
                    for ax in data_nd["reported_axioms"]
                ),
                msg=f"Unexpected axioms: {data_nd['reported_axioms']}",
            )

    def test_no_assert_statements_in_library_or_bin(self) -> None:
        import ast

        for folder in (REPO_ROOT / "mek_lean_hygiene", REPO_ROOT / "bin"):
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
                    assert_nodes = [n for n in ast.walk(tree) if isinstance(n, ast.Assert)]
                    self.assertEqual(assert_nodes, [], msg=f"Found assert in {path}")

    def test_unavailable_toolchain_reports_unavailable_status(self) -> None:
        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as empty_bin:
            proj = pathlib.Path(td) / "clean_proj"
            proj.mkdir()
            (proj / "Good.lean").write_text("theorem ok : True := trivial\n", encoding="utf-8")
            report = audit_project(
                proj,
                kernels=["lean", "leanchecker", "lean4lean", "nanoda_bin"],
                toolchain_bin=pathlib.Path(empty_bin),
            )
            self.assertEqual(report["status"], "UNAVAILABLE")
            self.assertEqual(report["exit_code"], 1)
            for kname in ("lean", "leanchecker", "lean4lean", "nanoda_bin"):
                self.assertEqual(report["kernels"][kname]["status"], "UNAVAILABLE")

    def test_redact_paths_and_bundled_examples(self) -> None:
        res_clean = _run_cli(["scan", str(REPO_ROOT / "examples" / "clean"), "--redact-paths", "--json"])
        self.assertEqual(res_clean.returncode, 0, msg=res_clean.stdout + res_clean.stderr)
        data_clean = json.loads(res_clean.stdout)
        self.assertTrue(data_clean["clean"])
        self.assertEqual(data_clean["target"], "clean")
        self.assertNotIn(str(REPO_ROOT), res_clean.stdout)

        res_viol = _run_cli(["scan", str(REPO_ROOT / "examples" / "violations"), "--redact-paths", "--json"])
        self.assertEqual(res_viol.returncode, 2, msg=res_viol.stdout + res_viol.stderr)
        data_viol = json.loads(res_viol.stdout)
        self.assertFalse(data_viol["clean"])
        self.assertGreaterEqual(data_viol["sorry_count"], 1)

        with tempfile.TemporaryDirectory() as td, tempfile.TemporaryDirectory() as empty_bin:
            proj = pathlib.Path(td) / "redacted_proj"
            proj.mkdir()
            (proj / "Good.lean").write_text("theorem ok : True := trivial\n", encoding="utf-8")
            report = audit_project(
                proj,
                kernels=["lean"],
                toolchain_bin=pathlib.Path(empty_bin),
                redact_paths=True,
            )
            self.assertEqual(report["project_dir"], "redacted_proj")
            self.assertEqual(report["lexical"]["target"], "redacted_proj")
            self.assertNotIn(td, json.dumps(report))

    def test_cli_self_test_and_usage_errors(self) -> None:
        res_self = _run_cli(["self-test", "--json"])
        self.assertEqual(res_self.returncode, 0, msg=res_self.stdout + res_self.stderr)
        data_self = json.loads(res_self.stdout)
        self.assertEqual(data_self["status"], "PASS")

        res_missing = _run_cli(["scan", "/nonexistent/path/for_hygiene_test", "--json"])
        self.assertEqual(res_missing.returncode, 1)

        res_bad_flag = _run_cli(["--unknown-flag"])
        self.assertEqual(res_bad_flag.returncode, 1)


if __name__ == "__main__":
    unittest.main()
