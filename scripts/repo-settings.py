#!/usr/bin/env python3
"""Audit and apply the standard settings of flowscripter org repositories.

Uses the gh CLI for all GitHub access (authenticate with GH_TOKEN or gh auth login).

  repo-settings.py audit [--repo NAME] [--json]
  repo-settings.py apply (REPO [--type TYPE] | --all) [--dry-run]
  repo-settings.py new NAME TYPE [--private] [--dry-run]

Exit codes: 0 clean (warnings allowed), 1 drift found, 2 usage or auth error.
"""
import argparse
import importlib.util
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(HERE, "repo-types.json")) as _f:
    CFG = json.load(_f)

ORG = CFG["org"]
ACTIONS_ID = CFG["github_actions_integration_id"]
TYPES = CFG["types"]
SPECIAL = CFG["special"]
RESTRICTED = CFG["restricted_refs"]

REPO_OPTIONS = {
    "default_branch": "main",
    "allow_squash_merge": True,
    "allow_merge_commit": False,
    "allow_rebase_merge": False,
    "allow_auto_merge": True,
    "delete_branch_on_merge": True,
}
SIMPLE_RULES = ["deletion", "non_fast_forward", "required_linear_history"]
PR_DEFAULTS = {
    "allowed_merge_methods": ["squash"],
    "dismiss_stale_reviews_on_push": True,
    "require_code_owner_review": False,
    "require_last_push_approval": False,
    "required_approving_review_count": 1,
    "required_review_thread_resolution": False,
}
BYPASS_ACTORS = [{"actor_id": 1, "actor_type": "OrganizationAdmin", "bypass_mode": "always"}]
RESTRICT_RULES = {
    "branch": [{"type": "update", "parameters": {"update_allows_fetch_and_merge": False}},
               {"type": "deletion"}, {"type": "non_fast_forward"}],
    "tag": [{"type": "creation"}, {"type": "update", "parameters": {"update_allows_fetch_and_merge": False}},
            {"type": "deletion"}],
}
RESTRICT_BYPASS = [{"actor_id": 1, "actor_type": "OrganizationAdmin", "bypass_mode": "always"}]
DEFAULT_CONDITIONS = {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}}


class GhError(Exception):
    pass


def gh(args, body=None):
    p = subprocess.run(
        ["gh"] + args,
        input=json.dumps(body) if body is not None else None,
        capture_output=True,
        text=True,
    )
    return p.returncode, p.stdout, p.stderr


def api(path, method="GET", body=None, raw=False):
    args = ["api", path, "-X", method]
    if body is not None:
        args += ["--input", "-"]
    if raw:
        args += ["-H", "Accept: application/vnd.github.raw+json"]
    rc, out, err = gh(args, body)
    if rc != 0:
        raise GhError((err.strip().splitlines() or [out.strip()])[0])
    if raw:
        return out
    return json.loads(out) if out.strip() else {}


def list_repos():
    rc, out, err = gh([
        "api", "--paginate", "orgs/%s/repos?type=all&per_page=100" % ORG,
        "--jq", ".[] | {name, archived, fork} | tojson",
    ])
    if rc != 0:
        raise GhError((err.strip().splitlines() or ["cannot list repos"])[0])
    repos = [json.loads(line) for line in out.splitlines() if line.strip()]
    return sorted((r for r in repos if not r["archived"]), key=lambda r: r["name"])


def audited_repos():
    """Returns (names to audit, {name: reason} that are skipped)."""
    names, skipped = [], {}
    for r in list_repos():
        n = r["name"]
        if n in CFG["ignore"]:
            skipped[n] = "ignored: " + CFG["ignore"][n]
        elif r["fork"]:
            skipped[n] = "ignored: fork"
        elif n in CFG["skip"]:
            skipped[n] = "skipped: " + CFG["skip"][n]
        else:
            names.append(n)
    return names, skipped


def infer_type(repo):
    """Returns a type name, 'special' for repos in the special map, or None."""
    if repo in SPECIAL:
        return "special"
    try:
        files = api("repos/%s/%s/contents/.github/workflows" % (ORG, repo))
    except GhError:
        return None
    by_workflow = {t["workflow"]: name for name, t in TYPES.items()}
    for f in files:
        if not re.fullmatch(r"validate-.*-pr\.ya?ml", f["name"]):
            continue
        text = api("repos/%s/%s/contents/.github/workflows/%s" % (ORG, repo, f["name"]), raw=True)
        m = re.search(r"\.github/workflows/(validate-[a-z-]+-pr)\.ya?ml@", text)
        if m and m.group(1) in by_workflow:
            return by_workflow[m.group(1)]
    return None


def required_checks(repo, rtype):
    if rtype == "special":
        return SPECIAL[repo]["checks"]
    return TYPES[rtype]["checks"]


def find_ruleset(repo):
    restricted = {spec["name"] for spec in RESTRICTED.get(repo, [])}
    for s in api("repos/%s/%s/rulesets" % (ORG, repo)):
        if s.get("target") != "branch" or s.get("name") in restricted:
            continue
        det = api("repos/%s/%s/rulesets/%s" % (ORG, repo, s["id"]))
        if "~DEFAULT_BRANCH" in det.get("conditions", {}).get("ref_name", {}).get("include", []):
            return det
    return None


def ruleset_findings(rs, checks):
    """Returns a list of (level, message) comparing a ruleset with the canonical one."""
    if rs is None:
        return [("drift", "no ruleset targeting ~DEFAULT_BRANCH")]
    f = []
    if rs.get("enforcement") != "active":
        f.append(("drift", "ruleset enforcement is %s, expected active" % rs.get("enforcement")))
    if rs.get("bypass_actors") is None:
        f.append(("warn", "ruleset bypass actors not visible to this token (the API returns null without admin rights), so not audited"))
    else:
        bypass = [(a.get("actor_type"), a.get("bypass_mode")) for a in rs["bypass_actors"]]
        if bypass != [(a["actor_type"], a["bypass_mode"]) for a in BYPASS_ACTORS]:
            f.append(("drift", "bypass actors are %s, expected org admins (always)" % (bypass or "none")))
    rules = {r["type"]: r.get("parameters") or {} for r in rs.get("rules", [])}
    for t in SIMPLE_RULES + ["pull_request", "required_status_checks"]:
        if t not in rules:
            f.append(("drift", "ruleset is missing rule: " + t))
    pr = rules.get("pull_request")
    if pr is not None:
        if pr.get("required_approving_review_count") != 1:
            f.append(("drift", "pull_request approvals is %s, expected 1" % pr.get("required_approving_review_count")))
        if pr.get("dismiss_stale_reviews_on_push") is not True:
            f.append(("drift", "pull_request does not dismiss stale approvals when the diff changes"))
        if pr.get("require_last_push_approval") is not False:
            f.append(("drift", "pull_request requires approval of the most recent push, which a branch update from main resets"))
        if pr.get("allowed_merge_methods") != ["squash"]:
            f.append(("drift", "pull_request allowed_merge_methods is %s, expected ['squash']" % pr.get("allowed_merge_methods")))
    sc = rules.get("required_status_checks")
    if sc is not None:
        if sc.get("strict_required_status_checks_policy") is not True:
            f.append(("drift", "required status checks are not strict"))
        have = {c["context"] for c in sc.get("required_status_checks", [])}
        missing = [c for c in checks if c not in have]
        if missing:
            f.append(("drift", "missing required checks: " + ", ".join(missing)))
        extra = sorted(have - set(checks))
        if extra:
            f.append(("drift", "extra required checks: " + ", ".join(extra)))
    return f


def repo_options(name):
    """REPO_OPTIONS plus wiki off, repo projects off except in .github, which holds the org board, and the
    template flag on for every type's template repo, which `new` creates repos from."""
    opts = dict(REPO_OPTIONS, has_wiki=False)
    if name != ".github":
        opts["has_projects"] = False
    if name in {t["template"] for t in TYPES.values()}:
        opts["is_template"] = True
    return opts


def option_diffs(repo_json):
    return {k: v for k, v in repo_options(repo_json.get("name", "")).items() if repo_json.get(k) != v}


def find_named_ruleset(repo, name, target):
    for s in api("repos/%s/%s/rulesets" % (ORG, repo)):
        if s.get("name") == name and s.get("target") == target:
            return api("repos/%s/%s/rulesets/%s" % (ORG, repo, s["id"]))
    return None


def restricted_body(spec):
    return {
        "name": spec["name"],
        "target": spec["target"],
        "enforcement": "active",
        "bypass_actors": RESTRICT_BYPASS,
        "conditions": {"ref_name": {"include": spec["include"], "exclude": []}},
        "rules": RESTRICT_RULES[spec["target"]],
    }


def restricted_spec_findings(spec, rs):
    """Compares one restricted-ref ruleset with its spec."""
    label = "%s ruleset %s" % (spec["target"], spec["name"])
    if rs is None:
        return [("drift", "no %s (restricts %s to org admins)" % (label, ", ".join(spec["include"])))]
    f = []
    if rs.get("enforcement") != "active":
        f.append(("drift", "%s enforcement is %s, expected active" % (label, rs.get("enforcement"))))
    if rs.get("conditions", {}).get("ref_name", {}).get("include") != spec["include"]:
        f.append(("drift", "%s targets %s, expected %s" % (label, rs.get("conditions", {}).get("ref_name", {}).get("include"), spec["include"])))
    have = sorted(r["type"] for r in rs.get("rules", []))
    want = sorted(r["type"] for r in RESTRICT_RULES[spec["target"]])
    if have != want:
        f.append(("drift", "%s rules are %s, expected %s" % (label, have, want)))
    if rs.get("bypass_actors") is None:
        f.append(("warn", "%s bypass actors not visible to this token, so not audited" % label))
    elif [(a.get("actor_type"), a.get("bypass_mode")) for a in rs["bypass_actors"]] != [
            (a["actor_type"], a["bypass_mode"]) for a in RESTRICT_BYPASS]:
        f.append(("drift", "%s bypass actors are not org admins (always)" % label))
    return f


def restricted_findings(repo):
    f = []
    for spec in RESTRICTED.get(repo, []):
        try:
            f += restricted_spec_findings(spec, find_named_ruleset(repo, spec["name"], spec["target"]))
        except GhError as e:
            f.append(("warn", "unable to read rulesets: %s" % e))
    return f


def apply_restricted(repo, dry_run):
    base = "repos/%s/%s" % (ORG, repo)
    for spec in RESTRICTED.get(repo, []):
        existing = find_named_ruleset(repo, spec["name"], spec["target"])
        body = restricted_body(spec)
        if existing is None:
            run_call("POST", base + "/rulesets", body, dry_run)
        elif [m for lvl, m in restricted_spec_findings(spec, existing) if lvl == "drift"]:
            run_call("PUT", "%s/rulesets/%s" % (base, existing["id"]), body, dry_run)
        else:
            print("%s ruleset %s already matches" % (spec["target"], spec["name"]))


def audit_repo(name):
    f = []
    rtype = infer_type(name)
    if rtype is None:
        f.append(("warn", "unknown type: no validate-*-pr workflow calling a known reusable workflow; required checks not audited"))
    try:
        repo = api("repos/%s/%s" % (ORG, name))
        hidden = [k for k in option_diffs(repo) if k not in repo]
        if hidden:
            f.append(("warn", "repo merge options not visible to this token (the API returns them only with push access); not audited: " + ", ".join(hidden)))
        for k, want in option_diffs(repo).items():
            if k in repo:
                f.append(("drift", "%s is %s, expected %s" % (k, repo.get(k), want)))
    except GhError as e:
        f.append(("warn", "unable to read repo settings: %s" % e))

    rc, out, err = gh(["api", "repos/%s/%s/dependabot/alerts?per_page=1&state=open" % (ORG, name)])
    if rc != 0:
        if "disabled" in (out + err).lower():
            f.append(("drift", "Dependabot alerts are disabled"))
        else:
            f.append(("warn", "unable to verify Dependabot alerts: " + ((err.strip().splitlines() or ["?"])[0])))

    try:
        wfs = api("repos/%s/%s/actions/workflows?per_page=100" % (ORG, name)).get("workflows", [])
        for w in wfs:
            if w["state"] == "disabled_inactivity":
                f.append(("drift", "workflow %s is disabled by inactivity (re-enable it: gh workflow enable)" % w["name"]))
            elif w["state"] == "disabled_manually":
                f.append(("warn", "workflow %s is disabled manually" % w["name"]))
    except GhError as e:
        f.append(("warn", "unable to list workflows: %s" % e))

    try:
        rs = find_ruleset(name)
        if rtype is None:
            if rs is None:
                f.append(("drift", "no ruleset targeting ~DEFAULT_BRANCH"))
        else:
            f += ruleset_findings(rs, required_checks(name, rtype))
    except GhError as e:
        f.append(("warn", "unable to read rulesets: %s" % e))
    f += restricted_findings(name)
    f += pages_findings(name, rtype)
    f += immutable_findings(name)
    f += security_updates_findings(name)
    f += badges_findings(name, rtype)
    f += description_findings(name, rtype)
    return {"repo": name, "type": rtype, "findings": f}


def audit_restricted_only(name):
    return {"repo": name, "type": "restricted refs only", "findings": restricted_findings(name)}


def cmd_audit(args):
    names, skipped = audited_repos()
    if args.repo:
        if args.repo in skipped and args.repo not in RESTRICTED:
            print("%s: %s" % (args.repo, skipped[args.repo]))
            return 0
        if args.repo not in names and args.repo not in skipped:
            print("error: %s is not a non-archived repo in %s" % (args.repo, ORG), file=sys.stderr)
            return 2
        names = [args.repo] if args.repo in names else []
    restricted_only = [n for n in skipped if n in RESTRICTED and (not args.repo or n == args.repo)]
    with ThreadPoolExecutor(max_workers=6) as ex:
        results = list(ex.map(audit_repo, names)) + list(ex.map(audit_restricted_only, restricted_only))
    counts = {"drift": 0, "warn": 0}
    drifted = 0
    for r in results:
        levels = [lvl for lvl, _ in r["findings"]]
        counts["drift"] += levels.count("drift")
        counts["warn"] += levels.count("warn")
        drifted += 1 if "drift" in levels else 0
    summary = {"audited": len(results), "repos_with_drift": drifted, "drift": counts["drift"],
               "warnings": counts["warn"], "skipped": len(skipped)}
    if args.json:
        out = {"summary": summary, "skipped": skipped, "repos": [
            {"repo": r["repo"], "type": r["type"],
             "drift": [m for lvl, m in r["findings"] if lvl == "drift"],
             "warnings": [m for lvl, m in r["findings"] if lvl == "warn"],
             "info": [m for lvl, m in r["findings"] if lvl == "info"]} for r in results]}
        print(json.dumps(out, indent=2))
    else:
        for r in results:
            label = "%s [%s]" % (r["repo"], r["type"] or "unknown")
            if not r["findings"]:
                print("%s: ok" % label)
                continue
            print(label)
            for lvl, m in r["findings"]:
                print("  %s: %s" % (lvl.upper() if lvl == "drift" else lvl, m))
        for n, why in sorted(skipped.items()):
            print("%s: %s" % (n, why))
        print("summary: %d audited, %d with drift (%d findings), %d warnings, %d skipped"
              % (summary["audited"], drifted, counts["drift"], counts["warn"], len(skipped)))
    return 1 if drifted else 0


def build_ruleset(existing, checks):
    current = {c["context"]: c for c in
               (next((r["parameters"]["required_status_checks"] for r in existing["rules"]
                      if r["type"] == "required_status_checks"), []) if existing else [])}
    statuses = [{"context": c,
                 "integration_id": current.get(c, {}).get("integration_id", ACTIONS_ID)}
                for c in checks]
    old = {r["type"]: r.get("parameters") or {} for r in (existing["rules"] if existing else [])}
    pr = {k: old.get("pull_request", {}).get(k, v) for k, v in PR_DEFAULTS.items()}
    pr["required_approving_review_count"] = PR_DEFAULTS["required_approving_review_count"]
    pr["require_last_push_approval"] = PR_DEFAULTS["require_last_push_approval"]
    pr["dismiss_stale_reviews_on_push"] = PR_DEFAULTS["dismiss_stale_reviews_on_push"]
    pr["allowed_merge_methods"] = ["squash"]
    sc = {"strict_required_status_checks_policy": True,
          "do_not_enforce_on_create": old.get("required_status_checks", {}).get("do_not_enforce_on_create", False),
          "required_status_checks": statuses}
    canonical = {"pull_request", "required_status_checks"} | set(SIMPLE_RULES)
    rules = [r for r in (existing["rules"] if existing else []) if r["type"] not in canonical]
    rules += [{"type": t} for t in SIMPLE_RULES]
    rules += [{"type": "pull_request", "parameters": pr},
              {"type": "required_status_checks", "parameters": sc}]
    return {
        "name": existing["name"] if existing else "main",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": BYPASS_ACTORS,
        "conditions": existing["conditions"] if existing else DEFAULT_CONDITIONS,
        "rules": rules,
    }


def run_call(method, path, body, dry_run):
    print("%s%s %s" % ("[dry-run] " if dry_run else "", method, path))
    if body is not None:
        print("  " + json.dumps(body, indent=2).replace("\n", "\n  "))
    if not dry_run:
        api(path, method, body)


def pages_findings(name, rtype):
    """Types whose release workflow deploys Pages need Pages on, built from GitHub Actions."""
    if not TYPES.get(rtype, {}).get("pages"):
        return []
    rc, out, err = gh(["api", "repos/%s/%s/pages" % (ORG, name)])
    if rc != 0:
        if "404" in err or "Not Found" in out + err:
            return [("drift", "GitHub Pages is not enabled; the release workflow's Pages deploy will fail")]
        return [("warn", "unable to read Pages settings: " + ((err.strip().splitlines() or ["?"])[0]))]
    build = json.loads(out).get("build_type")
    if build != "workflow":
        return [("drift", "GitHub Pages builds from %s, expected GitHub Actions (build_type workflow)" % build)]
    return []


def immutable_status(rc, out, err):
    """Map the immutable-releases GET result: 200 with enabled, 404 when off."""
    if rc == 0:
        return "on" if json.loads(out or "{}").get("enabled") else "off"
    if "404" in err or "Not Found" in out + err:
        return "off"
    return "unknown"


def immutable_findings(name):
    """Immutable releases lock assets and tags once a release is published."""
    rc, out, err = gh(["api", "repos/%s/%s/immutable-releases" % (ORG, name)])
    status = immutable_status(rc, out, err)
    if status == "off":
        return [("drift", "immutable releases are off")]
    if status == "unknown":
        return [("warn", "unable to read immutable releases (needs administration read): " + ((err.strip().splitlines() or ["?"])[0]))]
    return []


def apply_immutable(name, dry_run, fresh=False):
    if fresh or immutable_findings(name):
        run_call("PUT", "repos/%s/%s/immutable-releases" % (ORG, name), None, dry_run)


def security_updates_status(rc, out, err):
    """Map the automated-security-fixes GET result: 200 with enabled, 404 when Dependabot is off."""
    if rc == 0:
        return "on" if json.loads(out or "{}").get("enabled") else "off"
    if "404" in err or "Not Found" in out + err:
        return "off"
    return "unknown"


def security_updates_findings(name):
    """Dependabot security updates stay off; dependency updates come from the update workflows."""
    rc, out, err = gh(["api", "repos/%s/%s/automated-security-fixes" % (ORG, name)])
    status = security_updates_status(rc, out, err)
    if status == "on":
        return [("drift", "Dependabot security updates are on, expected off")]
    if status == "unknown":
        return [("warn", "unable to read Dependabot security updates (needs administration read): " + ((err.strip().splitlines() or ["?"])[0]))]
    return []


def apply_security_updates(name, dry_run, fresh=False):
    if fresh or security_updates_findings(name):
        run_call("DELETE", "repos/%s/%s/automated-security-fixes" % (ORG, name), None, dry_run)


def apply_pages(name, rtype, dry_run):
    for lvl, msg in pages_findings(name, rtype):
        path = "repos/%s/%s/pages" % (ORG, name)
        if "not enabled" in msg:
            run_call("POST", path, {"build_type": "workflow"}, dry_run)
        elif lvl == "drift":
            run_call("PUT", path, {"build_type": "workflow"}, dry_run)


def raw_file(name, path):
    rc, out, _ = gh(["api", "repos/%s/%s/contents/%s" % (ORG, name, path), "-H", "Accept: application/vnd.github.raw"])
    return out if rc == 0 else None


def manifest_description(package_json, cargo_toml):
    """The repo's description: package.json's, else Cargo.toml's (rust-library). None when neither has one."""
    if package_json is not None:
        value = json.loads(package_json).get("description")
        if isinstance(value, str) and value.strip():
            return value.strip()
    m = re.search(r'^description\s*=\s*"(.*)"', cargo_toml or "", re.MULTILINE)
    return m.group(1).strip() if m and m.group(1).strip() else None


def description_findings(name, rtype, current=None):
    """The GitHub About description must equal the manifest description (docs/repository-layout.md)."""
    if rtype not in TYPES:
        return []
    want = manifest_description(raw_file(name, "package.json"), raw_file(name, "Cargo.toml"))
    if want is None:
        return [("warn", "no description in package.json or Cargo.toml")]
    if current is None:
        current = api("repos/%s/%s" % (ORG, name)).get("description") or ""
    if current.strip() != want:
        return [("drift", "GitHub description is %r, expected %r from the manifest" % (current, want))]
    return []


def apply_description(name, rtype, dry_run):
    for lvl, msg in description_findings(name, rtype):
        if lvl == "drift":
            want = manifest_description(raw_file(name, "package.json"), raw_file(name, "Cargo.toml"))
            run_call("PATCH", "repos/%s/%s" % (ORG, name), {"description": want}, dry_run)


def badges_findings(name, rtype):
    """Every project type's release workflow publishes the README badges to the orphan `badges` branch."""
    if rtype not in TYPES:
        return []
    rc, out, err = gh(["api", "repos/%s/%s/branches/badges" % (ORG, name)])
    if rc == 0:
        return []
    if "404" in err or "Not Found" in out + err:
        return [("drift", "no badges branch, so the README badges are broken; apply publishes placeholder badges")]
    return [("warn", "unable to read the badges branch: " + ((err.strip().splitlines() or ["?"])[0]))]


def load_badges():
    path = os.path.join(HERE, "..", "actions", "publish-badges", "badges.py")
    spec = importlib.util.spec_from_file_location("badges", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def apply_badges(name, rtype, dry_run, fresh=False):
    """Publish placeholder badges where the branch is missing: the latest release (or `unreleased`) and
    coverage n/a. The next release overwrites them with real values."""
    if fresh:
        for _ in range(20):
            if gh(["api", "repos/%s/%s/branches/main" % (ORG, name)])[0] == 0:
                break
            time.sleep(3)
    elif not badges_findings(name, rtype):
        return
    rc, out, _ = gh(["api", "repos/%s/%s/releases/latest" % (ORG, name), "--jq", ".tag_name"])
    version = out.strip() if rc == 0 and out.strip() else "unreleased"
    docs_url = "https://%s.github.io/%s/index.html" % (ORG, name) if TYPES[rtype].get("pages") else ""
    print("%spublish badges %s to %s/%s badges branch" % ("[dry-run] " if dry_run else "", version, ORG, name))
    if dry_run:
        return
    badges = load_badges()
    with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as out_dir:
        for f in ("package.json", "Cargo.toml", "LICENSE"):
            rc, text, _ = gh(["api", "repos/%s/%s/contents/%s" % (ORG, name, f), "-H", "Accept: application/vnd.github.raw"])
            if rc == 0:
                with open(os.path.join(root, f), "w", encoding="utf-8") as fh:
                    fh.write(text)
        badges.write_badges(out_dir, version, "", docs_url, root)
        token = subprocess.run(["gh", "auth", "token"], capture_output=True, text=True, check=True).stdout.strip()
        try:
            badges.publish(out_dir, "https://github.com/%s/%s.git" % (ORG, name), token)
        except subprocess.CalledProcessError:
            state = "it exists now" if not badges_findings(name, rtype) else "it is still missing"
            print("warning: pushing the badges branch of %s failed, and %s" % (name, state))


def apply_repo(name, rtype, dry_run, fresh=False):
    """fresh=True means the repo was just created: skip reading current state."""
    checks = required_checks(name, rtype)
    base = "repos/%s/%s" % (ORG, name)
    repo, existing = None, None
    if not fresh:
        repo = api(base)
        existing = find_ruleset(name)
    print("== %s [%s]" % (name, rtype))

    wanted = {k: v for k, v in repo_options(name).items() if k != "default_branch"}
    if repo is None or any(repo.get(k) != v for k, v in wanted.items()):
        run_call("PATCH", base, wanted, dry_run)
    run_call("PUT", base + "/vulnerability-alerts", None, dry_run)

    body = build_ruleset(existing, checks)
    if existing is None:
        run_call("POST", base + "/rulesets", body, dry_run)
    elif [m for lvl, m in ruleset_findings(existing, checks) if lvl == "drift"]:
        run_call("PUT", "%s/rulesets/%s" % (base, existing["id"]), body, dry_run)
    else:
        print("ruleset already matches")
    apply_restricted(name, dry_run)
    apply_pages(name, rtype, dry_run)
    apply_immutable(name, dry_run, fresh)
    apply_security_updates(name, dry_run, fresh)
    if rtype in TYPES:
        apply_badges(name, rtype, dry_run, fresh)
        apply_description(name, rtype, dry_run)


def cmd_apply(args):
    names, skipped = audited_repos()
    if args.all:
        targets = [(n, infer_type(n)) for n in names]
        for n in sorted(skipped):
            if n in RESTRICTED:
                print("== %s [restricted refs only]" % n)
                apply_restricted(n, args.dry_run)
    else:
        if args.repo in skipped and args.repo in RESTRICTED:
            print("== %s [restricted refs only]" % args.repo)
            apply_restricted(args.repo, args.dry_run)
            return 0
        if args.repo in skipped:
            print("error: %s is %s" % (args.repo, skipped[args.repo]), file=sys.stderr)
            return 2
        rtype = args.type or infer_type(args.repo)
        targets = [(args.repo, rtype)]
    for name, rtype in targets:
        if name in SPECIAL:
            rtype = "special"
        if rtype is None or (rtype != "special" and rtype not in TYPES):
            msg = "unknown type for %s: pass --type (%s)" % (name, ", ".join(TYPES))
            if args.all:
                print("warning: " + msg)
                continue
            print("error: " + msg, file=sys.stderr)
            return 2
        apply_repo(name, rtype, args.dry_run)
    return 0


def cmd_new(args):
    if args.type not in TYPES:
        print("error: TYPE must be one of: %s" % ", ".join(TYPES), file=sys.stderr)
        return 2
    if not re.fullmatch(r"[A-Za-z0-9._-]+", args.name):
        print("error: invalid repo name", file=sys.stderr)
        return 2
    cmd = ["repo", "create", "%s/%s" % (ORG, args.name),
           "--template", "%s/%s" % (ORG, TYPES[args.type]["template"]),
           "--private" if args.private else "--public"]
    print("%sgh %s" % ("[dry-run] " if args.dry_run else "", " ".join(cmd)))
    if not args.dry_run:
        rc, out, err = gh(cmd)
        if rc != 0:
            print("error: " + err.strip(), file=sys.stderr)
            return 2
    apply_repo(args.name, args.type, args.dry_run, fresh=True)
    if not args.dry_run:
        check_repo_graph()
    return 0


def check_repo_graph():
    """A new repo changes repos.yaml. Report it; don't write the file, since this runs from the main checkout."""
    graph = os.path.join(HERE, "repos-graph.py")
    if not os.path.exists(graph):
        return
    p = subprocess.run([sys.executable, "-I", graph, "--check"], capture_output=True, text=True)
    if p.returncode != 0:
        print("repos.yaml is now out of date. Ask Claude to open the update PR now, or the sweep opens it within a day.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("audit", help="read-only drift report")
    a.add_argument("--repo")
    a.add_argument("--json", action="store_true")
    p = sub.add_parser("apply", help="set the standard settings on a repo or all repos")
    p.add_argument("repo", nargs="?")
    p.add_argument("--all", action="store_true")
    p.add_argument("--type", choices=sorted(TYPES))
    p.add_argument("--dry-run", action="store_true")
    n = sub.add_parser("new", help="create a repo from a template and apply the settings")
    n.add_argument("name")
    n.add_argument("type")
    n.add_argument("--private", action="store_true")
    n.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    if args.cmd == "apply" and bool(args.repo) == bool(args.all):
        ap.error("give either REPO or --all")
    rc, _, err = gh(["api", "rate_limit"])
    if rc != 0:
        print("error: gh is not authenticated (set GH_TOKEN or run gh auth login): " + err.strip(), file=sys.stderr)
        return 2
    try:
        return {"audit": cmd_audit, "apply": cmd_apply, "new": cmd_new}[args.cmd](args)
    except GhError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
