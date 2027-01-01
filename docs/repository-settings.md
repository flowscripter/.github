# Repository Settings

Every non-archived repository in the org follows the same settings:

* squash merge only
* auto-merge on
* branches deleted on merge
* wiki off, and repository projects off except in `.github` (the org project board is the only board)
* Dependabot alerts on
* Dependabot security updates off: dependency updates come from the shared update workflows. Reading the setting needs administration read, and `scripts/security-audit.py alerts` fails when it is on.
* immutable releases on, so a published release's assets and tag can't change (the release workflows that upload assets publish the release only after the last upload; ADR 0009). Reading the setting needs administration read.
* GitHub Pages on, built from GitHub Actions, for the types whose release workflow deploys the docs site (`"pages": true` in `scripts/repo-types.json`: bun-library, bun-rust-library, bun-wasm-rust-library and bun-webapp)
* a `badges` branch, which holds the README badges. The release workflow's `badges` job force-pushes it after each release. Without it the README badges are broken images.
* a `main` ruleset that requires a pull request with one approval (dismissed when later commits change the PR's diff, but kept when the branch is updated from `main`), linear history, no deletion or force-push, and strict status checks for the project type. Org owners can always bypass it. Release workflows rely on that: they push the version commit to `main` with `PUSH_TO_MAIN_TOKEN`, which belongs to an org owner. It also lets Nick merge his own PRs. `vectronic-claude` has the write role, not owner, so its PRs need Nick's approval.
* the GitHub description equal to the description in `package.json`, or `Cargo.toml` for a rust-library repo (see [Description](repository-layout.md#description))
* the `agent-config` check (part of `lint-pr-message`), which fails a PR that adds agent configuration other than `CLAUDE.md` and `.claude/skills/`, or that changes agent instructions when it was not opened by `vectronic` or `vectronic-claude`.

Third-party actions in the shared workflows and actions are pinned to commit SHAs, and Dependabot keeps the pins current. Dependency-update PRs are opened by `vectronic-claude` with auto-merge on, so they merge once Nick approves them. A Bun update that changes only `@flowscripter/*` packages in `package.json` and `bun.lock`, or a Cargo update that changes only flowscripter crates already in `Cargo.lock`, is approved by the workflow itself (`actions/approve-flowscripter-updates`), so it merges as soon as its checks pass. The job that installs and tests the updated dependencies has no write token; a separate job that runs no dependency code opens the PR and approves the exact commit it checked (ADR 0005). This needs the org setting "Allow GitHub Actions to create and approve pull requests". An update that changes only dev dependencies is titled `build(deps-dev): update dev dependencies`, which doesn't release; any other is `chore: update dependencies`, which releases a patch (ADR 0006).

The type of an existing repo is inferred from the `validate-*-pr` workflow it calls. `scripts/repo-types.json` holds the required checks for each repository type:

* bun-library
* bun-executable
* bun-webapp
* rust-library
* bun-rust-library
* bun-wasm-rust-library

`apply` sets the required checks to exactly that list and removes any others, and `audit` reports any other required check as drift.

## Scheduled Audit

`repo-settings.py` is used to ensure consistency of repo settings:

```bash
python3 scripts/repo-settings.py audit [--repo NAME] [--json]
python3 scripts/repo-settings.py apply REPO [--type TYPE] [--dry-run]
python3 scripts/repo-settings.py apply --all [--dry-run]
python3 scripts/repo-settings.py new NAME TYPE [--private] [--dry-run]
```

`audit` is read-only and exits 1 when anything has drifted. It also reports workflows disabled by inactivity.

`apply` and `new` change settings, so they need a repository admin: run them with `gh` logged in as yourself.

`new` creates the repo from `template-TYPE` and then applies the settings.

Where the `badges` branch is missing, `apply` and `new` publish placeholder badges: the latest release (or `unreleased`), coverage `n/a`, the license and, for Pages types, docs. The next release replaces them with the real values.

`audit` reports a GitHub description that differs from the manifest's, and `apply` sets it from the manifest. Secrets live at org level, so nothing is added per repo.

The `audit-repo-settings` workflow runs the audit every Monday. A failing run is the signal that something has drifted.

It needs an org secret `AUDIT_REPO_TOKEN`: a fine-grained personal access token with the flowscripter org as resource owner, access to all repositories, and read-only permissions for Administration, Actions, Contents, Metadata and Pages. Dependabot alerts, Code scanning alerts and Secret scanning alerts (all read) are needed as well.

One setting can't be audited or applied, because GitHub has no API for it: the repository home page should not include Packages (Settings -> General -> "Include in the home page"). Set it by hand when creating a repo.

## Exceptions

`homebrew-tap` is skipped on purpose: the `release-bun-executable` workflow checks it out with `PUSH_TO_MAIN_TOKEN` and pushes the formula update straight to its default branch, with no pull request. A ruleset requiring pull requests or status checks would block that push, and it has no CI of its own to require.

## Restricted Refs

Some refs are pushed only by automation running with `PUSH_TO_MAIN_TOKEN`, which belongs to an org owner. `restricted_refs` in `scripts/repo-types.json` gives each one a ruleset that blocks updates, deletion and force pushes for everyone except org owners:

* `.github` branch `v1`, which every repo's workflows load from and `update-v1` moves forward
* `.github` tags (there are none, and a tag named `v1` would be confused with the branch)
* `homebrew-tap` default branch, which `release-bun-executable` updates

`apply` creates these rulesets, including for `homebrew-tap`, which is otherwise skipped, and `audit` checks them. An org owner can still roll `v1` back with `git push origin <good-sha>:v1 --force`.

`winget-pkgs` is a fork and is ignored.

These exceptions and the `.github` repo's own checks are in `scripts/repo-types.json`.
