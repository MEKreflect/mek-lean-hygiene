"""Standalone Apache-2.0 Lean 4 proof-hygiene lexer and multi-kernel checker."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

from mek_lean_hygiene.lexer import (
    APPROVED_CLASSICAL_AXIOMS,
    APPROVED_CONSTRUCTIVE_AXIOMS,
    FORBIDDEN_PROOF_AXIOMS,
    classify_axiom_tier,
    evaluate_axiom_audit_status,
    extract_live_lean_code,
    scan_lean_lexical_detailed,
    scan_lean_lexical_sorry_admit,
    scan_lean_path,
    scan_lean_unicode_anomalies,
)

__version__ = "1.0.1"

__all__ = [
    "APPROVED_CLASSICAL_AXIOMS",
    "APPROVED_CONSTRUCTIVE_AXIOMS",
    "FORBIDDEN_PROOF_AXIOMS",
    "__version__",
    "classify_axiom_tier",
    "evaluate_axiom_audit_status",
    "extract_live_lean_code",
    "scan_lean_lexical_detailed",
    "scan_lean_lexical_sorry_admit",
    "scan_lean_path",
    "scan_lean_unicode_anomalies",
]
