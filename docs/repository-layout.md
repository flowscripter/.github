# Repository Layout

What the top-level files and folders are for in each type of flowscripter repository. The types and their templates are listed in `scripts/repo-types.json`, and each repo starts from `template-<type>`.

## Folders in Every Repo

| Path | What it holds | Committed |
|---|---|---|
| `src/` | source code | yes |
| `tests/` | unit tests | yes |
| `README.md` | what the repo is and how to use it. It also ships in the npm package. | yes |
| `README/` | longer user and developer docs, where a repo needs them, for example `key-concepts.md`, `development.md` and `implementation-details.md` | yes |
| `design/adr/` | architecture decision records for this repo. Org-wide ones are in `flowscripter/.github/docs/adr/`. | yes |
| `design/changes/NNNN-slug/` | the spec and plan for each change made through the agent workflow. It is history: agents read only the change they are working on. | yes |
| `.claude/CLAUDE.md` | agent context for this repo | yes |
| `.claude/skills/` | repo-specific agent skills, if any | yes |
| `.claude/` (anything else) | local agent settings and plans | no |
| `.github/workflows/` | thin callers of the shared workflows in `flowscripter/.github` (`validate-*-pr`, `release-*`, `check-*-dependencies`, `lint-pr-message`) | yes |
| `.github/CODEOWNERS` | `* @vectronic`, so GitHub requests Nick's review on every PR | yes |
| `LICENSE` | licence | yes |

Specs, plans and ADRs live in `design/`, never in `docs/`. `docs/` is generated, gitignored output, and typedoc empties it on every run.

## Description

Each repo has one description, written once and copied word for word to every place that shows it:

| Where | Field |
|---|---|
| `package.json` | `description`, the source for every Bun repo |
| `Cargo.toml` | `description`, the source for a rust-library repo. In a Bun + Rust repo it matches `package.json`. |
| GitHub | the repo's About description |
| `README.md` | the blockquote under the badges |

The description:

- is one sentence fragment of at most about 120 characters, starting with a capital letter and with no full stop at the end
- names another flowscripter repo by its name, for example `API for pluggable-io-framework`, never by URL. In the README blockquote the name is a link to the repo, and that link is the only difference allowed.
- says what the package is, not its state. "Work in progress" and similar notes go in a paragraph of their own under the blockquote.

`.github`, `docs`, `homebrew-tap` and `winget-pkgs` have no package manifest, so their GitHub description is the source.

## README.md

Every repo's `README.md` follows its template's README, in this order:

1. `# <repo name>`
2. The badge block, one badge per line, in this order: version, build, coverage, docs (only for the types with `"pages": true` in `scripts/repo-types.json`), rust doc (only for crates published to crates.io), license. The coverage badge appears even when there are no tests, and then shows `n/a`. The block to copy is under [Badge Block](#badge-block).
3. The description as a blockquote, then any status note.
4. The sections of the repo's template, with the template's headings, for example `## Bun Module Usage`, `## Development`, `## Documentation`, `## Design Records` and `## License`. A repo may add sections of its own between them. `## Template Usage` appears only in the `template-*` repos.

### Badge Block

Replace `<repo>` and `<release>` (the repo's `release-<type>.yml`). Keep the docs line only for Pages types, and add the rust doc line (`https://img.shields.io/docsrs/<crate>`, linking `https://docs.rs/<crate>`) only for crates published to crates.io.

```markdown
[![version](https://raw.githubusercontent.com/flowscripter/<repo>/badges/version.svg)](https://github.com/flowscripter/<repo>/releases)
[![build](https://github.com/flowscripter/<repo>/actions/workflows/<release>/badge.svg?branch=main)](https://github.com/flowscripter/<repo>/actions/workflows/<release>?query=branch%3Amain+is%3Asuccess)
[![coverage](https://raw.githubusercontent.com/flowscripter/<repo>/badges/coverage.svg)](https://github.com/flowscripter/<repo>/blob/badges/coverage.md)
[![docs](https://raw.githubusercontent.com/flowscripter/<repo>/badges/docs.svg)](https://flowscripter.github.io/<repo>/index.html)
[![license](https://raw.githubusercontent.com/flowscripter/<repo>/badges/license.svg)](https://github.com/flowscripter/<repo>/blob/main/LICENSE)
```

The build badge links to the successful runs of the release workflow on `main`. The coverage badge links to `coverage.md` on the `badges` branch, which the release run writes with the figure, the version and a link to that run.

Longer user and developer docs go in `README/` and are linked from `## Documentation`. `## Design Records` links `design/adr/` and `design/changes/`.

In the types with hosted API docs (`"pages": true`, and crates published to crates.io), an exported symbol name written as inline code in `README.md` or `README/*.md` prose links to its page in the API docs, its own repo's or a flowscripter dependency's. The links are maintained by `actions/api-doc-links` (`--fix`), not by hand; see [API Doc Links](../README.md#api-doc-links).

## Bun Repos

Shared by the bun-library, bun-executable, bun-webapp, bun-rust-library and bun-wasm-rust-library types.

| Path | What it holds | Committed |
|---|---|---|
| `index.ts` | the package entry point. Bun consumers import it directly, through the `bun` export condition. | yes |
| `package.json`, `bun.lock` | the package manifest and lockfile | yes |
| `tsconfig.json` | the type-check configuration | yes |
| `tsconfig.build.json` | the build configuration (`bun run build`, which runs `tsc -p tsconfig.build.json`) | yes |
| `dist/` | build output: `.js` and `.d.ts` files for non-bun consumers. It is published in the npm package (`files`). | no |
| `docs/` | typedoc API docs, generated by the release workflow and published to GitHub Pages | no |
| `coverage/`, `node_modules/`, `out/` | coverage reports, installed packages, scratch output | no |

A bun-library, bun-executable or bun-webapp repo opts into browser tests by defining a `test:browser` script in `package.json`. `run-bun-tests` and `run-bun-webapp-tests` then install Playwright's Chromium and Firefox and run `bun run test:browser`, on the Linux x64 runner only.

### Bun Executable

| Path | What it holds | Committed |
|---|---|---|
| `functional_tests/` | Python Behave tests that run the compiled executable. `pip-requirements.txt` lists their dependencies. | yes |
| `functional_tests/executable` | the executable those tests run, compiled with `bun build index.ts --compile` | no |
| `script/install.sh` | the install script for the released binaries | yes |

Releases compile one executable per platform. The release workflow signs them, attaches them to the GitHub release, and updates the Homebrew tap and winget.

### Bun Webapp

| Path | What it holds | Committed |
|---|---|---|
| `html/index.html` | the page that `build.ts` bundles | yes |
| `build.ts` | the bundler script (`bun run build`) | yes |
| `dist/` | the bundled site, which the release workflow publishes to GitHub Pages | no |
| `functional_tests/` | Python Behave tests driven through Firefox and geckodriver | yes |

### Bun + Rust Library (FFI)

| Path | What it holds | Committed |
|---|---|---|
| `Cargo.toml`, `Cargo.lock` | the Rust crate that builds the native library | yes |
| `target/` | Cargo build output | no |

The release workflow builds the native library for each platform and attaches it to the GitHub release, and `package.json`'s `ffiLibBaseUri` points at those downloads.

### Bun + Rust WASM Library

| Path | What it holds | Committed |
|---|---|---|
| `Cargo.toml`, `Cargo.lock` | the Rust crate compiled to WebAssembly | yes |
| `pkg/` | wasm-pack output, copied into `dist/pkg/` by `bun run build` | no |
| `target/` | Cargo build output | no |

## Rust Library

| Path | What it holds | Committed |
|---|---|---|
| `Cargo.toml`, `Cargo.lock` | the crate manifest and lockfile. The release workflow publishes it to crates.io. | yes |
| `target/` | Cargo build output | no |

## Special Repos

- **`.github`:** the shared workflows (`.github/workflows/`) and composite actions (`actions/`), the org issue forms (`.github/ISSUE_TEMPLATE/`), scripts and hooks (`scripts/`), and the org docs and ADRs (`docs/`). It has no generated docs, so it keeps its own ADRs and cross-cutting changes in `docs/`, not `design/`. Its agent skills are in `.claude/skills/`.
- **`homebrew-tap`:** Homebrew formulas, updated directly by the bun-executable release workflow.
