#!/usr/bin/env python3
"""Unit tests for release_impact.py. Run: python3 -I actions/dependency-update-title/test_release_impact.py"""
import importlib.util
import json
import os
import unittest

spec = importlib.util.spec_from_file_location(
    "release_impact", os.path.join(os.path.dirname(os.path.abspath(__file__)), "release_impact.py"))
ri = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ri)

PKG = {"name": "@flowscripter/example", "version": "0.0.0",
       "dependencies": {"@flowscripter/lib": "1.3.2"},
       "devDependencies": {"oxlint": "1.96.0"},
       "peerDependencies": {"typescript": "^7.0.2"}}

LOCK = """{
  "lockfileVersion": 1,
  "workspaces": {
    "": {
      "name": "@flowscripter/example",
      "dependencies": {
        "@flowscripter/lib": "1.3.2",
      },
      "devDependencies": {
        "oxlint": "1.96.0",
      },
      "peerDependencies": {
        "typescript": "^7.0.2",
      },
    },
  },
  "packages": {
    "@flowscripter/lib": ["@flowscripter/lib@1.3.2", "", { "dependencies": { "@flowscripter/loader": "^1.2.0", "left-pad": "^1.0.0" }, "peerDependencies": { "typescript": "^7.0.2" } }, "sha512-lib"],

    "@flowscripter/loader": ["@flowscripter/loader@1.2.0", "", {}, "sha512-loader"],

    "@flowscripter/lib/left-pad": ["left-pad@1.0.0", "", {}, "sha512-nested"],

    "left-pad": ["left-pad@2.0.0", "", {}, "sha512-top"],

    "oxlint": ["oxlint@1.96.0", "", {}, "sha512-oxlint"],

    "typescript": ["typescript@7.0.2", "", {}, "sha512-ts"],
  }
}
"""


def bun(base_pkg, base_lock, head_pkg, head_lock):
    files = {"base": {"package.json": json.dumps(base_pkg), "bun.lock": base_lock},
             "head": {"package.json": json.dumps(head_pkg), "bun.lock": head_lock}}
    return ri.runtime_changes(lambda side, path: files[side].get(path))


def with_deps(field, **deps):
    return dict(PKG, **{field: dict(PKG[field], **deps)})


class Bun(unittest.TestCase):
    def test_dev_dependency_bump_is_dev_only(self):
        lock = LOCK.replace("1.96.0", "1.97.0").replace("sha512-oxlint", "sha512-oxlint2")
        self.assertEqual(bun(PKG, LOCK, with_deps("devDependencies", oxlint="1.97.0"), lock), [])

    def test_peer_resolution_in_lock_is_dev_only(self):
        lock = LOCK.replace("typescript@7.0.2", "typescript@7.0.3").replace("sha512-ts", "sha512-ts2")
        self.assertEqual(bun(PKG, LOCK, PKG, lock), [])

    def test_runtime_dependency_bump_is_runtime(self):
        lock = LOCK.replace("lib@1.3.2", "lib@1.4.0")
        changes = bun(PKG, LOCK, with_deps("dependencies", **{"@flowscripter/lib": "1.4.0"}), lock)
        self.assertIn("package.json dependencies changed", changes)
        self.assertIn("bun.lock runtime package @flowscripter/lib changed", changes)

    def test_peer_dependency_range_change_is_runtime(self):
        self.assertEqual(bun(PKG, LOCK, with_deps("peerDependencies", typescript="^7.1.0"), LOCK),
                         ["package.json peerDependencies changed"])

    def test_transitive_lock_change_is_runtime(self):
        lock = LOCK.replace("loader@1.2.0", "loader@1.2.1")
        self.assertEqual(bun(PKG, LOCK, PKG, lock), ["bun.lock runtime package @flowscripter/loader changed"])

    def test_nested_package_resolves_before_top_level(self):
        nested = LOCK.replace("sha512-nested", "sha512-nested2")
        self.assertEqual(bun(PKG, LOCK, PKG, nested), ["bun.lock runtime package @flowscripter/lib/left-pad changed"])
        top = LOCK.replace("sha512-top", "sha512-top2")
        self.assertEqual(bun(PKG, LOCK, PKG, top), [])

    def test_unresolvable_lock_counts_as_runtime(self):
        lock = LOCK.replace('"@flowscripter/loader": ["', '"@flowscripter/gone": ["')
        self.assertTrue(bun(PKG, LOCK, PKG, lock)[0].startswith("could not compare"))

    def test_unparseable_manifest_counts_as_runtime(self):
        self.assertTrue(bun(PKG, LOCK, PKG, "{")[0].startswith("could not compare"))


TOML = """[package]
name = "flowscripter_example"
version = "0.1.0"

[dependencies]
serde = "1.0.1"

[target.'cfg(windows)'.dependencies]
winapi = "0.3.0"

[dev-dependencies]
criterion = "0.5.0"
"""

CARGO_LOCK = """version = 4

[[package]]
name = "flowscripter_example"
version = "0.1.0"
dependencies = [
 "criterion",
 "serde",
 "winapi",
]

[[package]]
name = "serde"
version = "1.0.1"
source = "registry+https://github.com/rust-lang/crates.io-index"
dependencies = [
 "itoa 1.0.0",
]

[[package]]
name = "itoa"
version = "1.0.0"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "itoa"
version = "0.4.0"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "winapi"
version = "0.3.0"
source = "registry+https://github.com/rust-lang/crates.io-index"

[[package]]
name = "criterion"
version = "0.5.0"
source = "registry+https://github.com/rust-lang/crates.io-index"
dependencies = [
 "itoa 0.4.0",
]
"""


def cargo(head_toml, head_lock):
    files = {"base": {"Cargo.toml": TOML, "Cargo.lock": CARGO_LOCK},
             "head": {"Cargo.toml": head_toml, "Cargo.lock": head_lock}}
    return ri.runtime_changes(lambda side, path: files[side].get(path))


class Cargo(unittest.TestCase):
    def test_dev_dependency_bump_is_dev_only(self):
        toml = TOML.replace('criterion = "0.5.0"', 'criterion = "0.6.0"')
        lock = CARGO_LOCK.replace('version = "0.5.0"', 'version = "0.6.0"').replace('"itoa 0.4.0"', '"itoa 0.4.1"') \
            .replace('version = "0.4.0"', 'version = "0.4.1"')
        self.assertEqual(cargo(toml, lock), [])

    def test_runtime_dependency_bump_is_runtime(self):
        toml = TOML.replace('serde = "1.0.1"', 'serde = "1.0.2"')
        lock = CARGO_LOCK.replace('version = "1.0.1"', 'version = "1.0.2"')
        changes = cargo(toml, lock)
        self.assertIn("Cargo.toml runtime dependencies changed", changes)
        self.assertIn("Cargo.lock runtime package serde 1.0.2 changed", changes)

    def test_target_dependency_lock_bump_is_runtime(self):
        lock = CARGO_LOCK.replace('version = "0.3.0"', 'version = "0.3.1"')
        self.assertIn("Cargo.lock runtime package winapi 0.3.1 changed", cargo(TOML, lock))

    def test_transitive_lock_bump_is_runtime(self):
        lock = CARGO_LOCK.replace('"itoa 1.0.0"', '"itoa 1.0.1"').replace('version = "1.0.0"', 'version = "1.0.1"')
        self.assertIn("Cargo.lock runtime package itoa 1.0.1 changed", cargo(TOML, lock))

    def test_missing_root_package_counts_as_runtime(self):
        self.assertTrue(cargo(TOML.replace("flowscripter_example", "renamed"), CARGO_LOCK)[0].startswith("could not compare"))


if __name__ == "__main__":
    unittest.main()
