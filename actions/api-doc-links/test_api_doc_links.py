import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import api_doc_links as adl  # noqa: E402

NAV = (HERE / "fixtures" / "navigation.js").read_text()
ALL_HTML = (HERE / "fixtures" / "all.html").read_text()
DPF = "https://flowscripter.github.io/dynamic-plugin-framework/"
OWN = "https://flowscripter.github.io/own/"
CRATE = "https://docs.rs/flowscripter_own/latest/flowscripter_own/"


def index(*sources):
    return adl.Index(list(sources))


OWN_INDEX = index(
    ("own", OWN, {"Widget": "classes/Widget.html", "makeWidget": "functions/makeWidget.html"}),
    ("dep", DPF, {"Plugin": "interfaces/Plugin.html", "Widget": "classes/Other.html"}),
)


class Repo(unittest.TestCase):
    """Runs each test in a temporary repo root with network requests replaced."""

    def setUp(self):
        self.old_cwd = os.getcwd()
        self.tmp = tempfile.TemporaryDirectory()
        os.chdir(self.tmp.name)
        self.old_request = adl.request
        self.old_sleep = adl.RETRY_SLEEP
        adl.RETRY_SLEEP = 0
        self.requests = []
        self.responses = {}
        adl.request = self.fake_request
        self.old_env = {k: os.environ.pop(k, None) for k in ("GITHUB_STEP_SUMMARY", "GITHUB_REPOSITORY")}

    def tearDown(self):
        adl.request = self.old_request
        adl.RETRY_SLEEP = self.old_sleep
        for k, v in self.old_env.items():
            if v is not None:
                os.environ[k] = v
            else:
                os.environ.pop(k, None)
        os.chdir(self.old_cwd)
        self.tmp.cleanup()

    def fake_request(self, url):
        self.requests.append(url)
        r = self.responses.get(url, (404, b""))
        if isinstance(r, list):
            r = r.pop(0)
        if isinstance(r, Exception):
            raise r
        return r

    def write(self, name, text):
        Path(name).parent.mkdir(parents=True, exist_ok=True)
        Path(name).write_text(text)

    def run_main(self, *args):
        out = io.StringIO()
        with redirect_stdout(out):
            code = adl.main(list(args))
        return code, out.getvalue()


class DecodeTests(unittest.TestCase):
    def test_navigation_fixture(self):
        symbols = adl.typedoc_symbols(NAV)
        self.assertEqual(symbols["NpmjsPluginRepository"], "classes/NpmjsPluginRepository.html")
        self.assertEqual(symbols["Plugin"], "interfaces/Plugin.html")

    def test_folders_walked_and_namespace_members_skipped(self):
        import base64
        import zlib

        nodes = [
            {"text": "Group", "children": [{"text": "A", "path": "classes/A.html", "kind": 128}]},
            {"text": "Ns", "path": "modules/Ns.html", "children": [{"text": "B", "path": "classes/Ns.B.html"}]},
        ]
        data = base64.b64encode(zlib.compress(json.dumps(nodes).encode())).decode()
        symbols = adl.typedoc_symbols(f'window.navigationData = "{data}"')
        self.assertEqual(symbols, {"A": "classes/A.html", "Ns": "modules/Ns.html"})

    def test_unknown_format_fails_loudly(self):
        with self.assertRaises(adl.IndexError_):
            adl.typedoc_symbols("window.somethingElse = []")
        with self.assertRaises(adl.IndexError_):
            adl.typedoc_symbols('window.navigationData = "bm90IHpsaWI="')

    def test_rustdoc_all_html(self):
        symbols = adl.rustdoc_symbols(ALL_HTML)
        self.assertEqual(symbols["hasher_init"], "fn.hasher_init.html")
        self.assertEqual(symbols["HasherContext"], "struct.HasherContext.html")
        self.assertEqual(symbols["DIGEST_LENGTH"], "constant.DIGEST_LENGTH.html")
        self.assertNotIn("index", symbols)

    def test_rustdoc_module_paths(self):
        symbols = adl.rustdoc_symbols('<a href="io/trait.Reader.html">Reader</a>')
        self.assertEqual(symbols, {"Reader": "io/trait.Reader.html"})


class DetectionTests(unittest.TestCase):
    def fix(self, text, idx=OWN_INDEX):
        return adl.process(text, idx)

    def test_prose_list_and_table(self):
        text = "Use `Widget` here.\n\n- a `makeWidget` call\n\n| x | `Plugin` |\n|---|---|\n"
        new, findings = self.fix(text)
        self.assertIn(f"Use [`Widget`]({OWN}classes/Widget.html) here.", new)
        self.assertIn(f"- a [`makeWidget`]({OWN}functions/makeWidget.html) call", new)
        self.assertIn(f"| x | [`Plugin`]({DPF}interfaces/Plugin.html) |", new)
        self.assertEqual([f[2] for f in findings], ["missing"] * 3)
        self.assertEqual([f[0] for f in findings], [1, 3, 5])

    def test_skipped_contexts(self):
        text = "\n".join(
            [
                "# The `Widget` heading",
                "",
                "```ts",
                "const w = `Widget`;",
                "```",
                "",
                "```mermaid",
                "A[`Widget`] --> B",
                "```",
                "",
                "    `Widget` indented code",
                "",
                "<!-- `Widget` in a comment -->",
                "<details>",
                "<summary>`Widget`</summary>",
                "</details>",
                "",
                "See [the `Widget` class](https://example.com) and [`Widget`](https://example.com/w).",
                "A ref [`Widget`][w] link and `Widget.make()` and `Extensions`.",
                "Setext `Widget`",
                "---",
                "",
                "[w]: https://example.com",
            ]
        )
        new, findings = self.fix(text)
        self.assertEqual(new, text)
        self.assertEqual(findings, [])

    def test_list_continuation_not_indented_code(self):
        text = "- item\n\n    more about `Widget`\n"
        new, findings = self.fix(text)
        self.assertEqual(len(findings), 1)

    def test_fence_closes_only_on_matching_fence(self):
        text = "````\n```\n`Widget`\n```\n````\nafter `Widget`\n"
        new, findings = self.fix(text)
        self.assertEqual([f[0] for f in findings], [6])

    def test_double_backtick_span(self):
        new, _ = self.fix("``Widget`` here\n")
        self.assertEqual(new, f"[``Widget``]({OWN}classes/Widget.html) here\n")

    def test_idempotent(self):
        text = "`Widget`, `Plugin` and `makeWidget` and `Widget` again.\n"
        once, findings = self.fix(text)
        self.assertEqual(len(findings), 4)
        twice, findings = self.fix(once)
        self.assertEqual(twice, once)
        self.assertEqual(findings, [])

    def test_stale_link_rewritten(self):
        text = f"[`Widget`]({OWN}interfaces/Widget.html)\n"
        new, findings = self.fix(text)
        self.assertEqual(new, f"[`Widget`]({OWN}classes/Widget.html)\n")
        self.assertEqual(findings[0][2:], ("stale", f"{OWN}interfaces/Widget.html", f"{OWN}classes/Widget.html"))

    def test_removed_symbol_unlinked(self):
        text = f"Old [`Gone`]({OWN}classes/Gone.html) and [`Old`](https://docs.rs/flowscripter_x/latest/x/fn.Old.html).\n"
        new, findings = self.fix(text)
        # The docs.rs link belongs to a crate with no loaded index, so it is left alone.
        self.assertEqual(new, "Old `Gone` and [`Old`](https://docs.rs/flowscripter_x/latest/x/fn.Old.html).\n")
        self.assertEqual([f[2] for f in findings], ["removed"])

    def test_non_owned_link_left_alone(self):
        text = "[`Widget`](https://example.com/widget)\n"
        self.assertEqual(self.fix(text), (text, []))

    def test_lookup_order(self):
        new, _ = self.fix("`Widget`\n")
        self.assertIn(f"{OWN}classes/Widget.html", new)
        idx = index(
            ("own typedoc", OWN, {"Hasher": "classes/Hasher.html"}),
            ("own crate", CRATE, {"Hasher": "struct.Hasher.html", "hash": "fn.hash.html"}),
        )
        new, _ = self.fix("`Hasher` and `hash`\n", idx)
        self.assertEqual(new, f"[`Hasher`]({OWN}classes/Hasher.html) and [`hash`]({CRATE}fn.hash.html)\n")

    def test_ignore_names(self):
        text = "<!-- api-doc-links: ignore Widget Plugin -->\n`Widget` `Plugin` `makeWidget`\n"
        new, findings = self.fix(text)
        self.assertEqual([f[1] for f in findings], ["makeWidget"])
        self.assertIn("`Widget` `Plugin` [`makeWidget`]", new)

    def test_ignore_file(self):
        text = "<!-- api-doc-links: ignore-file -->\n`Widget`\n"
        self.assertEqual(self.fix(text), (text, []))


class IndexTests(Repo):
    def test_own_typedoc_rustdoc_and_dependencies(self):
        self.write("docs/assets/navigation.js", NAV)
        self.write("Cargo.toml", '[package]\nname = "flowscripter_own"\n[dependencies]\nflowscripter_dep = "1"\nserde = "1"\n')
        self.write("target/doc/flowscripter_own/all.html", ALL_HTML)
        self.write(
            "package.json",
            json.dumps(
                {
                    "dependencies": {"@flowscripter/missing": "1", "left-pad": "1"},
                    "peerDependencies": {"@flowscripter/peer": "1"},
                    "devDependencies": {"@flowscripter/missing": "1"},
                }
            ),
        )
        self.responses["https://flowscripter.github.io/peer/assets/navigation.js"] = (200, NAV.encode())
        self.responses["https://docs.rs/flowscripter_dep/latest/flowscripter_dep/all.html"] = (200, ALL_HTML.encode())
        idx = adl.load_index("own", "docs", None)
        self.assertEqual(
            [base for _, base, _ in idx.sources],
            [
                OWN,
                CRATE,
                "https://flowscripter.github.io/peer/",
                "https://docs.rs/flowscripter_dep/latest/flowscripter_dep/",
            ],
        )
        self.assertEqual(
            self.requests,
            [
                "https://flowscripter.github.io/missing/assets/navigation.js",
                "https://flowscripter.github.io/peer/assets/navigation.js",
                "https://docs.rs/flowscripter_dep/latest/flowscripter_dep/all.html",
            ],
        )

    def test_rustdoc_none_skips_crate(self):
        self.write("Cargo.toml", '[package]\nname = "flowscripter_own"\n')
        self.write("target/doc/flowscripter_own/all.html", ALL_HTML)
        self.assertEqual(adl.load_index("own", "docs", "none").sources, [])

    def test_fetch_errors_retried_then_fail(self):
        self.write("package.json", json.dumps({"dependencies": {"@flowscripter/dep": "1"}}))
        url = "https://flowscripter.github.io/dep/assets/navigation.js"
        self.responses[url] = [OSError("reset"), (503, b""), (502, b"")]
        with self.assertRaises(adl.IndexError_) as e:
            adl.load_index("own", "docs", None)
        self.assertIn("HTTP 502 after 3 attempts", str(e.exception))
        self.assertEqual(len(self.requests), 3)

    def test_fetch_recovers_after_retry(self):
        self.write("package.json", json.dumps({"dependencies": {"@flowscripter/dep": "1"}}))
        url = "https://flowscripter.github.io/dep/assets/navigation.js"
        self.responses[url] = [OSError("reset"), (200, NAV.encode())]
        self.assertEqual(len(adl.load_index("own", "docs", None).sources), 1)


class CliTests(Repo):
    def setUp(self):
        super().setUp()
        self.write("docs/assets/navigation.js", NAV)
        self.summary = Path(self.tmp.name) / "summary.md"
        os.environ["GITHUB_STEP_SUMMARY"] = str(self.summary)

    def test_check_reports_and_exits_1(self):
        self.write("README.md", "# x\n\nThe `NpmjsPluginRepository` class.\n")
        self.write("README/key-concepts.md", "A [`Plugin`](https://flowscripter.github.io/r/classes/Plugin.html).\n")
        code, out = self.run_main("--check", "--repo", "r")
        self.assertEqual(code, 1)
        self.assertIn(
            "README.md:3: `NpmjsPluginRepository` is not linked; link it to "
            "https://flowscripter.github.io/r/classes/NpmjsPluginRepository.html",
            out,
        )
        self.assertIn(f"README/key-concepts.md:1: `Plugin` links to", out)
        self.assertIn("2 missing or stale API doc links. Fix them with:", out)
        summary = self.summary.read_text()
        self.assertIn("## API Doc Links", summary)
        self.assertIn("| `README.md` | 3 |", summary)
        self.assertIn("--fix", summary)

    def test_check_clean_exits_0(self):
        self.write("README.md", "Nothing to link.\n")
        code, out = self.run_main("--check", "--repo", "r")
        self.assertEqual(code, 0)
        self.assertIn("No missing or stale links", self.summary.read_text())

    def test_fix_then_check_passes(self):
        self.write("README.md", "The `NpmjsPluginRepository` class.\n")
        code, out = self.run_main("--fix", "--repo", "r")
        self.assertEqual(code, 0)
        self.assertIn("README.md: 1 links", out)
        self.assertEqual(
            Path("README.md").read_text(),
            "The [`NpmjsPluginRepository`](https://flowscripter.github.io/r/classes/NpmjsPluginRepository.html) class.\n",
        )
        self.assertEqual(self.run_main("--check", "--repo", "r")[0], 0)

    def test_index_error_exits_2(self):
        self.write("package.json", json.dumps({"dependencies": {"@flowscripter/dep": "1"}}))
        self.responses["https://flowscripter.github.io/dep/assets/navigation.js"] = (500, b"")
        err = io.StringIO()
        from contextlib import redirect_stderr

        with redirect_stderr(err):
            code, _ = self.run_main("--check", "--repo", "r")
        self.assertEqual(code, 2)
        self.assertIn("Could not build the symbol index", self.summary.read_text())

    def test_repo_from_environment(self):
        os.environ["GITHUB_REPOSITORY"] = "flowscripter/envrepo"
        self.write("README.md", "`Plugin`\n")
        self.run_main("--fix")
        self.assertIn("https://flowscripter.github.io/envrepo/", Path("README.md").read_text())

    def test_probe(self):
        good = "https://flowscripter.github.io/r/classes/A.html"
        bad = "https://flowscripter.github.io/r/classes/B.html"
        self.write("README.md", f"[`A`]({good}) [`B`]({bad}) [`A`]({good}) [`C`](https://example.com)\n")
        self.responses[good] = (200, b"")
        code, out = self.run_main("--probe")
        self.assertEqual(code, 1)
        self.assertIn(f"README.md:1: `B` links to {bad}, which returns 404", out)
        self.assertEqual(sorted(self.requests), [good, bad])


if __name__ == "__main__":
    unittest.main()
