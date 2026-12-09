# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository Purpose

This is the `flowscripter/.github` shared repository. It provides reusable GitHub Actions composite actions and reusable workflows consumed across all Flowscripter organization repositories via `uses: flowscripter/.github/actions/<name>@v1` and `workflow_call`.

## Structure

- `actions/` - Composite actions (referenced by workflows in consumer repos)
- `.github/workflows/` - Reusable workflows (triggered via `workflow_call` from consumer repos). The callers in each repo come from its `template-*` repo, which is the only source for a new repo's workflows; there are no org workflow templates.
- `.github/ISSUE_TEMPLATE/` - Issue templates

## Project Types Supported

Each project type has a corresponding check action, test action, and release workflow:

| Type | Check Action | Test Action | Release Workflow |
|------|-------------|-------------|-----------------|
| Bun library | `check-bun-source` | `run-bun-tests` | `release-bun-library` |
| Bun executable | `check-bun-source` | `run-bun-tests` + `run-bun-executable-tests` | `release-bun-executable` |
| Bun webapp | `check-bun-source` | `run-bun-tests` | `release-bun-webapp` |
| Rust library | `check-rust-source` | `run-rust-tests` | `release-rust-library` |
| Bun + Rust FFI library | `check-bun-rust-source` | `run-bun-rust-tests` | `release-bun-rust-library` |
| Bun + Rust WASM library | `check-bun-wasm-rust-source` | `run-bun-wasm-rust-tests` | `release-bun-wasm-rust-library` |

## Key Tooling Conventions

**TypeScript/Bun:**
- Lint: `bunx oxlint index.ts src/ tests/`
- Format check: `bunx oxfmt --check`
- Format fix: `bunx oxfmt`
- Tests: `bun test`
- Coverage: `bun test --coverage --coverage-reporter=lcov` (Bun writes the lcov to `coverage/lcov.info`)
- Docs: `bunx typedoc --readme none index.ts`
- Compile executable: `bun build index.ts --compile --outfile <name>`
- Bundle webapp: `bun run build`

**Rust:**
- Lint: `cargo clippy` (nightly)
- Format check: `cargo fmt -- --check`
- Tests: `cargo test` (nightly)
- Audit: `cargo install cargo-audit && cargo audit`
- Coverage: grcov with `RUSTFLAGS=-Cinstrument-coverage` and `llvm-tools-preview`
- WASM build: `wasm-pack build --target web --no-pack`

**Releases:** All release workflows use `semantic-release` with `conventionalcommits`. Both `docs` and `chore` commit types trigger a `patch` release. The `.releaserc` config is generated inline in the workflow at runtime. Releases require a `PUSH_TO_MAIN_TOKEN` secret; `CARGO_REGISTRY_TOKEN` is needed for Rust crate publishing. `semantic-release-rust` version `1.0.0-alpha.8` is pinned for Rust releases.

## Release Artifact Targets

- **Bun executable:** Linux x64/arm64 (zip+sha256), Windows x64/arm64 (signed zip+sha256), macOS aarch64 (signed+notarized zip+sha256). Also updates Homebrew tap and Winget package.
- **Bun + Rust FFI library:** Linux x64/arm64 (.so), Windows x64/arm64 (signed .dll), macOS (.dylib, signed+notarized). The `ffiLibBaseUri` field in `package.json` is updated to point to the release download URL. The prepare step then re-runs `bun run build` (when the repo has a build script), because a bundle inlines `package.json` and would otherwise carry the previous release's URL.

## Executable Functional Tests

Bun executables use Python Behave for functional/BDD tests (`functional_tests/` directory with `pip-requirements.txt`). The executable is compiled to `functional_tests/executable` and the path is set via `EXECUTABLE` env var.

## Webapp Functional Tests

Bun webapps use Python Behave with Firefox + geckodriver for browser-based functional tests.

## Code Signing

- **Windows (executables):** `release-bun-executable.yml` signs with Azure Artifact Signing: `azure/login` over GitHub OIDC (caller grants `id-token: write`), then `azure/artifact-signing-action`. The service principal's only role is the signer role on the signing account, so it sees no subscription and `azure/login` runs with `allow-no-subscriptions: true` and no `subscription-id`. Settings are org variables, not secrets (`AZURE_TENANT_ID`, `AZURE_CLIENT_ID`, `AZURE_SIGNING_ENDPOINT`, `AZURE_SIGNING_ACCOUNT`, `AZURE_SIGNING_CERTIFICATE_PROFILE`); signing is skipped with a notice when `AZURE_CLIENT_ID` or `AZURE_SIGNING_ACCOUNT` is unset. The action doesn't run on ARM runners, so arm64 is compiled on `windows-11-arm` (`build-windows-arm64`) and signed and released on `windows-latest`. Each repo needs an Entra federated credential whose subject is the repo's `sub_claim_prefix` (`gh api repos/flowscripter/<repo>/actions/oidc/customization/sub`) plus `:ref:refs/heads/main`: `repo:flowscripter/<repo>` for repos created up to 2026-07, and the immutable `repo:flowscripter@40216570/<repo>@<repo id>` for repos created from 2026-08. Setup: `docs/windows-code-signing.md`.
- **Windows (FFI .dll):** `release-bun-rust-library.yml` signs the `.dll` files in `target/release` the same way (same variables, same skip notice, arm64 split into `build-windows-arm64` and `release-windows-arm64`), before writing the `.shasum` files. Smart App Control checks each loaded binary, so a signed executable does not cover an unsigned FFI library.
- **macOS:** `indygreg/apple-code-sign-action@v1` with notarization via App Store Connect API. Secrets: `APPLE_CODESIGN_CERTIFICATE_P12_BASE64`, `APPLE_CODESIGN_CERTIFICATE_PASSWORD`, `APPLE_APP_STORE_CONNECT_KEY_PEM`, `APPLE_APP_STORE_CONNECT_API_KEY_ID`, `APPLE_APP_STORE_CONNECT_API_ISSUER_UUID`.

## GitHub Pages in Release Workflows

In `release-bun-library`, `release-bun-rust-library`, `release-bun-wasm-rust-library` and `release-bun-webapp`, Pages (typedoc, or the webapp's `dist/`) is two jobs after `release`: `pages-build` checks out the release tag, builds and uploads the artifact, and `pages` deploys it and holds the `github-pages` environment. A Pages failure doesn't skip the native asset jobs, which need `release` to succeed, and "Re-run failed jobs" re-runs only the failed Pages job with the tag output kept from the first attempt. Re-running `release` itself publishes nothing new, so its tag output is empty. The Pages artifact is named `github-pages-${{ github.run_attempt }}` (`deploy-pages` fails with "Multiple artifacts named github-pages" if each attempt uploads under the same name), and `pages-build` passes that name to `pages` as its `artifact-name` output, so re-running only `pages` deploys the artifact of the attempt that uploaded it. Upload and deploy are in separate jobs, and `pages` retries the deploy once after 60 s, because `deploy-pages` lists the run's artifacts and that list can lag the upload by seconds ("No artifacts named ...", actions/deploy-pages#451).

## Node.js Setup in Release Workflows

All release workflows install both Bun and Node.js (`lts/*`) because `semantic-release` checks for a Node version even though Bun is used as the runtime.

## Maintenance Automation

- **Default branch:** `main` (renamed from `master`). Consumers reference `@v1`, which is a branch, not a tag.
- **`v1` promotion:** `.github/workflows/update-v1.yml` fast-forwards `v1` to `main` on every push to `main` (`git push origin HEAD:refs/heads/v1`, no force). It authenticates with `PUSH_TO_MAIN_TOKEN` because `GITHUB_TOKEN` cannot update refs that touch `.github/workflows`. There are no pre-promotion gates, so a merge here reaches every consumer immediately. Rollback: `git push origin <good-sha>:v1 --force`.
- **Dependabot:** `.github/dependabot.yml` bumps third-party actions monthly (`/` and `/actions/*`), one PR per action, majors included, commit prefix `chore`.
- **PR title lint:** `.github/workflows/lint-pr-message.yml` is both the reusable workflow (`workflow_call`) and runs on PRs to this repo (`pull_request_target`), so PR titles must be conventional-commit format.
- **Webapp tests:** `run-bun-webapp-tests` uses the Firefox and geckodriver preinstalled on GitHub-hosted runners (`$GECKOWEBDRIVER` is appended to `PATH`); there is no setup-firefox or setup-geckodriver step. `windows-11-arm` is part of the webapp PR matrix.
- **actionlint gate:** `.github/workflows/actionlint.yml` installs the latest actionlint via its download script (no version pin, nothing to bump) and runs it on every PR with no path filter, so it can be a required check named `actionlint`. It does not lint `actions/*/action.yml`.
- **Repo settings tooling:** `scripts/repo-settings.py` (`audit`, `apply`, `new`) with `scripts/repo-types.json` standardises repo options, the `main` ruleset, required checks and GitHub Pages (on, `build_type: workflow`, for types with `"pages": true`) per project type for all non-archived flowscripter repos (ARM jobs are required checks). `apply` sets the required checks to exactly the canonical list (keeping each existing context's `integration_id`) and `audit` reports any other required check as drift. `.github/workflows/audit-repo-settings.yml` runs `audit` weekly with the org secret `AUDIT_REPO_TOKEN` (read-only fine-grained PAT; repo merge options are not visible to it, so those are only audited locally with a push-capable token). `apply` and `new` need admin rights (run as `vectronic`, not the machine account). See the `new-flowscripter-repo` skill and `docs/repository-settings.md`. `homebrew-tap` is a deliberate audit exception: release-bun-executable pushes formula updates straight to its default branch with `PUSH_TO_MAIN_TOKEN` (no PR), so do not give it a PR ruleset.
- **Agentic workflow:** design in `docs/agentic-sdlc-details.md`, stages, commands and routing in `docs/project-board.md`. The loop skills and `rules.md` live in `.claude/skills/`, and the workspace `.claude/skills` is a symlink to it, so this checkout must stay on `main` (branch work goes in worktrees under `~/projects/flowscripter/worktrees/.github/`). Hooks are in `scripts/hooks/` (`guard-gh.py` with `test_guard_gh.py`, and `worktree.py`); the guard also blocks PR approvals, and `sweep.py thread` drops untrusted comment bodies and untrusted issue/PR titles. `.gitignore` ignores `.claude/*` except `CLAUDE.md` and `skills/`. Shared workflows must keep their required check names (see `scripts/repo-types.json`).
- **Sweep CLI (`scripts/sweep.py`):** keeps to the shared API budget. One paged GraphQL board query (`snapshot()`) gives every card's issue, status, badge, type, assignees and referencing PRs (from `CROSS_REFERENCED_EVENT`, filtered by the `Refs` regex). Comment bodies are read over REST only when `thread_key` changed, cached in `~/.local/state/flowscripter/sweep-cache.json` for at most 24 h. `transitions` skips Backlog cards with open blocked-by issues (`issueDependenciesSummary.blockedBy` in the same query) and returns `security` (`security-audit.py status`), which the sweep copies to its report's `SECURITY:` line. `move` reads only its own issue. Never list PRs per repo or call `gh project item-list`. Rate limits raise `RateLimited` (prints `rate_limited`, exit 3). `gh()` has a 120 s timeout. A bot comment counts as a session decision (`decided_in_session`) only when it is our newest, starts with `Decided with Nick in session` (optionally bold) and has no `**For Nick:**` line; an In Progress card with one and no open referencing PR reports `[fix]`, except the monthly security scan issue, whose session decision only records the review. An In Progress card with a merged `docs(plan)` PR and no sub-issues reports `[split]`, and one with no open referencing PR and no update to the issue or its PRs for `STALE_DAYS` (3) reports `[stale]` (not parents with open sub-issues, not the monthly scan issue). A Review card whose referencing PRs are all merged moves to In Progress (the bot's turn) with `[verify]`, and an In Progress one reports `[verify]` while Nick doesn't have the last word. A parent reports `[verify]` only when every sub-issue is closed or its card is in Verification (`subIssuesSummary` plus each sub-issue's `parent` and card status, counted by `verifying_subissues()`) and none of its referencing PRs is open, whatever state its own spec and plan PRs are in; the sweep then checks the release and comments the release state on the issue. See `docs/agentic-sdlc-details.md` (Sweep CLI).
- **Coverage:** each `check-*-source` action ends with `actions/coverage-report` (`coverage.py`), which reports total and patch line coverage from lcov in the job summary. The `validate-*-pr.yml` inputs `coverage-total-min` (80), `coverage-patch-min` (80) and `coverage-gate` (true) set the thresholds; a repo overrides them in its caller's `with:` block, which is a workflow-file change Nick pushes. `release-*.yml` always runs with `coverage-gate: false`. No lcov data passes. There is no Codecov. See `docs/adr/0004-in-house-coverage.md`.
- **Badges:** README badges are SVGs on each repo's orphan `badges` branch, force-pushed by the `badges` job of every `release-*.yml` (`actions/publish-badges/badges.py`), together with `coverage.md` (figure, version and a link to the run), which the README coverage badge links to. The badge block is in `docs/repository-layout.md`. The job runs when a version was published even if a later release step, such as the Pages deploy, failed. `repo-settings.py audit` reports a missing `badges` branch, and `apply`/`new` publish placeholder badges (latest release or `unreleased`, coverage `n/a`) that the next release replaces.
- **Descriptions and READMEs:** the standard is in `docs/repository-layout.md` (Description, README.md): `package.json` (or `Cargo.toml`) is the source, copied word for word to the GitHub About text and the README blockquote. `repo-settings.py audit` reports a GitHub description that differs, and `apply` copies the manifest's.
- **Flowscripter-only dependency updates:** `check-bun-dependencies`, `check-bun-wasm-rust-dependencies` and `check-rust-dependencies` have two jobs (`docs/adr/0005-dependency-update-job-isolation.md`): `update` runs `bun update`, install and tests with `contents: read`, no persisted credentials and no secrets, and uploads only `package.json` and `bun.lock`; `pull-request` runs no dependency code, opens or updates the `update-dependencies` PR with `CLAUDE_CREATE_PR_TOKEN`, and runs `actions/approve-flowscripter-updates` with the PR head SHA, which it checks and approves with an explicit `commit_id` (skipped if the head has moved). `trusted_update.py` passes only when `package.json` and `bun.lock` are the only changed files and every changed dependency, lock workspace entry and lock package is `@flowscripter/*`. Then `github-actions[bot]` approves with the workflow token (the org allows Actions to approve PRs), and auto-merge merges it once checks pass. For `check-rust-dependencies` the files are `Cargo.toml` and `Cargo.lock`, and a changed crate passes only when it is named `flowscripter_*`/`flowscripter-*` and is already in the base `Cargo.lock` (crates.io names aren't scoped, so a new crate with that prefix could be anyone's). Any third-party change, including a new transitive package, leaves it for Nick.
- **Repo layout:** `docs/repository-layout.md` describes each repo type's folders. Per-repo specs, plans and ADRs live in `design/changes/` and `design/adr/`, never `docs/`, which is the gitignored typedoc output. This repo keeps its own in `docs/`.
- **Security deep scans** (documented in `docs/security.md`): `scripts/security-audit.py` `due|prepare|run|next|record` drive the monthly `claude-security` scans. Scans run on clean clones at `~/projects/flowscripter/worktrees/<repo>/security-scan`, and finished report folders are moved to `~/.local/state/flowscripter/security-reports/<repo>/` (backed up; the clones are disposable), and local scan state (scanned-not-recorded, earlier findings for the recheck) is read from the `CLAUDE-SECURITY-*/CLAUDE-SECURITY-REVISION-*.json` files there, so there is no state file for scan results. `next` gates scans on a `/approve` or `/go` from `vectronic` on the open monthly issue (no daily scan count; `--budget` is the only daily limit). Scans never run in the loop session (the plugin needs Nick's cost acceptance in the session, and a turn that uses it cannot schedule the next wakeup): `auto` runs them in headless `claude -p --agent claude-security:claude-security` sessions from a tmux session Nick keeps up, writing `~/.local/state/flowscripter/security-auto.json` (pid, scanning repo, day and spend; `--budget` is per UTC day and a scan without a report waits for the next day, so the runner exits only when every due repo is scanned). A repo's first scan is a whole-repo baseline; later ones are range scans from the ledger commit, followed by a headless recheck of earlier findings into `CLAUDE-SECURITY-RECHECK.json` (the plugin's triage needs an interactive confirmation), and `status` reports `record`/`runner-down`/`scanning`/`none` to the sweep, holding `record` back while the runner is busy (state `idle` is false) so a day's scans are recorded in one ledger push and one review. After recording, the main session posts a `**For Nick:**` comment with a review prompt on the monthly issue and moves it to Review; the same comment is posted whether or not there are findings. `transition()` moves a bot-authored issue with the `flowscripter-security-rescan:` marker from Review back to In Progress, with no report, when Nick comments or a session decision is posted. Repo and issue listing use REST, not GraphQL, because the sweep often exhausts the GraphQL limit. Repos missing from the ledger default to `medium` effort.
- **Script tests:** `.github/workflows/test-scripts.yml` runs `scripts/hooks/test_guard_gh.py`, `scripts/test_sweep.py`, `scripts/test_repo_settings.py`, `actions/coverage-report/test_coverage.py`, `actions/publish-badges/test_badges.py` and `actions/approve-flowscripter-updates/test_trusted_update.py` on every PR, and `test-scripts` is a required check here.
- **Issue forms:** `.github/ISSUE_TEMPLATE/` holds `intent.yml` (Change), `bug.yml` and `task.yml`. No repo has its own templates, so these apply org-wide. Each sets the org issue type (`type: Change|Bug|Task`).
- **Issue status badge:** the board Status is the source of truth; `sweep.py move` sets the card and the org issue status together (mapping `BADGE` in `sweep.py`, documented in `docs/project-board.md`), and `sweep.py reconcile --apply` (or `badges|types|assignees`) reconciles. The assignee shows whose turn it is (`TURN` in `sweep.py`; Spec/Plan go to Nick only while a docs PR has his review requested). The bot can set issue status (GraphQL `setIssueStatus`) and type (REST PATCH `type=<name>`) but can't read the org's issue type or field lists. Org issue statuses are a fixed GitHub list and can't be renamed. The project's "Sync with issue status" workflow must stay off.
