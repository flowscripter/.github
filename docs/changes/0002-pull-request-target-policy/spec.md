# Keep PR Title Checks Running After the pull_request_target Default Policy

Refs flowscripter/.github#82

## Problem

From 2026-12-02 GitHub blocks workflows triggered by `pull_request_target` in public repositories unless an Actions policy allows the event. The block is by event: it applies even though our workflow never checks out PR code. Until then, runs log a "Workflow execution policy warning (evaluate mode)".

`lint-pr-message.yml` runs on `pull_request_target` in 28 repos: `.github` (the reusable workflow and its own trigger), the `workflow-templates/lint-pr-message.yml` starter, and the caller copied into every other repo. Its `lint` job is the required check `call-lint-pr-message / lint`. If the event is blocked, the check never reports and no PR can merge. No other workflow in the org uses `pull_request_target`.

There are two fixes:

- **Org Actions policy**: an org owner adds a policy that allows `pull_request_target`. No workflow files change.
- **Workflow change**: switch the trigger to `pull_request` in the reusable workflow, the template and all 27 callers. GitHub recommends this when no secrets are needed, and these jobs need only a read token. The trade-off is that `pull_request` runs the workflow file from the PR itself, so a PR could edit its own caller to weaken the check. With `pull_request_target`, the workflow always comes from the base branch.

Both fixes need Nick. The agent's token can't change org settings or push to `.github/workflows/` (ADR 0001).

## Acceptance criteria

1. A `lint-pr-message` run on a PR opened after the change, in any of the 28 repos, logs no "Workflow execution policy warning".
2. After 2026-12-02, the required check `call-lint-pr-message / lint` still runs and reports on new PRs in every affected repo, both from same-repo branches and from forks.
3. A PR whose title isn't in conventional-commit format still fails `call-lint-pr-message / lint`. The `agent-config` job still fails a PR that changes disallowed agent-config paths.
4. A repo created from a `template-*` repo, or from `workflow-templates/lint-pr-message.yml`, gets criteria 1-3 without any per-repo settings step.
5. The policy route is recorded in `.github/.claude/CLAUDE.md` (the PR title lint bullet) and in org ADR 0004.
6. `repo-settings.py audit` reports a finding for a workflow other than `.github/workflows/lint-pr-message.yml` that triggers on `pull_request_target`, and none for the current org.

## Non-goals

- Changing what the PR title lint or the `agent-config` check enforces.
- Renaming the required check, or changing rulesets.
- Repos without `lint-pr-message.yml` (`docs`, `homebrew-tap`, `winget-pkgs`).

## Affected repos

The repo graph lists no package edges for `.github`. Consumers use it through `@v1` workflow refs (ADR 0003), not packages, so the affected set comes from a search of the org for `pull_request_target`:

- `.github`: owns the reusable `lint-pr-message.yml`, which also triggers on `pull_request_target` for its own PRs, and the `workflow-templates/lint-pr-message.yml` starter.
- Policy route: the org's Actions settings only. No repo changes, apart from the docs in `.github`.
- Workflow route: the caller `.github/workflows/lint-pr-message.yml` in each of these 27 repos: bun-ffi-loader, cli, dynamic-cli-framework, dynamic-cli-framework-api, dynamic-plugin-framework, example-cli, example-cli-plugin, example-host-application, example-plugin, example-plugin-api, flowscripter-io-cli, flowscripter-io-cli-hash-native, io-gateway-http, io-plugin-filesystem, io-plugin-filesystem-native, io-plugin-http, io-plugin-s3, pluggable-io-framework, pluggable-io-framework-api, plugin-api, runtime, template-bun-executable, template-bun-library, template-bun-rust-library, template-bun-wasm-rust-library, template-bun-webapp, template-rust-library. Nick would push all 27.

## Decisions

Decided with Nick in session on 2026-11-28.

1. **Policy route.** `pull_request_target` stays. With `pull_request`, a PR could edit its own caller to replace both jobs with no-ops under the same job names, and the required checks would still pass. The workflow is safe under `pull_request_target` as GitHub's guidance defines it:
   - `lint` reads only the PR title, through the API.
   - `agent-config` fetches the PR head without file contents and lists changed file names (`git diff --name-only`). The PR's files are data and nothing from the PR runs.
   - PR-controlled values reach `run:` only through `env:`.
   - The token is `contents: read` (capped by each caller) and isn't persisted to disk.
   - No cache is used.
2. **The policy (done by Nick).** An org Actions policy `pull_request_target` (id 18084, active):
   - repositories: `~ALL`
   - workflow path: `.github/workflows/lint-pr-message.yml`
   - rule: `restrict_action_events` with allowed events `pull_request_target`
   - no bypass actors

   The path matches each repo's own caller, which is the workflow the event starts. Repos created from the templates get the same path. A `pull_request_target` workflow under any other name stays blocked after 2026-12-02. "Restrict actors" and "Require lockfile" are not used: restricting actors would stop the required check reporting on fork PRs.
3. **Warning check (criterion 1).** Neither the job logs nor the run and check-run annotations available through the API have ever carried the warning, even for runs from before the policy, so it can only be checked on the run page. Nick checks it on the runs from 2026-11-28 13:02 UTC on example-cli#139 and .github#83. If the warning remains, fall back to the workflow route before 2026-12-02.
4. **Backstop.** `repo-settings.py audit` fails when any workflow other than `.github/workflows/lint-pr-message.yml` triggers on `pull_request_target`. That covers an unsafe workflow added under another name before anyone notices that it is blocked.
5. **Follow-up, separate and low priority.** Remove `secrets: inherit` from the 28 callers and the template, since the reusable workflow uses only `GITHUB_TOKEN`. This needs Nick to push the workflow changes. It is a separate Task issue, not part of this change.
6. **Records.** A new org ADR 0004 records the policy route and its safety conditions. Any future change to `lint-pr-message.yml` must keep PR code as data. The PR title lint bullet in `.claude/CLAUDE.md` gets the same rule.
