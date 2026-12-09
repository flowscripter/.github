# Plan: Use Bun's Built-in Formatter and Linter Instead of oxfmt and oxlint

Refs flowscripter/.github#79. Spec: [spec.md](spec.md).

## Gate: Bun 1.4.6 Stable

No work package starts until Bun 1.4.6 is a stable release (spec criterion 4). On 2026-11-28 the latest stable is `bun-v1.4.5` (2026-11-19). Every package is blocked by WP1, and WP1's first step is to check `gh api repos/oven-sh/bun/releases/latest`: if the tag is older than `bun-v1.4.6`, the agent stops and reports `[decision]` without changing anything. Canary Bun is used only for local measurement, never in CI.

## Answers Carried From the Spec

Nick approved the recommended answers to both open questions in his review of #80 ("I approve the recommended approach for the 2 open questions"). This plan builds on them. Please confirm the details below on this PR:

1. **Pre-commit hook:** the global `pre-commit` hook gets the format and lint steps (global `core.hooksPath` is `~/.config/git/hooks`, so it applies to every repo). The versioned hooks live in `.github` under `scripts/git-hooks/` (added by #181: `pre-commit`, `commit-msg` and a `pre-push` that runs typecheck, tests and typedoc), and Nick installs them. WP2 extends that `pre-commit` and keeps that `pre-push`. No per-repo hook tooling. Details in WP2.
2. **Guard-hook enforcement:** `scripts/hooks/guard-gh.py` (installed as `~/.claude/hooks/guard-gh.py`) blocks a `git commit` by Claude in a bun repo when `bun fmt --check` or the lint command fails. Details in WP2.

The plan also makes design decisions the spec left open. They are listed in [Decisions Made Here](#decisions-made-here) for the same confirmation.

## Findings From the Code

- **Bun hands off to oxfmt and oxlint while they are dev dependencies** (spec, "What was found"). That makes the rollout safe in one direction: once the shared actions run `bun fmt --check` and `bun lint`, every repo that still lists oxfmt and oxlint keeps today's checks. So `.github` goes first, and each repo switches on its own schedule.
- **The other direction breaks a repo.** After a repo drops the two dev dependencies, the current actions' `bunx oxfmt --check` would fetch oxfmt and fail on Bun's 80-column style. So no repo may drop them before WP1 is merged.
- **Removing the dependencies and reformatting can't be separate merges.** `bun fmt` only uses Bun's style once both dependencies are gone. A PR that only removes them leaves `main` failing `bun fmt --check`, and a PR that only reformats fails the oxfmt check it hands off to. Repos are squash-merge only, so the dependency removal and the reformat land in one `style:` commit on `main` (see Decision A).
- **Lint fixes can land first.** Every fix in the Current Findings (`await` on `rejects`, a real matcher on `expect(true)`, `const`, `{ cause }`, a narrower type) is also clean under oxlint, so a separate lint PR passes today's checks and keeps criterion 10's separation.
- **The `oxlint-disable` comments are honoured by `bun lint`,** so the spec's counts don't include the rules they suppress. There are six: five `no-control-regex` lines in `dynamic-cli-framework` (one in `src/service/chiselAsciiBannerGenerator/ChiselFontAsciiBannerGeneratorService.ts`, four in `tests/service/asciiBannerGenerator/DefaultAsciiBannerGeneratorService.test.ts`, all matching ANSI escape codes), and one `typescript/triple-slash-reference` in `template-bun-wasm-rust-library/src/lib.ts`.
- **No repo has a `fmt` or `lint` script, an oxfmt or oxlint config file, or a `bunfig.toml`** (checked on every repo's `main`). So criterion 9 holds today, and criterion 8 is the two dev dependencies and their `bun.lock` entries. `bun fmt` would run a `fmt` script instead of itself if one existed (`--no-script` overrides that), so the packages must not add one.
- **Where the names appear outside `package.json` and `bun.lock`** (each repo's `main`): `README.md` or `README/development.md` in 25 repos (not `bun-ffi-loader`), `.claude/CLAUDE.md` in 15. In `.github`: the three `check-bun-*` actions, `release-bun-rust-library.yml` and `release-rust-library.yml` (`bunx oxfmt Cargo.toml` in the semantic-release `prepareCmd`), and `.claude/CLAUDE.md` (Key Tooling Conventions). No other `.github` doc names them.
- **Bun is installed with `bun-version: "latest"`** in every action and workflow, which is the stable channel. The jobs that run `bun fmt` or `bun lint` are the three `check-bun-*` actions and the `release` jobs of `release-bun-rust-library` and `release-rust-library`. The `run-bun-*-tests` actions don't.
- **`check` is a required check in every bun repo type** (`scripts/repo-types.json`), and the validation workflows run the `check-bun-*` action in it, so a failing format or lint step blocks the merge (criterion 6). No check names change.
- **The current pre-push hook would fight switched repos.** It runs `bunx oxfmt` on changed files and fails the push when that changes anything. On a switched repo it would rewrite code in oxfmt's style. So the new hook must be installed before the first repo switches, and it must work in repos that haven't switched yet.
- **The guard hook only inspects `git push` today** (`check_git` returns early for any other subcommand). Its tests run in the required `test-scripts` check.

## Work Packages

Consumers get `.github` through the `v1` branch ([ADR 0003](../../adr/0003-v1-branch-for-shared-workflows.md)), so a merge there reaches every repo at once. No package in this plan cuts a release (Decision D), so "release order" here is merge order. "Nick-pushed" marks files under `.github/workflows/` that the machine token can't push: the agent commits them on the local branch in the worktree, tells Nick the branch, the change and why on the issue, and Nick pushes it ([ADR 0001](../../adr/0001-agentic-development-workflow.md), `rules.md`).

Package ids: `WP1` and `WP2` in `.github`, then `lint-<repo>` (10 repos) and `fmt-<repo>` (26 repos). That is 38 sub-issues.

### WP1: `.github` - shared actions and release workflows

- **Repo:** `flowscripter/.github`
- **First step:** the Bun 1.4.6 gate above.
- **Changes:**
  - `actions/check-bun-source/action.yml`, `actions/check-bun-rust-source/action.yml`, `actions/check-bun-wasm-rust-source/action.yml`:
    - After `Install Bun`, a `Check Bun version` step: read `bun --version`, and fail with `::error::bun fmt and bun lint need Bun 1.4.6 or newer, found <version>` unless `Bun.semver.satisfies(<version>, ">=1.4.6")`. A canary build reports a prerelease such as `1.4.6-canary.1`, which doesn't satisfy the range, so canary fails too.
    - `Lint`: `bunx oxlint index.ts src/ tests/` becomes `bun lint --max-warnings=0 index.ts src/ tests/` (same paths, Decision B).
    - `Format`: `bunx oxfmt --check` becomes `bun fmt --check` (the Rust actions keep `cargo fmt -- --check` after it).
  - `.github/workflows/release-bun-rust-library.yml` (**Nick-pushed**): in the `release` job, the same version check after `Install Bun`, and `bunx oxfmt Cargo.toml` becomes `bun fmt Cargo.toml` in `prepareCmd`.
  - `.github/workflows/release-rust-library.yml` (**Nick-pushed**): the same two changes in its `release` job.
  - `setup-bun` stays on `bun-version: "latest"` (Decision C).
- **Before it's marked ready (agent, locally, Bun 1.4.6 stable):** in clones of `template-bun-library`, `template-bun-rust-library` and `template-bun-wasm-rust-library`, which still list oxfmt and oxlint, run the new `Lint` and `Format` commands and confirm they hand off and pass, then fail on an unformatted file, a lint error and a lint warning. Confirm `bun lint` accepts the three paths when `index.ts` or `tests/` is missing (`bun-ffi-loader` has no `tests/`). Run `bun fmt Cargo.toml` in `template-bun-rust-library` (hand-off) and `template-rust-library` (no `package.json`, Bun's own TOML style) and check `cargo check` still passes. Put the results in the PR body.
- **After merge (agent):** in `template-bun-library`, push three throwaway branches (an unformatted file, a lint error, a lint-warning-only change), open draft PRs, confirm `check` fails on each and the merge is blocked, then close them and delete the branches. This proves the gate holds through the hand-off during the rollout.
- **Covers:** AC 1 (`.github` actions and workflows), AC 2, AC 3, AC 4, AC 5, AC 6, AC 16 (goes first, keeps unswitched repos green).
- **Commit type:** `ci` (`.github` has no package release).
- **Tests:** `actionlint` runs on the workflow files. The composite actions have no unit tests; the local runs and throwaway PRs above are the test.
- **Blocked by:** none (the Bun 1.4.6 gate).

### WP2: `.github` - Claude's commit rule, guard hook, git hook and docs

- **Repo:** `flowscripter/.github`
- **Changes:**
  - `scripts/git-hooks/hooks.py` (the `pre-commit` hook from #181, extended): a new step that is skipped unless the repo top level has `bun.lock`. Fails with a message naming 1.4.6 if `bun --version` is older. Runs `bun fmt --staged`, then `bun lint --max-warnings=0` on the staged files under `index.ts`, `src/` and `tests/` (from `git diff --cached --name-only --diff-filter=ACMR`), and exits non-zero if lint fails. No mention of oxfmt or oxlint. Before it's marked ready, confirm on Bun 1.4.6 that `bun fmt --staged` hands off correctly in a repo that still lists oxfmt. If it doesn't, stop and ask Nick rather than adding a fallback.
  - `scripts/hooks/guard-gh.py`: `check_git` also handles `commit`. It resolves the repo top level from the effective cwd (honouring `-C`), and if that has `bun.lock` it runs `bun fmt --check` and `bun lint --max-warnings=0 index.ts src/ tests/` there, each with a timeout. It raises `Blocked` naming the failing command (or the timeout, or a Bun older than 1.4.6, or `bun` not found). `--no-verify` and `-n` don't skip it. Repos without `bun.lock` (`.github`, `homebrew-tap`, `template-rust-library`, `docs`) are untouched. The check reads the working tree, which is what Claude formats before staging.
  - `.claude/skills/flowscripter-sweep/rules.md` (Pull Requests and Commits) and `.claude/skills/flowscripter-implement/SKILL.md` (steps): in a bun repo, run `bun fmt`, then `bun lint --max-warnings=0 index.ts src/ tests/`, before every commit, not only before a push, and commit only when both are clean. This holds whether or not a git hook is installed, and whether or not the commit skips hooks.
  - `.claude/CLAUDE.md`: Key Tooling Conventions get `Lint: bun lint --max-warnings=0 index.ts src/ tests/ (warnings fail)`, `Format check: bun fmt --check`, `Format fix: bun fmt`, and the minimum Bun version 1.4.6. The same commit rule as `rules.md`. The hooks line mentions `scripts/git-hooks/pre-commit`.
  - `README.md`: the Guard Hook section says it also blocks commits in bun repos that aren't formatted or linted. The Git Hooks section (from #181) adds the format and lint steps to its `pre-commit` list.
  - `docs/adr/NNNN-bun-fmt-and-lint.md` (next free number): Bun's built-in `bun fmt` and `bun lint` with default style and rules, 0 warnings, Bun 1.4.6 minimum, enforced in CI, the global pre-commit hook and the guard hook.
- **After merge (Nick, in this order):** upgrade local Bun to 1.4.6 or newer; check `~/.config/git/hooks/pre-commit` is the #181 symlink to `scripts/git-hooks/pre-commit` (it then runs the new steps from `main` with no copy); copy `scripts/hooks/guard-gh.py` to `~/.claude/hooks/guard-gh.py`. The agent then checks the installed files match the repo copies and tries a commit of an unformatted file and of a lint warning in a scratch worktree of `template-bun-library` (both must be blocked, by the guard and by the git hook).
- **Covers:** AC 1 (`.github` docs and the hook), AC 11, AC 13, AC 14, AC 15.
- **Commit type:** `feat` (changelog only).
- **Tests:** `scripts/hooks/test_guard_gh.py`: a temp git repo with `bun.lock` and a stub `bun` on `PATH` that fails `fmt --check`, fails `lint`, passes both, or reports `1.4.5`; assert a block naming the command for each failure, a pass when both pass, a block for the old version, a block with `--no-verify`, `git -C <repo> commit` resolving the right repo, and no check in a repo without `bun.lock`. No network and no real Bun, so it runs in `test-scripts` as it is.
- **Blocked by:** WP1.

### `lint-<repo>`: fix the lint findings (10 repos)

One PR per repo, before that repo's `fmt-` package. It only fixes code; it doesn't touch dependencies, formatting or docs.

- **Changes:**
  - Remove `oxfmt` and `oxlint` from `package.json` in the worktree only (never committed), run `bun lint --max-warnings=0 index.ts src/ tests/` on Bun 1.4.6 stable, and fix every finding in code. Re-measure first: the spec's counts came from a canary, and the default rules may differ in the stable release.
  - `bun:test/valid-expect`: add `await` to `expect(...).rejects`/`.resolves`, and give `expect(true);` a real matcher, or remove it where the test has another assertion.
  - Warnings: `const`, drop the useless assignment, `{ cause }` on rethrown errors, a narrower type than `any` or `{}`.
  - Replace each `oxlint-disable` comment: delete it if `bun lint` doesn't report the rule without it; otherwise use the `eslint-disable-line` or `eslint-disable-next-line` form with the rule and a `-- <reason>` on the same line. Nick approves each remaining disable comment in review (AC 7).
  - Run the full suite. If a newly running assertion fails, stop: the fix of the code under test is a separate `fix:` PR (see [Cascade](#cascade)), and the card goes to Review with the failure.
- **Commit type:** `test` if only `tests/` changes, otherwise `refactor` (no behaviour change, no release).
- **Covers:** AC 1 (disable comments), AC 7, AC 10.
- **Blocked by:** WP1.

| Package | Expected findings (spec, canary) | Notes |
|---|---|---|
| `lint-template-bun-library` | 1 error | `expect(true);` |
| `lint-template-bun-rust-library` | 1 error | |
| `lint-template-bun-wasm-rust-library` | 1 error | plus the `triple-slash-reference` disable in `src/lib.ts` |
| `lint-template-bun-executable` | 1 error | |
| `lint-template-bun-webapp` | 1 error | |
| `lint-dynamic-plugin-framework` | 10 errors, 2 warnings | `rejects` without `await`; may expose failing tests |
| `lint-plugin-api` | 1 warning | |
| `lint-dynamic-cli-framework` | 21 errors, 13 warnings | `rejects` without `await`; five `no-control-regex` disables; may expose failing tests |
| `lint-io-plugin-s3` | 1 warning | |
| `lint-cli` | 1 error | `expect(true);` |

### `fmt-<repo>`: switch the repo (26 repos)

One `style:` PR per repo.

- **Changes:**
  - `package.json`: remove the `oxfmt` and `oxlint` dev dependencies, then `bun install` to update `bun.lock`. Nothing else in `package.json` changes, and no `fmt` or `lint` script, `bunfig.toml` section or other config is added (AC 9).
  - `bun fmt` over the whole repo, unchanged by hand.
  - Development docs: `README.md`, or `README/development.md` where it exists, replace the `bunx oxfmt` and `bunx oxlint` commands with format (`bun fmt`), format check (`bun fmt --check`) and lint (`bun lint --max-warnings=0 index.ts src/ tests/`), and say that lint warnings fail the check and that Bun 1.4.6 or newer is needed. `.claude/CLAUDE.md`, where it names oxfmt or oxlint, gets the same commands.
  - Before pushing: `bun fmt --check`, the lint command, typecheck and the full suite all pass, and `git grep -i -E 'oxfmt|oxlint'` finds nothing.
  - The PR body says the diff is the dependency removal, the docs lines and the mechanical `bun fmt` output, with the line counts, so Nick can review the hand-written part. Commit the hand-written changes and the `bun fmt` output as two commits on the branch, so the PR's commit view separates them, even though the squash merge joins them (Decision A).
- **Commit type:** `style` (no release).
- **Covers:** AC 1, AC 7 (CI green on `main` with 0/0), AC 8, AC 9, AC 10, AC 12, AC 16.
- **Tests:** none added; the PR's own `check` job now runs Bun's native format and lint checks.
- **Blocked by:** WP1, WP2 (the new pre-commit steps must be installed before a switched branch is committed, and the old oxfmt pre-push hook must be gone, which #181's install replaces), and the repo's `lint-` package where there is one.
- **`fmt-template-bun-library` also:** after merge, repeat WP1's three throwaway PRs in `template-bun-library`, now on Bun's native checks, and confirm each fails `check` (AC 2, AC 6).

Order: templates first, so new repos start switched and the AC 2 check can run early, then libraries upstream first, then executables and apps, ending with `example-cli`. Only the `Blocked by` links are required; the rest of the order is a recommendation.

| # | Package | Blocked by | Docs file | `.claude/CLAUDE.md` |
|---|---|---|---|---|
| 1 | `fmt-template-bun-library` | WP1, WP2, `lint-template-bun-library` | `README.md` | yes |
| 2 | `fmt-template-bun-rust-library` | WP1, WP2, `lint-template-bun-rust-library` | `README.md` | yes |
| 3 | `fmt-template-bun-wasm-rust-library` | WP1, WP2, `lint-template-bun-wasm-rust-library` | `README.md` | yes |
| 4 | `fmt-template-bun-executable` | WP1, WP2, `lint-template-bun-executable` | `README.md` | yes |
| 5 | `fmt-template-bun-webapp` | WP1, WP2, `lint-template-bun-webapp` | `README.md` | yes |
| 6 | `fmt-dynamic-plugin-framework` | WP1, WP2, `lint-dynamic-plugin-framework` | `README/development.md` | yes |
| 7 | `fmt-pluggable-io-framework-api` | WP1, WP2 | `README.md` | yes |
| 8 | `fmt-example-plugin-api` | WP1, WP2 | `README.md` | yes |
| 9 | `fmt-bun-ffi-loader` | WP1, WP2 | `README.md` (add the commands; no reference today) | no |
| 10 | `fmt-flowscripter-io-cli-hash-native` | WP1, WP2 | `README.md` | no |
| 11 | `fmt-dynamic-cli-framework-api` | WP1, WP2 | `README.md` | yes |
| 12 | `fmt-plugin-api` | WP1, WP2, `lint-plugin-api` | `README.md` | no |
| 13 | `fmt-runtime` | WP1, WP2 | `README.md` | no |
| 14 | `fmt-dynamic-cli-framework` | WP1, WP2, `lint-dynamic-cli-framework` | `README/development.md` | yes |
| 15 | `fmt-pluggable-io-framework` | WP1, WP2 | `README/development.md` | no |
| 16 | `fmt-io-plugin-filesystem` | WP1, WP2 | `README.md` | no |
| 17 | `fmt-io-plugin-http` | WP1, WP2 | `README/development.md` | no |
| 18 | `fmt-io-plugin-s3` | WP1, WP2, `lint-io-plugin-s3` | `README/development.md` | no |
| 19 | `fmt-io-plugin-filesystem-native` | WP1, WP2 | `README/development.md` | yes |
| 20 | `fmt-cli` | WP1, WP2, `lint-cli` | `README.md` | no |
| 21 | `fmt-example-plugin` | WP1, WP2 | `README.md` | yes |
| 22 | `fmt-example-host-application` | WP1, WP2 | `README.md` | yes |
| 23 | `fmt-example-cli-plugin` | WP1, WP2 | `README.md` | no |
| 24 | `fmt-flowscripter-io-cli` | WP1, WP2 | `README.md` | yes |
| 25 | `fmt-io-gateway-http` | WP1, WP2 | `README/development.md` | yes |
| 26 | `fmt-example-cli` | WP1, WP2 | `README.md` | yes |

## Acceptance Criteria Map

| AC | Work packages |
|---|---|
| 1 | WP1 (actions, workflows), WP2 (`.github` docs, hook), `lint-*` (disable comments), `fmt-*` (dependencies, `bun.lock`, docs); org-wide search in the verify stage |
| 2 | WP1, checked again in `fmt-template-bun-library` |
| 3 | WP1 (local run; live check on the next release, Decision E) |
| 4 | WP1 (version check in every action and workflow that runs `bun fmt` or `bun lint`, the gate) |
| 5 | WP1 (no check names change; `repo-settings.py audit` in the verify stage) |
| 6 | WP1 (hand-off), `fmt-template-bun-library` (native) |
| 7 | `lint-*`, `fmt-*` |
| 8 | `fmt-*` |
| 9 | `fmt-*` |
| 10 | `lint-*` (separate PR), `fmt-*` (style commit, Decision A) |
| 11 | WP2 |
| 12 | `fmt-*` |
| 13 | WP2 (and Nick's install) |
| 14 | WP2 |
| 15 | WP2 |
| 16 | WP1 first, WP2, then each repo's `lint-` before its `fmt-` |

Every acceptance criterion maps to at least one package.

## Cross-Repo Testing

No package publishes a version, so there is no `next` channel or `@next` to test against, and no local dependency override is needed.

- **WP1:** local runs on Bun 1.4.6 stable in the three template clones (hand-off) and `template-rust-library`, then the throwaway PRs in `template-bun-library` after merge. Testing the actions from a branch ref (`@change/0001-bun-fmt-lint`) before merge would need temporary edits to the validation workflows' inner `@v1` references, which are workflow files; skip it unless Nick wants it, since the hand-off keeps unswitched repos on today's tools.
- **WP2:** unit tests with a stub `bun`, then the two blocked commits after Nick installs the hooks.
- **`lint-*`:** local run with the dev dependencies removed in the worktree only; the PR's CI still runs oxlint through the hand-off and must stay green.
- **`fmt-*`:** the PR's own `check` job, which after WP1 runs Bun's native checks for that branch.

## Cascade

None expected. Every package is `ci`, `feat` in `.github` (no package), `test`, `refactor` or `style`, so no repo releases and no bump PRs follow. The end state is every `fmt-` package merged with `check` green on each `main`, including `example-cli`.

The exception: if a `lint-` package in `dynamic-plugin-framework` or `dynamic-cli-framework` exposes a real failure, its `fix:` PR releases. Then the bump PRs run as usual: `dynamic-plugin-framework` through `dynamic-cli-framework-api`, `dynamic-cli-framework`, `plugin-api`, `runtime`, `pluggable-io-framework` and the `io-plugin-*` repos to `flowscripter-io-cli`, `io-gateway-http` and `example-cli`; `dynamic-cli-framework` to `example-cli`, `example-cli-plugin` and `flowscripter-io-cli`. The released end product is then `example-cli`.

Nick's manual steps, in order: push WP1's branch and approve; upgrade local Bun; approve WP2, then check the #181 git hooks are installed and install the guard hook; approve the `lint-` and `fmt-` PRs, including each remaining disable comment.

## Distillation

- WP1: nothing durable (WP2 documents the result).
- WP2: `.github` `.claude/CLAUDE.md` (Key Tooling Conventions, commit rule, hooks), `README.md` (Guard Hook, Git Hooks), `.claude/skills/flowscripter-sweep/rules.md`, `.claude/skills/flowscripter-implement/SKILL.md`, the new ADR in `docs/adr/`.
- `lint-*`: nothing durable.
- `fmt-*`: each repo's `README.md` or `README/development.md`, and its `.claude/CLAUDE.md` where it names the old tools (table above).

## Decisions Made Here

To confirm along with the answers above:

- A. **The style commit also removes the two dev dependencies and updates the docs lines.** Criterion 10 asks for a reformat commit with no config changes, but `bun fmt` only produces Bun's style once the dependencies are gone, repos are squash-only, and splitting them would leave `main` red (criterion 16). The PR keeps them as separate commits for review. The docs lines ride along so that the 26 repos don't each cut a `docs:` patch release for a README edit.
- B. **Lint scope stays `index.ts src/ tests/`**, the paths oxlint checks today and the ones the spec measured, in CI, the guard hook, the git hook and the docs. Formatting covers the whole repo, as today.
- C. **`setup-bun` stays on `latest`** with a version check step, rather than pinning `1.4.6`, so there is nothing to bump and the check gives the message criterion 4 asks for.
- D. **The rollout releases nothing.** `test`, `refactor` and `style` don't release, and a dev-dependency change doesn't affect any published package.
- E. **Criterion 3's live check is the next real release** of `template-bun-rust-library` and `template-rust-library` after WP1, not a release cut for the purpose. WP1's local run covers it until then, and the verify stage reports it as pending until both have released.
- F. **38 sub-issues**, one per package, so each `lint-` PR can be reviewed and merged before its repo's `fmt-` PR.

## Risks

- **Newly running assertions may fail.** The `rejects` fixes in `dynamic-plugin-framework` and `dynamic-cli-framework` turn on assertions that never ran. A failure needs a real `fix:` PR, which releases and cascades.
- **Bun 1.4.6 stable may differ from the canary** in default rules or style. Each `lint-` package re-measures, and WP1 re-runs the hand-off checks, on the stable release.
- **Open PRs conflict with the reformat.** Any PR open in a repo when its `fmt-` PR merges needs `bun fmt` after updating from `main`; `dynamic-cli-framework` (213 files) is the most exposed. Merge or park its open PRs first where possible.
- **Dependency bot PRs for oxfmt or oxlint** become obsolete when a repo switches; they are bot PRs, so they're reported to Nick rather than closed.
- **`bun fmt --staged` re-stages whole files,** so a partially staged file gets its unstaged hunks committed. That matches how the hook is meant to be used, but it is a change from the pre-push hook, which never touched the index.
- **Other work on the same actions.** The in-house coverage plan (#81) also edits the three `check-bun-*` actions; whichever merges second rebases.

## Open Questions

None blocking. Please confirm the two carried answers and Decisions A to F on this PR.
