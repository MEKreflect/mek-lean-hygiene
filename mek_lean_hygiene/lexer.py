"""Forward-state Lean 4 lexical scanner, Unicode hygiene gate, and axiom classifier."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import hashlib
import os
import pathlib
import unicodedata
from typing import Any, Dict, List, Tuple


APPROVED_CONSTRUCTIVE_AXIOMS = frozenset({"propext", "Quot.sound"})
APPROVED_CLASSICAL_AXIOMS = frozenset({"propext", "Quot.sound", "Classical.choice"})
FORBIDDEN_PROOF_AXIOMS = frozenset({"sorryAx", "Lean.ofReduceBool", "Lean.trustCompiler"})

MAX_SCAN_FILES = 5000
MAX_LEAN_FILE_BYTES = 16 * 1024 * 1024

_SKIP_DIRS = frozenset(
    {
        ".git",
        ".lake",
        "packages",
        "lake-packages",
        "build",
        "target",
        "node_modules",
        ".venv",
    }
)

_LEAN_INVISIBLE_CODEPOINTS = frozenset(
    {
        0x00AD,  # SOFT HYPHEN
        0x034F,  # COMBINING GRAPHEME JOINER
        0x061C,  # ARABIC LETTER MARK
        0x115F,  # HANGUL CHOSEONG FILLER
        0x1160,  # HANGUL JUNGSEONG FILLER
        0x17B4,  # KHMER VOWEL INHERENT AQ
        0x17B5,  # KHMER VOWEL INHERENT AA
        0x180E,  # MONGOLIAN VOWEL SEPARATOR
        0x200B,  # ZERO WIDTH SPACE
        0x200C,  # ZERO WIDTH NON-JOINER
        0x200D,  # ZERO WIDTH JOINER
        0x200E,  # LEFT-TO-RIGHT MARK
        0x200F,  # RIGHT-TO-LEFT MARK
        0x202A,  # LEFT-TO-RIGHT EMBEDDING
        0x202B,  # RIGHT-TO-LEFT EMBEDDING
        0x202C,  # POP DIRECTIONAL FORMATTING
        0x202D,  # LEFT-TO-RIGHT OVERRIDE
        0x202E,  # RIGHT-TO-LEFT OVERRIDE
        0x2060,  # WORD JOINER
        0x2066,  # LEFT-TO-RIGHT ISOLATE
        0x2067,  # RIGHT-TO-LEFT ISOLATE
        0x2068,  # FIRST STRONG ISOLATE
        0x2069,  # POP DIRECTIONAL ISOLATE
        0x2800,  # BRAILLE PATTERN BLANK
        0x3164,  # HANGUL FILLER
        0xFEFF,  # ZERO WIDTH NO-BREAK SPACE / BOM
        0xFFA0,  # HALFWIDTH HANGUL FILLER
    }
)

_LEAN_GREEK_LOOKALIKES = frozenset(
    {
        0x0391,
        0x0392,
        0x0395,
        0x0396,
        0x0397,
        0x0399,
        0x039A,
        0x039C,
        0x039D,
        0x039F,
        0x03A1,
        0x03A4,
        0x03A5,
        0x03A7,
        0x03B1,
        0x03B5,
        0x03B9,
        0x03BA,
        0x03BD,
        0x03BF,
        0x03C1,
        0x03C4,
        0x03C5,
        0x03C7,
        0x0130,
        0x0131,
        0x017F,
    }
)


def classify_axiom_tier(axioms: List[str]) -> str:
    """Classify reported Lean axioms into constructive, classical, or unclassified tiers."""
    ax_set = set(axioms)
    if not ax_set:
        return "NO_REPORTED_AXIOMS"
    if ax_set.issubset(APPROVED_CONSTRUCTIVE_AXIOMS):
        return "APPROVED_FOUNDATIONS"
    if ax_set.issubset(APPROVED_CLASSICAL_AXIOMS):
        return "ADDITIONAL_AXIOMS"
    return "UNCLASSIFIED"


def evaluate_axiom_audit_status(
    *,
    audit_ok: bool,
    sorry_cnt: int,
    admit_cnt: int,
    reported_axioms: List[str],
    require_choice_free: bool = False,
) -> Tuple[str, List[str]]:
    """Fail closed on non-zero audit, sorry/admit, forbidden axioms, or disallowed axioms."""
    extra_blockers: List[str] = []
    if not audit_ok:
        extra_blockers.append("axiom_audit process returned non-zero exit status.")
    if sorry_cnt > 0:
        extra_blockers.append(f"Lexical scan detected {sorry_cnt} unresolved sorry occurrence(s).")
    if admit_cnt > 0:
        extra_blockers.append(f"Lexical scan detected {admit_cnt} unresolved admit occurrence(s).")
    ax_set = set(reported_axioms)
    forbidden_found = sorted(ax_set & FORBIDDEN_PROOF_AXIOMS)
    if forbidden_found:
        extra_blockers.append(
            f"Forbidden unsound or unverified axiom(s) reported: {', '.join(forbidden_found)}."
        )
    allowed = APPROVED_CONSTRUCTIVE_AXIOMS if require_choice_free else APPROVED_CLASSICAL_AXIOMS
    disallowed_other = sorted((ax_set - FORBIDDEN_PROOF_AXIOMS) - allowed)
    if disallowed_other:
        if require_choice_free and "Classical.choice" in disallowed_other:
            extra_blockers.append(
                "Choice-free mode rejected Classical.choice dependency."
            )
        remaining = [a for a in disallowed_other if not (require_choice_free and a == "Classical.choice")]
        if remaining:
            extra_blockers.append(
                f"Unapproved axiom(s) reported: {', '.join(remaining)}."
            )
    if extra_blockers:
        return "FAILED", extra_blockers
    return "VERIFIED", []


def scan_lean_unicode_anomalies(source: str) -> List[str]:
    """Fail-closed Unicode hygiene gate blocking invisible, Bidi, tag, filler, Cyrillic, and mixed-script spoofs."""
    hits: List[str] = []
    try:
        source.encode("utf-8", errors="strict")
    except UnicodeEncodeError as exc:
        return [f"INVALID_SURROGATE:{exc.reason}"]

    line_no = 1
    n = len(source)
    i = 0
    while i < n:
        ch = source[i]
        cp = ord(ch)
        if ch == "\n":
            line_no += 1
            i += 1
            continue
        if ch in ("\t", "\r"):
            i += 1
            continue
        cat = unicodedata.category(ch)
        if cp in _LEAN_INVISIBLE_CODEPOINTS:
            hits.append(f"L{line_no}:INVISIBLE_OR_BIDI:U+{cp:04X}")
        elif 0xE0000 <= cp <= 0xE007F:
            hits.append(f"L{line_no}:UNICODE_TAG:U+{cp:04X}")
        elif (0xFE00 <= cp <= 0xFE0F) or (0xE0100 <= cp <= 0xE01EF):
            hits.append(f"L{line_no}:VARIATION_SELECTOR:U+{cp:04X}")
        elif cat in ("Cc", "Cf", "Cs", "Zl", "Zp"):
            hits.append(f"L{line_no}:CONTROL_OR_FORMAT({cat}):U+{cp:04X}")
        elif cat in ("Mn", "Mc"):
            hits.append(f"L{line_no}:COMBINING_MARK({cat}):U+{cp:04X}")
        elif 0xFF01 <= cp <= 0xFF5E:
            hits.append(f"L{line_no}:FULLWIDTH_ASCII:U+{cp:04X}")
        elif 0x0400 <= cp <= 0x052F:
            hits.append(f"L{line_no}:CYRILLIC_CONFUSABLE:U+{cp:04X}")
        elif cp in _LEAN_GREEK_LOOKALIKES:
            prev_ascii = i > 0 and source[i - 1].isascii() and source[i - 1].isalpha()
            next_ascii = (i + 1) < n and source[i + 1].isascii() and source[i + 1].isalpha()
            if prev_ascii or next_ascii:
                hits.append(f"L{line_no}:MIXED_SCRIPT_CONFUSABLE:U+{cp:04X}")
        if len(hits) >= 32:
            break
        i += 1
    return hits


_scan_lean_unicode_anomalies = scan_lean_unicode_anomalies


def extract_live_lean_code(source: str) -> Tuple[str, List[str]]:
    """Forward-state Lean 4 lexer stripping comments and string literals while keeping interpolated code."""
    n = len(source)
    i = 0
    out: List[str] = []
    anomalies: List[str] = []
    interp_brace_stack: List[int] = []
    pending_interp_bang = False

    def _is_ident_char(c: str) -> bool:
        return c.isalnum() or c in ("_", "'", "?", "!")

    def _prev_live_is_ident() -> bool:
        for ch in reversed(out):
            if ch in (" ", "\t"):
                continue
            return _is_ident_char(ch)
        return False

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        # 1. Nested block comment /- ... -/ (preserve pending_interp_bang across INTERP comment gaps)
        if ch == "/" and nxt == "-":
            depth = 1
            i += 2
            while i < n and depth > 0:
                if source[i] == "/" and i + 1 < n and source[i + 1] == "-":
                    depth += 1
                    i += 2
                elif source[i] == "-" and i + 1 < n and source[i + 1] == "/":
                    depth -= 1
                    i += 2
                else:
                    if source[i] == "\n":
                        out.append("\n")
                    i += 1
            if depth > 0:
                anomalies.append("UNCLOSED_BLOCK_COMMENT")
            out.append(" ")
            continue

        # 2. Line comment -- ... \n (preserve pending_interp_bang across INTERP comment gaps)
        if ch == "-" and nxt == "-":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            out.append(" ")
            continue

        # 3. Guillemet-escaped identifier «...» (prevents «/-», «"», «--» desync while catching «sorry»/«admit»)
        if ch == "\u00ab":
            pending_interp_bang = False
            i += 1
            start_g = i
            while i < n and source[i] != "\u00bb":
                i += 1
            if i >= n:
                anomalies.append("UNCLOSED_GUILLEMET_IDENT")
                break
            inner_g = source[start_g:i]
            nl_count = inner_g.count("\n")
            stripped_g = inner_g.strip()
            if stripped_g in ("sorry", "admit"):
                out.append(" " + stripped_g + ("\n" * nl_count) + " ")
            else:
                out.append(" __guillemet_ident__" + ("\n" * nl_count) + " ")
            i += 1
            continue

        # 4. Raw string literal r#"..."# (arbitrary '#' count, RAW_STR)
        if ch == "r" and not _prev_live_is_ident():
            j = i + 1
            while j < n and source[j] == "#":
                j += 1
            hashes = j - (i + 1)
            if hashes >= 1 and j < n and source[j] == '"':
                pending_interp_bang = False
                i = j + 1
                end_marker = '"' + ("#" * hashes)
                end_pos = source.find(end_marker, i)
                if end_pos < 0:
                    anomalies.append("UNCLOSED_RAW_STRING")
                    out.append(' "" ')
                    break
                nl_count = source[i:end_pos].count("\n")
                out.append(' ""' + ("\n" * nl_count) + " ")
                i = end_pos + len(end_marker)
                continue

        # 5. Interpolated string prefix s!, m!, f! (INTERP_PREFIX)
        if ch in ("s", "m", "f") and nxt == "!" and not _prev_live_is_ident():
            out.append(ch)
            out.append("!")
            pending_interp_bang = True
            i += 2
            continue

        # 6. String literal "..." (regular or interpolated)
        if ch == '"':
            is_interp = pending_interp_bang
            pending_interp_bang = False
            i += 1
            out.append(' "')
            closed = False
            while i < n:
                c = source[i]
                if c == "\\":
                    if i + 1 < n:
                        if source[i + 1] == "\n":
                            out.append("\n")
                        i += 2
                        continue
                    anomalies.append("TRAILING_BACKSLASH_IN_STRING")
                    i += 1
                    break
                if c == '"':
                    i += 1
                    out.append('" ')
                    closed = True
                    break
                if is_interp and c == "{":
                    interp_brace_stack.append(1)
                    out.append('" ( ')
                    i += 1
                    closed = True
                    break
                if c == "\n":
                    out.append("\n")
                i += 1
            if not closed:
                anomalies.append("UNCLOSED_STRING_LITERAL")
            continue

        # 7. Braces inside an active interpolated-string hole (INTERP_NESTED_BRACES)
        if interp_brace_stack:
            if ch == "{":
                interp_brace_stack[-1] += 1
                pending_interp_bang = False
                out.append("{")
                i += 1
                continue
            if ch == "}":
                interp_brace_stack[-1] -= 1
                if interp_brace_stack[-1] == 0:
                    interp_brace_stack.pop()
                    out.append(' ) "')
                    i += 1
                    closed = False
                    while i < n:
                        c = source[i]
                        if c == "\\":
                            if i + 1 < n:
                                if source[i + 1] == "\n":
                                    out.append("\n")
                                i += 2
                                continue
                            anomalies.append("TRAILING_BACKSLASH_IN_INTERP_STRING")
                            i += 1
                            break
                        if c == '"':
                            i += 1
                            out.append('" ')
                            closed = True
                            break
                        if c == "{":
                            interp_brace_stack.append(1)
                            out.append('" ( ')
                            i += 1
                            closed = True
                            break
                        if c == "\n":
                            out.append("\n")
                        i += 1
                    if not closed:
                        anomalies.append("UNCLOSED_INTERP_STRING_LITERAL")
                    continue
                pending_interp_bang = False
                out.append("}")
                i += 1
                continue

        # 8. Character literal 'x' / '\n' / '\u0041' (avoid Lean prime suffix x')
        if ch == "'" and not _prev_live_is_ident():
            if i + 2 < n and source[i + 1] == "\\":
                k = i + 2
                while k < n and source[k] != "'" and source[k] != "\n" and (k - i) <= 10:
                    k += 1
                if k < n and source[k] == "'":
                    pending_interp_bang = False
                    out.append(" '' ")
                    i = k + 1
                    continue
            elif i + 2 < n and source[i + 1] != "\n" and source[i + 2] == "'":
                pending_interp_bang = False
                out.append(" '' ")
                i += 3
                continue

        # 9. Regular code character
        if not ch.isspace():
            pending_interp_bang = False
        out.append(ch)
        i += 1

    if interp_brace_stack:
        anomalies.append("UNCLOSED_INTERP_BRACE")

    return "".join(out), anomalies


def scan_lean_lexical_detailed(source: str) -> Dict[str, Any]:
    """Run Unicode hygiene and forward-state Lean 4 lexical scan returning counts, lines, and anomalies."""
    unicode_hits = scan_lean_unicode_anomalies(source)
    live_code, anomalies = extract_live_lean_code(source)

    sorry_count = 0
    admit_count = 0
    sorry_lines: List[int] = []
    admit_lines: List[int] = []
    n = len(live_code)
    i = 0

    def _is_ident_char(ch: str) -> bool:
        return ch.isalnum() or ch in ("_", "'", "?", "!")

    while i < n:
        ch = live_code[i]
        if ch.isalpha() or ch == "_":
            start = i
            while i < n and _is_ident_char(live_code[i]):
                i += 1
            ident = live_code[start:i]
            preceded_by_dot = start > 0 and live_code[start - 1] == "."
            followed_by_dot = i < n and live_code[i] == "."
            if not preceded_by_dot and not followed_by_dot:
                if ident == "sorry":
                    sorry_count += 1
                    sorry_lines.append(live_code[:start].count("\n") + 1)
                elif ident == "admit":
                    admit_count += 1
                    admit_lines.append(live_code[:start].count("\n") + 1)
            continue
        i += 1

    return {
        "sorry_count": sorry_count,
        "admit_count": admit_count,
        "sorry_lines": sorry_lines,
        "admit_lines": admit_lines,
        "anomalies": anomalies,
        "unicode_hits": unicode_hits,
    }


def scan_lean_lexical_sorry_admit(source: str) -> Tuple[int, int]:
    """Fail-closed Lean 4 lexical scanner returning (sorry_or_anomaly_count, admit_count)."""
    res = scan_lean_lexical_detailed(source)
    fail_closed_sorry = int(res["sorry_count"]) + len(res["anomalies"]) + len(res["unicode_hits"])
    return fail_closed_sorry, int(res["admit_count"])


def _read_regular_file_bytes(file_path: pathlib.Path, max_bytes: int = MAX_LEAN_FILE_BYTES) -> bytes:
    """Read regular file bytes safely without following symlinks."""
    if file_path.is_symlink():
        raise OSError(f"Refusing symlink: {file_path}")
    flags = os.O_RDONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(str(file_path), flags)
    try:
        st = os.fstat(fd)
        if st.st_size > max_bytes:
            raise OSError(f"File exceeds {max_bytes} bytes: {file_path}")
        chunks: List[bytes] = []
        total = 0
        while True:
            chunk = os.read(fd, 65536)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                raise OSError(f"File exceeds {max_bytes} bytes: {file_path}")
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def scan_lean_path(
    target_path: pathlib.Path,
    *,
    max_files: int = MAX_SCAN_FILES,
    redact_paths: bool = False,
) -> Dict[str, Any]:
    """Scan a single .lean file or directory tree fail-closed without following symlinks."""
    if not target_path.exists() and not target_path.is_symlink():
        raise FileNotFoundError(f"Path does not exist: {target_path}")
    if target_path.is_symlink():
        raise OSError(f"Refusing symlink root: {target_path}")

    lean_files: List[Tuple[str, pathlib.Path]] = []
    attempted_files = 0
    omitted_files = 0

    if target_path.is_file():
        attempted_files = 1
        lean_files.append((target_path.name, target_path))
        base_dir = target_path.parent
    elif target_path.is_dir():
        base_dir = target_path
        for root, dirs, files in os.walk(target_path, followlinks=False):
            clean_dirs: List[str] = []
            for d in sorted(dirs):
                if d in _SKIP_DIRS:
                    continue
                dp = pathlib.Path(root) / d
                if dp.is_symlink():
                    omitted_files += 1
                    continue
                clean_dirs.append(d)
            dirs[:] = clean_dirs
            for fn in sorted(files):
                if fn.endswith(".lean"):
                    attempted_files += 1
                    cand = pathlib.Path(root) / fn
                    if cand.is_symlink():
                        omitted_files += 1
                        continue
                    if len(lean_files) < max_files:
                        rel = cand.relative_to(base_dir).as_posix()
                        lean_files.append((rel, cand))
                    else:
                        omitted_files += 1
    else:
        raise OSError(f"Unsupported file type: {target_path}")

    total_sorry = 0
    total_admit = 0
    total_anomalies = 0
    total_unicode = 0
    inspected_files = 0
    failed_files = 0
    file_reports: List[Dict[str, Any]] = []
    failed_details: List[Dict[str, str]] = []
    h = hashlib.sha256()

    for rel, lf in lean_files:
        try:
            raw = _read_regular_file_bytes(lf)
            h.update(rel.encode("utf-8") + b"\x00" + raw + b"\x00")
            decoded = raw.decode("utf-8", errors="strict")
            detail = scan_lean_lexical_detailed(decoded)
            s_cnt = int(detail["sorry_count"])
            a_cnt = int(detail["admit_count"])
            anom_cnt = len(detail["anomalies"])
            uni_cnt = len(detail["unicode_hits"])
            total_sorry += s_cnt
            total_admit += a_cnt
            total_anomalies += anom_cnt
            total_unicode += uni_cnt
            inspected_files += 1
            if s_cnt or a_cnt or anom_cnt or uni_cnt:
                file_reports.append(
                    {
                        "file": rel,
                        "sorry_count": s_cnt,
                        "admit_count": a_cnt,
                        "sorry_lines": detail["sorry_lines"],
                        "admit_lines": detail["admit_lines"],
                        "anomalies": detail["anomalies"],
                        "unicode_hits": detail["unicode_hits"],
                    }
                )
        except (OSError, UnicodeDecodeError) as exc:
            failed_files += 1
            err_msg = str(exc)
            if redact_paths:
                err_msg = err_msg.replace(str(target_path), target_path.name)
            failed_details.append({"file": rel, "error": err_msg})

    complete_scope = bool(
        attempted_files > 0
        and inspected_files == attempted_files
        and omitted_files == 0
        and failed_files == 0
    )

    fail_closed_sorry = total_sorry + total_anomalies + total_unicode
    clean = bool(
        complete_scope
        and fail_closed_sorry == 0
        and total_admit == 0
    )

    return {
        "target": target_path.name if redact_paths else str(target_path),
        "attempted_files": attempted_files,
        "inspected_files": inspected_files,
        "omitted_files": omitted_files,
        "failed_files": failed_files,
        "complete_scope": complete_scope,
        "sorry_count": total_sorry,
        "admit_count": total_admit,
        "anomaly_count": total_anomalies,
        "unicode_hit_count": total_unicode,
        "fail_closed_sorry_count": fail_closed_sorry,
        "source_digest": h.hexdigest(),
        "clean": clean,
        "file_findings": file_reports,
        "failed_details": failed_details,
        "lean_files": [rel for rel, _ in lean_files],
    }
