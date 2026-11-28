import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import coverage  # noqa: E402

BUN = """TN:
SF:src/a.ts
FNF:1
FNH:1
DA:1,1
DA:2,1
DA:3,0
DA:4,1
LF:4
LH:3
end_of_record
TN:
SF:src/b.ts
DA:1,2
DA:2,0
LF:2
LH:1
end_of_record
"""

GRCOV = """TN:
SF:./src/lib.rs
FN:1,foo
FNDA:1,foo
DA:1,3
DA:2,0
BRDA:2,0,0,-
LF:2
LH:1
end_of_record
SF:/home/runner/.cargo/registry/src/dep/lib.rs
DA:1,1
LF:1
LH:1
end_of_record
"""

DIFF = """diff --git a/src/a.ts b/src/a.ts
index 1..2 100644
--- a/src/a.ts
+++ b/src/a.ts
@@ -1,0 +2,2 @@
+covered
+uncovered
@@ -10 +11 @@
-old
+not coverable
diff --git a/src/gone.ts b/src/gone.ts
deleted file mode 100644
--- a/src/gone.ts
+++ /dev/null
@@ -1,2 +0,0 @@
-x
-y
diff --git a/src/old.ts b/src/b.ts
similarity index 90%
rename from src/old.ts
rename to src/b.ts
--- a/src/old.ts
+++ b/src/b.ts
@@ -1 +1 @@
-was
+now
diff --git a/README.md b/README.md
--- a/README.md
+++ b/README.md
@@ -1 +1,2 @@
+text
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.root = self.dir.name

    def tearDown(self):
        self.dir.cleanup()

    def write(self, name, text):
        path = os.path.join(self.root, name)
        with open(path, "w") as f:
            f.write(text)
        return path


class LcovTests(Base):
    def test_bun_totals(self):
        lines, summary = coverage.parse_lcov([self.write("lcov.info", BUN)], self.root)
        self.assertEqual(coverage.total_counts(lines, summary), (4, 6))

    def test_grcov_paths_normalised_and_outside_files_dropped(self):
        lines, _ = coverage.parse_lcov([self.write("coverage.lcov", GRCOV)], self.root)
        self.assertEqual(list(lines), ["src/lib.rs"])

    def test_absolute_path_inside_root_made_relative(self):
        text = f"SF:{self.root}/src/a.ts\nDA:1,1\nend_of_record\n"
        lines, _ = coverage.parse_lcov([self.write("l", text)], self.root)
        self.assertEqual(list(lines), ["src/a.ts"])

    def test_merge_two_files(self):
        a = self.write("a", "SF:src/x.ts\nDA:1,0\nDA:2,0\nend_of_record\n")
        b = self.write("b", "SF:./src/x.ts\nDA:2,1\nDA:3,1\nend_of_record\nSF:src/lib.rs\nDA:1,0\nend_of_record\n")
        lines, summary = coverage.parse_lcov([a, b], self.root)
        self.assertEqual(lines["src/x.ts"], {1: 0, 2: 1, 3: 1})
        self.assertEqual(coverage.total_counts(lines, summary), (2, 4))

    def test_lf_lh_without_da(self):
        lines, summary = coverage.parse_lcov([self.write("l", "SF:src/x.ts\nLF:10\nLH:7\nend_of_record\n")], self.root)
        self.assertEqual(coverage.total_counts(lines, summary), (7, 10))

    def test_missing_file_ignored(self):
        lines, summary = coverage.parse_lcov([os.path.join(self.root, "nope")], self.root)
        self.assertEqual((lines, summary), ({}, {}))


class DiffTests(unittest.TestCase):
    def test_added_lines(self):
        added = coverage.parse_diff(DIFF)
        self.assertEqual(added, {"src/a.ts": {2, 3, 11}, "src/b.ts": {1}, "README.md": {1}})

    def test_deleted_only(self):
        self.assertEqual(coverage.parse_diff("--- a/x\n+++ /dev/null\n@@ -1 +0,0 @@\n-gone\n"), {})

    def test_context_lines_counted(self):
        added = coverage.parse_diff("+++ b/x\n@@ -1,3 +1,4 @@\n a\n+b\n c\n+d\n")
        self.assertEqual(added, {"x": {2, 4}})

    def test_patch_counts(self):
        lines = {"src/a.ts": {1: 1, 2: 1, 3: 0, 4: 1}, "src/b.ts": {1: 2, 2: 0}}
        self.assertEqual(coverage.patch_counts(lines, coverage.parse_diff(DIFF)), (2, 3))


class ReportTests(Base):
    def lcov(self, covered, coverable):
        das = "".join(f"DA:{i},{1 if i <= covered else 0}\n" for i in range(1, coverable + 1))
        return [self.write("lcov.info", f"SF:src/a.ts\n{das}end_of_record\n")]

    def test_at_threshold_passes(self):
        md, out, code = coverage.report(self.lcov(80, 100), 80, 80, True, "push", root=self.root)
        self.assertEqual(code, 0)
        self.assertEqual(out, {"total": "80.0", "result": "pass"})
        self.assertIn("| Total | 80.0% | 80/100 | 80% | pass |", md)
        self.assertNotIn("Patch", md)

    def test_below_threshold_fails_with_shortfall(self):
        md, out, code = coverage.report(self.lcov(79, 100), 80, 80, True, "push", root=self.root)
        self.assertEqual(code, 1)
        self.assertEqual(out["result"], "fail")
        self.assertIn("| Total | 79.0% | 79/100 | 80% | fail (1 pp below) |", md)

    def test_just_below_does_not_display_threshold(self):
        md, out, code = coverage.report(self.lcov(1599, 2000), 80, 80, True, "push", root=self.root)
        self.assertEqual(code, 1)
        self.assertEqual(out["total"], "79.9")
        self.assertIn("fail (0.1 pp below)", md)

    def test_gate_off_reports_but_passes(self):
        md, out, code = coverage.report(self.lcov(50, 100), 80, 80, False, "push", root=self.root)
        self.assertEqual(code, 0)
        self.assertEqual(out["result"], "fail")
        self.assertIn("not gated (30 pp below)", md)
        self.assertIn("gate is off", md)

    def test_gate_off_passing_says_not_gated(self):
        md, _, _ = coverage.report(self.lcov(90, 100), 80, 80, False, "push", root=self.root)
        self.assertIn("| 80% | not gated |", md)

    def test_no_lcov_passes(self):
        md, out, code = coverage.report([os.path.join(self.root, "none")], 80, 80, True, "pr", "", self.root)
        self.assertEqual(code, 0)
        self.assertEqual(out, {"total": "", "result": "no-data"})
        self.assertIn("No coverage data", md)

    def test_patch_fails(self):
        diff = "+++ b/src/a.ts\n@@ -0,0 +90,11 @@\n" + "+x\n" * 11
        md, out, code = coverage.report(self.lcov(95, 100), 80, 80, True, "pr", diff, self.root)
        self.assertEqual(code, 1)
        self.assertIn("| Total | 95.0% | 95/100 | 80% | pass |", md)
        self.assertIn("| Patch | 54.5% | 6/11 | 80% | fail (25.5 pp below) |", md)

    def test_patch_no_coverable_lines(self):
        diff = "+++ b/README.md\n@@ -0,0 +1 @@\n+x\n"
        md, out, code = coverage.report(self.lcov(90, 100), 80, 80, True, "pr", diff, self.root)
        self.assertEqual(code, 0)
        self.assertIn("| Patch | n/a (no coverable lines changed) | 0/0 | 80% | pass |", md)

    def test_custom_thresholds(self):
        diff = "+++ b/src/a.ts\n@@ -0,0 +100 @@\n+x\n"
        md, out, code = coverage.report(self.lcov(45, 100), 40, 0, True, "pr", diff, self.root)
        self.assertEqual(code, 0)
        self.assertIn("| 40% | pass |", md)
        self.assertIn("| Patch | 0.0% | 0/1 | 0% | pass |", md)


if __name__ == "__main__":
    unittest.main()
