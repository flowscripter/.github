# .github

![reactorcat](reactorcat.gif)

## Agentic SDLC Overview

Most work on the flowscripter repos is done by a local Claude Code agent acting as `vectronic-claude`. Each change starts as an issue on the org project board. For larger changes the agent writes a spec and a plan, each as a docs-only PR. Cross-repo work is split into one sub-issue per repo, linked by blocked-by relationships.

The agent implements each sub-issue as a PR and, once it is released, checks the result itself. Nick approves at each gate by merging, and steers with `/approve`, `/go`, `/park` and `/revise` in comments. The agent never merges and never pushes to a default branch, and a local hook enforces both. Merging a docs-only PR runs no build and cuts no release.

Work starts from an issue opened with one of the org issue forms:

* **Change** for features and cross-repo work
* **Bug** for wrong behaviour
* **Task** for small single-repo chores

Each form has a required field that becomes the acceptance criteria.

Decisions that apply across the org are recorded as architecture decision records in [docs/adr/](docs/adr/), starting from `0000-template.md`. A decision local to one repo goes in that repo's own `design/adr/`, and its specs and plans in `design/changes/`.

- [Agentic SDLC Details](docs/agentic-sdlc-details.md)
- [Repository Layout](docs/repository-layout.md)
- [Repository Settings](docs/repository-settings.md)
- [Project Board](docs/project-board.md)
- [Security](docs/security.md)
- [Windows Code Signing](docs/windows-code-signing.md)
- [Architecture Decision Records](docs/adr/)

## Coverage

Every PR's `check` job ends with a coverage step (`actions/coverage-report`). It reads the lcov written by the tests, writes total and patch line coverage to the job summary, and fails the job when a threshold isn't met. Patch coverage counts only the lines the PR adds. A repo with no tests, or no lcov, has no coverage data and passes. Release runs report coverage but never fail on it.

The thresholds are inputs of the shared `validate-*-pr.yml` workflows: `coverage-total-min` (default 80), `coverage-patch-min` (default 80) and `coverage-gate` (default `true`). A repo below the default sets its own in its caller workflow:

```yaml
jobs:
  call-validate-bun-library-pr:
    uses: flowscripter/.github/.github/workflows/validate-bun-library-pr.yml@v1
    secrets: inherit
    with:
      coverage-total-min: 75
```

Each release writes the version, coverage, license and (for Pages types) docs badges to the repo's orphan `badges` branch, served from `https://raw.githubusercontent.com/flowscripter/<repo>/badges/<name>.svg`. The badge block every README copies is in [Repository Layout](docs/repository-layout.md#badge-block). The design is in [ADR 0004](docs/adr/0004-in-house-coverage.md).

## Crates.io Publishing

`release-rust-library` and `release-bun-rust-library` publish crates with [trusted publishing](https://crates.io/docs/trusted-publishing). No crates.io token is stored: `rust-lang/crates-io-auth-action` exchanges the job's GitHub OIDC token for a short-lived crates.io token, which it revokes when the job ends. The caller workflow must grant `id-token: write`.

Each published crate needs a GitHub trusted publisher in its crates.io settings:

- Repository owner: `flowscripter`
- Repository name: the crate's repo
- Workflow filename: the caller's workflow file in that repo, `release-rust-library.yml` or `release-bun-rust-library.yml`. crates.io matches the top-level workflow (the `workflow_ref` claim), not the reusable workflow in `.github`.
- Environment: empty

A release run fails at the authentication step until the crate has a trusted publisher.

## API Doc Links

In the repos with hosted API docs, an exported symbol name in `README.md` or `README/*.md` prose, written as inline code (`` `NpmjsPluginRepository` ``), is a link to the symbol's page: typedoc on `https://flowscripter.github.io/<repo>/`, or for a crate on docs.rs. A symbol from another flowscripter repo links to that repo's docs. The links are committed, with absolute URLs, so they work on GitHub, on npmjs.com and offline.

[actions/api-doc-links/](actions/api-doc-links/) maintains them. Run it from the repo root after building the docs:

```bash
bunx typedoc index.ts
cargo doc --no-deps    # crates only
python3 -I ~/projects/flowscripter/.github/actions/api-doc-links/api_doc_links.py --fix
```

It looks a name up in the repo's own typedoc build (`docs/`), then its own rustdoc build (`target/doc/<crate>/`), then the published docs of its `@flowscripter/*` dependencies (`package.json`) and `flowscripter_*` crates (`Cargo.toml`), in that order. Only an inline code span whose whole text is the name counts; code blocks, Mermaid diagrams, HTML, headings and the text of other links are skipped. `--fix` adds missing links, rewrites links whose page has moved, and unlinks a symbol that no longer exists. `--check` reports the same without changing anything and exits 1, and `--probe` requests every link and reports any that doesn't return 200.

For a name that shouldn't be linked, put `<!-- api-doc-links: ignore Name OtherName -->` anywhere in the file, or `<!-- api-doc-links: ignore-file -->` to skip the file.

Each `check-*-source` action runs `--check` after building the docs and writes the result to the job summary. Its `api-doc-links` input is `off`, `report` (the summary only) or `gate` (the default: fail `pull_request` runs on a missing or stale link; push runs only report). See [ADR 0007](docs/adr/0007-api-doc-links.md). The tests are in `actions/api-doc-links/test_api_doc_links.py` and run in the `test-scripts` check.

## Git Hooks

[scripts/git-hooks/](scripts/git-hooks/) holds the git hooks that check the loop rules at commit and push time, before CI or review would catch them. They run only in repos whose `origin` is a flowscripter repo and do nothing elsewhere. Each failure names the rule it checks.

`pre-commit` checks the staged changes:

1. No added line looks like a secret (private keys, cloud, GitHub, npm and API tokens). The repos are public.
2. No `CLAUDE-SECURITY-*` report folder, `.env` file (`.env.example` is allowed), `*.p12` or `*.pem` file is staged, even with `git add -f`.
3. In a repo with `bun.lock`, a `package.json` dependency change is staged with `bun.lock`.
4. Staged `.github/workflows/*.yml` files pass `actionlint` (a warning if it isn't installed). When the committer is `vectronic-claude`, it warns that the machine token can't push workflow changes.
5. New files under `design/` are `design/changes/NNNN-slug/spec.md` or `plan.md`, or `design/adr/NNNN-slug.md`, and no two changes or ADRs share a number.
6. In a repo with `bun.lock`: `bun fmt --staged` formats the staged files and stages them again, then `bun lint --max-warnings=0` runs on the staged `index.ts`, `src/` and `tests/` sources (warnings fail). `bun` must be on `PATH`.
7. When `README.md`, `package.json` or `Cargo.toml` is staged: `##` and lower headings are Title Case (code spans excepted), and in a repo with a manifest the blockquote equals its `description` and the [badge block](docs/repository-layout.md#badge-block) is present.

`commit-msg` checks that the header is a conventional commit with the types `lint-pr-message` accepts (`fixup!`, merge and revert messages pass) and that there is no AI attribution.

`pre-push` runs, in a repo with `bun.lock`, `bunx tsc --noEmit`, then `bun test` (when there is a `tests/` folder) and `bunx typedoc --emit none index.ts` (when there is an `index.ts`), and stops the push on the first failure. Deleting a branch runs nothing.

`pre-commit`, `commit-msg` and `pre-push` are symlinks to `hooks.py`, which picks the hook from the name it runs as. Install them as symlinks in the global hooks folder, so they follow this checkout's `main`:

```bash
git config --global core.hooksPath ~/.config/git/hooks
for h in pre-commit commit-msg pre-push; do
  ln -sf ~/projects/flowscripter/.github/scripts/git-hooks/$h ~/.config/git/hooks/$h
done
```

This replaces any earlier global `pre-push` hook. The tests are in `scripts/git-hooks/test_hooks.py` and run in the `test-scripts` check.

## Repository Structure

* [.claude/](.claude/): agent context for this repo (`CLAUDE.md`) and the loop skills (`skills/`), which the workspace `.claude/skills` links to.
* [.github/](.github/): the shared reusable workflows that every repo calls at `@v1`, this repo's own workflows, the org issue forms, `CODEOWNERS` and the Dependabot config.
* [actions/](actions/): composite actions used by the shared workflows, one per check and test step for each project type, plus coverage reporting and badge publishing.
* [docs/](docs/): the org docs linked above, the org ADRs (`adr/`) and the specs and plans for cross-cutting changes (`changes/`).
* [scripts/](scripts/): repo settings audit and apply, the sweep CLI, the repo graph generator, the security scan tooling, their tests, the agent hooks (`hooks/`) and the git hooks (`git-hooks/`).
* [security/](security/): `scan-ledger.json`, the record of each repo's last deep security scan.
* [repos.yaml](repos.yaml): lists every repo, the packages it publishes, its runtime dependencies (`depends_on`) and dev-only dependencies (`dev_depends_on`) on other flowscripter repos, and the release order.
