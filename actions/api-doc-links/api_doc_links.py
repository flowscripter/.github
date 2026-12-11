#!/usr/bin/env python3
"""Link exported symbol names in README.md and README/*.md to the hosted API docs.

A reference is an inline code span in prose whose whole text is a symbol name, for example
`NpmjsPluginRepository`. The symbol index comes from the repo's own typedoc build
(<typedoc-dir>/assets/navigation.js), its own rustdoc build (<rustdoc-dir>/all.html), and the
published docs of its flowscripter dependencies (package.json and Cargo.toml), in that order.

  --fix    rewrite the files in place
  --check  report missing and stale links, exit 1 when there are any
  --probe  request every owned link and report any that doesn't return 200

Opt-outs, in the Markdown file: <!-- api-doc-links: ignore Name OtherName --> skips those names in
that file, and <!-- api-doc-links: ignore-file --> skips the file.

Exit codes: 0 clean, 1 findings, 2 an index could not be read or fetched.
"""

import argparse
import base64
import json
import os
import re
import subprocess
import sys
import time
import tomllib
import urllib.error
import urllib.request
import zlib
from pathlib import Path

PAGES = "https://flowscripter.github.io/"
DOCS_RS = "https://docs.rs/"
OWNED_URL = re.compile(r"https://(flowscripter\.github\.io/|docs\.rs/flowscripter[_-])")
SCOPE = "@flowscripter/"
FIX_COMMAND = "python3 -I ~/projects/flowscripter/.github/actions/api-doc-links/api_doc_links.py --fix"
RETRIES = 3
RETRY_SLEEP = 5

RUST_ITEM = re.compile(
    r'href="((?:\w+/)*(?:struct|enum|fn|trait|type|macro|constant|static|union|attr|derive|traitalias)'
    r'\.(\w+)\.html)"'
)
NAVIGATION_DATA = re.compile(r'navigationData\s*=\s*"([A-Za-z0-9+/=]+)"')

FENCE = re.compile(r"^\s*(`{3,}|~{3,})")
HEADING = re.compile(r"^ {0,3}#{1,6}(\s|$)")
SETEXT = re.compile(r"^ {0,3}(=+|-+)\s*$")
LIST_ITEM = re.compile(r"^\s*([-*+]|\d+[.)])\s")
HTML_START = re.compile(r"^ {0,3}(<[A-Za-z/]|<!)")
COMMENT = re.compile(r"<!--.*?-->", re.S)
IGNORE = re.compile(r"<!--\s*api-doc-links:\s*ignore\s+(.*?)\s*-->", re.S)
IGNORE_FILE = re.compile(r"<!--\s*api-doc-links:\s*ignore-file\s*-->")
CODE_RUN = re.compile(r"`+")
LINK = re.compile(r"(!?)\[([^\[\]]*)\]\(\s*<?([^()\s<>]*)>?(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")
REF_LINK = re.compile(r"!?\[[^\[\]]*\]\[[^\[\]]*\]")


class IndexError_(Exception):
    pass


def request(url):
    """GET url, returning (status, body). Network failures raise OSError."""
    req = urllib.request.Request(url, headers={"User-Agent": "flowscripter-api-doc-links"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, b""


def get(url):
    """request() with retries on network errors, 429 and 5xx. Returns (status, body) or raises IndexError_."""
    problem = None
    for attempt in range(RETRIES):
        try:
            status, body = request(url)
            if status != 429 and status < 500:
                return status, body
            problem = f"HTTP {status}"
        except OSError as e:
            problem = str(e)
        if attempt < RETRIES - 1:
            time.sleep(RETRY_SLEEP * (attempt + 1))
    raise IndexError_(f"{url}: {problem} after {RETRIES} attempts")


def fetch(url):
    """Body of url, or None when it is 404."""
    status, body = get(url)
    if status == 404:
        return None
    if status != 200:
        raise IndexError_(f"{url}: HTTP {status}")
    return body.decode("utf-8")


def typedoc_symbols(navigation_js):
    """{name: path} from typedoc's assets/navigation.js. Top-level symbols only; folders are walked."""
    m = NAVIGATION_DATA.search(navigation_js)
    if not m:
        raise IndexError_("navigation.js: no navigationData found (typedoc format changed?)")
    try:
        nodes = json.loads(zlib.decompress(base64.b64decode(m.group(1))))
    except (ValueError, zlib.error) as e:
        raise IndexError_(f"navigation.js: cannot decode navigationData: {e}") from e
    if not isinstance(nodes, list):
        raise IndexError_("navigation.js: navigationData is not a list (typedoc format changed?)")
    symbols = {}

    def walk(items):
        for n in items:
            if n.get("path"):
                symbols.setdefault(n["text"], n["path"])
            elif n.get("children"):
                walk(n["children"])

    walk(nodes)
    return symbols


def rustdoc_symbols(all_html):
    """{name: path} from rustdoc's all.html, relative to the crate's doc root."""
    symbols = {}
    for path, name in RUST_ITEM.findall(all_html):
        symbols.setdefault(name, path)
    return symbols


class Index:
    def __init__(self, sources):
        self.sources = sources  # [(label, base_url, {name: path})]

    def resolve(self, name):
        for _, base, symbols in self.sources:
            if name in symbols:
                return base + symbols[name]
        return None

    def judges(self, url):
        return any(url.startswith(base) for _, base, _ in self.sources)


def repo_name():
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"].split("/")[-1]
    try:
        url = subprocess.run(
            ["git", "remote", "get-url", "origin"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    m = re.search(r"[:/]flowscripter/([^/]+?)(\.git)?$", url)
    return m.group(1) if m else None


def crate_names(cargo):
    package = cargo.get("package", {}).get("name")
    if not package:
        return None, None
    return package, cargo.get("lib", {}).get("name", package.replace("-", "_"))


def load_index(repo, typedoc_dir, rustdoc_dir):
    sources = []
    navigation = Path(typedoc_dir) / "assets" / "navigation.js"
    if repo and navigation.is_file():
        sources.append((f"{repo} (typedoc)", f"{PAGES}{repo}/", typedoc_symbols(navigation.read_text())))

    cargo = tomllib.loads(Path("Cargo.toml").read_text()) if Path("Cargo.toml").is_file() else {}
    package, lib = crate_names(cargo)
    if package and rustdoc_dir != "none":
        all_html = Path(rustdoc_dir or f"target/doc/{lib}") / "all.html"
        if all_html.is_file():
            sources.append((f"{package} (rustdoc)", f"{DOCS_RS}{package}/latest/{lib}/", rustdoc_symbols(all_html.read_text())))

    manifest = json.loads(Path("package.json").read_text()) if Path("package.json").is_file() else {}
    deps = []
    for field in ("dependencies", "peerDependencies", "devDependencies"):
        for name in manifest.get(field, {}):
            dep = name[len(SCOPE):] if name.startswith(SCOPE) else None
            if dep and dep != repo and dep not in deps:
                deps.append(dep)
    for dep in deps:
        text = fetch(f"{PAGES}{dep}/assets/navigation.js")
        if text is not None:
            sources.append((f"{dep} (typedoc)", f"{PAGES}{dep}/", typedoc_symbols(text)))

    crates = []
    for field in ("dependencies", "build-dependencies", "dev-dependencies"):
        for name in cargo.get(field, {}):
            if re.match(r"flowscripter[_-]", name) and name != package and name not in crates:
                crates.append(name)
    for crate in crates:
        base = f"{DOCS_RS}{crate}/latest/{crate.replace('-', '_')}/"
        text = fetch(base + "all.html")
        if text is not None:
            sources.append((f"{crate} (docs.rs)", base, rustdoc_symbols(text)))
    return Index(sources)


def markdown_files():
    files = [Path("README.md")] if Path("README.md").is_file() else []
    if Path("README").is_dir():
        files += sorted(Path("README").glob("*.md"))
    return files


def prose_lines(lines):
    """Indices of lines that are prose: not code blocks, HTML blocks or headings."""
    fence = None
    in_html = in_list = in_indented = False
    prev_blank = True
    for i, line in enumerate(lines):
        expanded = line.expandtabs(4)
        stripped = expanded.strip()
        if fence:
            m = FENCE.match(expanded)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not stripped.strip(m.group(1)[0]):
                fence = None
            continue
        if in_html:
            in_html = bool(stripped)
            prev_blank = not stripped
            continue
        if not stripped:
            prev_blank = True
            continue
        indent = len(expanded) - len(expanded.lstrip())
        if indent >= 4 and (prev_blank or in_indented) and not in_list:
            in_indented = True
            continue
        in_indented = False
        was_blank, prev_blank = prev_blank, False
        if LIST_ITEM.match(expanded):
            in_list = True
        elif indent == 0 and was_blank:
            in_list = False
        m = FENCE.match(expanded)
        if m:
            fence = m.group(1)
            continue
        if HTML_START.match(expanded):
            in_html = True
            continue
        if HEADING.match(expanded):
            continue
        if indent < 4 and i + 1 < len(lines) and SETEXT.match(lines[i + 1]) and not LIST_ITEM.match(expanded):
            continue
        yield i


def code_spans(line):
    """[(start, end, text)] of the inline code spans in line, backticks included in start..end."""
    spans = []
    pos = 0
    while m := CODE_RUN.search(line, pos):
        close = m
        while close := CODE_RUN.search(line, close.end()):
            if len(close.group()) == len(m.group()):
                break
        if not close:
            pos = m.end()
            continue
        text = line[m.end() : close.start()]
        if len(text) >= 2 and text[0] == " " and text[-1] == " " and text.strip():
            text = text[1:-1]
        spans.append((m.start(), close.end(), text))
        pos = close.end()
    return spans


def blank_comments(text):
    return COMMENT.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)


def references(text):
    """Yield (line_index, kind, start, end, code, name, url) for each reference in text.

    kind is "code" for a bare code span (url None), or "owned" for a link whose text is a single code
    span and whose URL is one this tool maintains (start..end covers the whole link). code is the code
    span with its backticks.
    """
    lines = blank_comments(text).split("\n")
    for i in prose_lines(lines):
        line = lines[i]
        spans = code_spans(line)
        if not spans:
            continue
        hidden = list(line)
        for s, e, _ in spans:
            hidden[s:e] = "\x00" * (e - s)
        hidden = "".join(hidden)
        links = list(LINK.finditer(hidden))
        refs = list(REF_LINK.finditer(hidden))
        for s, e, name in spans:
            link = next((m for m in links if m.start() <= s and e <= m.end()), None)
            if link is None:
                if not any(m.start() <= s and e <= m.end() for m in refs):
                    yield i, "code", s, e, line[s:e], name, None
                continue
            if not link.group(1) and link.start(2) == s and link.end(2) == e and OWNED_URL.match(link.group(3)):
                yield i, "owned", link.start(), link.end(), line[s:e], name, link.group(3)


def process(text, index):
    """Return (new_text, findings) with findings as (line_number, name, problem, url, expected)."""
    if IGNORE_FILE.search(text):
        return text, []
    ignored = {n for m in IGNORE.finditer(text) for n in m.group(1).split()}
    lines = text.split("\n")
    edits = {}
    findings = []
    for i, kind, s, e, code, name, url in references(text):
        if name in ignored:
            continue
        expected = index.resolve(name)
        if kind == "code":
            if expected:
                findings.append((i + 1, name, "missing", None, expected))
                edits.setdefault(i, []).append((s, e, f"[{code}]({expected})"))
            continue
        if expected == url:
            continue
        if expected:
            findings.append((i + 1, name, "stale", url, expected))
            edits.setdefault(i, []).append((s, e, f"[{code}]({expected})"))
        elif index.judges(url):
            findings.append((i + 1, name, "removed", url, None))
            edits.setdefault(i, []).append((s, e, code))
    for i, line_edits in edits.items():
        line = lines[i]
        for s, e, replacement in sorted(line_edits, reverse=True):
            line = line[:s] + replacement + line[e:]
        lines[i] = line
    return "\n".join(lines), findings


def describe(name, problem, url, expected):
    if problem == "missing":
        return f"`{name}` is not linked; link it to {expected}"
    if problem == "stale":
        return f"`{name}` links to {url}; the current page is {expected}"
    return f"`{name}` links to {url}, but `{name}` is no longer in the API docs; unlink it"


def write_summary(lines):
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if path:
        with open(path, "a") as f:
            f.write("\n".join(lines) + "\n")


def index_line(index):
    if not index.sources:
        return "Symbol indexes: none (no local typedoc or rustdoc build, no dependency docs)"
    return "Symbol indexes: " + ", ".join(f"{label} {len(symbols)}" for label, _, symbols in index.sources)


def run_check_or_fix(index, fix):
    total = []
    for path in markdown_files():
        text = path.read_text()
        new_text, findings = process(text, index)
        if fix and new_text != text:
            path.write_text(new_text)
            print(f"{path}: {len(findings)} links added, updated or removed")
        total += [(path, *f) for f in findings]
    if fix:
        if not total:
            print("No changes")
        return 0
    for path, line, name, problem, url, expected in total:
        print(f"{path}:{line}: {describe(name, problem, url, expected)}")
    summary = ["## API Doc Links", "", index_line(index), ""]
    if total:
        print(f"{len(total)} missing or stale API doc links. Fix them with: {FIX_COMMAND}")
        summary += ["| File | Line | Problem |", "|---|---|---|"]
        summary += [f"| `{p}` | {ln} | {describe(n, pr, u, x)} |" for p, ln, n, pr, u, x in total]
        summary += ["", f"Fix them locally with `{FIX_COMMAND}` (after `bunx typedoc index.ts`, and `cargo doc --no-deps` for a crate)."]
    else:
        print("No missing or stale API doc links")
        summary.append("No missing or stale links in `README.md` and `README/*.md`.")
    write_summary(summary)
    return 1 if total else 0


def run_probe():
    failures = 0
    checked = {}
    for path in markdown_files():
        text = path.read_text()
        if IGNORE_FILE.search(text):
            continue
        for i, kind, _, _, _, name, url in references(text):
            if kind != "owned":
                continue
            if url not in checked:
                try:
                    checked[url] = str(get(url)[0])
                except IndexError_ as e:
                    checked[url] = str(e)
            if checked[url] != "200":
                failures += 1
                print(f"{path}:{i + 1}: `{name}` links to {url}, which returns {checked[url]}")
    print(f"Probed {len(checked)} links, {failures} not 200")
    return 1 if failures else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--fix", action="store_true")
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--probe", action="store_true")
    parser.add_argument("--typedoc-dir", default="docs")
    parser.add_argument("--rustdoc-dir", help="default target/doc/<crate>; none to skip the crate")
    parser.add_argument("--repo", help="default from GITHUB_REPOSITORY or the origin remote")
    args = parser.parse_args(argv)
    if args.probe:
        return run_probe()
    try:
        index = load_index(args.repo or repo_name(), args.typedoc_dir, args.rustdoc_dir)
    except IndexError_ as e:
        print(f"api-doc-links: {e}", file=sys.stderr)
        write_summary(["## API Doc Links", "", f"Could not build the symbol index: {e}"])
        return 2
    print(index_line(index))
    return run_check_or_fix(index, args.fix)


if __name__ == "__main__":
    sys.exit(main())
