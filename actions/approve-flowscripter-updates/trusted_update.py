"""Decide whether a dependency-update branch changes only flowscripter packages.

Bun: @flowscripter/* in package.json and bun.lock. Cargo: crates named flowscripter_* or flowscripter-* that
Cargo.lock already lists on the base branch, since anyone can publish a crate with that prefix.

Usage: trusted_update.py BASE_REF HEAD_REF (run in the repo checkout, with both refs fetched).
Exit 0 and print `trusted` when it does, exit 1 and print the reason when it doesn't.
"""
import json
import re
import subprocess
import sys
import tomllib

SCOPE = "@flowscripter/"
CRATE_PREFIXES = ("flowscripter_", "flowscripter-")
ALLOWED_FILES = {"package.json", "bun.lock", "Cargo.toml", "Cargo.lock"}
DEP_FIELDS = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")
CARGO_DEP_FIELDS = ("dependencies", "dev-dependencies", "build-dependencies")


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


def without_version(spec):
    """A Cargo.toml dependency spec with its version requirement removed."""
    return {k: v for k, v in spec.items() if k != "version"} if isinstance(spec, dict) else None


def cargo_toml_problems(old, new, known):
    """known: flowscripter crate names in the base Cargo.lock."""
    problems = []
    for key in sorted(set(old) | set(new)):
        if key not in CARGO_DEP_FIELDS:
            if old.get(key) != new.get(key):
                problems.append("Cargo.toml [%s] changed" % key)
            continue
        o, n = old.get(key) or {}, new.get(key) or {}
        for name in sorted(set(o) | set(n)):
            if o.get(name) == n.get(name):
                continue
            if name not in known or name not in o or name not in n or without_version(o[name]) != without_version(n[name]):
                problems.append("Cargo.toml [%s] changes %s" % (key, name))
    return problems


def lock_crates(lock):
    """{name: sorted entries} for the [[package]] list of a parsed Cargo.lock."""
    out = {}
    for p in lock.get("package") or []:
        out.setdefault(p.get("name"), []).append(json.dumps(p, sort_keys=True))
    return {k: sorted(v) for k, v in out.items()}


def cargo_lock_problems(old, new):
    problems = ["Cargo.lock field %s changed" % k for k in sorted(set(old) | set(new))
                if k != "package" and old.get(k) != new.get(k)]
    o, n = lock_crates(old), lock_crates(new)
    for name in sorted(set(o) | set(n), key=str):
        if o.get(name) == n.get(name):
            continue
        if name not in o or name not in n or not str(name).startswith(CRATE_PREFIXES):
            problems.append("Cargo.lock package %s changes" % name)
    return problems


def known_crates(lock):
    return {name for name in lock_crates(lock) if str(name).startswith(CRATE_PREFIXES)}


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
        if "Cargo.toml" in files or "Cargo.lock" in files:
            base_lock = tomllib.loads(read("base", "Cargo.lock") or "")
            if "Cargo.toml" in files:
                problems += cargo_toml_problems(tomllib.loads(read("base", "Cargo.toml") or ""),
                                                tomllib.loads(read("head", "Cargo.toml") or ""), known_crates(base_lock))
            if "Cargo.lock" in files:
                problems += cargo_lock_problems(base_lock, tomllib.loads(read("head", "Cargo.lock") or ""))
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
