# Link Markdown Docs to the API Documentation

Refs flowscripter/.github#189

## Problem

Repos that publish API documentation (typedoc on GitHub Pages, or rustdoc on docs.rs) describe their code in `README.md` and `README/*.md`, but the names of classes, interfaces, functions and types in that prose are plain inline code. A reader of `dynamic-plugin-framework/README/key-concepts.md` who sees `NpmjsPluginRepository` has to open the API docs and search for it. The names should be links to the symbol's page, for example `https://flowscripter.github.io/dynamic-plugin-framework/classes/NpmjsPluginRepository.html`, or for a crate a page under `https://docs.rs/<crate>/latest/<crate>/`.

Links are only useful if they stay correct: a renamed or removed symbol must not leave a dead link behind.

## Acceptance criteria

1. In every in-scope repo (see Affected repos), a reference in `README.md` or `README/*.md` prose to a symbol exported by that repo's published API (inline code whose text is the symbol name, such as `` `NpmjsPluginRepository` ``) is a Markdown link to that symbol's page in the repo's hosted API docs. Example: on https://github.com/flowscripter/dynamic-plugin-framework, `NpmjsPluginRepository` in `README.md` and in `README/*.md` links to `https://flowscripter.github.io/dynamic-plugin-framework/classes/NpmjsPluginRepository.html`.
2. For a crate published to crates.io, references to its public Rust items link to the item's page under `https://docs.rs/<crate>/latest/<crate>/`.
3. The links are plain Markdown links with absolute `https://` URLs, so they work when the file is rendered on GitHub, on npmjs.com (where `README.md` ships), and when the Markdown is viewed offline from a clone (opening the target needs network access).
4. (proposed) Every link target opens a page for that symbol, not a 404 or the docs index, in the API docs published from `main` at the time of verification.
5. (proposed) A symbol exported by another flowscripter repo (for example a `dynamic-plugin-framework` class named in `dynamic-cli-framework/README/key-concepts.md`) links to that repo's API docs, not to the current repo's.
6. (proposed) A PR that leaves a linkable symbol reference unlinked, or keeps a link to a symbol that no longer exists in the repo's API (renamed or removed), fails a check on that PR, so links stay correct after the first pass.
7. (proposed) A repo created from a `template-*` repo with API docs gets the check in criterion 6 without a per-repo setup step.

## Non-goals

- Links inside fenced code blocks and Mermaid diagrams (`README/implementation-details.md` has many). GitHub renders neither as links.
- Repos without hosted API docs: the `bun-executable` type (`cli`, `example-cli`, `example-host-application`, `flowscripter-io-cli`, `template-bun-executable`), `docs`, `homebrew-tap`, and `.github` itself.
- Version-pinned links. Links target the latest published docs; the Pages sites keep only the latest release.
- Changing the API docs themselves, their URLs, or typedoc and rustdoc output (no new pages, no anchors added).
- Linking from TSDoc or rustdoc comments, or from `design/` documents.

## Affected repos

The repo graph's package edges don't define this set: each repo links its own README to its own docs. It comes from `scripts/repo-types.json` (`"pages": true` types) and the crates with a docs.rs badge.

- `.github`: the release workflows (`release-bun-library`, `release-bun-rust-library`, `release-bun-wasm-rust-library`, `release-bun-webapp`) generate the typedoc sites the links point to, and the shared `validate-*-pr` workflows are where a check for criterion 6 would run for every repo (ADR 0003, consumed `@v1`). `docs/repository-layout.md` describes the README conventions and would record the linking rule.
- `bun-library` repos with typedoc on Pages, whose README docs name exported symbols: `bun-ffi-loader`, `dynamic-cli-framework`, `dynamic-cli-framework-api`, `dynamic-plugin-framework`, `example-cli-plugin`, `example-plugin`, `example-plugin-api`, `io-gateway-http`, `io-plugin-filesystem`, `io-plugin-http`, `io-plugin-s3`, `pluggable-io-framework`, `pluggable-io-framework-api`, `plugin-api`, `runtime`. The ones with a `README/` folder (`dynamic-cli-framework`, `dynamic-plugin-framework`, `io-gateway-http`, `io-plugin-http`, `io-plugin-s3`, `pluggable-io-framework`) carry most of the references.
- `bun-rust-library` repos: `flowscripter-io-cli-hash-native`, `io-plugin-filesystem-native` (typedoc on Pages), and `template-bun-rust-library` (also a docs.rs crate).
- `bun-wasm-rust-library`: `template-bun-wasm-rust-library` (typedoc on Pages).
- `rust-library`: `template-rust-library` (docs.rs crate, `flowscripter_template_rust_library`).
- `template-bun-library`, `template-bun-webapp`: templates for Pages types, so new repos start with the convention and the check (criterion 7).

Cross-repo links (criterion 5) are where the graph matters: `dynamic-cli-framework`, `dynamic-cli-framework-api`, `plugin-api`, the `io-plugin-*` repos and `pluggable-io-framework` depend on `dynamic-plugin-framework` or `pluggable-io-framework-api` and name their symbols in prose.

## Open questions

1. **How are the links produced and kept correct?** Hand-written links are cheap to add but rot when symbols change. A tool can read typedoc's JSON output (which knows each symbol's kind, so `classes/` vs `interfaces/` vs `functions/`) and rustdoc's output to rewrite inline-code references into links in the committed Markdown, and the same tool in check mode fails a PR whose links are missing or stale. **Recommended:** a shared tool in `.github`, run by the developer (or agent) to rewrite the Markdown, and in check mode in the shared `validate-*-pr` workflows. Links are committed, so GitHub, npm and offline viewing all work without a build step (criterion 3).
2. **What counts as a reference to link?** Linking every inline-code token that matches a symbol name could catch words that aren't meant as API references (for example `Error`, `Plugin`, or a config key named like a type). **Recommended:** link only exact matches of symbols exported from the repo's entry point (`index.ts` or the crate root) and of flowscripter dependencies, link every occurrence, and allow an opt-out per file or per name for false positives.
3. **Cross-repo links:** should a reference to a dependency's symbol link to the dependency's docs (criterion 5), or is linking only the repo's own symbols enough for a first pass? **Recommended:** include it; the docs in `dynamic-cli-framework` and the `io-plugin-*` repos lean heavily on `dynamic-plugin-framework` and `pluggable-io-framework-api` types.
4. **Bun + Rust repos:** `template-bun-rust-library` publishes both typedoc and a docs.rs crate. When a name exists in both, which docs win? **Recommended:** typedoc for README prose about the TypeScript API, docs.rs only in sections about the Rust crate; in practice the TypeScript and Rust names rarely collide, and the opt-out in question 2 handles the rest.
5. **Docs-only gate:** README edits are not docs-only under ADR 0002 (only `design/**`, `.claude/**` and `CLAUDE.md` are), so the PR that adds links in each repo cuts a `docs` patch release and starts cascade bumps. **Recommended:** accept it; `README.md` ships in the npm package, so the release carries the change to npmjs.com. Batch the link changes in one PR per repo to keep it to one release each.

<!-- flowscripter-agent:v1 -->
