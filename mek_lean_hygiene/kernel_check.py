"""Multi-kernel Lean 4 checker and axiom auditor (lean, leanchecker, optional lean4lean/nanoda_bin)."""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import hashlib
import json
import os
import pathlib
import subprocess
import tempfile
import time
from typing import Any, Dict, List, Optional, Tuple

from mek_lean_hygiene.lexer import (
    classify_axiom_tier,
    evaluate_axiom_audit_status,
    scan_lean_path,
)


SUPPORTED_KERNELS = ("lean", "leanchecker", "lean4lean", "nanoda_bin")
DEFAULT_KERNELS = ("lean", "leanchecker")

_LEAN_AXIOM_INSPECTOR_TEMPLATE = """import Lean
open Lean

def collectEnvAxioms (env : Environment) (name : Name) : IO (Array Name) := do
  let m : Core.CoreM (Array Name) := Lean.collectAxioms name
  let (axs, _) ← m.toIO { fileName := "<audit>", fileMap := default } { env := env }
  return axs

def inspectMod (modName : Name) : IO Unit := do
  initSearchPath (← findSysroot)
  let env ← importModules #[{ module := modName }] {}
  let some modIdx := env.getModuleIdx? modName | throw <| IO.userError s!"missing module {modName}"
  let modData := env.header.moduleData[modIdx.toNat]!
  for name in modData.constNames do
    if let some info := env.find? name then
      match info with
      | .thmInfo _ | .defnInfo _ | .opaqueInfo _ =>
        let axs ← collectEnvAxioms env name
        let axList := axs.toList.map (·.toString)
        IO.println s!"DECL {name} AXIOMS {String.intercalate "," axList}"
      | .axiomInfo _ =>
        IO.println s!"AXIOM_DECL {name}"
      | _ => pure ()
"""


def _file_sha256(path: pathlib.Path) -> Optional[str]:
    try:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            while True:
                chunk = fh.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _is_executable_file(path: pathlib.Path) -> bool:
    return path.is_file() and os.access(str(path), os.X_OK)


def _read_lean_toolchain_spec(project_dir: Optional[pathlib.Path]) -> Optional[str]:
    if project_dir is None:
        return None
    tc_file = project_dir / "lean-toolchain"
    if not tc_file.is_file() or tc_file.is_symlink():
        return None
    try:
        return tc_file.read_text(encoding="utf-8", errors="strict").strip()
    except (OSError, UnicodeDecodeError):
        return None


def _elan_toolchain_dir_name(spec: str) -> str:
    return spec.replace("/", "--").replace(":", "---")


def discover_lean_toolchain(
    *,
    toolchain_bin: Optional[pathlib.Path] = None,
    project_dir: Optional[pathlib.Path] = None,
) -> Dict[str, Any]:
    """Discover Lean binaries from explicit --toolchain-bin, PATH, or $HOME/.elan/toolchains/*."""
    search_dirs: List[pathlib.Path] = []
    if toolchain_bin is not None:
        if not toolchain_bin.is_dir():
            raise FileNotFoundError(f"Toolchain bin directory does not exist: {toolchain_bin}")
        search_dirs.append(toolchain_bin)
    else:
        path_env = os.environ.get("PATH", "")
        for entry in path_env.split(os.pathsep):
            if entry:
                cand = pathlib.Path(entry)
                if cand.is_dir():
                    search_dirs.append(cand)

        elan_toolchains = pathlib.Path.home() / ".elan" / "toolchains"
        if elan_toolchains.is_dir():
            tc_spec = _read_lean_toolchain_spec(project_dir)
            if tc_spec:
                preferred = elan_toolchains / _elan_toolchain_dir_name(tc_spec) / "bin"
                if preferred.is_dir():
                    search_dirs.append(preferred)
            tc_dirs = sorted(
                (p for p in elan_toolchains.iterdir() if p.is_dir() and not p.is_symlink()),
                key=lambda p: p.name,
                reverse=True,
            )
            for tc_dir in tc_dirs:
                bin_dir = tc_dir / "bin"
                if bin_dir.is_dir():
                    search_dirs.append(bin_dir)

        elan_bin = pathlib.Path.home() / ".elan" / "bin"
        if elan_bin.is_dir():
            search_dirs.append(elan_bin)

    dedup_dirs: List[pathlib.Path] = []
    seen_dirs: set[str] = set()
    for d in search_dirs:
        key = str(d.resolve())
        if key not in seen_dirs:
            seen_dirs.add(key)
            dedup_dirs.append(d)

    tools: Dict[str, Dict[str, Any]] = {}
    for name in ("lean", "lake", "leanchecker", "lean4lean", "nanoda_bin", "leanexport"):
        found: Optional[pathlib.Path] = None
        for d in dedup_dirs:
            cand = d / name
            if _is_executable_file(cand):
                found = cand
                break
        if found is not None:
            tools[name] = {
                "state": "AVAILABLE",
                "path": str(found),
                "sha256": _file_sha256(found),
            }
        else:
            tools[name] = {
                "state": "UNAVAILABLE",
                "path": None,
                "sha256": None,
            }

    version_str: Optional[str] = None
    if tools["lean"]["state"] == "AVAILABLE":
        lean_path = pathlib.Path(tools["lean"]["path"])
        env = _build_tool_env(tools, extra_lean_paths=[])
        try:
            proc = subprocess.run(
                [str(lean_path), "--version"],
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=15,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                version_str = proc.stdout.strip().splitlines()[0]
        except (OSError, subprocess.TimeoutExpired):
            version_str = None

    return {
        "lean_version": version_str,
        "search_dirs": [str(d) for d in dedup_dirs],
        "tools": tools,
    }


def _build_tool_env(tools: Dict[str, Dict[str, Any]], *, extra_lean_paths: List[pathlib.Path]) -> Dict[str, str]:
    env = os.environ.copy()
    bin_dirs: List[str] = []
    for tinfo in tools.values():
        p = tinfo.get("path")
        if p:
            bdir = str(pathlib.Path(p).parent)
            if bdir not in bin_dirs:
                bin_dirs.append(bdir)
    if bin_dirs:
        existing_path = env.get("PATH", "")
        env["PATH"] = os.pathsep.join(bin_dirs + ([existing_path] if existing_path else []))
    if extra_lean_paths:
        existing_lp = env.get("LEAN_PATH", "")
        lp_items = [str(p) for p in extra_lean_paths]
        if existing_lp:
            lp_items.append(existing_lp)
        env["LEAN_PATH"] = os.pathsep.join(lp_items)
    return env


def _module_name_from_rel(rel_posix: str) -> str:
    stem = rel_posix[:-5] if rel_posix.endswith(".lean") else rel_posix
    return ".".join(part for part in stem.split("/") if part)


def _discover_lake_lean_paths(project_dir: pathlib.Path) -> List[pathlib.Path]:
    paths: List[pathlib.Path] = []
    main_lib = project_dir / ".lake" / "build" / "lib" / "lean"
    if main_lib.is_dir():
        paths.append(main_lib)
    legacy_lib = project_dir / ".lake" / "build" / "lib"
    if legacy_lib.is_dir() and legacy_lib not in paths:
        paths.append(legacy_lib)
    pkg_root = project_dir / ".lake" / "packages"
    if pkg_root.is_dir():
        for pkg in sorted(pkg_root.iterdir()):
            if not pkg.is_dir():
                continue
            pkg_lib = pkg / ".lake" / "build" / "lib" / "lean"
            if pkg_lib.is_dir():
                paths.append(pkg_lib)
    return paths


def _compile_standalone_modules(
    *,
    lean_exe: str,
    project_dir: pathlib.Path,
    lean_files: List[str],
    olean_root: pathlib.Path,
    env: Dict[str, str],
    timeout_s: int,
) -> Tuple[bool, List[str], List[str], List[str]]:
    """Compile standalone .lean files into an isolated temporary .olean tree."""
    compiled_modules: List[str] = []
    warnings: List[str] = []
    errors: List[str] = []
    compile_env = env.copy()
    existing_lp = compile_env.get("LEAN_PATH", "")
    compile_env["LEAN_PATH"] = f"{olean_root}{os.pathsep}{existing_lp}" if existing_lp else str(olean_root)

    for rel in lean_files:
        src = project_dir / rel
        mod_name = _module_name_from_rel(rel)
        out_olean = (olean_root / rel).with_suffix(".olean")
        out_olean.parent.mkdir(parents=True, exist_ok=True)
        try:
            proc = subprocess.run(
                [lean_exe, "-o", str(out_olean), str(src)],
                cwd=str(project_dir),
                env=compile_env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
        except subprocess.TimeoutExpired:
            errors.append(f"Timed out compiling {rel} after {timeout_s}s.")
            return False, compiled_modules, warnings, errors
        combined = "\n".join(x for x in (proc.stdout, proc.stderr) if x).strip()
        if combined:
            for line in combined.splitlines():
                if "warning:" in line:
                    warnings.append(line)
                elif proc.returncode != 0:
                    errors.append(line)
        if proc.returncode != 0:
            if not errors:
                errors.append(f"lean failed on {rel} with exit code {proc.returncode}.")
            return False, compiled_modules, warnings, errors
        compiled_modules.append(mod_name)

    return True, compiled_modules, warnings, errors


def _run_lean_axiom_collector(
    *,
    lean_exe: str,
    project_dir: pathlib.Path,
    modules: List[str],
    env: Dict[str, str],
    timeout_s: int,
) -> Dict[str, Any]:
    """Run Lean.collectAxioms over compiled modules using lean --stdin."""
    if not modules:
        return {
            "ok": False,
            "error": "No compiled modules available for axiom collection.",
            "reported_axioms": [],
            "custom_axiom_decls": [],
            "checked_declarations": 0,
            "declarations": [],
        }

    eval_lines = [f"#eval inspectMod `{mod}" for mod in modules]
    script = _LEAN_AXIOM_INSPECTOR_TEMPLATE + "\n" + "\n".join(eval_lines) + "\n"

    try:
        proc = subprocess.run(
            [lean_exe, "--stdin"],
            cwd=str(project_dir),
            env=env,
            input=script,
            capture_output=True,
            text=True,
            timeout=timeout_s,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": f"Timed out running Lean axiom collector after {timeout_s}s.",
            "reported_axioms": [],
            "custom_axiom_decls": [],
            "checked_declarations": 0,
            "declarations": [],
        }

    axioms_union: set[str] = set()
    custom_axiom_decls: List[str] = []
    declarations: List[Dict[str, Any]] = []

    for line in proc.stdout.splitlines():
        if line.startswith("DECL "):
            rest = line[5:]
            if " AXIOMS " in rest:
                dname, ax_csv = rest.split(" AXIOMS ", 1)
                axs = [a.strip() for a in ax_csv.split(",") if a.strip()]
                axioms_union.update(axs)
                declarations.append({"name": dname.strip(), "axioms": axs})
        elif line.startswith("AXIOM_DECL "):
            ax_name = line[len("AXIOM_DECL "):].strip()
            if ax_name:
                custom_axiom_decls.append(ax_name)
                axioms_union.add(ax_name)

    err_text = (proc.stderr or "").strip()
    if proc.returncode != 0:
        out_err = (proc.stdout or "").strip()
        msg = err_text or out_err or f"lean --stdin exited with {proc.returncode}"
        return {
            "ok": False,
            "error": msg[:1000],
            "reported_axioms": sorted(axioms_union),
            "custom_axiom_decls": sorted(set(custom_axiom_decls)),
            "checked_declarations": len(declarations),
            "declarations": declarations,
        }

    return {
        "ok": True,
        "error": None,
        "reported_axioms": sorted(axioms_union),
        "custom_axiom_decls": sorted(set(custom_axiom_decls)),
        "checked_declarations": len(declarations),
        "declarations": declarations,
    }


def _run_module_checker_binary(
    *,
    kernel_name: str,
    exe_path: str,
    modules: List[str],
    project_dir: pathlib.Path,
    env: Dict[str, str],
    timeout_s: int,
) -> Dict[str, Any]:
    """Run leanchecker or lean4lean against each compiled module."""
    t0 = time.monotonic()
    checked: List[str] = []
    failures: List[Dict[str, Any]] = []

    for mod in modules:
        try:
            proc = subprocess.run(
                [exe_path, mod],
                cwd=str(project_dir),
                env=env,
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=timeout_s,
            )
            if proc.returncode != 0:
                msg = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
                failures.append({"module": mod, "returncode": proc.returncode, "message": msg[:500]})
            else:
                checked.append(mod)
        except subprocess.TimeoutExpired:
            failures.append({"module": mod, "returncode": -1, "message": f"Timed out after {timeout_s}s"})

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        "kernel": kernel_name,
        "status": "PASS" if (modules and not failures) else "FAIL",
        "modules_checked": checked,
        "failures": failures,
        "elapsed_ms": elapsed_ms,
    }


def _run_nanoda_checker(
    *,
    nanoda_exe: str,
    leanexport_exe: str,
    modules: List[str],
    project_dir: pathlib.Path,
    env: Dict[str, str],
    timeout_s: int,
) -> Dict[str, Any]:
    """Export compiled modules via leanexport and verify via nanoda_bin inside an isolated temp dir."""
    t0 = time.monotonic()
    checked: List[str] = []
    failures: List[Dict[str, Any]] = []

    with tempfile.TemporaryDirectory() as td:
        tmp_dir = pathlib.Path(td)
        for idx, mod in enumerate(modules):
            exp_path = tmp_dir / f"mod_{idx}.export"
            cfg_path = tmp_dir / f"cfg_{idx}.json"
            try:
                exp_proc = subprocess.run(
                    [leanexport_exe, mod],
                    cwd=str(project_dir),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
            except subprocess.TimeoutExpired:
                failures.append({"module": mod, "returncode": -1, "message": f"leanexport timed out after {timeout_s}s"})
                continue
            if exp_proc.returncode != 0:
                msg = (exp_proc.stderr or exp_proc.stdout or f"leanexport exit {exp_proc.returncode}").strip()
                failures.append({"module": mod, "returncode": exp_proc.returncode, "message": msg[:500]})
                continue
            exp_path.write_text(exp_proc.stdout, encoding="utf-8")
            cfg = {
                "export_file_path": str(exp_path),
                "use_stdin": False,
                "permitted_axioms": ["propext", "Classical.choice", "Quot.sound"],
                "unpermitted_axiom_hard_error": False,
                "nat_extension": True,
                "string_extension": True,
                "print_success_message": True,
            }
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            try:
                nan_proc = subprocess.run(
                    [nanoda_exe, str(cfg_path)],
                    cwd=str(tmp_dir),
                    env=env,
                    stdin=subprocess.DEVNULL,
                    capture_output=True,
                    text=True,
                    timeout=timeout_s,
                )
            except subprocess.TimeoutExpired:
                failures.append({"module": mod, "returncode": -1, "message": f"nanoda_bin timed out after {timeout_s}s"})
                continue
            if nan_proc.returncode != 0:
                msg = (nan_proc.stderr or nan_proc.stdout or f"nanoda_bin exit {nan_proc.returncode}").strip()
                failures.append({"module": mod, "returncode": nan_proc.returncode, "message": msg[:500]})
            else:
                checked.append(mod)

    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    return {
        "kernel": "nanoda_bin",
        "status": "PASS" if (modules and not failures) else "FAIL",
        "modules_checked": checked,
        "failures": failures,
        "elapsed_ms": elapsed_ms,
    }


def parse_kernel_list(kernels_arg: Optional[str]) -> List[str]:
    """Validate and normalize --kernels comma-separated argument."""
    if not kernels_arg:
        return list(DEFAULT_KERNELS)
    raw_parts = [p.strip() for p in kernels_arg.split(",") if p.strip()]
    if not raw_parts:
        raise ValueError("Empty --kernels specification.")
    if raw_parts == ["all"]:
        return list(SUPPORTED_KERNELS)
    selected: List[str] = []
    for item in raw_parts:
        if item not in SUPPORTED_KERNELS:
            raise ValueError(
                f"Unsupported kernel '{item}'. Supported: {', '.join(SUPPORTED_KERNELS)}."
            )
        if item not in selected:
            selected.append(item)
    return selected


def audit_project(
    project_dir: pathlib.Path,
    *,
    require_choice_free: bool = False,
    kernels: Optional[List[str]] = None,
    toolchain_bin: Optional[pathlib.Path] = None,
    timeout_s: int = 120,
    redact_paths: bool = False,
) -> Dict[str, Any]:
    """Run lexical hygiene + multi-kernel verification + axiom audit on a Lean 4 project directory."""
    if not project_dir.exists() or not project_dir.is_dir() or project_dir.is_symlink():
        raise FileNotFoundError(f"Project directory is missing or invalid: {project_dir}")

    requested_kernels = list(kernels) if kernels is not None else list(DEFAULT_KERNELS)
    lexical = scan_lean_path(project_dir, redact_paths=redact_paths)
    toolchain = discover_lean_toolchain(toolchain_bin=toolchain_bin, project_dir=project_dir)
    tools = toolchain["tools"]

    blockers: List[str] = []
    if lexical["attempted_files"] == 0:
        blockers.append("No .lean source files found in project directory.")
    if lexical["omitted_files"] > 0:
        blockers.append(
            f"Lexical scan omitted {lexical['omitted_files']} symlinked or capped file(s); coverage incomplete."
        )
    if lexical["failed_files"] > 0:
        blockers.append(
            f"Lexical scan failed to decode {lexical['failed_files']} Lean file(s) as strict UTF-8."
        )
    if lexical["sorry_count"] > 0:
        blockers.append(f"Lexical scan detected {lexical['sorry_count']} unresolved sorry occurrence(s).")
    if lexical["admit_count"] > 0:
        blockers.append(f"Lexical scan detected {lexical['admit_count']} unresolved admit occurrence(s).")
    if lexical["anomaly_count"] > 0:
        blockers.append(f"Lexical scan detected {lexical['anomaly_count']} structural lexer anomaly(ies).")
    if lexical["unicode_hit_count"] > 0:
        blockers.append(f"Lexical scan detected {lexical['unicode_hit_count']} Unicode hygiene anomaly(ies).")

    kernel_results: Dict[str, Dict[str, Any]] = {}
    reported_axioms: List[str] = []
    custom_axiom_decls: List[str] = []
    checked_declarations = 0
    compile_warnings: List[str] = []
    tooling_unavailable = False

    is_lake_project = (project_dir / "lakefile.lean").is_file() or (project_dir / "lakefile.toml").is_file()
    lean_files = list(lexical["lean_files"])

    with tempfile.TemporaryDirectory() as olean_td:
        olean_root = pathlib.Path(olean_td)
        extra_lean_paths: List[pathlib.Path] = []
        compiled_modules: List[str] = []
        compile_ok = False

        if is_lake_project:
            extra_lean_paths.extend(_discover_lake_lean_paths(project_dir))
            env = _build_tool_env(tools, extra_lean_paths=extra_lean_paths)
            if tools["lake"]["state"] == "AVAILABLE" and lean_files:
                try:
                    nb_proc = subprocess.run(
                        [tools["lake"]["path"], "build", "--no-build"],
                        cwd=str(project_dir),
                        env=env,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=timeout_s,
                    )
                    if nb_proc.returncode == 0:
                        compile_ok = True
                        compiled_modules = [_module_name_from_rel(rel) for rel in lean_files]
                    else:
                        msg = (nb_proc.stderr or nb_proc.stdout or "lake build --no-build failed").strip()
                        blockers.append(f"Lake .olean artifacts missing or stale: {msg[:300]}")
                except subprocess.TimeoutExpired:
                    blockers.append(f"lake build --no-build timed out after {timeout_s}s.")
            elif tools["lake"]["state"] != "AVAILABLE":
                tooling_unavailable = True
                blockers.append("Lake project detected, but 'lake' executable is UNAVAILABLE.")
        else:
            extra_lean_paths.append(olean_root)
            env = _build_tool_env(tools, extra_lean_paths=extra_lean_paths)
            if tools["lean"]["state"] == "AVAILABLE" and lean_files:
                compile_ok, compiled_modules, compile_warnings, compile_errors = _compile_standalone_modules(
                    lean_exe=tools["lean"]["path"],
                    project_dir=project_dir,
                    lean_files=lean_files,
                    olean_root=olean_root,
                    env=env,
                    timeout_s=timeout_s,
                )
                if not compile_ok:
                    for err in compile_errors[:5]:
                        blockers.append(f"Lean compilation error: {err}")
            elif tools["lean"]["state"] != "AVAILABLE":
                tooling_unavailable = True
                blockers.append("Requested kernel 'lean' is UNAVAILABLE.")

        # Execute each requested kernel binary and record its exit verdict.
        for kname in requested_kernels:
            if kname == "lean":
                if tools["lean"]["state"] != "AVAILABLE":
                    tooling_unavailable = True
                    kernel_results["lean"] = {"kernel": "lean", "status": "UNAVAILABLE"}
                    if "Requested kernel 'lean' is UNAVAILABLE." not in blockers:
                        blockers.append("Requested kernel 'lean' is UNAVAILABLE.")
                    continue
                if not compile_ok:
                    kernel_results["lean"] = {
                        "kernel": "lean",
                        "status": "FAIL",
                        "warnings": compile_warnings,
                        "checked_declarations": 0,
                        "reported_axioms": [],
                    }
                    continue
                ax_res = _run_lean_axiom_collector(
                    lean_exe=tools["lean"]["path"],
                    project_dir=project_dir,
                    modules=compiled_modules,
                    env=env,
                    timeout_s=timeout_s,
                )
                reported_axioms = list(ax_res["reported_axioms"])
                custom_axiom_decls = list(ax_res["custom_axiom_decls"])
                checked_declarations = int(ax_res["checked_declarations"])
                ax_status, ax_blockers = evaluate_axiom_audit_status(
                    audit_ok=bool(ax_res["ok"]),
                    sorry_cnt=int(lexical["fail_closed_sorry_count"]),
                    admit_cnt=int(lexical["admit_count"]),
                    reported_axioms=reported_axioms,
                    require_choice_free=require_choice_free,
                )
                for blk in ax_blockers:
                    if blk not in blockers:
                        blockers.append(blk)
                if ax_res.get("error"):
                    err_msg = f"Lean axiom collector error: {ax_res['error']}"
                    if err_msg not in blockers:
                        blockers.append(err_msg)
                kernel_results["lean"] = {
                    "kernel": "lean",
                    "status": "PASS" if ax_status == "VERIFIED" else "FAIL",
                    "warnings": compile_warnings,
                    "checked_declarations": checked_declarations,
                    "reported_axioms": reported_axioms,
                    "custom_axiom_decls": custom_axiom_decls,
                }

            elif kname in ("leanchecker", "lean4lean"):
                if tools[kname]["state"] != "AVAILABLE":
                    tooling_unavailable = True
                    kernel_results[kname] = {"kernel": kname, "status": "UNAVAILABLE"}
                    blockers.append(f"Requested kernel '{kname}' is UNAVAILABLE.")
                    continue
                if not compile_ok:
                    kernel_results[kname] = {
                        "kernel": kname,
                        "status": "FAIL",
                        "modules_checked": [],
                        "failures": [{"module": "*", "returncode": -1, "message": "Compilation did not succeed."}],
                    }
                    continue
                res = _run_module_checker_binary(
                    kernel_name=kname,
                    exe_path=tools[kname]["path"],
                    modules=compiled_modules,
                    project_dir=project_dir,
                    env=env,
                    timeout_s=timeout_s,
                )
                kernel_results[kname] = res
                if res["status"] != "PASS":
                    blockers.append(f"Kernel '{kname}' rejected compiled module(s).")

            elif kname == "nanoda_bin":
                if tools["nanoda_bin"]["state"] != "AVAILABLE" or tools["leanexport"]["state"] != "AVAILABLE":
                    tooling_unavailable = True
                    missing = [x for x in ("nanoda_bin", "leanexport") if tools[x]["state"] != "AVAILABLE"]
                    kernel_results["nanoda_bin"] = {
                        "kernel": "nanoda_bin",
                        "status": "UNAVAILABLE",
                        "missing_tools": missing,
                    }
                    blockers.append(f"Requested kernel 'nanoda_bin' is UNAVAILABLE (missing {', '.join(missing)}).")
                    continue
                if not compile_ok:
                    kernel_results["nanoda_bin"] = {
                        "kernel": "nanoda_bin",
                        "status": "FAIL",
                        "modules_checked": [],
                        "failures": [{"module": "*", "returncode": -1, "message": "Compilation did not succeed."}],
                    }
                    continue
                res = _run_nanoda_checker(
                    nanoda_exe=tools["nanoda_bin"]["path"],
                    leanexport_exe=tools["leanexport"]["path"],
                    modules=compiled_modules,
                    project_dir=project_dir,
                    env=env,
                    timeout_s=timeout_s,
                )
                kernel_results["nanoda_bin"] = res
                if res["status"] != "PASS":
                    blockers.append("Kernel 'nanoda_bin' rejected exported module(s).")

    # Record availability status of optional external kernels even when not requested.
    optional_kernels: Dict[str, str] = {}
    for opt_name in ("lean4lean", "nanoda_bin"):
        if opt_name in kernel_results:
            optional_kernels[opt_name] = kernel_results[opt_name]["status"]
        else:
            optional_kernels[opt_name] = tools[opt_name]["state"]

    axiom_tier = classify_axiom_tier(reported_axioms) if "lean" in kernel_results and compile_ok else "NOT_CHECKED"

    all_kernels_passed = bool(
        requested_kernels
        and all(kernel_results.get(k, {}).get("status") == "PASS" for k in requested_kernels)
    )
    overall_ok = bool(lexical["clean"] and all_kernels_passed and not blockers)

    if overall_ok:
        status = "VERIFIED"
        exit_code = 0
    elif tooling_unavailable and not any(
        kernel_results.get(k, {}).get("status") == "FAIL" for k in requested_kernels
    ) and lexical["clean"]:
        status = "UNAVAILABLE"
        exit_code = 1
    else:
        status = "FAILED"
        exit_code = 2

    if redact_paths:
        reported_tools: Dict[str, Dict[str, Any]] = {}
        for tname, tinfo in tools.items():
            tpath = tinfo.get("path")
            reported_tools[tname] = {
                "state": tinfo["state"],
                "path": f"<redacted>/{pathlib.Path(tpath).name}" if tpath else None,
                "sha256": tinfo["sha256"],
            }
        reported_project_dir = project_dir.name
    else:
        reported_tools = tools
        reported_project_dir = str(project_dir)

    return {
        "project_dir": reported_project_dir,
        "status": status,
        "exit_code": exit_code,
        "require_choice_free": require_choice_free,
        "requested_kernels": requested_kernels,
        "lean_version": toolchain["lean_version"],
        "toolchain_tools": reported_tools,
        "optional_kernels": optional_kernels,
        "lexical": lexical,
        "axiom_tier": axiom_tier,
        "reported_axioms": reported_axioms,
        "custom_axiom_decls": custom_axiom_decls,
        "checked_declarations": checked_declarations,
        "kernels": kernel_results,
        "blockers": blockers,
    }
