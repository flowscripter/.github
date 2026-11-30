"""Write the README badges as SVGs and force-push them to the orphan `badges` branch.

Inputs come from the environment: VERSION, COVERAGE (percentage, empty for no data),
DOCS_URL (empty means no docs badge), TOKEN, GITHUB_REPOSITORY, GITHUB_SERVER_URL and GITHUB_RUN_ID.
Next to the SVGs it writes coverage.md, the page the README coverage badge links to, with a link to the run.
Each run pushes a single fresh orphan commit, so the branch never grows.
"""

import base64
import json
import os
import re
import subprocess
import sys
import tempfile
from xml.sax.saxutils import escape

BLUE = "#007ec6"
GREEN = "#4c1"
YELLOW = "#dfb317"
RED = "#e05d44"
GREY = "#9f9f9f"
LABEL = "#555"

TEMPLATE = """<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="20" role="img" aria-label="{label}: {message}">
<title>{label}: {message}</title>
<linearGradient id="s" x2="0" y2="100%"><stop offset="0" stop-color="#bbb" stop-opacity=".1"/><stop offset="1" stop-opacity=".1"/></linearGradient>
<clipPath id="r"><rect width="{width}" height="20" rx="3" fill="#fff"/></clipPath>
<g clip-path="url(#r)"><rect width="{lw}" height="20" fill="{label_color}"/><rect x="{lw}" width="{mw}" height="20" fill="{color}"/><rect width="{width}" height="20" fill="url(#s)"/></g>
<g fill="#fff" text-anchor="middle" font-family="Verdana,Geneva,DejaVu Sans,sans-serif" font-size="11">
<text x="{lx}" y="15" fill="#010101" fill-opacity=".3">{label}</text><text x="{lx}" y="14">{label}</text>
<text x="{mx}" y="15" fill="#010101" fill-opacity=".3">{message}</text><text x="{mx}" y="14">{message}</text>
</g>
</svg>
"""


def text_width(text):
    return round(len(text) * 6.5 + 10)


def svg(label, message, color):
    lw, mw = text_width(label), text_width(message)
    return TEMPLATE.format(
        width=lw + mw,
        lw=lw,
        mw=mw,
        lx=lw / 2,
        mx=lw + mw / 2,
        label=escape(label),
        message=escape(message),
        color=color,
        label_color=LABEL,
    )


def coverage_badge(value):
    if not value:
        return "n/a", GREY
    number = float(value)
    color = RED if number < 60 else YELLOW if number < 80 else GREEN
    return f"{value}%", color


def detect_license(root):
    package = os.path.join(root, "package.json")
    if os.path.isfile(package):
        with open(package, encoding="utf-8") as f:
            value = json.load(f).get("license")
        if isinstance(value, str) and value:
            return value
    cargo = os.path.join(root, "Cargo.toml")
    if os.path.isfile(cargo):
        with open(cargo, encoding="utf-8") as f:
            m = re.search(r'^license\s*=\s*"([^"]+)"', f.read(), re.MULTILINE)
        if m:
            return m.group(1)
    license_file = os.path.join(root, "LICENSE")
    if os.path.isfile(license_file):
        with open(license_file, encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    return line.strip()
    return "unknown"


def coverage_page(version, coverage, run_url):
    figure = "%s%%" % coverage if coverage else "n/a (no coverage data)"
    lines = ["# Coverage", "", "Line coverage: **%s**" % figure, "", "Release: %s" % version, ""]
    if run_url:
        lines.append("Measured by [this release run](%s). Its summary has the coverage report." % run_url)
    else:
        lines.append("No release run has published coverage yet. The next release replaces this page.")
    return "\n".join(lines) + "\n"


def write_badges(out_dir, version, coverage, docs_url, root, run_url=""):
    badges = {
        "coverage.md": coverage_page(version, coverage, run_url),
        "version.svg": svg("version", version, BLUE),
        "coverage.svg": svg("coverage", *coverage_badge(coverage)),
        "license.svg": svg("license", detect_license(root), BLUE),
    }
    if docs_url:
        badges["docs.svg"] = svg("docs", version, BLUE)
    for name, content in badges.items():
        with open(os.path.join(out_dir, name), "w", encoding="utf-8") as f:
            f.write(content)
    return sorted(badges)


def publish(out_dir, remote, token=None):
    env = dict(os.environ)
    if token:
        auth = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        env.update(
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="http.extraheader",
            GIT_CONFIG_VALUE_0=f"AUTHORIZATION: basic {auth}",
        )

    def git(*args):
        subprocess.run(["git", *args], cwd=out_dir, env=env, check=True)

    git("init", "-q", "-b", "badges")
    git("config", "user.name", "github-actions[bot]")
    git("config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    git("add", ".")
    git("commit", "-q", "-m", "chore: update badges")
    git("push", "-q", "--force", remote, "HEAD:refs/heads/badges")


def main():
    version = os.environ.get("VERSION", "").strip()
    if not version:
        sys.exit("VERSION is required")
    repo = os.environ["GITHUB_REPOSITORY"]
    server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
    run_id = os.environ.get("GITHUB_RUN_ID", "").strip()
    run_url = f"{server}/{repo}/actions/runs/{run_id}" if run_id else ""
    with tempfile.TemporaryDirectory() as out_dir:
        names = write_badges(
            out_dir,
            version,
            os.environ.get("COVERAGE", "").strip(),
            os.environ.get("DOCS_URL", "").strip(),
            os.getcwd(),
            run_url,
        )
        publish(out_dir, f"{server}/{repo}.git", os.environ["TOKEN"])
    print(f"Published {', '.join(names)} to the badges branch of {repo}")


if __name__ == "__main__":
    main()
