#!/usr/bin/env python3
"""Git hooks for flowscripter repos. pre-commit, commit-msg and pre-push are symlinks to this
file, and it picks the hook from the name it was run as. Install: see the .github README."""
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib

COMMIT_TYPES = ("feat", "fix", "docs", "style", "refactor", "perf", "test", "build", "ci", "chore", "revert")
HEADER = re.compile(r"^(%s)(\([^()\s][^()]*\))?!?: \S" % "|".join(COMMIT_TYPES))
AUTOSQUASH = re.compile(r"^(fixup|squash|amend)! |^Merge |^Revert \"")

SECRETS = [
    ("private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("AWS access key", re.compile(r"\b(AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{22,})")),
    ("Anthropic API key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}")),
    ("OpenAI API key", re.compile(r"\bsk-(proj-)?[A-Za-z0-9]{32,}")),
    ("Slack token", re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}")),
    ("npm token", re.compile(r"\bnpm_[A-Za-z0-9]{36}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b")),
    ("Stripe key", re.compile(r"\b[rs]k_live_[0-9A-Za-z]{24,}")),
    ("Azure storage key", re.compile(r"AccountKey=[A-Za-z0-9+/]{80,}={0,2}")),
]

ATTRIBUTION = re.compile(
    r"co-authored-by:.*(claude|anthropic|copilot|openai|chatgpt|gemini|cursor)"
    r"|generated (with|by) .{0,40}(claude|copilot|chatgpt|openai|gemini|\bai\b)"
    r"|claude-session:|claude\.ai/code|noreply@anthropic\.com|\U0001F916",
    re.IGNORECASE)

SMALL_WORDS = {"a", "an", "and", "as", "at", "but", "by", "for", "from", "in", "into", "nor", "of", "on",
               "or", "per", "so", "the", "to", "up", "via", "vs", "with", "yet"}

DESIGN_CHANGE = re.compile(r"^design/changes/(\d{4})-[a-z0-9]+(-[a-z0-9]+)*/(spec|plan)\.md$")
DESIGN_ADR = re.compile(r"^design/adr/(\d{4})-[a-z0-9]+(-[a-z0-9]+)*\.md$")
BADGES = [
    r"\[!\[version\]\(https://raw\.githubusercontent\.com/flowscripter/{repo}/badges/version\.svg\)\]"
    r"\(https://github\.com/flowscripter/{repo}/releases\)",
    r"\[!\[build\]\(https://github\.com/flowscripter/{repo}/actions/workflows/(release-[a-z-]+\.yml)/badge\.svg\?branch=main\)\]"
    r"\(https://github\.com/flowscripter/{repo}/actions/workflows/\1\?query=branch%3Amain\+is%3Asuccess\)",
    r"\[!\[coverage\]\(https://raw\.githubusercontent\.com/flowscripter/{repo}/badges/coverage\.svg\)\]"
    r"\(https://github\.com/flowscripter/{repo}/blob/badges/coverage\.md\)",
    r"\[!\[license\]\(https://raw\.githubusercontent\.com/flowscripter/{repo}/badges/license\.svg\)\]"
    r"\(https://github\.com/flowscripter/{repo}/blob/main/LICENSE\)",
]
LINTED = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs")
DEP_KEYS = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies", "overrides")


def git(*args, check=True):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=check).stdout


def repo_name():
    """The flowscripter repo name of origin, or None for any other repo."""
    url = git("remote", "get-url", "origin", check=False).strip()
    m = re.search(r"github\.com[:/]flowscripter/([^/]+?)(\.git)?/?$", url)
    return m.group(1) if m else None


def staged(diff_filter="ACMR"):
    out = git("diff", "--cached", "--name-only", "--no-renames", "-z", "--diff-filter=" + diff_filter)
    return [f for f in out.split("\0") if f]


def show(rev_path):
    r = subprocess.run(["git", "show", rev_path], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else None


def check_secrets():
    errors, path = [], None
    for line in git("diff", "--cached", "-U0", "--no-color", "--no-ext-diff").splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("+") and path:
            for name, rx in SECRETS:
                if rx.search(line):
                    errors.append(f"secret scan: {path}: a line added looks like a {name}")
    return errors


def forbidden(path):
    parts = path.split("/")
    base = parts[-1]
    if any(p.startswith("CLAUDE-SECURITY-") for p in parts):
        return "Claude Security report folders (CLAUDE-SECURITY-*)"
    if base == ".env" or (base.startswith(".env.") and base not in (".env.example", ".env.sample", ".env.template")):
        return ".env files"
    if base.endswith((".p12", ".pem")):
        return "*.p12 and *.pem files"
    return None


def check_paths(files):
    return [f"never committed: {f} ({why})" for f in files if (why := forbidden(f))]


def deps(text):
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return None
    return {k: data.get(k) for k in DEP_KEYS}


def check_lockfile(top, files):
    if not os.path.exists(os.path.join(top, "bun.lock")) or any(os.path.basename(f) == "bun.lock" for f in files):
        return []
    errors = []
    for f in files:
        if os.path.basename(f) == "package.json" and deps(show("HEAD:" + f)) != deps(show(":" + f)):
            errors.append(f"bun.lock: {f} changes dependencies but bun.lock is not staged (run bun install)")
    return errors


def check_workflows(files):
    workflows = [f for f in files if re.match(r"^\.github/workflows/[^/]+\.ya?ml$", f)]
    if not workflows:
        return [], []
    warnings = []
    if "vectronic-claude" in git("var", "GIT_COMMITTER_IDENT"):
        warnings.append("workflows: the machine token can't push .github/workflows/ changes; "
                        "keep this commit on a local branch and ask Nick to push it")
    if not shutil.which("actionlint"):
        return [], warnings + ["actionlint: not installed, staged workflows not linted"]
    errors = []
    for f in workflows:
        r = subprocess.run(["actionlint", "-no-color", "-stdin-filename", f, "-"],
                           input=show(":" + f), capture_output=True, text=True)
        if r.returncode:
            errors.append(f"actionlint: {f}:\n{r.stdout.strip()}{r.stderr.strip()}")
    return errors, warnings


def check_design(added):
    new = [f for f in added if f.startswith("design/")]
    if not new:
        return []
    errors = [f"design: {f} must be design/changes/NNNN-slug/spec.md or plan.md, or design/adr/NNNN-slug.md"
              for f in new if not (DESIGN_CHANGE.match(f) or DESIGN_ADR.match(f))]
    changes, adrs = {}, {}
    for f in git("ls-files", "-z", "design/").split("\0"):
        if m := DESIGN_CHANGE.match(f):
            changes.setdefault(m.group(1), set()).add(f.split("/")[2])
        elif m := DESIGN_ADR.match(f):
            adrs.setdefault(m.group(1), set()).add(f)
    for kind, seen in (("design/changes", changes), ("design/adr", adrs)):
        for num, names in sorted(seen.items()):
            if len(names) > 1 and any(f"/{num}-" in f for f in new):
                errors.append(f"design: duplicate number {num} in {kind}: {', '.join(sorted(names))}")
    return errors


def manifest_description():
    if (text := show(":package.json")) is not None:
        try:
            return json.loads(text).get("description")
        except ValueError:
            return None
    if (text := show(":Cargo.toml")) is not None:
        try:
            return tomllib.loads(text).get("package", {}).get("description")
        except tomllib.TOMLDecodeError:
            return None
    return None


def bad_heading(text):
    words = re.sub(r"`[^`]*`", " ", text).split()
    for i, w in enumerate(words):
        core = w.strip("\"'([{*_")
        if not core or not core[0].isalpha() or core[0].isupper():
            continue
        if i > 0 and core.lower().rstrip(".,:;!?)]}*_") in SMALL_WORDS:
            continue
        return True
    return False


def check_readme(files, repo):
    if not {"README.md", "package.json", "Cargo.toml"} & set(files):
        return []
    readme = show(":README.md")
    if readme is None:
        return []
    errors, fence = [], False
    lines = readme.splitlines()
    for line in lines:
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        elif not fence and (m := re.match(r"^(#{2,6})\s+(.*?)\s*#*\s*$", line)) and bad_heading(m.group(2)):
            errors.append(f"README: heading is not Title Case: {line}")
    description = manifest_description()
    if description is not None:
        start = next((i for i, ln in enumerate(lines) if ln.startswith(">")), None)
        quote = None
        if start is not None:
            block = []
            for ln in lines[start:]:
                if not ln.startswith(">"):
                    break
                block.append(ln[1:].strip())
            quote = " ".join(block)
        if quote is None or re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", quote) != description:
            errors.append(f"README: the blockquote must equal the manifest description: {description}")
        if not all(any(re.fullmatch(rx.format(repo=re.escape(repo)), ln) for ln in lines) for rx in BADGES):
            errors.append("README: the badge block from docs/repository-layout.md (version, build, coverage, "
                          "license) is missing or wrong")
    return errors


def lint_targets(files):
    return [f for f in files if (f == "index.ts" or f.startswith(("src/", "tests/"))) and f.endswith(LINTED)]


def check_bun(top):
    """Formats the staged files and lints the staged sources under index.ts, src/ and tests/ (bun repos only)."""
    if not os.path.exists(os.path.join(top, "bun.lock")):
        return []
    if not shutil.which("bun"):
        return ["bun: not found; bun fmt and bun lint must run before every commit in a bun repo"]
    if subprocess.run(["bun", "fmt", "--staged"], cwd=top, stdout=sys.stderr).returncode:
        return ["bun fmt --staged failed"]
    targets = lint_targets(staged())
    if targets and subprocess.run(["bun", "lint", "--max-warnings=0", *targets], cwd=top,
                                  stdout=sys.stderr).returncode:
        return ["bun lint --max-warnings=0 failed on the staged files (fix them, or run bun lint --fix)"]
    return []


def pre_commit():
    top = git("rev-parse", "--show-toplevel").strip()
    errors = check_bun(top)
    files = staged()
    errors += check_secrets() + check_paths(files) + check_lockfile(top, files)
    wf_errors, warnings = check_workflows(files)
    errors += wf_errors + check_design(staged("A")) + check_readme(files, repo_name())
    return errors, warnings


def commit_msg(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read().split("# ------------------------ >8 ------------------------")[0]
    lines = [ln for ln in text.splitlines() if not ln.startswith("#")]
    header = next((ln for ln in lines if ln.strip()), "")
    errors = []
    if not AUTOSQUASH.match(header) and not HEADER.match(header):
        errors.append(f"commit message: header is not a conventional commit ({', '.join(COMMIT_TYPES)}): {header}")
    errors += [f"commit message: no AI attribution: {ln.strip()}" for ln in lines if ATTRIBUTION.search(ln)]
    return errors, []


def pre_push(stdin):
    if all(ln.split()[1] == "0" * len(ln.split()[1]) for ln in stdin.splitlines() if len(ln.split()) == 4):
        return [], []
    top = git("rev-parse", "--show-toplevel").strip()
    if not any(os.path.exists(os.path.join(top, f)) for f in ("bun.lock", "bun.lockb")):
        return [], []
    steps = [["bunx", "tsc", "--noEmit"]]
    if os.path.isdir(os.path.join(top, "tests")):
        steps.append(["bun", "test"])
    if os.path.exists(os.path.join(top, "index.ts")):
        steps.append(["bunx", "typedoc", "--emit", "none", "index.ts"])
    for cmd in steps:
        print("pre-push: " + " ".join(cmd), file=sys.stderr)
        if subprocess.run(cmd, cwd=top).returncode:
            return [f"pre-push: {' '.join(cmd)} failed (run the full suite and typecheck before pushing)"], []
    return [], []


def main(argv, stdin):
    hook = os.path.basename(argv[0])
    if repo_name() is None:
        return 0
    if hook == "pre-commit":
        errors, warnings = pre_commit()
    elif hook == "commit-msg":
        errors, warnings = commit_msg(argv[1])
    elif hook == "pre-push":
        errors, warnings = pre_push(stdin.read())
    else:
        return 0
    for w in warnings:
        print(f"{hook}: warning: {w}", file=sys.stderr)
    for e in errors:
        print(f"{hook}: {e}", file=sys.stderr)
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv, sys.stdin))
