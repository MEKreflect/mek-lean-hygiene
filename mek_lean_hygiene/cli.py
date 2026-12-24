"""Command-line interface for mek-lean-hygiene."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import pathlib
from typing import Any, Dict, List, Optional, Sequence

from mek_lean_hygiene.kernel_check import (
    audit_project,
    discover_lean_toolchain,
    parse_kernel_list,
)
from mek_lean_hygiene.lexer import (
    classify_axiom_tier,
    evaluate_axiom_audit_status,
    scan_lean_lexical_sorry_admit,
    scan_lean_path,
)


class _HygieneArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that exits with code 1 on CLI usage errors (reserving 2 for proof violations)."""

    def error(self, message: str) -> None:
        self.print_usage(sys.stderr)
        sys.stderr.write(f"{self.prog}: error: {message}\n")
        raise SystemExit(1)


def _run_self_test() -> Dict[str, Any]:
    """Run zero-assert internal verification of lexer, Unicode gate, and axiom classifier."""
    checks: List[Dict[str, Any]] = []
    all_ok = True

    adversarial = [
        ("interp_s_sorry", 'def x : String := s!"ok {sorry}"'),
        ("interp_comment_gap", 'def x : String := s! /- c -/ "ok {sorry}"'),
        ("nested_braces", 'def x : String := s!"a { let y := { a := sorry }; y } b"'),
        ("raw_str_embedded_block", 'def x := r#"a"/-"#\ntheorem t : True := by sorry'),
        ("guillemet_line_desync", 'def \u00ab--\u00bb := by sorry'),
        ("unclosed_block_comment", "/- unclosed comment\ntheorem t : True := trivial"),
        ("unicode_zwsp", "theorem t : True := by sor\u200bry"),
        ("unicode_cyrillic_o", "theorem t : True := by s\u043erry"),
    ]
    for cid, src in adversarial:
        s_cnt, a_cnt = scan_lean_lexical_sorry_admit(src)
        passed = (s_cnt + a_cnt) > 0
        if not passed:
            all_ok = False
        checks.append({"check": f"adversarial:{cid}", "passed": passed, "sorry": s_cnt, "admit": a_cnt})

    benign = [
        ("benign_greek_binders", "theorem t {\u03b1 : Type} (\u03b5 : Nat) : \u2200 x : \u03b1, x = x := fun _ => rfl\n"),
        ("benign_raw_and_escaped_interp", 'def raw := r##"sorry "# admit /-"##\ndef msg := s!"count = {1 + 2} \\{sorry}"\n'),
        ("benign_qualified_and_prime", "def Foo.sorry : Nat := 1\ndef x' : Char := 's'\n"),
    ]
    for cid, src in benign:
        s_cnt, a_cnt = scan_lean_lexical_sorry_admit(src)
        passed = (s_cnt, a_cnt) == (0, 0)
        if not passed:
            all_ok = False
        checks.append({"check": cid, "passed": passed, "sorry": s_cnt, "admit": a_cnt})

    tier_ok = (
        classify_axiom_tier(["propext", "Quot.sound"]) == "APPROVED_FOUNDATIONS"
        and classify_axiom_tier(["propext", "Classical.choice"]) == "ADDITIONAL_AXIOMS"
        and classify_axiom_tier(["sorryAx"]) == "UNCLASSIFIED"
    )
    if not tier_ok:
        all_ok = False
    checks.append({"check": "axiom_tier_classification", "passed": tier_ok})

    st_cf, _ = evaluate_axiom_audit_status(
        audit_ok=True,
        sorry_cnt=0,
        admit_cnt=0,
        reported_axioms=["propext", "Classical.choice", "Quot.sound"],
        require_choice_free=True,
    )
    cf_ok = st_cf == "FAILED"
    if not cf_ok:
        all_ok = False
    checks.append({"check": "choice_free_rejects_classical", "passed": cf_ok})

    toolchain = discover_lean_toolchain()
    kernel_availability = {
        name: toolchain["tools"][name]["state"]
        for name in ("lean", "leanchecker", "lean4lean", "nanoda_bin")
    }

    return {
        "status": "PASS" if all_ok else "FAIL",
        "passed_checks": sum(1 for c in checks if c["passed"]),
        "total_checks": len(checks),
        "lean_version": toolchain["lean_version"],
        "kernel_availability": kernel_availability,
        "checks": checks,
    }


def _print_scan_human(report: Dict[str, Any]) -> None:
    status = "CLEAN" if report["clean"] else "VIOLATION"
    print(
        f"[{status}] target={report['target']} "
        f"files={report['inspected_files']}/{report['attempted_files']} "
        f"sorry={report['sorry_count']} admit={report['admit_count']} "
        f"anomalies={report['anomaly_count']} unicode={report['unicode_hit_count']} "
        f"failed_files={report['failed_files']}"
    )
    for finding in report.get("file_findings", []):
        print(
            f"  - {finding['file']}: sorry={finding['sorry_count']} "
            f"admit={finding['admit_count']} anomalies={finding['anomalies']} "
            f"unicode={finding['unicode_hits']}"
        )
    for fail in report.get("failed_details", []):
        print(f"  - {fail['file']}: ERROR {fail['error']}")


def _print_audit_human(report: Dict[str, Any]) -> None:
    lex = report["lexical"]
    print(
        f"[{report['status']}] project={report['project_dir']} "
        f"axiom_tier={report['axiom_tier']} "
        f"axioms={report['reported_axioms']} "
        f"decls={report['checked_declarations']} "
        f"files={lex['inspected_files']}/{lex['attempted_files']}"
    )
    for kname, kres in report.get("kernels", {}).items():
        print(f"  kernel {kname}: {kres.get('status')}")
    for opt_name, opt_state in report.get("optional_kernels", {}).items():
        if opt_name not in report.get("kernels", {}):
            print(f"  optional {opt_name}: {opt_state}")
    for blk in report.get("blockers", []):
        print(f"  blocker: {blk}")


def _print_self_test_human(report: Dict[str, Any]) -> None:
    print(
        f"[{report['status']}] self-test {report['passed_checks']}/{report['total_checks']} "
        f"lean_version={report['lean_version'] or 'UNAVAILABLE'} "
        f"kernels={report['kernel_availability']}"
    )


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _HygieneArgumentParser(
        prog="mek-lean-hygiene",
        description="Forward-state Lean 4 proof-hygiene lexer and multi-kernel checker.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    p_scan = subparsers.add_parser("scan", help="Lexically scan a .lean file or directory tree.")
    p_scan.add_argument("path", help="Path to a .lean file or directory.")
    p_scan.add_argument(
        "--redact-paths",
        action="store_true",
        help="Emit basename-only target labels instead of full host filesystem paths.",
    )
    p_scan.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_audit = subparsers.add_parser(
        "audit",
        help="Run lexical scan, Lean compilation/axiom audit, and multi-kernel checks on a project directory.",
    )
    p_audit.add_argument("project_dir", help="Lean project directory.")
    p_audit.add_argument(
        "--require-choice-free",
        action="store_true",
        help="Fail if Classical.choice (or any axiom outside propext/Quot.sound) is used.",
    )
    p_audit.add_argument(
        "--kernels",
        default="lean,leanchecker",
        help="Comma-separated kernels to run (lean,leanchecker,lean4lean,nanoda_bin or all).",
    )
    p_audit.add_argument(
        "--toolchain-bin",
        default=None,
        help="Explicit directory containing Lean toolchain executables.",
    )
    p_audit.add_argument(
        "--redact-paths",
        action="store_true",
        help="Redact host filesystem paths from project_dir and toolchain_tools output.",
    )
    p_audit.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_self = subparsers.add_parser("self-test", help="Run built-in lexer and classifier self-tests.")
    p_self.add_argument("--json", action="store_true", help="Emit JSON output.")

    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "scan":
        target = pathlib.Path(args.path)
        try:
            report = scan_lean_path(target, redact_paths=bool(args.redact_paths))
        except (FileNotFoundError, OSError) as exc:
            if args.json:
                print(json.dumps({"status": "ERROR", "error": str(exc)}, indent=2))
            else:
                sys.stderr.write(f"error: {exc}\n")
            return 1
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            _print_scan_human(report)
        return 0 if report["clean"] else 2

    if args.command == "audit":
        project_dir = pathlib.Path(args.project_dir)
        toolchain_bin = pathlib.Path(args.toolchain_bin) if args.toolchain_bin else None
        try:
            kernels = parse_kernel_list(args.kernels)
            report = audit_project(
                project_dir,
                require_choice_free=bool(args.require_choice_free),
                kernels=kernels,
                toolchain_bin=toolchain_bin,
                redact_paths=bool(args.redact_paths),
            )
        except (FileNotFoundError, ValueError, OSError) as exc:
            if args.json:
                print(json.dumps({"status": "ERROR", "error": str(exc)}, indent=2))
            else:
                sys.stderr.write(f"error: {exc}\n")
            return 1
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            _print_audit_human(report)
        return int(report["exit_code"])

    if args.command == "self-test":
        report = _run_self_test()
        if args.json:
            print(json.dumps(report, indent=2))
        else:
            _print_self_test_human(report)
        return 0 if report["status"] == "PASS" else 2

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
