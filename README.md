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
- [Architecture Decision Records](docs/adr/)
- [Rollout plan](docs/agentic-sdlc-rollout.md) (temporary, removed once the rollout is done)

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

## Repository Structure

* [.claude/](.claude/): agent context for this repo (`CLAUDE.md`) and the loop skills (`skills/`), which the workspace `.claude/skills` links to.
* [.github/](.github/): the shared reusable workflows that every repo calls at `@v1`, this repo's own workflows, the org issue forms, `CODEOWNERS` and the Dependabot config.
* [actions/](actions/): composite actions used by the shared workflows, one per check and test step for each project type, plus coverage reporting and badge publishing.
* [docs/](docs/): the org docs linked above, the org ADRs (`adr/`) and the specs and plans for cross-cutting changes (`changes/`).
* [scripts/](scripts/): repo settings audit and apply, the sweep CLI, the repo graph generator, the security scan tooling, their tests, and the agent hooks (`hooks/`).
* [security/](security/): `scan-ledger.json`, the record of each repo's last deep security scan.
* [repos.yaml](repos.yaml): lists every repo, the packages it publishes, its dependencies on other flowscripter repos, and the release order.
