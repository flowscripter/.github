# 0008: Bun Fmt and Bun Lint

- **Status:** Accepted
- **Date:** 2026-12-22

## Context

Change 0001 (`docs/changes/0001-bun-fmt-lint/`) moves every bun repo from `oxfmt` and `oxlint` to Bun's built-in `bun fmt` and `bun lint`, with default style and rules. WP1 made CI fail a PR on an unformatted file or any lint warning. Without a local check, those failures show up only after a push, in Claude's PRs and Nick's commits alike.

## Decision

- Bun's `bun fmt` and `bun lint` with their default style and rules are the formatter and linter for every bun repo. A lint warning fails like an error (`--max-warnings=0`).
- Both run before every commit, not only in CI:
  - `rules.md` and the implement skill tell Claude to run `bun fmt`, then `bun lint --max-warnings=0 --no-error-on-unmatched-pattern index.ts src/ tests/`, before every commit.
  - The guard hook blocks `git commit` in a repo with `bun.lock` until `bun fmt --check` and that lint command pass on the working tree, whatever the commit's flags.
  - The shared git `pre-commit` hook (`scripts/git-hooks/hooks.py`) runs `bun fmt --staged` and lints the staged `index.ts`, `src/` and `tests/` sources.
- There is no Bun version check, in CI or in the hooks. `setup-bun` installs `latest` (Bun 1.5.0 when this was decided), and a local Bun is expected to be kept current.
- The existing `pre-push` hook (typecheck, tests, typedoc) stays. The plan's separate `pre-commit` script was folded into `hooks.py`, which already provides `pre-commit` (#186).

## Consequences

- An unformatted or lint-dirty commit can't be made by Claude in a bun repo, and Nick's commits are formatted as they are staged.
- The guard's check runs inside a 10 second hook timeout, so each command gets 4 seconds. A repo slow enough to hit that is blocked with a message to run the commands by hand.
- `bun fmt --staged` restages whole files, so a partly staged file is committed whole once formatted.
- `bun` must be on `PATH` wherever commits are made in a bun repo.
