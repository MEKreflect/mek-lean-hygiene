# mek-lean-hygiene

Standalone `Apache-2.0` Lean 4 proof-hygiene lexer and multi-kernel audit CLI, built with Python `3.12` standard library only (`0` third-party packages).

## 1. What It Is

`mek-lean-hygiene` is a lightweight command-line verifier for Lean 4 proof repositories. It pairs a forward-state Lean 4 lexical and Unicode scanner with real Lean toolchain execution (`lean`, `leanchecker`, and optional `lean4lean` or `nanoda_bin` when installed).

## 2. What It Does

Simple regular-expression checks (`grep sorry`) miss real proof escapes and fail on benign Lean code:

- **Interpolated string bypasses:** `def x := s!"ok {sorry}"` hides live `sorry` or `admit` inside code holes (`s!`, `m!`, `f!`, including comment gaps and nested `{ ... }` expressions).
- **Comment and raw-string desynchronization:** Nested block comments (`/- /- ... -/ -/`), raw strings (`r#"a"/-"#`), and guillemet identifiers (`«/-»`) trick naive scanners into thinking live code is commented out.
- **Unicode spoofing:** Invisible characters (`U+200B`, `U+3164`, `U+FEFF`), bidirectional overrides (`U+202E`), Unicode tag characters, and Cyrillic/mixed-script lookalikes (`sоrry`) evade text search.
- **Kernel axiom drift:** Even when `leanchecker` returns `0` on compiled `.olean` artifacts, a theorem can depend on `sorryAx`, `Lean.ofReduceBool`, `Lean.trustCompiler`, custom axioms, or `Classical.choice`.

`mek-lean-hygiene` closes both sides: it parses Lean 4 lexemes forward with explicit state, fails closed on malformed syntax or invalid UTF-8, extracts kernel-level axiom dependencies via `Lean.collectAxioms`, and invokes `leanchecker` (plus optional external checkers when present, reporting `"UNAVAILABLE"` honestly if absent).

## 3. Where It Goes

Drop `mek-lean-hygiene` directly into local pre-commit checks, CI pull-request gates, or formal-verification audit workflows alongside any standalone Lean 4 directory or Lake project. It inspects source files read-only and compiles standalone modules inside an isolated temporary directory so your repository stays untouched.

For how compile-time proof checks relate to compiled binary constant-time checks and runtime tool-call containment, see:

- [Compile-Time and Runtime Boundaries](https://mekreflect.com/research/compile-time-and-runtime-boundaries/)
- [ReflectBench](https://github.com/MEKreflect/ReflectBench) (runtime AI agent policy and receipt benchmark)
- [mek-rattle-boundary-tester](https://github.com/MEKreflect/mek-rattle-boundary-tester) (compiled constant-time lowering and runtime boundary tester)
- [mek-mcp-escape-lab](https://github.com/MEKreflect/mek-mcp-escape-lab) (synthetic multi-turn MCP agent containment lab)

## 4. How It Runs

Zero setup or `pip install` is needed. Run directly from a fresh checkout:

```sh
# 1. Run built-in smoke self-test
./bin/mek-lean-hygiene self-test --json

# 2. Lexically scan a Lean file or directory (exit 0 clean, 2 violation, 1 IO/usage error)
./bin/mek-lean-hygiene scan path/to/Proofs --json

# 3. Full audit: lexical scan + Lean compilation/axiom audit + leanchecker
./bin/mek-lean-hygiene audit path/to/Project --kernels lean,leanchecker --json

# 4. Enforce constructive foundations only (propext, Quot.sound; reject Classical.choice)
./bin/mek-lean-hygiene audit path/to/Project --require-choice-free --json

# 5. Run the full test suite (under both -I -B and -O -I -B)
make test
make test-opt
make verify-sha
```

### Exit Codes

- `0`: Clean pass (all scanned files valid UTF-8, zero `sorry`/`admit`/anomalies, requested kernels passed, axiom tier permitted).
- `2`: Proof, hygiene, axiom, or kernel verification violation detected.
- `1`: Usage error, missing input path, or explicitly requested kernel binary unavailable.

## 5. What It Can Become

Today `mek-lean-hygiene` verifies Lean 4 lexical/Unicode hygiene, kernel type-checking via `leanchecker`, and exact constructive/classical axiom tiers, while integrating optional external checkers (`lean4lean`, `nanoda_bin`) when present on `PATH` or `--toolchain-bin`. Next steps include richer Lake workspace graph caching and machine-readable attestation summaries for CI release gates, while keeping runtime execution containment scoped to dedicated runtime boundary testers.
