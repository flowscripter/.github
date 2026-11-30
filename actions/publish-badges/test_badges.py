import os
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import badges  # noqa: E402


class SvgTests(unittest.TestCase):
    def test_valid_xml_with_label_and_message(self):
        root = ET.fromstring(badges.svg("version", "v1.2.3", badges.BLUE))
        texts = [t.text for t in root.iter("{http://www.w3.org/2000/svg}text")]
        self.assertEqual(texts, ["version", "version", "v1.2.3", "v1.2.3"])

    def test_escapes_message(self):
        ET.fromstring(badges.svg("license", "A & B <c>", badges.BLUE))

    def test_coverage_bands(self):
        self.assertEqual(badges.coverage_badge("59.9"), ("59.9%", badges.RED))
        self.assertEqual(badges.coverage_badge("60.0"), ("60.0%", badges.YELLOW))
        self.assertEqual(badges.coverage_badge("79.9"), ("79.9%", badges.YELLOW))
        self.assertEqual(badges.coverage_badge("80.0"), ("80.0%", badges.GREEN))
        self.assertEqual(badges.coverage_badge(""), ("n/a", badges.GREY))


class LicenseTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name

    def tearDown(self):
        self.dir.cleanup()

    def write(self, name, text):
        with open(os.path.join(self.root, name), "w") as f:
            f.write(text)

    def test_package_json(self):
        self.write("package.json", '{"license": "MIT"}')
        self.write("LICENSE", "Apache License\n")
        self.assertEqual(badges.detect_license(self.root), "MIT")

    def test_cargo_toml(self):
        self.write("Cargo.toml", '[package]\nname = "x"\nlicense = "Apache-2.0"\n')
        self.assertEqual(badges.detect_license(self.root), "Apache-2.0")

    def test_license_file_first_line(self):
        self.write("package.json", '{"name": "x"}')
        self.write("LICENSE", "\nMIT License\n\nCopyright\n")
        self.assertEqual(badges.detect_license(self.root), "MIT License")

    def test_unknown(self):
        self.assertEqual(badges.detect_license(self.root), "unknown")


class PublishTests(unittest.TestCase):
    def test_writes_and_force_pushes_single_orphan_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            remote = os.path.join(tmp, "remote.git")
            subprocess.run(["git", "init", "-q", "--bare", remote], check=True)
            with open(os.path.join(tmp, "package.json"), "w") as f:
                f.write('{"license": "MIT"}')
            for run, (coverage, docs) in enumerate([("81.2", "https://example.org/"), ("", "")]):
                out = os.path.join(tmp, f"out{run}")
                os.mkdir(out)
                names = badges.write_badges(out, "v1.0.0", coverage, docs, tmp)
                badges.publish(out, remote)
            self.assertEqual(names, ["coverage.md", "coverage.svg", "license.svg", "version.svg"])
            log = subprocess.run(
                ["git", "-C", remote, "rev-list", "--count", "badges"], capture_output=True, text=True, check=True
            )
            self.assertEqual(log.stdout.strip(), "1")
            files = subprocess.run(
                ["git", "-C", remote, "ls-tree", "--name-only", "badges"], capture_output=True, text=True, check=True
            )
            self.assertEqual(files.stdout.split(), ["coverage.md", "coverage.svg", "license.svg", "version.svg"])
            content = subprocess.run(
                ["git", "-C", remote, "show", "badges:coverage.svg"], capture_output=True, text=True, check=True
            )
            self.assertIn("n/a", content.stdout)

    def test_docs_badge_written_when_docs_url_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = badges.write_badges(tmp, "v2.0.0", "90.0", "https://example.org/", tmp)
            self.assertEqual(names, ["coverage.md", "coverage.svg", "docs.svg", "license.svg", "version.svg"])


class CoveragePageTests(unittest.TestCase):
    def test_links_the_run(self):
        page = badges.coverage_page("v1.2.3", "87.5", "https://github.com/o/r/actions/runs/42")
        self.assertIn("**87.5%**", page)
        self.assertIn("v1.2.3", page)
        self.assertIn("(https://github.com/o/r/actions/runs/42)", page)

    def test_placeholder_without_run(self):
        page = badges.coverage_page("unreleased", "", "")
        self.assertIn("n/a", page)
        self.assertIn("No release run", page)


if __name__ == "__main__":
    unittest.main()
