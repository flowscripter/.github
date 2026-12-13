# Plan: Link Markdown Docs to the API Documentation

Refs flowscripter/.github#189. Spec: [spec.md](spec.md).

## Assumed Answers to the Spec's Open Questions

Nick approved the spec (#190) without answering its open questions, so this plan uses the recommended answer to each. Please confirm them on this PR, or say which to change:

1. A shared tool in `.github` rewrites the committed Markdown (`--fix`) and checks it in the shared check actions (`--check`).
2. Link only exact matches of exported symbols (the repo's own and its flowscripter dependencies'), every occurrence, with an opt-out per file or per name.
3. Cross-repo links are included.
4. In a repo with both typedoc and a crate, the typedoc page wins when a name exists in both; Rust-only names link to docs.rs. The opt-out handles anything else.
5. README link changes are `docs` commits and cut a patch release in each repo, one PR per repo.

The plan also makes design decisions the spec left open; they are listed in [Decisions Made Here](#decisions-made-here) for the same confirmation.

## Findings From the Code

- **The check actions already build the docs.** `check-bun-source`, `check-bun-rust-source` and `check-bun-wasm-rust-source` run `bunx typedoc index.ts` (output in `docs/`), and `check-rust-source` runs `cargo doc` (output in `target/doc/<crate>/`). The link check can run straight after, against the same output the release workflows publish, with no extra build.
- **typedoc's own navigation file is a complete symbol index.** `docs/assets/navigation.js` holds a base64, zlib-deflated JSON list of `{text, path, kind}` for every top-level symbol, for example `{"text": "NpmjsPluginRepository", "path": "classes/NpmjsPluginRepository.html"}` (checked on 2026-12-10 against a local build of `dynamic-plugin-framework` and the live site). The same file is served at `https://flowscripter.github.io/<repo>/assets/navigation.js`, so one decoder reads both the local build (own symbols) and a dependency's published site (cross-repo symbols), and the paths always match what typedoc actually wrote, including its `classes/`, `interfaces/`, `functions/`, `types/`, `variables/` and `enums/` folders and any case-collision suffixes.
- **rustdoc names its pages by item kind.** Items are `fn.<name>.html`, `struct.<Name>.html`, `trait.`, `enum.`, `type.`, `macro.`, `constant.`, `static.`, `union.` under `target/doc/<crate>/` (modules in subfolders), the same paths docs.rs serves under `https://docs.rs/<crate>/latest/<crate>/`. A dependency crate's items are listed by `https://docs.rs/<crate>/latest/<crate>/all.html`.
- **Crates are published by two types only.** `release-bun-rust-library` runs `cargo publish`, and `release-rust-library` runs `semantic-release-rust publish`. `release-bun-wasm-rust-library` doesn't publish a crate, so the wasm type links to typedoc only. `check-bun-rust-source` has no `cargo doc` step today.
- **`check-bun-source` is also the executable type's check action**, and every executable repo has an `index.ts`, so typedoc runs there too. Executables are a non-goal, so their callers turn the link check off explicitly (see WP1).
- **README edits are not docs-only** under ADR 0002, so the `check` job runs on every README PR and the link check sees it.
- **Changes under `actions/` reach every repo when merged to `main`** (ADR 0003, `update-v1`), with no workflow change in the consumer repos. That gives criterion 7 for free: any repo of a Pages type, including new ones from a template, gets the check from the shared action.
- **Where the references are.** A count of inline-code names in `README.md` and `README/*.md` on 2026-12-10: `dynamic-cli-framework` (116 distinct capitalised names), `pluggable-io-framework-api` (20), `dynamic-plugin-framework` (21), `pluggable-io-framework` (19), `dynamic-cli-framework-api` (17), `io-plugin-filesystem` (11), `io-plugin-filesystem-native` (10), `io-plugin-s3` (10), `io-plugin-http` (8), `io-gateway-http` (5), `bun-ffi-loader` (`loadLibrary`, `LibraryNotFoundError`), `flowscripter-io-cli-hash-native` (`Sha256Hasher`, and the Rust functions `hasher_init`, `hasher_update`, `hasher_final`). `example-cli-plugin`, `example-plugin`, `example-plugin-api`, `plugin-api`, `runtime` and the five templates name no exported symbols in their README docs, so they get no work package; WP1's dry run confirms it.

## Decisions Made Here

- **What the tool treats as a reference:** an inline code span in prose whose whole text equals a symbol name (`` `NpmjsPluginRepository` ``, not `` `NpmjsPluginRepository.search()` `` or `` `Extensions` ``). It skips fenced and indented code blocks (so Mermaid diagrams), HTML blocks and comments, headings, and code spans that are already the text of some other link.
- **Link form:** `` [`Name`](https://flowscripter.github.io/<repo>/classes/Name.html) ``, an absolute URL (criterion 3).
- **Links the tool owns:** a link whose text is a single code span and whose URL starts with `https://flowscripter.github.io/` or `https://docs.rs/flowscripter_`. `--check` fails if such a link's target isn't the current index entry for that name (stale, renamed or removed); `--fix` rewrites it to the new path, or unlinks it when the symbol no longer exists.
- **Lookup order** for a name: the repo's own typedoc, then its own crate, then flowscripter dependencies in the order they appear in `package.json` (`dependencies`, `peerDependencies`, `devDependencies` with the `@flowscripter/` scope, repo name = package name without the scope) and `Cargo.toml` (crates named `flowscripter_*`).
- **Opt-out** lives in the Markdown file itself, so there is no new config file: `<!-- api-doc-links: ignore Name OtherName -->` anywhere in a file skips those names in that file, and `<!-- api-doc-links: ignore-file -->` skips the file.
- **Network:** a dependency's index that returns 404 (the dependency has no Pages site) is skipped. Any other fetch failure is retried three times and then fails the step with the URL, because a check that silently passes would defeat criterion 6.
- **Gate:** the action input `api-doc-links` is `off`, `report` or `gate`. `report` writes the findings to the job summary and passes. `gate` fails the step on `pull_request` runs only; push runs on `main` (the release workflows' `check` job) always report, so a stale link never blocks a release. The default is `report` in WP1 and becomes `gate` in WP14.

## Work Packages

Release order from `repos-graph.py --print` (2026-12-10). The repo packages depend only on WP1, not on each other: a link to an upstream symbol targets the upstream's docs that are already published, so no repo's README change needs another's release first. "Nick-pushed" marks files under `.github/workflows/` that the machine token can't push: the agent commits them on the branch and tells Nick, who pushes it (`rules.md`).

### WP1: `.github` - the link tool, in report mode

- **Repo:** `flowscripter/.github`
- **Changes (agent-pushable):**
  - New `actions/api-doc-links/` composite action with `api_doc_links.py` (Python 3 stdlib, run with `python3 -I`). CLI: `--fix` | `--check` | `--probe`, `--typedoc-dir` (default `docs`), `--rustdoc-dir` (default `target/doc/<crate>` when `Cargo.toml` exists and the dir does), `--repo` (default from `GITHUB_REPOSITORY` or the `origin` remote). It scans `README.md` and `README/*.md`, builds the index described in [Decisions Made Here](#decisions-made-here), and:
    - `--fix` rewrites the files in place and prints a per-file count;
    - `--check` prints each missing or stale link as `file:line: <name> ...` with the fix command, writes the same list as a table to `$GITHUB_STEP_SUMMARY` when set, and exits 1 when there are any;
    - `--probe` requests every owned link's URL and reports any that doesn't return 200 (criterion 4; used by hand in WP14 and by the verify stage, never in CI).
    When neither a typedoc nor a rustdoc index exists locally, it still checks dependency symbols.
  - `action.yml`: input `mode` (`off`, `report`, `gate`, default `report`); runs `--check`, and fails only when `mode` is `gate` and `github.event_name == 'pull_request'`.
  - `check-bun-source`, `check-bun-rust-source`, `check-bun-wasm-rust-source`, `check-rust-source`: add input `api-doc-links` (default `report`) and a final step that calls `api-doc-links` with it, after the docs step. `check-bun-rust-source` also gets `cargo doc --no-deps` before it. `check-bun-wasm-rust-source` passes no rustdoc dir (no crate is published).
  - `README.md`: an "API Doc Links" section with the local command (`bunx typedoc index.ts`, plus `cargo doc --no-deps` for crates, then `python3 -I ~/projects/flowscripter/.github/actions/api-doc-links/api_doc_links.py --fix` from the repo root), the opt-out comments, and the `api-doc-links` input.
  - `docs/repository-layout.md`: under `README.md` and `README/`, the rule that exported symbol names in prose link to the API docs, maintained by the tool.
- **Changes (Nick-pushed):**
  - `.github/workflows/validate-bun-executable-pr.yml` and `release-bun-executable.yml`: pass `api-doc-links: off` to `check-bun-source`.
  - `.github/workflows/test-scripts.yml`: a step `python3 -I actions/api-doc-links/test_api_doc_links.py`.
- **Dry run before marking ready:** run `--check` in a clean clone of each of the 22 in-scope repos (after `bunx typedoc index.ts` and, for crates, `cargo doc --no-deps`) and paste a table of missing and stale counts per repo into the PR. If a repo without a work package below needs changes, say so in the report so the main session can add a sub-issue.
- **Covers:** AC 1, 2, 3, 5 (the mechanism), AC 6 (report only), AC 7.
- **Commit type:** `feat` (`.github` has no package release; the type is for the changelog only).
- **Tests:** `actions/api-doc-links/test_api_doc_links.py` (stdlib `unittest`, no network; fetches go through one function the tests replace): navigation.js decoding (fixture from a real build); rustdoc dir scanning; reference detection (prose, lists, tables; skips fenced and indented code, Mermaid, headings, HTML comments, existing non-owned links); `--fix` output and idempotence (a second run changes nothing); stale link rewritten, removed symbol unlinked; lookup order (own over dependency, typedoc over rustdoc); both opt-out comments; 404 dependency skipped, other fetch errors fail after retries; `--check` exit codes and summary text.
- **Blocked by:** none.

### WP2: `bun-ffi-loader` - link README symbols

- **Repo:** `flowscripter/bun-ffi-loader`
- **Changes:** `README.md` via `--fix` (`loadLibrary`, `LibraryNotFoundError`, `LoadLibraryOptions`, `getLibPath` where named). Review the diff for false positives and add opt-out comments where needed.
- **Covers:** AC 1, 3.
- **Commit type:** `docs` (patch release).
- **Tests:** `--check` passes locally and in the PR's `check` summary.
- **Blocked by:** WP1.

### WP3: `dynamic-plugin-framework` - link README symbols

- **Repo:** `flowscripter/dynamic-plugin-framework`
- **Changes:** `README.md`, `README/key-concepts.md`, `README/implementation-details.md` via `--fix`. Names that aren't exported, such as `HostApplication`, stay plain; check that `Plugin` and `Extension` read sensibly when linked and opt out where they don't.
- **Covers:** AC 1, 3 (the spec's example, `NpmjsPluginRepository`, if the docs name it).
- **Commit type:** `docs`.
- **Tests:** as WP2.
- **Blocked by:** WP1.

### WP4: `dynamic-cli-framework-api` - link README symbols

- **Repo:** `flowscripter/dynamic-cli-framework-api`
- **Changes:** `README.md` via `--fix`, own symbols and `dynamic-plugin-framework` symbols.
- **Covers:** AC 1, 3, 5.
- **Commit type:** `docs`.
- **Tests:** as WP2.
- **Blocked by:** WP1.

### WP5: `dynamic-cli-framework` - link README symbols

- **Repo:** `flowscripter/dynamic-cli-framework`
- **Changes:** `README.md` and `README/*.md` via `--fix`, own symbols and those of `dynamic-cli-framework-api` and `dynamic-plugin-framework`. The largest set (116 names); expect several opt-outs for names that are command or option names rather than types.
- **Covers:** AC 1, 3, 5.
- **Commit type:** `docs`.
- **Tests:** as WP2.
- **Blocked by:** WP1.

### WP6: `flowscripter-io-cli-hash-native` - link README symbols

- **Repo:** `flowscripter/flowscripter-io-cli-hash-native`
- **Changes:** `README.md` via `--fix`: `Sha256Hasher` to typedoc, `hasher_init`, `hasher_update`, `hasher_final` to `https://docs.rs/flowscripter_io_cli_hash_native/latest/flowscripter_io_cli_hash_native/fn.<name>.html`.
- **Covers:** AC 1, 2, 3.
- **Commit type:** `docs`.
- **Tests:** as WP2, and confirm the docs.rs pages exist for the current crate version (`--probe`).
- **Blocked by:** WP1.

### WP7: `pluggable-io-framework-api` - link README symbols

- **Repo:** `flowscripter/pluggable-io-framework-api`
- **Changes:** `README.md` and `README/*.md` (if any) via `--fix`.
- **Covers:** AC 1, 3.
- **Commit type:** `docs`.
- **Tests:** as WP2.
- **Blocked by:** WP1.

### WP8: `io-plugin-filesystem` - link README symbols

- **Repo:** `flowscripter/io-plugin-filesystem`
- **Changes:** `README.md` via `--fix`, own symbols and those of `pluggable-io-framework-api` and `dynamic-plugin-framework`.
- **Covers:** AC 1, 3, 5.
- **Commit type:** `docs`.
- **Tests:** as WP2.
- **Blocked by:** WP1.

### WP9: `pluggable-io-framework` - link README symbols

- **Repo:** `flowscripter/pluggable-io-framework`
- **Changes:** `README.md` and `README/*.md` via `--fix`, own symbols and those of `pluggable-io-framework-api` and `dynamic-plugin-framework`.
- **Covers:** AC 1, 3, 5.
- **Commit type:** `docs`.
- **Tests:** as WP2.
- **Blocked by:** WP1.

### WP10: `io-plugin-http` - link README symbols

- **Repo:** `flowscripter/io-plugin-http`
- **Changes:** `README.md` and `README/*.md` via `--fix`, own and dependency symbols.
- **Covers:** AC 1, 3, 5.
- **Commit type:** `docs`.
- **Tests:** as WP2.
- **Blocked by:** WP1.

### WP11: `io-plugin-s3` - link README symbols

- **Repo:** `flowscripter/io-plugin-s3`
- **Changes:** `README.md` and `README/*.md` via `--fix`, own and dependency symbols.
- **Covers:** AC 1, 3, 5.
- **Commit type:** `docs`.
- **Tests:** as WP2.
- **Blocked by:** WP1.

### WP12: `io-gateway-http` - link README symbols

- **Repo:** `flowscripter/io-gateway-http`
- **Changes:** `README.md` and `README/*.md` via `--fix`, own symbols and those of the `io-plugin-*` repos and `pluggable-io-framework(-api)`.
- **Covers:** AC 1, 3, 5.
- **Commit type:** `docs`.
- **Tests:** as WP2.
- **Blocked by:** WP1.

### WP13: `io-plugin-filesystem-native` - link README symbols

- **Repo:** `flowscripter/io-plugin-filesystem-native`
- **Changes:** `README.md` and `README/*.md` via `--fix`: own typedoc symbols, own crate items (docs.rs) where the README names them, and dependency symbols.
- **Covers:** AC 1, 2, 3, 5.
- **Commit type:** `docs`.
- **Tests:** as WP6.
- **Blocked by:** WP1.

### WP14: `.github` - turn the gate on, ADR

- **Repo:** `flowscripter/.github`
- **Before starting:** run `--check` and `--probe` in a clean clone of every in-scope repo. All must pass with no missing, stale or non-200 links; otherwise stop and report the repo.
- **Changes:**
  - `actions/api-doc-links/action.yml` and the four check actions: the `api-doc-links` default becomes `gate`.
  - `docs/adr/0006-api-doc-links.md`: README symbol names link to the hosted API docs; links are committed and maintained by the shared tool; the check gates PRs only; the lookup order and opt-out.
  - `.claude/CLAUDE.md`: one line on the `api-doc-links` action and the local `--fix` command.
  - `.claude/skills/flowscripter-implement/SKILL.md`: when a change touches exported names or README docs, run `--fix` before pushing; a `[cascade-bump]` that fails the link check (an upstream rename) runs `--fix` in the same PR.
- **Covers:** AC 4, AC 6 (gate), AC 7.
- **Commit type:** `feat`.
- **Tests:** WP1's tests already cover the gate logic. After merge, open a throwaway branch in one in-scope repo (not pushed as a PR) or use the next real PR to confirm the summary shows the check gating.
- **Blocked by:** WP1 to WP13.

## Cross-Repo Testing

- **WP1** can't be tried through `@<branch>` in a consumer without a workflow-file change, so it's tested by its unit tests plus the dry run across all 22 clones. It ships in `report` mode, so nothing it does can fail a PR, and the first real PRs in WP2 to WP13 show the summary in CI.
- **WP2 to WP13** need no unreleased upstream work: own links come from the local typedoc build in the PR, and cross-repo links from the dependencies' published sites. No `next` channel or local override is needed.
- **WP14** flips a default in shared actions; the pre-check run against every clone is its test.

## Cascade

Each repo package cuts one `docs` patch release, and its dependents get the usual bump PRs (`[cascade-bump]`), in release order:

- `bun-ffi-loader` -> `flowscripter-io-cli-hash-native`, `io-plugin-filesystem-native`, `template-bun-rust-library` -> `example-cli-plugin`, `template-bun-executable`.
- `dynamic-plugin-framework` -> `dynamic-cli-framework-api`, `dynamic-cli-framework`, `plugin-api`, `pluggable-io-framework`, `io-plugin-filesystem`, `io-plugin-http`, `io-plugin-s3`, `io-plugin-filesystem-native`, `example-plugin`, `example-host-application`, `example-cli`, `flowscripter-io-cli`; then `runtime` (via `plugin-api`).
- `dynamic-cli-framework-api` -> `dynamic-cli-framework`, `plugin-api`, `example-cli-plugin`, `example-cli`, `flowscripter-io-cli`.
- `dynamic-cli-framework` -> `example-cli`, `example-cli-plugin`, `flowscripter-io-cli`.
- `flowscripter-io-cli-hash-native` -> `flowscripter-io-cli`.
- `pluggable-io-framework-api` -> `io-plugin-filesystem`, `io-plugin-http`, `io-plugin-s3`, `pluggable-io-framework`, `io-gateway-http`, `io-plugin-filesystem-native`, `flowscripter-io-cli`.
- `io-plugin-filesystem` -> `flowscripter-io-cli`, `io-gateway-http`, `io-plugin-filesystem-native`.
- `pluggable-io-framework` -> `flowscripter-io-cli`, `io-gateway-http`, `io-plugin-filesystem-native`.
- `io-plugin-http`, `io-plugin-s3` -> `io-gateway-http`.
- `io-gateway-http`, `io-plugin-filesystem-native`: no flowscripter dependents.

End products: `example-cli` and `flowscripter-io-cli` (released executables), plus `example-host-application`, `runtime` and `io-gateway-http`. The README links are visible on GitHub at merge and on npmjs.com at each repo's own release; the bumps carry no behaviour change and can merge as they come.

## Distillation

- **WP1:** `.github` `README.md` (API Doc Links section), `docs/repository-layout.md` (the linking rule).
- **WP2 to WP13:** none beyond the README links themselves. Where the repo has a `.claude/CLAUDE.md`, add one line pointing to the `--fix` command in `.github`'s README.
- **WP14:** `docs/adr/0006-api-doc-links.md`, `.github` `.claude/CLAUDE.md`, the `flowscripter-implement` skill.

## Risks

- **A rename upstream fails downstream PRs once the gate is on.** After `dynamic-plugin-framework` renames a class, the next PR in every dependent that links to it fails, including bump PRs. That is criterion 6 working as intended, but it puts README fixes into cascade bumps. WP14's skill change makes the bump fixer run `--fix` in the same PR.
- **The check depends on GitHub Pages and docs.rs being reachable.** An outage fails `check` on PRs that name dependency symbols. Retries cover blips; a longer outage needs a re-run.
- **A new own symbol's link 404s until the release.** The check uses the PR's local build, so a README that links a symbol added in the same PR passes, but the page exists only after the release deploys Pages, usually minutes after merge.
- **typedoc's `navigation.js` format is internal.** A typedoc major release could change it. `check-bun-source` runs `bunx typedoc` at latest, so a format change shows up as a decode error in every repo's `check` summary at once; the decoder fails loudly rather than returning an empty index, and the fix is in one place.
