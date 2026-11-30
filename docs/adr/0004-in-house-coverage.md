# 0004: In-House Coverage Reporting Instead of Codecov

- **Status:** Accepted
- **Date:** 2026-11-30

## Context

Coverage was uploaded to Codecov, whose `codecov/patch` and `codecov/project` statuses were required checks. Repos without tests never got a status, which blocked their PRs, and `example-cli` failed by design, so its failures were waived by hand. Codecov also needed an org secret and a third-party app, and served the README coverage badge. The change is specified in [docs/changes/0001-in-house-coverage](../changes/0001-in-house-coverage/).

## Decision

- Codecov is removed: no upload, no required codecov checks, no `CODECOV_TOKEN`.
- Each `check-*-source` action ends with `actions/coverage-report`, a stdlib Python script that reads lcov (Bun's `coverage/lcov.info`, grcov's `coverage.lcov`, or both merged for the WASM type), and writes total and patch coverage to the job summary. Patch coverage is the share of coverable lines added in the PR's merge commit (`HEAD^1..HEAD`) that are hit.
- Coverage is line coverage only (`LF`, `LH`, `DA`). Branch and function records are ignored.
- Thresholds are inputs of the shared `validate-*-pr.yml` workflows: `coverage-total-min` and `coverage-patch-min` (default 80) and `coverage-gate` (default `true`). A repo below the default sets its own in its caller workflow's `with:` block.
- No coverage data (no tests or no lcov) passes and shows `n/a`.
- Release runs report coverage with the gate off, so raising a threshold never blocks releasing code that already passed its PR.
- Badges (version, coverage, license, and docs for Pages types) are SVGs written by `actions/publish-badges` and force-pushed as a single commit to each repo's orphan `badges` branch by the release workflow's `badges` job. The build badge is GitHub's workflow badge.

## Consequences

- No third-party service or secret is involved, and PR coverage results stay in the job summary, with no token in the check job.
- A threshold change is a workflow-file change in the repo, which only Nick can push.
- Templates use the default, so a new repo starts at 80%; a template that lowered its threshold would pass it to every repo made from it.
- Badges can lag a release by up to five minutes (raw.githubusercontent.com caching).
- There is no coverage history or trend view.
