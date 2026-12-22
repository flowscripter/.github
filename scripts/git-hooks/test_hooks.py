#!/usr/bin/env python3
"""Tests for the git hooks in this folder. Each test runs a hook in a temporary repo with stub
tools on PATH, so no network and no real Bun or actionlint are needed.
Run: python3 -I scripts/git-hooks/test_hooks.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
GIT_DIR = os.path.dirname(shutil.which("git"))
ORIGIN = "https://github.com/flowscripter/example-lib.git"
BADGES = """[![version](https://raw.githubusercontent.com/flowscripter/example-lib/badges/version.svg)](https://github.com/flowscripter/example-lib/releases)
[![build](https://github.com/flowscripter/example-lib/actions/workflows/release-bun-library.yml/badge.svg?branch=main)](https://github.com/flowscripter/example-lib/actions/workflows/release-bun-library.yml?query=branch%3Amain+is%3Asuccess)
[![coverage](https://raw.githubusercontent.com/flowscripter/example-lib/badges/coverage.svg)](https://github.com/flowscripter/example-lib/blob/badges/coverage.md)
[![license](https://raw.githubusercontent.com/flowscripter/example-lib/badges/license.svg)](https://github.com/flowscripter/example-lib/blob/main/LICENSE)
"""
README = "# example-lib\n\n" + BADGES + """
> Example library for
> [plugin-api](https://github.com/flowscripter/plugin-api)

## Bun Module Usage

### Use `bun add` in a Project

```bash
# not a heading
```
"""
PACKAGE = {"name": "@flowscripter/example-lib", "description": "Example library for plugin-api",
           "dependencies": {"a": "1.0.0"}}


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.repo = os.path.join(self.tmp, "repo")
        self.bin = os.path.join(self.tmp, "bin")
        os.makedirs(self.bin)
        self.env = {"PATH": self.bin + os.pathsep + GIT_DIR, "HOME": self.tmp, "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_AUTHOR_NAME": "Nick", "GIT_AUTHOR_EMAIL": "nick@example.com",
                    "GIT_COMMITTER_NAME": "Nick", "GIT_COMMITTER_EMAIL": "nick@example.com"}
        self.git("init", "-q", "-b", "main", self.repo, cwd=self.tmp)
        self.git("remote", "add", "origin", ORIGIN)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def git(self, *args, cwd=None):
        subprocess.run(["git", "-c", "core.hooksPath=/dev/null", *args], cwd=cwd or self.repo, env=self.env,
                       check=True, capture_output=True)

    def write(self, path, text, stage=True):
        full = os.path.join(self.repo, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w") as fh:
            fh.write(text if isinstance(text, str) else json.dumps(text))
        if stage:
            self.git("add", "-f", path)

    def commit(self, **files):
        for path, text in files.items():
            self.write(path.replace("__", "/"), text)
        self.git("commit", "-q", "--allow-empty", "-m", "chore: base")

    def stub(self, name, script):
        path = os.path.join(self.bin, name)
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\n" + script + "\n")
        os.chmod(path, 0o755)

    def hook(self, name, *args, stdin=""):
        r = subprocess.run([sys.executable, os.path.join(HERE, name), *args], cwd=self.repo, env=self.env,
                           input=stdin, capture_output=True, text=True)
        return r.returncode, r.stderr

    def assertFails(self, name, rule, *args, **kw):
        code, err = self.hook(name, *args, **kw)
        self.assertEqual(code, 1, err)
        self.assertIn(rule, err)

    def assertPasses(self, name, *args, **kw):
        code, err = self.hook(name, *args, **kw)
        self.assertEqual(code, 0, err)
        return err


class PreCommitTest(HookTest):
    def setUp(self):
        super().setUp()
        self.log = os.path.join(self.tmp, "calls")
        self.stub("bun", f'echo "bun $*" >> {self.log}; case "$*" in *"$FAIL"*) exit 1;; esac')
        self.env["FAIL"] = "nothing-fails"

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as fh:
            return fh.read().splitlines()

    def test_bun_fmt_and_lint_on_staged_sources(self):
        self.commit(**{"bun.lock": "{}"})
        for path in ("index.ts", "src/a.ts", "tests/a.test.ts", "README.md", "scripts/x.ts", "src/b.json"):
            self.write(path, "x\n")
        self.assertPasses("pre-commit")
        self.assertEqual(self.calls(), ["bun fmt --staged",
                                        "bun lint --max-warnings=0 index.ts src/a.ts tests/a.test.ts"])

    def test_bun_lint_skipped_without_staged_sources(self):
        self.commit(**{"bun.lock": "{}"})
        self.write("README.md", "# x\n")
        self.assertPasses("pre-commit")
        self.assertEqual(self.calls(), ["bun fmt --staged"])

    def test_bun_fmt_failure(self):
        self.commit(**{"bun.lock": "{}"})
        self.write("src/a.ts", "x\n")
        self.env["FAIL"] = "fmt"
        self.assertFails("pre-commit", "bun fmt --staged failed")
        self.assertEqual(self.calls(), ["bun fmt --staged"])

    def test_bun_lint_failure(self):
        self.commit(**{"bun.lock": "{}"})
        self.write("src/a.ts", "x\n")
        self.env["FAIL"] = "lint"
        self.assertFails("pre-commit", "bun lint --max-warnings=0 failed")

    def test_bun_missing(self):
        self.commit(**{"bun.lock": "{}"})
        os.remove(os.path.join(self.bin, "bun"))
        self.write("src/a.ts", "x\n")
        self.assertFails("pre-commit", "bun: not found")

    def test_bun_skipped_without_bun_lock(self):
        self.write("src/a.ts", "x\n")
        self.assertPasses("pre-commit")
        self.assertEqual(self.calls(), [])

    def test_bun_deleted_source_not_linted(self):
        self.commit(**{"bun.lock": "{}", "src__a.ts": "x\n"})
        self.git("rm", "-q", "src/a.ts")
        self.assertPasses("pre-commit")
        self.assertEqual(self.calls(), ["bun fmt --staged"])

    def test_non_flowscripter_repo_is_skipped(self):
        self.git("remote", "set-url", "origin", "https://github.com/someone/else.git")
        self.write(".env", "X=1")
        self.assertPasses("pre-commit")

    def test_secret_in_staged_diff(self):
        self.write("src/a.ts", "const k = '" + "AKIA" + "Q" * 16 + "';\n")
        self.assertFails("pre-commit", "secret scan: src/a.ts")
        self.git("rm", "-q", "--cached", "src/a.ts")
        self.write("src/b.ts", "-----BEGIN RSA " + "PRIVATE KEY-----\n")
        self.assertFails("pre-commit", "private key")

    def test_clean_diff_passes(self):
        self.write("src/a.ts", "export const a = 1;\n")
        self.assertPasses("pre-commit")

    def test_forbidden_paths(self):
        for path in (".env", "config/.env.local", "certs/key.pem", "sign.p12", "CLAUDE-SECURITY-2026/report.json"):
            with self.subTest(path=path):
                self.write(path, "x")
                self.assertFails("pre-commit", "never committed: " + path)
                self.git("rm", "-q", "--cached", path)
        self.write(".env.example", "X=")
        self.assertPasses("pre-commit")

    def test_dependency_change_needs_bun_lock(self):
        self.commit(**{"bun.lock": "{}", "package.json": PACKAGE})
        self.write("package.json", dict(PACKAGE, dependencies={"a": "2.0.0"}))
        self.assertFails("pre-commit", "bun.lock: package.json changes dependencies")
        self.write("bun.lock", "{ }")
        self.assertPasses("pre-commit")

    def test_non_dependency_change_needs_no_bun_lock(self):
        self.commit(**{"bun.lock": "{}", "package.json": PACKAGE})
        self.write("package.json", dict(PACKAGE, version="1.2.3"))
        self.assertPasses("pre-commit")

    def test_lock_check_skipped_without_bun_lock(self):
        self.commit(**{"package.json": PACKAGE})
        self.write("package.json", dict(PACKAGE, dependencies={"a": "2.0.0"}))
        self.assertPasses("pre-commit")

    def test_actionlint_failure(self):
        self.stub("actionlint", "cat >/dev/null; echo 'ci.yml:3:5: bad key'; exit 1")
        self.write(".github/workflows/ci.yml", "on: push\n")
        self.assertFails("pre-commit", "actionlint: .github/workflows/ci.yml")

    def test_actionlint_gets_staged_content(self):
        self.stub("actionlint", "grep -q staged || exit 1")
        self.write(".github/workflows/ci.yml", "# staged\n")
        self.write(".github/workflows/ci.yml", "# unstaged\n", stage=False)
        self.assertPasses("pre-commit")

    def test_actionlint_missing_warns(self):
        self.write(".github/workflows/ci.yml", "on: push\n")
        err = self.assertPasses("pre-commit")
        self.assertIn("actionlint: not installed", err)

    def test_machine_account_workflow_warning(self):
        self.stub("actionlint", "exit 0")
        self.env["GIT_COMMITTER_NAME"] = "vectronic-claude"
        self.write(".github/workflows/ci.yml", "on: push\n")
        err = self.assertPasses("pre-commit")
        self.assertIn("machine token can't push", err)

    def test_no_workflow_no_actionlint(self):
        self.stub("actionlint", "exit 1")
        self.write("src/a.ts", "export const a = 1;\n")
        self.assertPasses("pre-commit")

    def test_design_paths(self):
        self.write("design/changes/0001-new-thing/spec.md", "# Spec\n")
        self.write("design/adr/0001-use-bun.md", "# ADR\n")
        self.assertPasses("pre-commit")
        for path in ("design/notes.md", "design/changes/1-x/spec.md", "design/changes/0002-x/notes.md",
                     "design/adr/0002_Use_Bun.md"):
            with self.subTest(path=path):
                self.write(path, "x")
                self.assertFails("pre-commit", "design: " + path + " must be")
                self.git("rm", "-q", "--cached", path)

    def test_design_duplicate_number(self):
        self.commit(**{"design__changes__0001-first__spec.md": "x", "design__adr__0001-first.md": "x"})
        self.write("design/changes/0001-second/spec.md", "x")
        self.assertFails("pre-commit", "design: duplicate number 0001 in design/changes")
        self.git("rm", "-q", "--cached", "design/changes/0001-second/spec.md")
        self.write("design/adr/0001-second.md", "x")
        self.assertFails("pre-commit", "design: duplicate number 0001 in design/adr")
        self.git("rm", "-q", "--cached", "design/adr/0001-second.md")
        self.write("design/changes/0001-first/plan.md", "x")
        self.write("design/adr/0002-second.md", "x")
        self.assertPasses("pre-commit")

    def test_readme_passes(self):
        self.write("package.json", PACKAGE)
        self.write("README.md", README)
        self.assertPasses("pre-commit")

    def test_readme_title_case(self):
        self.write("package.json", PACKAGE)
        self.write("README.md", README + "\n## Running the tests\n")
        self.assertFails("pre-commit", "README: heading is not Title Case: ## Running the tests")

    def test_readme_blockquote(self):
        self.write("package.json", dict(PACKAGE, description="Something else"))
        self.write("README.md", README)
        self.assertFails("pre-commit", "README: the blockquote must equal the manifest description")

    def test_readme_cargo_description(self):
        self.write("Cargo.toml", '[package]\nname = "x"\ndescription = "Example library for plugin-api"\n')
        self.write("README.md", README)
        self.assertPasses("pre-commit")

    def test_readme_badges(self):
        self.write("package.json", PACKAGE)
        self.write("README.md", README.replace(BADGES.splitlines()[2] + "\n", ""))
        self.assertFails("pre-commit", "README: the badge block")

    def test_readme_without_manifest_checks_headings_only(self):
        self.write("README.md", "# .github\n\n## Agentic SDLC Overview\n")
        self.assertPasses("pre-commit")

    def test_readme_check_skipped_when_not_staged(self):
        self.commit(**{"README.md": "# x\n\n## bad heading\n"})
        self.write("src/a.ts", "export const a = 1;\n")
        self.assertPasses("pre-commit")


class CommitMsgTest(HookTest):
    def msg(self, text):
        self.write(".git/COMMIT_EDITMSG", text, stage=False)
        return ".git/COMMIT_EDITMSG"

    def test_conventional_headers(self):
        for header in ("feat: add x", "fix(sweep): y", "feat!: break", "chore(deps)!: bump",
                       "fixup! feat: add x", "Merge branch 'main'", 'Revert "feat: add x"'):
            with self.subTest(header=header):
                self.assertPasses("commit-msg", self.msg("# comment\n" + header + "\n\nbody\n"))

    def test_bad_headers(self):
        for header in ("add x", "feature: add x", "feat:add x", "Feat: add x", "feat(): x"):
            with self.subTest(header=header):
                self.assertFails("commit-msg", "header is not a conventional commit", self.msg(header + "\n"))

    def test_ai_attribution(self):
        for line in ("Co-Authored-By: Claude Opus <noreply@anthropic.com>",
                     "Generated with [Claude Code](https://claude.com/claude-code)",
                     "Claude-Session: https://claude.ai/code/session_1", "\U0001F916 Generated by AI"):
            with self.subTest(line=line):
                self.assertFails("commit-msg", "no AI attribution", self.msg("feat: x\n\n" + line + "\n"))

    def test_mentions_and_comments_are_allowed(self):
        text = "docs: update CLAUDE.md\n\nCo-Authored-By: Nick <n@example.com>\n# Generated with Claude Code\n"
        self.assertPasses("commit-msg", self.msg(text))

    def test_scissors_cuts_the_message(self):
        text = "feat: x\n# ------------------------ >8 ------------------------\nGenerated with Claude Code\n"
        self.assertPasses("commit-msg", self.msg(text))


class PrePushTest(HookTest):
    PUSH = "refs/heads/x 1111111111111111111111111111111111111111 refs/heads/x 0000000000000000000000000000000000000000\n"

    def setUp(self):
        super().setUp()
        self.log = os.path.join(self.tmp, "calls")
        for tool in ("bun", "bunx"):
            self.stub(tool, f'echo "{tool} $*" >> {self.log}; case "$*" in *"$FAIL"*) exit 1;; esac')
        self.env["FAIL"] = "nothing-fails"

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as fh:
            return fh.read().splitlines()

    def test_runs_typecheck_tests_and_typedoc(self):
        self.commit(**{"bun.lock": "{}", "index.ts": "", "tests__a.test.ts": ""})
        self.assertPasses("pre-push", stdin=self.PUSH)
        self.assertEqual(self.calls(), ["bunx tsc --noEmit", "bun test", "bunx typedoc --emit none index.ts"])

    def test_failure_stops_the_push(self):
        self.commit(**{"bun.lock": "{}", "index.ts": "", "tests__a.test.ts": ""})
        self.env["FAIL"] = "test"
        self.assertFails("pre-push", "pre-push: bun test failed", stdin=self.PUSH)
        self.assertEqual(self.calls(), ["bunx tsc --noEmit", "bun test"])

    def test_skips_missing_tests_and_index(self):
        self.commit(**{"bun.lock": "{}"})
        self.assertPasses("pre-push", stdin=self.PUSH)
        self.assertEqual(self.calls(), ["bunx tsc --noEmit"])

    def test_skipped_without_bun_lock(self):
        self.commit(**{"Cargo.toml": "[package]\n"})
        self.assertPasses("pre-push", stdin=self.PUSH)
        self.assertEqual(self.calls(), [])

    def test_delete_only_push_is_skipped(self):
        self.commit(**{"bun.lock": "{}"})
        delete = "(delete) " + "0" * 40 + " refs/heads/x " + "1" * 40 + "\n"
        self.assertPasses("pre-push", stdin=delete)
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main()
