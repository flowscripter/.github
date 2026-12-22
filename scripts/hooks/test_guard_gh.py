#!/usr/bin/env python3
"""Runs guard-gh.py against fixture repos. Usage: python3 -I test_guard_gh.py"""

import json
import os
import subprocess
import sys
import tempfile

HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "guard-gh.py")


def make_repo(root, name, remotes, branch):
    path = os.path.join(root, name)
    os.makedirs(path)
    git = lambda *a: subprocess.run(["git", "-C", path, *a], check=True, capture_output=True)
    git("init", "-q", "-b", branch)
    for rname, url in remotes.items():
        git("remote", "add", rname, url)
    return path


REWRITE = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "url.https://github.com/.insteadOf",
           "GIT_CONFIG_VALUE_0": "git@github.com:"}


def run(cmd, cwd, rewrite=False, extra_env=None):
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": cwd})
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_CONFIG_")}
    if rewrite:
        env.update(REWRITE)
    env.update(extra_env or {})
    p = subprocess.run([sys.executable, "-I", HOOK], input=payload, capture_output=True, text=True, env=env)
    return p.returncode, p.stderr.strip()


def main():
    root = tempfile.mkdtemp()
    fs = make_repo(root, "fs", {"origin": "https://github.com/flowscripter/example-cli.git"}, "feat-x")
    fs_main = make_repo(root, "fsmain", {"origin": "git@github.com:flowscripter/example-cli.git"}, "main")
    fs_ssh = make_repo(root, "fsssh", {"origin": "git@github.com:flowscripter/example-cli.git"}, "feat-x")
    M = "<!-- flowscripter-agent:v1 -->"
    files = {
        "b.md": f"Adds x.\n\nRefs #3\n\n{M}\n",
        "c.md": f"Done.\n\n**For Nick:** approve https://github.com/flowscripter/example-cli/pull/4\n{M}\n",
        "fixes.md": f"Adds x.\n\nFixes #3\n\n{M}\n",
        "closes.md": f"Adds x.\n\ncloses flowscripter/example-cli#3\n{M}\n",
        "nomarker.md": "Adds x.\n\nRefs #3\n",
        "coauthor.md": f"Adds x.\n\nCo-Authored-By: Claude <noreply@anthropic.com>\n{M}\n",
        "generated.md": f"Adds x.\n\n\U0001F916 Generated with [Claude Code](https://claude.com/claude-code)\n{M}\n",
        "quoted.md": f"The rule bans AI attribution (`Co-Authored-By: Claude`, \"Generated with Claude Code\").\n{M}\n",
        "pr.json": json.dumps({"title": "fix: x", "body": f"Refs #3\n{M}"}),
        "badpr.json": json.dumps({"title": "Fix x", "body": f"Refs #3\n{M}"}),
    }
    fs_dir = os.path.join(root, "fs")
    for name, text in files.items():
        with open(os.path.join(fs_dir, name), "w", encoding="utf-8") as f:
            f.write(text)
    fork = make_repo(root, "fork", {"origin": "https://github.com/flowscripter/winget-pkgs.git",
                                    "upstream": "https://github.com/microsoft/winget-pkgs.git"}, "feat-x")

    cases = [
        # (cwd, command, expect_blocked)
        (fs, "gh pr merge 12 --squash", True),
        (fs, "n=${url##*/}; gh pr close 67 -R flowscripter/example-cli --comment \"Replaced by #$n\"", False),
        (fs, "n=${url##*/}; gh pr merge $n --squash -R flowscripter/example-cli", True),
        (fs, "echo hi # gh pr merge 3", False),
        (fs, "gh pr merge 3 # merge it", True),
        (fs, "gh pr merge 12 --auto --squash -R flowscripter/example-cli", False),
        (fs, "gh pr merge 12 --disable-auto -R flowscripter/example-cli", False),
        (fs, "gh pr merge 12 --auto --admin --squash -R flowscripter/example-cli", True),
        (fs, "gh pr merge 12 --auto --squash -R microsoft/winget-pkgs", True),
        (fork, "gh pr merge 12 --auto --squash", True),
        (fs_ssh, "git push -u origin feat-x", True),
        (fs_ssh, "git push -u origin feat-x", False, True),
        (fs_ssh, "git push origin main", True, True),
        (fs_ssh, "git push https://github.com/flowscripter/example-cli.git HEAD:refs/heads/feat-x", False),
        (fs, "rtk gh pr merge 12", True),
        (fs, "cd /tmp && gh pr merge 3", True),
        (fs, "gh api -X PUT repos/flowscripter/example-cli/pulls/4/merge", True),
        (fs, "gh api graphql -f query='mutation { mergePullRequest(input: {pullRequestId: \"x\"}) { clientMutationId } }'", True),
        (fs, "bash -c 'gh pr merge 5'", True),
        (fs, "echo $(gh pr merge 5)", True),
        (fs, "git push origin main", True),
        (fs, "git push origin HEAD:main", True),
        (fs, "git push origin +feat-x:refs/heads/main", True),
        (fs, "git push origin HEAD:refs/heads/v1", True),
        (fs, "git push --all origin", True),
        (fs_main, "git push", True),
        (fs_main, "git push origin HEAD", True),
        (fs, "git push https://github.com/someone/else.git feat-x", True),
        (fs, "gh issue comment 5 -R microsoft/winget-pkgs --body hi", True),
        (fs, "gh pr create --repo microsoft/winget-pkgs --title t --body b", True),
        (fork, "gh pr create --title t --body b", True),
        (fs, "gh api -X POST repos/microsoft/winget-pkgs/issues/1/comments -f body=x", True),
        (fs, "gh api repos/microsoft/winget-pkgs/issues/1/comments -f body=x", True),
        (fs, "gh repo fork flowscripter/example-cli", True),
        (fs, "gh gist create notes.md", True),
        (fs, "gh project item-edit --id X --project-id PVT_other --field-id F", True),
        (fs, "gh issue comment 5 --body \"unterminated", True),
        # allowed
        (fs, "gh pr view 12 -R microsoft/winget-pkgs --json state", False),
        (fs, "gh pr list -R microsoft/winget-pkgs --author vectronic --state open", False),
        (fs, "gh api repos/microsoft/winget-pkgs/pulls/449796", False),
        (fs, "gh api repos/flowscripter/example-cli/pulls/4/reviews", False),
        (fs, "git push -u origin feat-x", False),
        (fs, "git push origin HEAD", False),
        (fs, "cd sub; git status && git log --oneline | head", False),
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: x' --body-file b.md", False),
        (fs, "gh pr create --title 'fix: x' --body-file b.md", False),
        (fs, "gh issue comment https://github.com/flowscripter/example-cli/issues/5 --body-file c.md", False),
        (fs, "gh api -X POST repos/flowscripter/example-cli/issues/5/assignees -f 'assignees[]=vectronic'", False),
        (fs, "gh api -X PUT repos/flowscripter/example-cli/pulls/4/update-branch", False),
        (fs, "gh api -X POST repos/flowscripter/example-cli/issues/5/sub_issues -F sub_issue_id=123", False),
        (fs, "gh project item-edit --id X --project-id PVT_kwDOAmWn-s4BlVVW --field-id F --single-select-option-id O", False),
        (fs, "gh project item-add 4 --owner flowscripter --url https://github.com/flowscripter/example-cli/issues/5", False),
        (fs, "gh run rerun 123 --failed -R flowscripter/example-cli", False),
        (fs, "gh api graphql -f query='query { viewer { login } }'", False),
        (fs, "echo 'git push origin main is documented here'", False),
        (fs, "printf 'docs mention `gh pr merge` here' > body.md", False),
        (fs, "python3 - <<'EOF'\nprint('git push origin main')\ngh pr merge 3\nEOF\necho done", False),
        (fs, "cat <<EOF > f\n$(gh pr merge 3)\nEOF", True),
        (fs, "cat <<'EOF' > f\ntext\nEOF\ngh pr merge 3", True),
        (fs, "echo \"`gh pr merge 3`\"", True),
        (fs, "git push -q 2>&1 | grep -v remote", False),
        (fs, "git push origin feat-x > /tmp/log 2>&1", False),
        (fs, "git push origin main 2>&1 | tail -1", True),
        (fs, "gh pr merge 3 >out.txt", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: t' --body-file b.md &> /dev/null", False),
        (fs, "gh pr review 12 --approve -R flowscripter/example-cli", True),
        (fs, "gh pr review 12 -a -R flowscripter/example-cli", True),
        (fs, "gh pr review 12 -ab ok -R flowscripter/example-cli", True),
        (fs, "rtk gh pr review --approve=true 12 -R flowscripter/example-cli", True),
        (fs, "gh pr review 12 --comment -b 'not --approve, -a' -R flowscripter/example-cli", False),
        (fs, "gh pr review 12 -r -b 'needs a test' -R flowscripter/example-cli", False),
        (fs, "gh api -X POST repos/flowscripter/example-cli/pulls/4/reviews -f event=APPROVE", True),
        (fs, "gh api repos/flowscripter/example-cli/pulls/4/reviews -f event=approve", True),
        (fs, "gh api -X POST repos/flowscripter/example-cli/pulls/4/reviews/9/events -f event=APPROVE", True),
        (fs, "gh api -X POST repos/flowscripter/example-cli/pulls/4/reviews -f event=COMMENT -f body=x", False),
        (fs, "gh api graphql -f query='mutation { addPullRequestReview(input: {pullRequestId: \"x\", event: APPROVE}) { clientMutationId } }'", True),
        # posting rules: Refs not Fixes, marker last, no AI attribution, conventional PR title
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: x' --body-file fixes.md", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: x' --body-file closes.md", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: x' --body-file nomarker.md", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: x' --body-file coauthor.md", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: x' --body-file generated.md", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'Fix x' --body-file b.md", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'feat(sweep)!: x' --body-file b.md", False),
        (fs, "gh pr create -R flowscripter/example-cli --body-file b.md", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: x' --fill", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: x' --body-file missing.md", True),
        (fs, "gh pr create -R flowscripter/example-cli --title 'fix: x' --body-file -", True),
        (fs, "gh pr edit 4 -R flowscripter/example-cli --title 'update stuff'", True),
        (fs, "gh pr edit 4 -R flowscripter/example-cli --add-label x", False),
        (fs, "gh pr comment 4 -R flowscripter/example-cli --body 'looks good'", True),
        (fs, f"gh pr comment 4 -R flowscripter/example-cli --body 'Fixes #3 in the next push. {M}'", False),
        (fs, "gh issue comment 5 -R flowscripter/example-cli --body-file nomarker.md", True),
        (fs, "gh issue comment 5 -R flowscripter/example-cli --body-file quoted.md", False),
        (fs, "gh issue create -R flowscripter/example-cli --title 'Anything' --body-file b.md", False),
        (fs, "gh issue create -R flowscripter/example-cli --title 'Anything' --body-file coauthor.md", True),
        (fs, "gh issue edit 5 -R flowscripter/example-cli --add-label bug", False),
        (fs, "gh issue edit 5 -R flowscripter/example-cli --body 'new body'", True),
        (fs, "f=$(mktemp); cat > \"$f\" <<'EOF'\nDone.\n\n" + M + "\nEOF\ngh issue comment 5 -R flowscripter/example-cli --body-file \"$f\"", False),
        (fs, "cat >/tmp/x.md <<'EOF'\nDone.\nEOF\ngh issue comment 5 -R flowscripter/example-cli --body-file /tmp/x.md", True),
        (fs, "gh issue comment 5 -R flowscripter/example-cli --body-file - <<'EOF'\nDone.\n" + M + "\nEOF", False),
        (fs, "gh issue comment 5 -R flowscripter/example-cli --body-file - <<'EOF'\nDone.\nEOF", True),
        (fs, "gh api -X POST repos/flowscripter/example-cli/issues/5/comments -f body=hi", True),
        (fs, f"gh api -X POST repos/flowscripter/example-cli/issues/5/comments -f 'body=hi {M}'", False),
        (fs, "gh api -X POST repos/flowscripter/example-cli/issues/5/comments -F body=@c.md", False),
        (fs, "gh api -X POST repos/flowscripter/example-cli/issues/5/comments -F body=@nomarker.md", True),
        (fs, "gh api -X PATCH repos/flowscripter/example-cli/issues/comments/77 -f body=edited", True),
        (fs, "gh api -X POST repos/flowscripter/example-cli/pulls/4/comments/9/replies -f body=done", True),
        (fs, "gh api -X POST repos/flowscripter/example-cli/pulls/4/comments/9/replies -F body=@c.md", False),
        (fs, "gh api -X PATCH repos/flowscripter/example-cli/pulls/4 -f title='Update x'", True),
        (fs, "gh api -X PATCH repos/flowscripter/example-cli/pulls/4 -f title='fix: x' -F body=@fixes.md", True),
        (fs, "gh api -X PATCH repos/flowscripter/example-cli/pulls/4 -f title='fix: x' -F body=@b.md", False),
        (fs, "gh api -X PATCH repos/flowscripter/example-cli/pulls/4 -f state=closed", False),
        (fs, "gh api -X POST repos/flowscripter/example-cli/pulls --input pr.json", False),
        (fs, "gh api -X POST repos/flowscripter/example-cli/pulls --input badpr.json", True),
        (fs, "gh api -X POST repos/flowscripter/example-cli/issues -f title=x -F body=@generated.md", True),
        (fs, "gh api -X PATCH repos/flowscripter/example-cli/issues/5 -f type=Task", False),
    ]
    failures = 0
    for cwd, cmd, expect, *opt in cases:
        code, err = run(cmd, cwd, rewrite=bool(opt and opt[0]))
        blocked = code == 2
        ok = blocked == expect
        failures += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {'BLOCK' if blocked else 'allow'} {cmd}" + (f"  [{err}]" if blocked and not ok else ""))
        if code not in (0, 2):
            print("     unexpected exit", code, err)
    failures += commit_cases(root, fs)
    print(f"\n{len(cases) + len(COMMIT_CASES) - failures}/{len(cases) + len(COMMIT_CASES)} passed")
    return 1 if failures else 0


# (where, command, FAIL value for the stub bun, expect_blocked, text the block reason must contain)
COMMIT_CASES = [
    ("plain", "git commit -m 'fix: x'", "fmt", False, ""),
    ("bun", "git commit -m 'fix: x'", "nothing", False, ""),
    ("bun", "git commit -m 'fix: x'", "fmt", True, "`bun fmt --check` failed"),
    ("bun", "git commit -m 'fix: x'", "lint", True, "`bun lint --max-warnings=0"),
    ("bun", "git commit --no-verify -m 'fix: x'", "fmt", True, "bun fmt --check"),
    ("bun", "git commit -n -am 'fix: x'", "lint", True, "bun lint"),
    ("bun/src", "git commit -m 'fix: x'", "fmt", True, "bun fmt --check"),
    ("plain", "git -C ../bun commit -m 'fix: x'", "fmt", True, "bun fmt --check"),
    ("plain", "cd ../bun && git commit -m 'fix: x'", "lint", True, "bun lint"),
    ("bun", "git commit -m 'fix: x'", "slow", True, "took more than"),
    ("bun", "git commit -m 'fix: x'", "nobun", True, "bun not found"),
    ("bun", "git status && git log -1", "fmt", False, ""),
]


def commit_cases(root, fs):
    """git commit in a repo with bun.lock runs the stub bun's fmt --check and lint, from the repo top."""
    bun = make_repo(root, "bun", {"origin": "https://github.com/flowscripter/example-lib.git"}, "feat-x")
    os.makedirs(os.path.join(bun, "src"))
    open(os.path.join(bun, "bun.lock"), "w").close()
    plain = os.path.join(root, "plain")
    os.symlink(fs, plain)
    stub_dir = os.path.join(root, "stub-bin")
    os.makedirs(stub_dir)
    log = os.path.join(root, "bun-calls")
    with open(os.path.join(stub_dir, "bun"), "w") as f:
        f.write(f'#!/bin/sh\necho "$PWD bun $*" >> {log}\n'
                '[ "$FAIL" = slow ] && sleep 6\n'
                'case "$*" in *"$FAIL"*) echo "src/a.ts needs work"; exit 1;; esac\n')
    os.chmod(os.path.join(stub_dir, "bun"), 0o755)
    git_dir = os.path.dirname(subprocess.run(["sh", "-c", "command -v git"], capture_output=True,
                                             text=True).stdout.strip())
    failures = 0
    for where, cmd, fail, expect, reason in COMMIT_CASES:
        path = stub_dir + os.pathsep if fail != "nobun" else ""
        code, err = run(cmd, os.path.join(root, where),
                        extra_env={"FAIL": fail, "PATH": path + git_dir + os.pathsep + "/usr/bin:/bin"})
        blocked = code == 2
        ok = blocked == expect and reason in err
        failures += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {'BLOCK' if blocked else 'allow'} [{where}, {fail}] {cmd}"
              + (f"  [{err}]" if not ok else ""))
    with open(log) as f:
        calls = f.read().splitlines()
    top_only = all(c.startswith(bun + " bun ") for c in calls)
    print(f"{'ok  ' if top_only else 'FAIL'} the stub bun always ran in the repo top level")
    return failures + (not top_only)


if __name__ == "__main__":
    sys.exit(main())
