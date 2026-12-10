"""Decide whether a dependency update changes what a release ships.

An update is dev-only when the published manifest fields and the runtime dependency closure in the lock file
are unchanged: package.json `dependencies`, `peerDependencies` and `optionalDependencies` plus every bun.lock
package reachable from the root's `dependencies` and `optionalDependencies`, or Cargo.toml `[dependencies]`,
`[build-dependencies]` and their target-specific tables plus every Cargo.lock package reachable from them.
Anything that can't be parsed or resolved counts as a runtime change.

Usage: release_impact.py BASE_REF (run in the repo checkout with the updated files in the working tree).
Prints `runtime` or `dev-only`, then the reasons, and exits 0.
"""
import json
import re
import subprocess
import sys
import tomllib

BUN_RUNTIME_FIELDS = ("dependencies", "peerDependencies", "optionalDependencies")
BUN_FOLLOW_FIELDS = ("dependencies", "optionalDependencies")
CARGO_RUNTIME_FIELDS = ("dependencies", "build-dependencies")


def parse_jsonc(text):
    """bun.lock is JSON with trailing commas."""
    return json.loads(re.sub(r",(\s*[}\]])", r"\1", text))


def bun_closure(lock):
    """{lock path: entry} for every package reachable from the root workspace's runtime dependencies."""
    packages = lock.get("packages") or {}
    root = (lock.get("workspaces") or {}).get("", {})
    out = {}
    todo = [("", name) for field in BUN_FOLLOW_FIELDS for name in root.get(field) or {}]
    while todo:
        parent, name = todo.pop()
        path = resolve_bun(packages, parent, name)
        if path is None:
            raise ValueError("bun.lock does not resolve %s" % name)
        if path in out:
            continue
        entry = packages[path]
        out[path] = entry
        meta = next((e for e in entry[1:] if isinstance(e, dict)), {}) if isinstance(entry, list) else {}
        todo += [(path, dep) for field in BUN_FOLLOW_FIELDS for dep in meta.get(field) or {}]
    return out


def resolve_bun(packages, parent, name):
    """Node-style lookup: `parent/name`, then each ancestor's `.../name`, then top-level `name`."""
    tokens, segments = parent.split("/") if parent else [], []
    while tokens:
        t = tokens.pop(0)
        segments.append(t + "/" + tokens.pop(0) if t.startswith("@") and tokens else t)
    for i in range(len(segments), 0, -1):
        candidate = "/".join(segments[:i] + [name])
        if candidate in packages:
            return candidate
    return name if name in packages else None


def bun_changes(read):
    changes = []
    old_pkg, new_pkg = json.loads(read("base", "package.json") or "{}"), json.loads(read("head", "package.json") or "{}")
    changes += ["package.json %s changed" % f for f in BUN_RUNTIME_FIELDS if old_pkg.get(f) != new_pkg.get(f)]
    old_lock, new_lock = read("base", "bun.lock"), read("head", "bun.lock")
    if old_lock is not None or new_lock is not None:
        old, new = bun_closure(parse_jsonc(old_lock or "{}")), bun_closure(parse_jsonc(new_lock or "{}"))
        changes += ["bun.lock runtime package %s changed" % p for p in sorted(set(old) | set(new)) if old.get(p) != new.get(p)]
    return changes


def cargo_runtime_tables(manifest):
    tables = [manifest.get(f) or {} for f in CARGO_RUNTIME_FIELDS]
    for target in (manifest.get("target") or {}).values():
        tables += [target.get(f) or {} for f in CARGO_RUNTIME_FIELDS]
    return tables


def cargo_runtime_names(manifest):
    """Crate names (after `package = ...` renames) of the runtime dependencies in a parsed Cargo.toml."""
    names = set()
    for table in cargo_runtime_tables(manifest):
        for key, spec in table.items():
            names.add(spec.get("package", key) if isinstance(spec, dict) else key)
    return names


def cargo_closure(manifest, lock):
    """{(name, version): entry} for every Cargo.lock package reachable from the runtime dependencies."""
    packages = lock.get("package") or []
    by_name = {}
    for p in packages:
        by_name.setdefault(p.get("name"), []).append(p)
    root_name = (manifest.get("package") or {}).get("name")
    roots = by_name.get(root_name) or []
    if len(roots) != 1:
        raise ValueError("Cargo.lock does not list package %s once" % root_name)
    wanted = cargo_runtime_names(manifest)
    todo = [d for d in roots[0].get("dependencies") or [] if d.split(" ")[0] in wanted]
    out = {}
    while todo:
        ref = todo.pop().split(" ")
        candidates = [p for p in by_name.get(ref[0]) or [] if len(ref) < 2 or p.get("version") == ref[1]]
        if len(candidates) != 1:
            raise ValueError("Cargo.lock does not resolve %s" % " ".join(ref))
        p = candidates[0]
        key = (p["name"], p.get("version"))
        if key in out:
            continue
        out[key] = p
        todo += p.get("dependencies") or []
    return out


def cargo_changes(read):
    old_manifest, new_manifest = tomllib.loads(read("base", "Cargo.toml") or ""), tomllib.loads(read("head", "Cargo.toml") or "")
    changes = ["Cargo.toml runtime dependencies changed"] if cargo_runtime_tables(old_manifest) != cargo_runtime_tables(new_manifest) else []
    old = cargo_closure(old_manifest, tomllib.loads(read("base", "Cargo.lock") or ""))
    new = cargo_closure(new_manifest, tomllib.loads(read("head", "Cargo.lock") or ""))
    changes += ["Cargo.lock runtime package %s %s changed" % k for k in sorted(set(old) | set(new)) if old.get(k) != new.get(k)]
    return changes


def runtime_changes(read):
    """read(side, path) returns the file text or None, side 'base' or 'head'. Returns the runtime changes."""
    try:
        if read("head", "package.json") is not None:
            return bun_changes(read)
        if read("head", "Cargo.toml") is not None:
            return cargo_changes(read)
        return ["no package.json or Cargo.toml"]
    except (ValueError, TypeError, KeyError, AttributeError, IndexError) as e:
        return ["could not compare the manifests: %s" % e]


def main():
    base = sys.argv[1]

    def read(side, path):
        if side == "head":
            try:
                with open(path, encoding="utf-8") as f:
                    return f.read()
            except FileNotFoundError:
                return None
        r = subprocess.run(["git", "show", "%s:%s" % (base, path)], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None

    changes = runtime_changes(read)
    print("runtime" if changes else "dev-only")
    for c in changes:
        print("- " + c)
    return 0


if __name__ == "__main__":
    sys.exit(main())
