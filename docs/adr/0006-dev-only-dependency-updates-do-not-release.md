# 0006: Dev-Only Dependency Updates Do Not Release

- **Status:** Accepted
- **Date:** 2026-12-10

## Context

Every `update-dependencies` PR was titled `chore: update dependencies`, and the release workflows release a patch for `chore`. An update that bumped only dev tools (oxlint, oxfmt) therefore published a new version, which every downstream repo then picked up in its own dependency update, and so on down the cascade (issue flowscripter/.github#191).

## Decision

- `actions/dependency-update-title` (`release_impact.py`) compares the base branch with the updated files before the PR is opened. The update is dev-only when the runtime manifest fields are unchanged and so is every lock package reachable from them:
  - Bun: `package.json` `dependencies`, `peerDependencies` and `optionalDependencies`, and the `bun.lock` closure from the root's `dependencies` and `optionalDependencies`, following each package's `dependencies` and `optionalDependencies`. Peer dependencies are not followed, since the consumer supplies them.
  - Cargo: `[dependencies]`, `[build-dependencies]` and their `[target.*]` tables in `Cargo.toml`, and the `Cargo.lock` closure from those crates.
- A dev-only update is titled `build(deps-dev): update dev dependencies`. `build` is not in the release rules, so semantic-release does not release it. Any other update keeps `chore: update dependencies` and releases a patch.
- A manifest that can't be parsed or a lock entry that can't be resolved counts as a runtime change.

## Consequences

- Dev-tool updates no longer cascade. Their commits ship with the next release that something else triggers.
- A lock-only change to a transitive runtime package still releases, because executables and webapps bundle what the lock resolves.
- The title is chosen per run, so an open update PR changes title when a later run adds or drops a runtime change.
