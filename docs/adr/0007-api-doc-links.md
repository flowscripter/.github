# 0007: README Symbol Names Link to the Hosted API Docs

- **Status:** Accepted
- **Date:** 2026-12-20

## Context

README docs name exported classes, functions and types as inline code, but readers on GitHub and npmjs.com had no way to reach the symbol's API page from them. Hand-written links go stale when a symbol is renamed or moved, in the repo itself or in a flowscripter dependency (change 0003, `docs/changes/0003-api-doc-links/`).

## Decision

- In the repos with hosted API docs, an exported symbol name written as inline code in `README.md` or `README/*.md` prose is a Markdown link to its page: typedoc on `https://flowscripter.github.io/<repo>/`, or docs.rs for a crate. The links are committed with absolute URLs.
- The links are maintained by the shared tool `actions/api-doc-links/api_doc_links.py` (`--fix`), not by hand.
- A name is looked up in the repo's own typedoc build, then its own rustdoc build, then the published docs of its `@flowscripter/*` dependencies and `flowscripter_*` crates, in that order.
- A file opts out of names with `<!-- api-doc-links: ignore Name OtherName -->`, or entirely with `<!-- api-doc-links: ignore-file -->`.
- Every `check-*-source` action runs `--check`, and its `api-doc-links` input defaults to `gate`: a missing or stale link fails `pull_request` runs. Push and release runs only report it in the job summary. A repo sets the input to `report` or `off` in its caller's `with:` block.

## Consequences

- README links work on GitHub, npmjs.com and offline, and a rename can't leave a stale link on `main`.
- An upstream rename fails the next PR in each dependent that links the symbol, including dependency bump PRs; that PR runs `--fix`.
- PR checks depend on GitHub Pages and docs.rs being reachable for dependency symbols; a long outage needs a re-run.
- The typedoc index is read from `navigation.js`, an internal format; a typedoc change to it fails every repo's check at once, and the fix is in the one tool.
