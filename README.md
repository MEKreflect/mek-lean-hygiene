# mek-lean-hygiene

Standalone Apache-2.0 Lean 4 proof-hygiene lexer, Unicode anomaly gate, and multi-kernel auditor built with Python 3.10+ standard library only (zero third-party packages).

## Quickstart

Zero setup or `pip install` is required. Run directly from a fresh checkout:

```sh
git clone https://github.com/MEKreflect/mek-lean-hygiene.git
cd mek-lean-hygiene
./bin/mek-lean-hygiene self-test --json
./bin/mek-lean-hygiene scan examples/clean --json
./bin/mek-lean-hygiene scan examples/violations --json
```

When a Lean 4 toolchain (`lean`, `leanchecker`, and optional `lean4lean` or `nanoda_bin`) is installed:

```sh
./bin/mek-lean-hygiene audit examples/clean --require-choice-free --kernels lean,leanchecker --redact-paths --json
```

Run the test suite and manifest checks:

```sh
make test
make test-opt
make verify-sha
```

## Verification Capabilities

Simple regular-expression checks (`grep sorry`) miss proof escapes and flag benign Lean code:

- **Interpolated string escapes:** `def x := s!"ok {sorry}"` hides live `sorry` or `admit` inside code holes (`s!`, `m!`, `f!`, including comment gaps and nested `{ ... }` expressions).
- **Comment and raw-string desynchronization:** Nested block comments (`/- /- ... -/ -/`), raw strings (`r#"a"/-"#`), and guillemet identifiers (`«/-»`) mislead stateless scanners.
- **Unicode spoofing:** Invisible characters (`U+200B`, `U+3164`, `U+FEFF`), bidirectional overrides (`U+202E`), Unicode tag characters, and Cyrillic/mixed-script lookalikes (`sоrry` using Cyrillic `о`, `U+043E`) evade plain-text search.
- **Kernel axiom drift:** Even when `leanchecker` returns `0` on compiled `.olean` artifacts, a theorem can depend on `sorryAx`, `Lean.ofReduceBool`, `Lean.trustCompiler`, custom axioms, or `Classical.choice`.

`mek-lean-hygiene` parses Lean 4 lexemes forward with explicit state, fails closed on malformed syntax or invalid UTF-8, extracts kernel-level axiom dependencies via `Lean.collectAxioms`, and invokes `leanchecker` plus optional external checkers (`lean4lean`, `nanoda_bin`), reporting `"UNAVAILABLE"` when an external kernel binary is absent.

## Command Reference

| Subcommand | Scope / Flags | Kernels | Exit Codes |
| :-- | :-- | :-- | :-- |
| `self-test` | Built-in 13-check lexer, Unicode, and axiom policy suite (`--json`) | Reports availability | `0` pass, `2` fail |
| `scan <path>` | Forward-state lexical and Unicode gate (`--redact-paths`, `--json`) | None (pure Python) | `0` clean, `2` violation, `1` IO/usage |
| `audit <dir>` | Lexical scan + `Lean.collectAxioms` + kernel checks (`--require-choice-free`, `--kernels`, `--toolchain-bin`, `--redact-paths`, `--json`) | `lean`, `leanchecker`, optional `lean4lean`, `nanoda_bin` | `0` verified, `2` violation, `1` error or missing kernel |

<details>
<summary>Sample JSON output (<code>./bin/mek-lean-hygiene scan examples/clean --redact-paths --json</code>)</summary>

```json
{
  "target": "clean",
  "attempted_files": 1,
  "inspected_files": 1,
  "omitted_files": 0,
  "failed_files": 0,
  "complete_scope": true,
  "sorry_count": 0,
  "admit_count": 0,
  "anomaly_count": 0,
  "unicode_hit_count": 0,
  "fail_closed_sorry_count": 0,
  "clean": true,
  "file_findings": [],
  "failed_details": [],
  "lean_files": [
    "Constructive.lean"
  ]
}
```

</details>

## CI Integration

Run `mek-lean-hygiene` in pre-commit hooks, CI pull-request gates, or formal-verification audit workflows against standalone Lean 4 directories or Lake projects. Source files are inspected read-only and standalone modules compile into an isolated temporary directory without modifying the target repository. Pass `--redact-paths` in CI artifacts to emit basename-only target labels instead of host filesystem paths.

## Verify Release Integrity

Tagged releases publish deterministic `git archive` source bundles with SHA-256 digests, keyless Sigstore Cosign signatures, and GitHub SLSA Build Level 2 provenance attestations:

```sh
TAG=v1.0.2
VERSION="${TAG#v}"
curl -fsSLO "https://github.com/MEKreflect/mek-lean-hygiene/releases/download/${TAG}/mek-lean-hygiene-${VERSION}.tar.gz"
curl -fsSLO "https://github.com/MEKreflect/mek-lean-hygiene/releases/download/${TAG}/mek-lean-hygiene-${VERSION}.tar.gz.sha256"
curl -fsSLO "https://github.com/MEKreflect/mek-lean-hygiene/releases/download/${TAG}/mek-lean-hygiene-${VERSION}.tar.gz.sigstore.json"
curl -fsSLO "https://github.com/MEKreflect/mek-lean-hygiene/releases/download/${TAG}/mek-lean-hygiene-${VERSION}.tar.gz.attestation.jsonl"

shasum -a 256 -c "mek-lean-hygiene-${VERSION}.tar.gz.sha256"
cosign verify-blob "mek-lean-hygiene-${VERSION}.tar.gz" \
  --bundle "mek-lean-hygiene-${VERSION}.tar.gz.sigstore.json" \
  --certificate-identity "https://github.com/MEKreflect/mek-lean-hygiene/.github/workflows/ci.yml@refs/tags/${TAG}" \
  --certificate-oidc-issuer "https://token.actions.githubusercontent.com"
gh attestation verify "mek-lean-hygiene-${VERSION}.tar.gz" \
  --bundle "mek-lean-hygiene-${VERSION}.tar.gz.attestation.jsonl" \
  --repo MEKreflect/mek-lean-hygiene \
  --signer-workflow MEKreflect/mek-lean-hygiene/.github/workflows/ci.yml \
  --source-ref "refs/tags/${TAG}" \
  --cert-oidc-issuer "https://token.actions.githubusercontent.com" \
  --deny-self-hosted-runners \
  --predicate-type "https://slsa.dev/provenance/v1"
```

## Related Verification Tools

- **Research Study:** [Compile-Time Proof Boundaries and Runtime Controls](https://mekreflect.com/research/compile-time-and-runtime-boundaries/)
- **mek-rattle-boundary-tester:** [github.com/MEKreflect/mek-rattle-boundary-tester](https://github.com/MEKreflect/mek-rattle-boundary-tester) (compiled constant-time lowering and runtime boundary tester)
- **ReflectBench:** [github.com/MEKreflect/ReflectBench](https://github.com/MEKreflect/ReflectBench) (runtime AI agent policy and receipt benchmark)
- **mek-mcp-escape-lab:** [github.com/MEKreflect/mek-mcp-escape-lab](https://github.com/MEKreflect/mek-mcp-escape-lab) (isolated local multi-turn MCP agent containment lab)

## License

Apache License 2.0. See `LICENSE`.
