"""Decide whether a dependency-update branch changes only @flowscripter/* packages.

Usage: trusted_update.py BASE_REF HEAD_REF (run in the repo checkout, with both refs fetched).
Exit 0 and print `trusted` when it does, exit 1 and print the reason when it doesn't.
"""
import json
import re
import subprocess
import sys

SCOPE = "@flowscripter/"
ALLOWED_FILES = {"package.json", "bun.lock"}
DEP_FIELDS = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")


def parse_jsonc(text):
    """bun.lock is JSON with trailing commas."""
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", text))


def outside_scope(old, new):
    """Names in two {name: value} maps that differ and aren't @flowscripter/*."""
    names = set(old) | set(new)
    return sorted(n for n in names if old.get(n) != new.get(n) and not n.startswith(SCOPE))


def package_json_problems(old, new):
    problems = []
    for key in sorted(set(old) | set(new)):
        if key in DEP_FIELDS:
            bad = outside_scope(old.get(key) or {}, new.get(key) or {})
            if bad:
                problems.append("package.json %s changes %s" % (key, ", ".join(bad)))
        elif old.get(key) != new.get(key):
            problems.append("package.json field %s changed" % key)
    return problems


def lock_package_name(entry):
    """`["@scope/name@1.2.3", ...]` -> `@scope/name`."""
    spec = entry[0] if isinstance(entry, list) and entry else ""
    name = spec.rpartition("@")[0]
    return name or spec


def bun_lock_problems(old, new):
    problems = []
    for key in sorted(set(old) | set(new)):
        if key == "workspaces":
            for ws in sorted(set(old.get(key, {})) | set(new.get(key, {}))):
                problems += ["bun.lock workspace '%s': %s" % (ws, p)
                             for p in package_json_problems(old.get(key, {}).get(ws, {}), new.get(key, {}).get(ws, {}))]
        elif key == "packages":
            o, n = old.get(key, {}), new.get(key, {})
            for path in sorted(set(o) | set(n)):
                if o.get(path) == n.get(path):
                    continue
                names = {lock_package_name(e) for e in (o.get(path), n.get(path)) if e is not None}
                bad = sorted(x for x in names if not x.startswith(SCOPE))
                if bad:
                    problems.append("bun.lock package %s changes (%s)" % (path, ", ".join(bad)))
        elif old.get(key) != new.get(key):
            problems.append("bun.lock field %s changed" % key)
    return problems


def problems_between(files, read):
    """files: changed paths. read(ref_side, path) returns text or None ('base' or 'head')."""
    problems = ["changes %s" % f for f in sorted(files) if f not in ALLOWED_FILES]
    if problems:
        return problems
    try:
        if "package.json" in files:
            problems += package_json_problems(json.loads(read("base", "package.json") or "{}"),
                                              json.loads(read("head", "package.json") or "{}"))
        if "bun.lock" in files:
            problems += bun_lock_problems(parse_jsonc(read("base", "bun.lock") or "{}"),
                                          parse_jsonc(read("head", "bun.lock") or "{}"))
    except (ValueError, TypeError) as e:
        problems.append("could not parse the manifests: %s" % e)
    return problems


def main():
    base, head = sys.argv[1], sys.argv[2]

    def git(*args):
        r = subprocess.run(["git", *args], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None

    files = set((git("diff", "--name-only", "%s...%s" % (base, head)) or "").split())
    if not files:
        print("no changes")
        return 1
    problems = problems_between(files, lambda side, path: git("show", "%s:%s" % (base if side == "base" else head, path)))
    if problems:
        print("not trusted:\n" + "\n".join("- " + p for p in problems))
        return 1
    print("trusted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
