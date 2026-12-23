# 0009: Release Provenance and Draft Releases

- **Status:** Accepted
- **Date:** 2026-12-23

## Context

Release assets carried only `.shasum`/`.sha256` files, which catch corruption but not a replaced asset, since anyone who can change a release can replace both. Issue flowscripter/.github#206 asks for build provenance attestations, a Sigstore bundle beside each asset, and immutable releases on every repo. Immutable releases lock a release's assets once it is published, but `release-bun-executable` and `release-bun-rust-library` upload platform assets in jobs that run after semantic-release has created the release.

## Decision

- semantic-release creates the GitHub release as a draft (`draftRelease: true`). A `publish-release` job, which needs every platform job, publishes it with `gh release edit <tag> --draft=false`. The Homebrew and Winget jobs need `publish-release`, because their download URLs only work once the release is published.
- Each platform job attests its binary assets (zips, `.so`, `.dll`, `.dylib`) with `actions/attest` (v4, which `actions/attest-build-provenance` v4 now wraps), then uploads the asset, its checksum and the attestation bundle as `<asset>.sigstore.json` with `gh release upload --clobber`. The checksum files are not attested.
- `gh release upload` replaces `softprops/action-gh-release`, because `gh` finds a draft release by its pending tag and `--clobber` makes a re-run of a failed platform job idempotent.
- `scripts/repo-settings.py` audits immutable releases on every repo and turns them on in `apply` and `new`.

## Consequences

- Callers of these two workflows must grant `attestations: write` in their own `permissions:` block, or the run fails to start. The callers' change has to reach `main` in every consumer repo before this change reaches `v1`.
- A failed platform job leaves the release as a draft. "Re-run failed jobs" uploads the missing assets and publishes it.
- Release workflows that upload no assets (bun-library, bun-webapp, bun-wasm-rust-library, rust-library) are unchanged; immutable releases still lock their tags once published.
