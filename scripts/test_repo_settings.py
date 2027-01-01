#!/usr/bin/env python3
"""Unit tests for the pure functions in repo-settings.py. Run: python3 -I scripts/test_repo_settings.py"""
import importlib.util
import os
import unittest

spec = importlib.util.spec_from_file_location(
    "repo_settings", os.path.join(os.path.dirname(os.path.abspath(__file__)), "repo-settings.py"))
rs = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rs)

CODECOV = [{"context": "codecov/patch", "integration_id": 254},
           {"context": "codecov/project", "integration_id": 254}]


def ruleset(checks):
    return {
        "id": 1,
        "name": "main",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": rs.BYPASS_ACTORS,
        "conditions": rs.DEFAULT_CONDITIONS,
        "rules": [{"type": t} for t in rs.SIMPLE_RULES] + [
            {"type": "pull_request", "parameters": dict(rs.PR_DEFAULTS, allowed_merge_methods=["squash"])},
            {"type": "required_status_checks", "parameters": {
                "strict_required_status_checks_policy": True,
                "do_not_enforce_on_create": False,
                "required_status_checks": checks}},
        ],
    }


def contexts(body):
    sc = next(r for r in body["rules"] if r["type"] == "required_status_checks")
    return sc["parameters"]["required_status_checks"]


class RequiredChecks(unittest.TestCase):
    def test_special_repo(self):
        self.assertEqual(rs.required_checks(".github", "special"),
                         ["actionlint", "lint", "agent-config", "test-scripts"])

    def test_type(self):
        self.assertEqual(rs.required_checks("any", "bun-library"), rs.TYPES["bun-library"]["checks"])


class BuildRuleset(unittest.TestCase):
    def test_drops_codecov_contexts(self):
        checks = rs.TYPES["bun-library"]["checks"]
        existing = ruleset([{"context": c, "integration_id": rs.ACTIONS_ID} for c in checks] + CODECOV)
        self.assertEqual([c["context"] for c in contexts(rs.build_ruleset(existing, checks))], checks)

    def test_keeps_existing_integration_id(self):
        existing = ruleset([{"context": "lint", "integration_id": 99}])
        self.assertEqual(contexts(rs.build_ruleset(existing, ["lint", "test"])),
                         [{"context": "lint", "integration_id": 99},
                          {"context": "test", "integration_id": rs.ACTIONS_ID}])

    def test_new_ruleset(self):
        body = rs.build_ruleset(None, ["lint"])
        self.assertEqual(contexts(body), [{"context": "lint", "integration_id": rs.ACTIONS_ID}])
        self.assertEqual(body["conditions"], rs.DEFAULT_CONDITIONS)


class RulesetFindings(unittest.TestCase):
    def test_codecov_context_is_drift(self):
        checks = rs.TYPES["bun-library"]["checks"]
        existing = ruleset([{"context": c, "integration_id": rs.ACTIONS_ID} for c in checks] + CODECOV)
        self.assertIn(("drift", "extra required checks: codecov/patch, codecov/project"),
                      rs.ruleset_findings(existing, checks))

    def test_canonical_is_clean(self):
        checks = rs.TYPES["bun-library"]["checks"]
        existing = ruleset([{"context": c, "integration_id": rs.ACTIONS_ID} for c in checks])
        self.assertEqual(rs.ruleset_findings(existing, checks), [])

    def test_built_ruleset_has_no_drift(self):
        checks = rs.TYPES["bun-library"]["checks"]
        existing = ruleset(CODECOV)
        body = rs.build_ruleset(existing, checks)
        self.assertEqual([f for f in rs.ruleset_findings(body, checks) if f[0] == "drift"], [])



class ManifestDescription(unittest.TestCase):
    def test_package_json_wins(self):
        self.assertEqual(rs.manifest_description('{"description": " A lib "}', 'description = "crate"'), "A lib")

    def test_cargo_when_no_package_json(self):
        self.assertEqual(rs.manifest_description(None, '[package]\nname = "x"\ndescription = "A crate"\n'), "A crate")

    def test_none_when_missing(self):
        self.assertIsNone(rs.manifest_description('{"name": "x"}', None))



class RepoOptions(unittest.TestCase):
    def test_wiki_and_projects_off(self):
        opts = rs.repo_options("runtime")
        self.assertEqual((opts["has_wiki"], opts["has_projects"]), (False, False))

    def test_github_keeps_projects(self):
        opts = rs.repo_options(".github")
        self.assertFalse(opts["has_wiki"])
        self.assertNotIn("has_projects", opts)

    def test_option_diffs_reports_wiki(self):
        repo = dict(rs.REPO_OPTIONS, name="runtime", has_wiki=True, has_projects=False)
        self.assertEqual(rs.option_diffs(repo), {"has_wiki": False})

    def test_template_repo_must_be_template(self):
        self.assertTrue(rs.repo_options("template-bun-webapp")["is_template"])
        self.assertNotIn("is_template", rs.repo_options("runtime"))
        repo = dict(rs.REPO_OPTIONS, name="template-bun-webapp", has_wiki=False, has_projects=False, is_template=False)
        self.assertEqual(rs.option_diffs(repo), {"is_template": True})


class ImmutableReleases(unittest.TestCase):
    def test_enabled(self):
        self.assertEqual(rs.immutable_status(0, '{"enabled": true, "enforced_by_owner": false}', ""), "on")

    def test_disabled_body(self):
        self.assertEqual(rs.immutable_status(0, '{"enabled": false}', ""), "off")

    def test_not_found_means_off(self):
        self.assertEqual(rs.immutable_status(1, '{"message":"Not Found"}', "gh: Not Found (HTTP 404)"), "off")

    def test_forbidden_is_unknown(self):
        self.assertEqual(rs.immutable_status(1, "", "gh: Resource not accessible (HTTP 403)"), "unknown")

    def test_findings_and_apply(self):
        calls = []
        orig_gh, orig_run = rs.gh, rs.run_call
        rs.run_call = lambda m, p, b, d: calls.append((m, p))
        try:
            rs.gh = lambda args, body=None: (1, "", "gh: Not Found (HTTP 404)")
            self.assertEqual(rs.immutable_findings("runtime"), [("drift", "immutable releases are off")])
            rs.apply_immutable("runtime", False)
            rs.gh = lambda args, body=None: (0, '{"enabled": true}', "")
            self.assertEqual(rs.immutable_findings("runtime"), [])
            rs.apply_immutable("runtime", False)
            rs.apply_immutable("new-repo", False, fresh=True)
        finally:
            rs.gh, rs.run_call = orig_gh, orig_run
        self.assertEqual(calls, [("PUT", "repos/flowscripter/runtime/immutable-releases"),
                                 ("PUT", "repos/flowscripter/new-repo/immutable-releases")])


class SecurityUpdates(unittest.TestCase):
    def test_enabled(self):
        self.assertEqual(rs.security_updates_status(0, '{"enabled": true, "paused": false}', ""), "on")

    def test_disabled_body(self):
        self.assertEqual(rs.security_updates_status(0, '{"enabled": false, "paused": false}', ""), "off")

    def test_not_found_means_off(self):
        self.assertEqual(rs.security_updates_status(1, '{"message":"Not Found"}', "gh: Not Found (HTTP 404)"), "off")

    def test_forbidden_is_unknown(self):
        self.assertEqual(rs.security_updates_status(1, "", "gh: Resource not accessible by personal access token (HTTP 403)"), "unknown")

    def test_findings_and_apply(self):
        calls = []
        orig_gh, orig_run = rs.gh, rs.run_call
        rs.run_call = lambda m, p, b, d: calls.append((m, p))
        try:
            rs.gh = lambda args, body=None: (0, '{"enabled": true, "paused": false}', "")
            self.assertEqual(rs.security_updates_findings("runtime"),
                             [("drift", "Dependabot security updates are on, expected off")])
            rs.apply_security_updates("runtime", False)
            rs.gh = lambda args, body=None: (0, '{"enabled": false, "paused": false}', "")
            self.assertEqual(rs.security_updates_findings("runtime"), [])
            rs.apply_security_updates("runtime", False)
            rs.apply_security_updates("new-repo", False, fresh=True)
        finally:
            rs.gh, rs.run_call = orig_gh, orig_run
        self.assertEqual(calls, [("DELETE", "repos/flowscripter/runtime/automated-security-fixes"),
                                 ("DELETE", "repos/flowscripter/new-repo/automated-security-fixes")])


if __name__ == "__main__":
    unittest.main()
