"""Line coverage report and gate from lcov files.

Reads the lcov files given in LCOV (space-separated), writes a Markdown table to
$GITHUB_STEP_SUMMARY and sets the outputs `total` and `result` in $GITHUB_OUTPUT.
In `pr` mode it also measures patch coverage over the lines added between
HEAD^1 and HEAD. It exits 1 only when GATE is true and a threshold fails.
"""

import math
import os
import re
import subprocess
import sys

HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


def normalise(path, root):
    path = path.strip()
    if os.path.isabs(path):
        rel = os.path.relpath(path, root)
        if rel.startswith(".."):
            return None
        path = rel
    path = os.path.normpath(path).replace(os.sep, "/")
    return path


def parse_lcov(paths, root):
    """Return {file: {line: hits}} for files with DA records, and {file: (lh, lf)} for those without."""
    lines = {}
    summary = {}
    for p in paths:
        if not os.path.isfile(p):
            continue
        current = None
        lf = lh = None
        with open(p, encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if line.startswith("SF:"):
                    current = normalise(line[3:], root)
                    lf = lh = None
                elif current is None:
                    continue
                elif line.startswith("DA:"):
                    parts = line[3:].split(",")
                    number, hits = int(parts[0]), int(float(parts[1]))
                    file_lines = lines.setdefault(current, {})
                    file_lines[number] = max(file_lines.get(number, 0), hits)
                elif line.startswith("LF:"):
                    lf = int(line[3:])
                elif line.startswith("LH:"):
                    lh = int(line[3:])
                elif line == "end_of_record":
                    if current not in lines and lf is not None:
                        prev = summary.get(current, (0, 0))
                        summary[current] = (max(prev[0], lh or 0), max(prev[1], lf))
                    current = None
    for name in lines:
        summary.pop(name, None)
    return lines, summary


def total_counts(lines, summary):
    covered = sum(1 for f in lines.values() for h in f.values() if h > 0)
    coverable = sum(len(f) for f in lines.values())
    for lh, lf in summary.values():
        covered += lh
        coverable += lf
    return covered, coverable


def parse_diff(text):
    """Return {file: set(added line numbers)} from a unified diff."""
    added = {}
    current = None
    number = 0
    for line in text.splitlines():
        if line.startswith("+++ "):
            target = line[4:].strip()
            if target.startswith('"') and target.endswith('"'):
                target = target[1:-1]
            current = None if target == "/dev/null" else target[2:] if target.startswith("b/") else target
            continue
        if line.startswith("--- ") or line.startswith("diff ") or line.startswith("index "):
            continue
        m = HUNK.match(line)
        if m:
            number = int(m.group(1))
            continue
        if current is None:
            continue
        if line.startswith("+"):
            added.setdefault(current, set()).add(number)
            number += 1
        elif line.startswith(" "):
            number += 1
    return added


def patch_counts(lines, added):
    covered = coverable = 0
    for name, numbers in added.items():
        file_lines = lines.get(name)
        if not file_lines:
            continue
        for n in numbers:
            if n in file_lines:
                coverable += 1
                if file_lines[n] > 0:
                    covered += 1
    return covered, coverable


def pct(covered, coverable):
    return math.floor(covered * 1000 / coverable) / 10


def fmt_min(value):
    return f"{value:g}%"


def evaluate(name, covered, coverable, minimum, gate):
    """Return (row, failed) for one summary table row."""
    if coverable == 0:
        return f"| {name} | n/a (no coverable lines changed) | 0/0 | {fmt_min(minimum)} | pass |", False
    value = covered * 100 / coverable
    failed = value < minimum
    if failed:
        shortfall = f"{math.ceil((minimum - value) * 10) / 10:g} pp below"
        result = f"fail ({shortfall})" if gate else f"not gated ({shortfall})"
    else:
        result = "pass" if gate else "not gated"
    return f"| {name} | {pct(covered, coverable):.1f}% | {covered}/{coverable} | {fmt_min(minimum)} | {result} |", failed


def report(lcov_paths, total_min, patch_min, gate, mode, diff_text=None, root="."):
    """Return (summary markdown, outputs dict, exit code)."""
    lines, summary = parse_lcov(lcov_paths, root)
    total_cov, total_all = total_counts(lines, summary)
    if total_all == 0:
        return "### Coverage\n\nNo coverage data.\n", {"total": "", "result": "no-data"}, 0
    rows = ["| | Coverage | Lines | Threshold | Result |", "|---|---|---|---|---|"]
    row, total_failed = evaluate("Total", total_cov, total_all, total_min, gate)
    rows.append(row)
    patch_failed = False
    if mode == "pr":
        patch_cov, patch_all = patch_counts(lines, parse_diff(diff_text or ""))
        row, patch_failed = evaluate("Patch", patch_cov, patch_all, patch_min, gate)
        rows.append(row)
    failed = total_failed or patch_failed
    outputs = {"total": f"{pct(total_cov, total_all):.1f}", "result": "fail" if failed else "pass"}
    markdown = "### Coverage\n\n" + "\n".join(rows) + "\n"
    if not gate:
        markdown += "\nThe coverage gate is off, so this check does not fail on coverage.\n"
    return markdown, outputs, 1 if gate and failed else 0


def main():
    lcov_paths = os.environ.get("LCOV", "").split()
    total_min = float(os.environ.get("TOTAL_MIN") or 80)
    patch_min = float(os.environ.get("PATCH_MIN") or 80)
    gate = os.environ.get("GATE", "false").strip().lower() == "true"
    mode = os.environ.get("MODE", "push").strip()
    if mode not in ("pr", "push"):
        sys.exit(f"mode must be pr or push, not {mode!r}")
    diff_text = None
    if mode == "pr":
        diff_text = subprocess.run(
            ["git", "diff", "--unified=0", "--no-color", "--no-ext-diff", "HEAD^1", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout
    markdown, outputs, code = report(lcov_paths, total_min, patch_min, gate, mode, diff_text, os.getcwd())
    print(markdown)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
            f.write(markdown)
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
            for key, value in outputs.items():
                f.write(f"{key}={value}\n")
    sys.exit(code)


if __name__ == "__main__":
    main()
