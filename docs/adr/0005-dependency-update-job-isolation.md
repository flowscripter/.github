# 0005: Dependency Updates Run Without Write Tokens

- **Status:** Accepted
- **Date:** 2026-12-02

## Context

`check-bun-dependencies.yml` and `check-bun-wasm-rust-dependencies.yml` ran `bun update`, `bun install` and the tests in the same job that opened the `update-dependencies` PR with `CREATE_PR_TOKEN` and then approved it with a `pull-requests: write` workflow token. Install scripts and tests of an updated package could reach those tokens, and the approval was not tied to the commit that `trusted_update.py` checked (issue flowscripter/.github#144).

## Decision

- Each workflow has two jobs. `update` runs the updated dependencies with `contents: read` only, `persist-credentials: false` and no secrets, and uploads just `package.json` and `bun.lock` as an artifact.
- `pull-request` runs no dependency code. It checks out `main` without persisted credentials, copies in the two files, opens or updates the PR with `CREATE_PR_TOKEN`, enables auto-merge and runs `actions/approve-flowscripter-updates`. It alone holds `pull-requests: write` and the PAT.
- The approval action takes the PR head SHA from `create-pull-request`, checks that commit, confirms it is still the PR head, and approves it with an explicit `commit_id`.

- `check-rust-dependencies.yml` follows the same split. `update` runs `cargo update`, `cargo upgrade`, `cargo audit` and `cargo build` and uploads just `Cargo.toml` and `Cargo.lock`. `trusted_update.py` passes a Cargo update only when every changed crate is named `flowscripter_*` or `flowscripter-*` and is already in the base `Cargo.lock`, because crates.io names are not scoped: anyone can publish a crate with that prefix, but only we can publish new versions of the crates we already use.

## Consequences

- Only `package.json` and `bun.lock` (or `Cargo.toml` and `Cargo.lock`) reach the PR. Anything else the update or build writes is dropped, which the trust check already required for auto-approval.
- A compromised package can at most change those two files, which `trusted_update.py` checks before approval and Nick reviews otherwise.
- A push to the branch after the check leaves the PR unapproved, and the `main` ruleset dismisses stale approvals.
