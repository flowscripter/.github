#!/usr/bin/env python3
"""Unit tests for the pure functions in repos-graph.py. Run: python3 -I scripts/test_repos_graph.py"""
import importlib.util
import json
import os
import unittest

spec = importlib.util.spec_from_file_location(
    "repos_graph", os.path.join(os.path.dirname(os.path.abspath(__file__)), "repos-graph.py"))
rg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rg)


def pkg(name, **deps):
    return json.dumps(dict(name=name, **deps))


CARGO = '''[package]
name = "crate_a"

[dependencies]
lib_b = "1"

[build-dependencies]
build_c = "1"

[dev-dependencies]
test_d = "1"
lib_b = "1"
'''


class ParseManifest(unittest.TestCase):
    def test_package_json_dev_only(self):
        names, deps, dev = rg.parse_manifest(pkg(
            "a", dependencies={"r": "1"}, peerDependencies={"p": "1"},
            optionalDependencies={"o": "1"}, devDependencies={"d": "1"}), None)
        self.assertEqual(names, ["a"])
        self.assertEqual(deps, {"r", "p", "o"})
        self.assertEqual(dev, {"d"})

    def test_runtime_wins_over_dev(self):
        _, deps, dev = rg.parse_manifest(pkg("a", dependencies={"r": "1"}, devDependencies={"r": "1"}), None)
        self.assertEqual(deps, {"r"})
        self.assertEqual(dev, set())

    def test_private_package_is_not_published(self):
        names, _, _ = rg.parse_manifest(json.dumps({"name": "a", "private": True}), None)
        self.assertEqual(names, [])

    def test_cargo_sections(self):
        names, deps, dev = rg.parse_manifest(None, CARGO)
        self.assertEqual(names, ["crate_a"])
        self.assertEqual(deps, {"lib_b", "build_c"})
        self.assertEqual(dev, {"test_d"})


class Build(unittest.TestCase):
    def setUp(self):
        self.info, self.edges, self.dev = rg.build({
            "api": (["@f/api"], set(), set()),
            "plugin": (["@f/plugin"], {"@f/api"}, set()),
            "gateway": (["@f/gateway"], {"@f/api"}, {"@f/plugin", "@f/api", "@f/gateway", "third-party"}),
        })

    def test_edges(self):
        self.assertEqual(self.edges["gateway"], {"api"})
        self.assertEqual(self.dev["gateway"], {"plugin"})
        self.assertEqual(self.dev["plugin"], set())

    def test_render(self):
        text = rg.render(self.info, self.edges, self.dev)
        self.assertIn('  "plugin":\n    packages: ["@f/plugin"]\n    depends_on: ["api"]\n'
                      '    dev_depends_on: []\n    dependents: []\n    dev_dependents: ["gateway"]\n', text)
        self.assertIn('  "gateway":\n    packages: ["@f/gateway"]\n    depends_on: ["api"]\n'
                      '    dev_depends_on: ["plugin"]\n    dependents: []\n    dev_dependents: []\n', text)
        self.assertIn('    dependents: ["gateway", "plugin"]\n', text)

    def test_release_order_includes_dev_edges(self):
        text = rg.render(self.info, self.edges, self.dev)
        order = [line[4:].strip('"') for line in text.split("release_order:\n")[1].splitlines()]
        self.assertEqual(order, ["api", "plugin", "gateway"])


if __name__ == "__main__":
    unittest.main()
