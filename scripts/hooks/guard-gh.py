#!/usr/bin/env python3
"""PreToolUse guard for Bash calls made by the flowscripter agents.

Blocks (exit 2, reason on stderr, which Claude sees):
  1. merging a PR: `gh pr merge` (including --auto), `gh api .../pulls/N/merge`,
     GraphQL mergePullRequest / enablePullRequestAutoMerge
  2. `git push` to a protected branch (main, master), or with --all / --mirror
  3. approving a PR: `gh pr review --approve`, `gh api .../pulls/N/reviews` with event=APPROVE,
     GraphQL addPullRequestReview (not on the mutation allowlist)
  4. GitHub writes (gh write subcommands, non-GET `gh api`, `git push`) whose
     target owner is not flowscripter, or cannot be worked out
  5. posts that break the posting rules in .claude/skills/flowscripter-sweep/rules.md:
     `gh pr create|edit|comment`, `gh issue create|comment|edit` and the matching `gh api`
     writes to issues, issue comments, pulls and PR review comments. See check_post().
  6. `git commit` in a bun repo (bun.lock at the top level) unless `bun fmt --check` and
     `bun lint --max-warnings=0` pass on the working tree. See check_commit().

Reads are never blocked. Nick's own `! <cmd>` lines don't go through hooks.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys

OWNER = "flowscripter"
PROJECT_ID = "PVT_kwDOAmWn-s4BlVVW"
PROTECTED = {"main", "master", "v1"}
SEPARATORS = {";", "&&", "||", "|", "&", "\n", "(", ")", "|&"}
PREFIXES = {"rtk", "env", "command", "nohup", "time", "exec"}
COMMIT_CHECKS = (["bun", "fmt", "--check"],
                 ["bun", "lint", "--max-warnings=0", "--no-error-on-unmatched-pattern", "index.ts", "src/", "tests/"])
# Each check gets this long; both together stay under the hook's own 10 s timeout in settings.json.
COMMIT_CHECK_TIMEOUT = 4
SHELLS = {"bash", "sh", "zsh"}

GH_WRITES = {
    "issue": {"create", "comment", "edit", "close", "reopen", "delete", "transfer",
              "pin", "unpin", "lock", "unlock", "develop"},
    "pr": {"create", "comment", "edit", "close", "reopen", "ready", "review",
           "merge", "update-branch", "lock", "unlock"},
    "release": {"create", "edit", "delete", "delete-asset", "upload"},
    "repo": {"create", "edit", "delete", "fork", "rename", "archive", "unarchive",
             "sync", "set-default", "deploy-key"},
    "label": {"create", "edit", "delete", "clone"},
    "run": {"rerun", "cancel", "delete"},
    "workflow": {"run", "enable", "disable"},
    "secret": {"set", "delete"},
    "variable": {"set", "delete"},
    "cache": {"delete"},
    "ruleset": set(),
    "project": {"create", "edit", "delete", "close", "copy", "link", "unlink",
                "mark-template", "field-create", "field-delete", "item-add",
                "item-archive", "item-create", "item-delete", "item-edit"},
    "gist": {"create", "edit", "delete", "clone", "rename"},
}
GRAPHQL_MUTATION_ALLOW = {
    "updateProjectV2ItemFieldValue", "addProjectV2ItemById",
    "addSubIssue", "removeSubIssue", "reprioritizeSubIssue",
    "addBlockedBy", "removeBlockedBy",
}


MARKER = "<!-- flowscripter-agent:v1 -->"
# Same types as lint-pr-message (amannn/action-semantic-pull-request defaults).
CONVENTIONAL = re.compile(r"^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([^()]+\))?!?: \S")
CLOSING = re.compile(r"(?i)\b(close[sd]?|fix(e[sd])?|resolve[sd]?):?\s+"
                     r"([\w.-]+/[\w.-]+#\d+|#\d+|https://github\.com/[\w.-]+/[\w.-]+/issues/\d+)")
# Attribution lines, not prose that mentions them, so the rules themselves can be quoted mid-sentence.
ATTRIBUTION = re.compile(r"(?im)^[^\w\n]*(co-authored-by:.*\b(claude|anthropic)\b|generated (with|by) \[?claude"
                         r"|claude-session:|https://claude\.ai/code/session_)|noreply@anthropic\.com")
POST_FLAGS = {"title": ("-t", "--title"), "body": ("-b", "--body"), "body_file": ("-F", "--body-file")}


class Blocked(Exception):
    pass


# Heredoc bodies of the command being checked: (head line, body). A body file or stdin written by a heredoc
# in the same command doesn't exist yet when the hook runs, so the guard reads the heredoc instead.
HEREDOCS = []


def run_git(cwd, *args):
    try:
        out = subprocess.run(["git", "-C", cwd, *args], capture_output=True,
                             text=True, timeout=5)
        return out.stdout.strip() if out.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def owner_of(spec):
    """Owner from 'owner/repo', 'HOST/owner/repo', a github URL or a git remote URL."""
    s = re.sub(r"^(https?://|ssh://)?(git@)?", "", spec)
    s = re.sub(r"^github\.com[:/]", "", s)
    parts = [p for p in s.split("/") if p]
    return parts[0].lower() if len(parts) >= 2 else None


def remote_owners(cwd):
    names = run_git(cwd, "remote").split()
    return {owner_of(run_git(cwd, "remote", "get-url", "--push", n)) for n in names}


REDIRECT = re.compile(r"^\d*(>>?|<|>\|)$")
REDIRECT_JOINED = re.compile(r"^\d*(>>?|<)\S")


def drop_redirections(argv):
    out, skip = [], False
    for a in argv:
        if skip:
            skip = False
        elif REDIRECT.match(a):
            skip = True
        elif not REDIRECT_JOINED.match(a):
            out.append(a)
    return out


def split_commands(command):
    command = re.sub(r"\d*>&\d*-?|&>>?", " > ", command)
    lex = shlex.shlex(command, posix=True, punctuation_chars=";&|()\n")
    lex.whitespace = " \t\r"
    lex.whitespace_split = True
    # Bash only starts a comment with # at the start of a word, so ${x##*/} or #123 must stay text.
    # A real comment is then just extra words after the command, which the checks ignore.
    lex.commenters = ""
    cmds, cur = [], []
    for tok in lex:
        if tok in SEPARATORS or set(tok) <= set(";&|()\n"):
            if cur:
                cmds.append(cur)
            cur = []
        else:
            cur.append(tok)
    if cur:
        cmds.append(cur)
    return cmds


def strip_prefixes(argv):
    while argv:
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", argv[0]) or argv[0] in PREFIXES:
            argv = argv[1:]
        elif argv[0] == "timeout" and len(argv) > 1:
            argv = argv[2:]
        else:
            break
    return argv


def opt(argv, *names):
    for i, a in enumerate(argv):
        for n in names:
            if a == n and i + 1 < len(argv):
                return argv[i + 1]
            if n.startswith("--") and a.startswith(n + "="):
                return a.split("=", 1)[1]
    return None


def check_commit(cwd):
    """In a bun repo (bun.lock at the top level), the working tree must pass bun fmt and bun lint.
    Runs whatever the commit's flags, so --no-verify doesn't skip it."""
    top = run_git(cwd, "rev-parse", "--show-toplevel")
    if not top or not os.path.exists(os.path.join(top, "bun.lock")):
        return
    if not shutil.which("bun"):
        raise Blocked("git commit in a bun repo: bun not found; bun fmt and bun lint must pass before every commit")
    for cmd in COMMIT_CHECKS:
        try:
            r = subprocess.run(cmd, cwd=top, capture_output=True, text=True, timeout=COMMIT_CHECK_TIMEOUT)
        except subprocess.TimeoutExpired:
            raise Blocked(f"git commit in a bun repo: `{' '.join(cmd)}` took more than {COMMIT_CHECK_TIMEOUT}s; "
                          "run it yourself, fix what it reports, then commit")
        if r.returncode:
            tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-15:])
            raise Blocked(f"git commit in a bun repo: `{' '.join(cmd)}` failed; run `bun fmt` and "
                          f"`bun lint --fix`, fix the rest, then commit\n{tail}")


def check_git(argv, cwd):
    i = 1
    while i < len(argv) and argv[i].startswith("-"):
        if argv[i] == "-C" and i + 1 < len(argv):
            cwd = os.path.join(cwd, argv[i + 1])
            i += 2
        elif argv[i] == "-c":
            i += 2
        else:
            i += 1
    if i < len(argv) and argv[i] == "commit":
        return check_commit(cwd)
    if i >= len(argv) or argv[i] != "push":
        return
    args = argv[i + 1:]
    if any(a in ("--all", "--mirror") for a in args):
        raise Blocked("git push --all/--mirror is not allowed")
    flags_with_value = {"--repo", "-o", "--push-option", "--receive-pack", "--exec"}
    pos, skip = [], False
    for a in args:
        if skip:
            skip = False
        elif a in flags_with_value:
            skip = True
        elif not a.startswith("-"):
            pos.append(a)
    remote = pos[0] if pos else (run_git(cwd, "config", f"branch.{run_git(cwd, 'branch', '--show-current')}.pushRemote")
                                 or run_git(cwd, "config", "remote.pushDefault") or "origin")
    url = run_git(cwd, "remote", "get-url", "--push", remote) if not re.search(r"[:/]", remote) else remote
    if owner_of(url or "") != OWNER:
        raise Blocked(f"git push to remote '{remote}' ({url or 'unknown url'}): owner is not {OWNER}")
    if re.match(r"^(git@|ssh://)", url):
        raise Blocked(f"git push over SSH ({url}) would authenticate with Nick's SSH key, not the machine account token; "
                      "push to the https:// URL instead")
    refspecs = pos[1:]
    if not refspecs:
        dest = run_git(cwd, "rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{push}")
        dest = dest.split("/", 1)[1] if "/" in dest else run_git(cwd, "branch", "--show-current")
        refspecs = [dest or "HEAD"]
    for spec in refspecs:
        dst = spec.lstrip("+").split(":")[-1]
        if dst == "HEAD":
            dst = run_git(cwd, "branch", "--show-current")
        dst = re.sub(r"^refs/heads/", "", dst)
        if dst in PROTECTED or not dst:
            raise Blocked(f"git push to protected branch '{dst or '(detached/unknown)'}' is not allowed; push a feature branch and open a PR")


def check_gh_api(args, cwd):
    method = (opt(args, "-X", "--method") or "").upper()
    has_fields = any(a in ("-f", "-F", "--field", "--raw-field", "--input") or
                     re.match(r"^--(raw-)?field=|^--input=", a) for a in args)
    write = method not in ("", "GET", "HEAD") or (method == "" and has_fields)
    pos, skip = [], False
    takes_value = {"-X", "--method", "-H", "--header", "-f", "-F", "--field",
                   "--raw-field", "--input", "-q", "--jq", "-t", "--template",
                   "--hostname", "--cache", "-p", "--preview"}
    for a in args:
        if skip:
            skip = False
        elif a in takes_value:
            skip = True
        elif not a.startswith("-"):
            pos.append(a)
    path = (pos[0] if pos else "").lstrip("/")
    if path == "graphql":
        body = " ".join(args)
        if re.search(r"\b(mergePullRequest|enablePullRequestAutoMerge)\b", body):
            raise Blocked("merging PRs (GraphQL) is not allowed; Nick merges")
        if re.search(r"\bmutation\b", body):
            names = set(re.findall(r"\b([a-z][A-Za-z0-9]+)\s*\(\s*input\s*:", body))
            if not names or not names <= GRAPHQL_MUTATION_ALLOW:
                raise Blocked(f"GraphQL mutation not on the allowlist: {sorted(names) or 'unparsed'}")
        return
    if re.search(r"(^|/)pulls/\d+/merge$", path) and write:
        raise Blocked("merging PRs via the API is not allowed; Nick merges")
    if re.search(r"(^|/)pulls/\d+/reviews(/\d+/events)?$", path) and write and \
            any(re.search(r"^event=APPROVE$", a, re.I) for a in args):
        raise Blocked("approving PRs is not allowed; only Nick approves")
    if not write:
        return
    m = re.match(r"^(repos|orgs)/([^/{}]+)/", path + "/")
    if not m or m.group(2).lower() != OWNER:
        raise Blocked(f"gh api write to '{path}': target owner is not {OWNER}")
    check_api_post(path, method, args, cwd)


def heredoc_for(path):
    """Body of a heredoc in this command that writes `path` (`> path`, `tee path`), or that feeds stdin for `-`."""
    for head, body in HEREDOCS:
        if path == "-":
            if re.search(r"\bgh\b", head):
                return body
            continue
        try:
            words = shlex.split(head.replace("<<", " <<"), comments=False)
        except ValueError:
            continue
        for i, w in enumerate(words[:-1]):
            if w in (">", ">>", "tee", "-a") and words[i + 1] == path:
                return body
        if any(re.fullmatch(r">>?" + re.escape(path), w) for w in words):
            return body
    return None


def read_source(path, cwd, what):
    body = heredoc_for(path)
    if body is not None:
        return body
    if path == "-":
        raise Blocked(f"{what} comes from stdin, which the guard can't read; write it to a file and pass the path")
    try:
        with open(os.path.join(cwd, os.path.expanduser(path)), encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        raise Blocked(f"can't read {what} '{path}' to check the posting rules; write the file in an earlier "
                      "command, or with a heredoc in this one (cat > file <<'EOF'), and pass its literal path") from None


def check_post(kind, title, body, creating):
    """kind: 'pr', 'issue' or 'comment'. title/body: text, or None when not being set."""
    if creating and body is None:
        raise Blocked(f"posting a {kind} without a body: pass --body-file, because every post must end with {MARKER}")
    if kind == "pr" and creating and title is None:
        raise Blocked("gh pr create without --title: the PR title must be a conventional commit")
    if kind == "pr" and title is not None and not CONVENTIONAL.match(title):
        raise Blocked(f"PR title '{title}' is not a conventional commit (type(scope): subject); "
                      "lint-pr-message checks it and the squash merge uses it as the commit message")
    for text in (title, body):
        m = ATTRIBUTION.search(text or "")
        if m:
            raise Blocked(f"AI attribution ('{m.group(0).strip()}') is not allowed in commits, PRs or comments")
    if body is None:
        return
    if kind == "pr":
        m = CLOSING.search(body)
        if m:
            raise Blocked(f"PR body uses '{m.group(0)}': reference issues with a non-closing 'Refs #N'; "
                          "Nick closes issues")
    if not body.rstrip().endswith(MARKER):
        raise Blocked(f"every {kind} body and comment must end with {MARKER}")


def check_gh_post(group, sub, args, cwd):
    if group == "pr" and sub == "comment" or group == "issue" and sub == "comment":
        kind = "comment"
    elif group == "pr" and sub in ("create", "edit"):
        kind = "pr"
    elif group == "issue" and sub in ("create", "edit"):
        kind = "issue"
    else:
        return
    title = opt(args, *POST_FLAGS["title"]) if sub in ("create", "edit") else None
    body = opt(args, *POST_FLAGS["body"])
    body_file = opt(args, *POST_FLAGS["body_file"])
    if body_file is not None:
        body = read_source(body_file, cwd, "body file")
    check_post(kind, title, body, creating=sub in ("create", "comment"))


API_POSTS = [
    (re.compile(r"^repos/[^/]+/[^/]+/pulls$"), "pr", True),
    (re.compile(r"^repos/[^/]+/[^/]+/pulls/\d+$"), "pr", False),
    (re.compile(r"^repos/[^/]+/[^/]+/issues$"), "issue", True),
    (re.compile(r"^repos/[^/]+/[^/]+/issues/\d+$"), "issue", False),
    (re.compile(r"^repos/[^/]+/[^/]+/(issues|pulls)/(\d+/comments(/\d+/replies)?|comments/\d+)$"), "comment", True),
]


def api_fields(args, cwd):
    """Fields set by -f/-F/--field/--raw-field/--input, with -F key=@file and --input read."""
    fields = {}
    for i, a in enumerate(args):
        m = re.match(r"^(-f|-F|--field|--raw-field|--input)(?:=(.*))?$", a)
        if not m:
            continue
        val = m.group(2) if m.group(2) is not None else (args[i + 1] if i + 1 < len(args) else "")
        if m.group(1) == "--input":
            try:
                data = json.loads(read_source(val, cwd, "--input file"))
            except ValueError:
                raise Blocked(f"--input '{val}' is not JSON the guard can check") from None
            fields.update({k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {})
            continue
        key, _, v = val.partition("=")
        if m.group(1) in ("-F", "--field") and v.startswith("@"):
            v = read_source(v[1:], cwd, f"field file for {key}")
        fields[key] = v
    return fields


def check_api_post(path, method, args, cwd):
    for pattern, kind, body_required in API_POSTS:
        if pattern.match(path):
            break
    else:
        return
    if method == "DELETE":
        return
    fields = api_fields(args, cwd)
    creating = method in ("", "POST") and body_required
    if kind == "pr" and not creating and "title" not in fields and "body" not in fields:
        return
    check_post(kind, fields.get("title") if kind == "pr" else None, fields.get("body"), creating)


def approves(args):
    """True when gh pr review args include --approve or -a, also inside a short-flag cluster."""
    skip = False
    for a in args:
        if skip:
            skip = False
        elif a in ("-b", "--body", "-F", "--body-file"):
            skip = True
        elif a == "--approve" or a.startswith("--approve="):
            return True
        elif re.match(r"^-[^-]", a):
            for ch in a[1:]:
                if ch == "a":
                    return True
                if ch in "bF":
                    break
    return False


def check_gh(argv, cwd):
    args = argv[1:]
    if not args:
        return
    group = args[0]
    if group == "api":
        return check_gh_api(args[1:], cwd)
    sub = args[1] if len(args) > 1 else ""
    if group == "pr" and sub == "merge":
        flags = set(args[2:])
        if "--admin" in flags or not flags & {"--auto", "--disable-auto"}:
            raise Blocked("only gh pr merge --auto (or --disable-auto) is allowed: GitHub then merges after Nick approves")
    if group == "pr" and sub == "review" and approves(args[2:]):
        raise Blocked("gh pr review --approve is not allowed; only Nick approves")
    if group not in GH_WRITES:
        return
    if group in ("pr", "issue"):
        check_gh_post(group, sub, args[2:], cwd)
    if GH_WRITES[group] and sub not in GH_WRITES[group]:
        return
    if group == "gist":
        raise Blocked("gists are owned by the user account, not flowscripter")
    if group == "project":
        owner = opt(args, "--owner")
        pid = opt(args, "--project-id")
        if (owner and owner.lower() == OWNER) or pid == PROJECT_ID:
            return
        raise Blocked(f"gh project write must use --owner {OWNER} or --project-id {PROJECT_ID}")
    repo = opt(args, "-R", "--repo")
    if group == "repo" and not repo:
        cand = [a for a in args[2:] if not a.startswith("-")]
        repo = cand[0] if cand else None
        if sub == "fork":
            raise Blocked("gh repo fork is not allowed")
    if not repo:
        cand = [a for a in args[2:] if a.startswith("https://github.com/")]
        repo = cand[0] if cand else None
    if repo:
        if owner_of(repo) != OWNER:
            raise Blocked(f"gh {group} {sub} targets '{repo}': owner is not {OWNER}")
        return
    owners = remote_owners(cwd)
    if owners != {OWNER}:
        raise Blocked(f"gh {group} {sub} without -R in a checkout whose remotes are {sorted(o or '?' for o in owners) or 'none'}; pass -R {OWNER}/<repo>")


HEREDOC = re.compile(
    r"<<-?[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1[^\n]*\n(.*?)(?:\n[ \t]*\2[ \t]*(?=\n|$)|\Z)", re.S)


def strip_heredocs(command):
    """Removes heredoc bodies; returns (command, bodies whose substitutions still expand)."""
    expanding = []

    def keep_head(m):
        if not m.group(1):
            expanding.append(m.group(3))
        line_start = command.rfind("\n", 0, m.start()) + 1
        HEREDOCS.append((command[line_start:m.start(3)].rstrip("\n"), m.group(3)))
        return m.group(0)[:m.start(3) - m.start(0)].rstrip("\n") + "\n"
    return HEREDOC.sub(keep_head, command), expanding


def substitutions(text):
    """Bodies of $(...) and backticks outside single quotes."""
    unquoted = re.sub(r"'[^']*'", "''", text)
    return [a or b for a, b in re.findall(r"\$\(([^()]*)\)|`([^`]*)`", unquoted)]


def check(command, cwd, depth=0):
    if depth > 3:
        raise Blocked("nested shell too deep to check")
    command, bodies = strip_heredocs(command)
    for text in [command] + bodies:
        for inner in substitutions(text):
            check(inner, cwd, depth + 1)
    try:
        cmds = split_commands(command)
    except ValueError:
        if re.search(r"\b(gh|git)\b", command):
            raise Blocked("command could not be parsed; simplify the quoting")
        return
    for argv in cmds:
        argv = strip_prefixes(drop_redirections(argv))
        if not argv:
            continue
        name = os.path.basename(argv[0])
        if name == "cd" and len(argv) > 1:
            cwd = os.path.join(cwd, os.path.expanduser(argv[1]))
        elif name in SHELLS and "-c" in argv:
            idx = argv.index("-c")
            if idx + 1 < len(argv):
                check(argv[idx + 1], cwd, depth + 1)
        elif name == "eval":
            check(" ".join(argv[1:]), cwd, depth + 1)
        elif name == "xargs" and any(os.path.basename(a) in ("gh", "git") for a in argv):
            raise Blocked("gh/git through xargs can't be checked; run the commands directly")
        elif name == "git":
            check_git(argv, cwd)
        elif name == "gh":
            check_gh(argv, cwd)


def main():
    data = json.load(sys.stdin)
    if data.get("tool_name") != "Bash":
        return 0
    command = data.get("tool_input", {}).get("command", "")
    cwd = data.get("cwd") or os.getcwd()
    HEREDOCS.clear()
    try:
        check(command, cwd)
    except Blocked as e:
        print(f"Blocked by flowscripter guard: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
