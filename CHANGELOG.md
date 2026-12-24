# Changelog

All notable changes to `mek-lean-hygiene` are documented in this file.

## v1.0.2 (2026-12-24)

- Added `--redact-paths` support to `scan` and `audit` subcommands to emit basename-only target labels and redacted toolchain paths in JSON reports.
- Bundled standalone Lean 4 example fixtures (`examples/clean/Constructive.lean` and `examples/violations/InterpSorry.lean`) with unit test coverage.
- Expanded `.github/workflows/ci.yml` verification matrix to Python 3.10 and Python 3.12 on `ubuntu-latest` and `macos-latest`, aligned release note publication with `CHANGELOG.md`, and bumped package version to `1.0.2`.

## v1.0.1 (2026-12-20)

- Added immutable release tag enforcement (`guard-release-tag-immutability`) and signed release artifact publication (`release-tag-and-attest`) in `.github/workflows/ci.yml` producing deterministic source archives, SHA-256 digests, keyless Sigstore Cosign signature bundles, and GitHub SLSA Build Level 2 provenance attestations.
- Aligned package version metadata (`mek_lean_hygiene/__init__.py` and `CITATION.cff`) to `1.0.1`.
- Standardized `LICENSE` to verbatim Apache License 2.0 text and moved copyright and attribution notices to `NOTICE`.
- Added `.github/dependabot.yml` for automated weekly GitHub Actions update checks.

## v1.0.0 (2026-12-19)

- Initial release of the zero-dependency forward-state Lean 4 lexical scanner, Unicode hygiene gate, and multi-kernel axiom auditor (`lean`, `leanchecker`, optional `lean4lean` and `nanoda_bin`).
