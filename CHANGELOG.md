# Changelog

All notable changes to `mek-lean-hygiene` are documented in this file.

## v1.0.1 (2026-12-20)

- Added immutable release tag enforcement (`guard-release-tag-immutability`) and signed release artifact publication (`release-tag-and-attest`) in `.github/workflows/ci.yml` producing deterministic source archives, SHA-256 digests, keyless Sigstore Cosign signature bundles, and GitHub SLSA Build Level 2 provenance attestations.
- Aligned package version metadata (`mek_lean_hygiene/__init__.py` and `CITATION.cff`) to `1.0.1`.
- Standardized `LICENSE` to verbatim Apache License 2.0 text and moved copyright and attribution notices to `NOTICE`.
- Added `.github/dependabot.yml` for automated weekly GitHub Actions update checks.

## v1.0.0 (2026-12-19)

- Initial release of the zero-dependency forward-state Lean 4 lexical scanner, Unicode hygiene gate, and multi-kernel axiom auditor (`lean`, `leanchecker`, optional `lean4lean` and `nanoda_bin`).
