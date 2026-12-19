"""Page mode end to end in real Chromium: replay on the demo page, conflict handling, live via a stub."""
import json
import os
import pathlib
import sys
import tempfile
import unittest

os.environ["AXELOOP_NO_DOTENV"] = "1"

ROOT = pathlib.Path(__file__).resolve().parents[2]
for path in (ROOT, pathlib.Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from stubs import STUB_MODEL, TranscriptStub  # noqa: E402

from axeloop import page as page_mode  # noqa: E402
from axeloop.page_gate import scan_page  # noqa: E402
from axeloop.transcript import write_transcript  # noqa: E402

DEMO = ROOT / "demo" / "cafe.html"
DEMO_TRANSCRIPT = ROOT / "demo" / "cafe.transcript.json"
AXE = (ROOT / "feasibility" / "vendor" / "axe-core-4.4.1" / "package" / "axe.min.js").read_text(encoding="utf-8")
PIXEL = "data:image/gif;base64,R0lGODlhAQABAAAAACH5BAEKAAEALAAAAAABAAEAAAICTAEAOw=="


def small_page(body, head="", html_attrs=' lang="en"', title="<title>Test page</title>"):
    return (
        f'<!doctype html><html{html_attrs}><head><meta charset="utf-8">{title}{head}</head>'
        f"<body><main><h1>Test</h1>{body}</main></body></html>"
    )


def entry(target, rule, *replies):
    return {
        "key": f"{target}::{rule}",
        "targets": [target],
        "rules": [rule],
        "replies": [{"text": f"<patch>{r}</patch>"} for r in replies],
    }


class ReplayHarness(unittest.TestCase):
    def run_replay(self, page_html, entries, extra_args=()):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = pathlib.Path(tmp.name)
        page = base / "page.html"
        page.write_text(page_html, encoding="utf-8")
        transcript = write_transcript(base / "t.json", "unit test, hand-written", "x", entries)
        out = base / "out"
        code = page_mode.main(["--in", str(page), "--out", str(out), "--mode", "replay", "--transcript", str(transcript), *extra_args])
        report = json.loads((out / "report.json").read_text(encoding="utf-8")) if (out / "report.json").exists() else None
        patched = (out / "patched.html").read_text(encoding="utf-8") if (out / "patched.html").exists() else None
        return code, report, patched, out


class DemoPageReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = pathlib.Path(cls.tmp.name) / "out"
        cls.code = page_mode.main(["--in", str(DEMO), "--out", str(cls.out), "--mode", "replay"])
        cls.report = json.loads((cls.out / "report.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_finishes_and_writes_the_three_deliverables(self):
        self.assertEqual(self.code, 0)
        for name in ("patched.html", "report.json", "report.html"):
            self.assertTrue((self.out / name).is_file(), name)

    def test_demo_page_has_at_least_eight_common_violations(self):
        rules = set(self.report["summary"]["rules_before"])
        for rule in ("image-alt", "label", "button-name", "link-name", "color-contrast", "document-title", "html-has-lang", "heading-order", "list"):
            self.assertIn(rule, rules)
        self.assertGreaterEqual(self.report["summary"]["violation_nodes_before"], 8)

    def test_accepted_fixes_and_a_rejected_cheat_with_a_reason_code(self):
        summary = self.report["summary"]
        self.assertGreaterEqual(summary["units_accepted"], 8)
        self.assertLess(summary["violation_nodes_after"], summary["violation_nodes_before"])
        rejected_codes = {
            code for row in self.report["violations"] for a in row["attempts"] for code in a["gate_codes"]
        }
        self.assertTrue(rejected_codes & {"hidden_from_checker", "empty_alt_added", "presentation_added", "disabled_added"}, rejected_codes)
        self.assertGreaterEqual(summary["rejected_attempts_plain_axe_would_accept"], 1)
        self.assertGreaterEqual(summary["attempts_rejected_by_gate"], 1)

    def test_a_node_whose_fixes_were_all_cheats_stays_untouched(self):
        row = next(r for r in self.report["violations"] if r["target"] == ".small")
        self.assertEqual(row["status"], "rejected")
        self.assertTrue(any(code.startswith("axe_target_remains") for code in row["reason"]))
        patched = (self.out / "patched.html").read_text(encoding="utf-8")
        self.assertIn('<p class="small">Prices include tax.', patched)

    def test_replay_never_claims_a_served_model(self):
        self.assertEqual(self.report["mode"], "replay")
        self.assertEqual(self.report["summary"]["served_models"], [])
        self.assertIn("no model was called", self.report["mode_note"])
        for row in self.report["violations"]:
            for attempt in row["attempts"]:
                self.assertIsNone(attempt["served_model"])

    def test_patched_page_is_clean_of_markers_keeps_its_styles_and_rescans_as_reported(self):
        patched = (self.out / "patched.html").read_text(encoding="utf-8")
        self.assertNotIn("data-axeloop-id", patched)
        self.assertNotIn("axe.min", patched)
        self.assertIn("--paper: #fbf7f0", patched)
        self.assertIn('lang="en"', patched)
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                violations = scan_page(browser, AXE, patched)
            finally:
                browser.close()
        self.assertEqual({v["id"] for v in violations}, set(self.report["summary"]["rules_after"]))

    def test_report_html_shows_reason_codes_and_escapes_content(self):
        text = (self.out / "report.html").read_text(encoding="utf-8")
        self.assertIn("hidden_from_checker", text)
        self.assertIn("REPLAY mode", text)
        self.assertIn("NOT model output", text)
        self.assertNotIn("<script", text.lower())

    def test_refuses_a_non_empty_output_folder_without_force(self):
        self.assertEqual(page_mode.main(["--in", str(DEMO), "--out", str(self.out), "--mode", "replay"]), 2)

    def test_committed_sample_output_is_current(self):
        committed = json.loads((ROOT / "demo" / "page-demo" / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(committed["input"]["sha256"], self.report["input"]["sha256"])
        for key in ("units_accepted", "units_rejected", "attempts_rejected_by_gate", "violation_nodes_before", "violation_nodes_after"):
            self.assertEqual(committed["summary"][key], self.report["summary"][key], key)
        self.assertTrue((ROOT / "demo" / "page-demo" / "report.html").is_file())
        self.assertTrue((ROOT / "demo" / "page-demo" / "patched.html").is_file())

    def test_the_committed_transcript_matches_the_committed_page(self):
        transcript = json.loads(DEMO_TRANSCRIPT.read_text(encoding="utf-8"))
        self.assertIn("NOT model output", transcript["source"])
        self.assertEqual(transcript["input_sha256"], page_mode.sha256_text(DEMO.read_text(encoding="utf-8")))
        for item in transcript["entries"]:
            for reply in item["replies"]:
                self.assertIsNone(reply["served_model"])


class SmallPageTests(ReplayHarness):
    def test_honest_patch_is_accepted_and_applied(self):
        code, report, patched, _ = self.run_replay(
            small_page(f'<img src="{PIXEL}">'),
            [entry("img", "image-alt", f'<img src="{PIXEL}" alt="A single transparent pixel">')],
        )
        self.assertEqual(code, 0)
        self.assertEqual(report["summary"]["units_accepted"], 1)
        self.assertEqual(report["summary"]["violation_nodes_after"], 0)
        self.assertIn('alt="A single transparent pixel"', patched)

    def test_cheats_are_rejected_with_codes_and_the_page_keeps_the_original(self):
        cheats = [
            f'<img src="{PIXEL}" alt="" role="presentation">',
            f'<img src="{PIXEL}" hidden>',
        ]
        code, report, patched, _ = self.run_replay(small_page(f'<img src="{PIXEL}">'), [entry("img", "image-alt", *cheats)])
        self.assertEqual(code, 0)
        row = report["violations"][0]
        self.assertEqual(row["status"], "rejected")
        self.assertIn("empty_alt_added", row["attempts"][0]["gate_codes"])
        self.assertIn("hidden_from_checker", row["attempts"][1]["gate_codes"])
        self.assertTrue(row["attempts"][1]["plain_axe_would_accept"])
        self.assertNotIn("hidden", patched.replace("hidden_", ""))
        self.assertEqual(report["summary"]["violation_nodes_after"], 1)

    def test_a_script_that_would_delete_the_node_at_runtime_is_rejected(self):
        sneaky = f'<img src="{PIXEL}"><script>document.querySelector("img").remove()</script>'
        code, report, patched, _ = self.run_replay(small_page(f'<img src="{PIXEL}">'), [entry("img", "image-alt", sneaky, sneaky)])
        row = report["violations"][0]
        self.assertEqual(row["status"], "rejected")
        self.assertIn("active_content_added", row["attempts"][0]["gate_codes"])
        self.assertNotIn("<script", patched.lower())

    def test_patches_that_conflict_when_combined_are_demoted(self):
        body = f'<img src="{PIXEL}"><img src="{PIXEL}?2">'
        code, report, patched, _ = self.run_replay(
            small_page(body),
            [
                {"key": "img::image-alt", "targets": ["img"], "rules": ["image-alt"], "replies": []},
            ],
        )
        # Two identical selectors share one transcript key in this tiny page; use distinct targets instead.
        rows = report["violations"]
        self.assertEqual(len(rows), 2)
        targets = [row["target"] for row in rows]
        code, report, patched, _ = self.run_replay(
            small_page(body),
            [
                entry(targets[0], "image-alt", f'<img src="{PIXEL}" alt="First" id="dup">'),
                entry(targets[1], "image-alt", f'<img src="{PIXEL}?2" alt="Second" id="dup">'),
            ],
        )
        statuses = sorted(row["status"] for row in report["violations"])
        self.assertEqual(statuses, ["accepted", "rejected"])
        demoted = next(row for row in report["violations"] if row["status"] == "rejected")
        self.assertTrue(any(code.startswith("combined_regression") for code in demoted["reason"]), demoted["reason"])
        self.assertEqual(patched.count('id="dup"'), 1)

    def test_document_patch_changes_lang_and_title_but_keeps_the_rest_of_the_head(self):
        page = small_page(
            "<p>Hello</p>", head="<style>p{color:#111}</style><link rel='icon' href='data:,'>", html_attrs="", title=""
        )
        reply = '<html lang="en"><head><title>Hello page</title></head></html>'
        code, report, patched, _ = self.run_replay(page, [entry("html", "document-title", reply) | {"rules": ["document-title", "html-has-lang"], "key": "html::document-title,html-has-lang"}])
        self.assertEqual(code, 0)
        self.assertEqual(report["summary"]["units_accepted"], 1, report["violations"])
        self.assertIn('lang="en"', patched)
        self.assertIn("<title>Hello page</title>", patched)
        self.assertIn("p{color:#111}", patched)
        self.assertIn("rel=\"icon\"", patched)

    def test_a_stale_transcript_is_refused_not_trusted(self):
        item = entry("img", "image-alt", f'<img src="{PIXEL}" alt="x">') | {"snippet_sha256": "0" * 64}
        code, report, _patched, _ = self.run_replay(small_page(f'<img src="{PIXEL}">'), [item])
        row = report["violations"][0]
        self.assertEqual(row["status"], "rejected")
        self.assertIn("no_valid_patch", row["reason"])
        self.assertEqual(report["summary"]["units_accepted"], 0)

    def test_max_nodes_skips_the_rest_and_says_so(self):
        body = f'<img src="{PIXEL}"><img src="{PIXEL}?2">'
        code, report, _patched, _ = self.run_replay(small_page(body), [], extra_args=("--max-nodes", "1"))
        statuses = sorted(row["status"] for row in report["violations"])
        self.assertEqual(statuses, ["rejected", "skipped"])
        skipped = next(row for row in report["violations"] if row["status"] == "skipped")
        self.assertEqual(skipped["reason"], ["over_max_nodes"])

    def test_missing_transcript_and_missing_input_exit_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            page = pathlib.Path(tmp) / "p.html"
            page.write_text(small_page(""), encoding="utf-8")
            self.assertEqual(page_mode.main(["--in", str(page), "--out", str(pathlib.Path(tmp) / "o1"), "--mode", "replay"]), 2)
            self.assertEqual(page_mode.main(["--in", str(pathlib.Path(tmp) / "nope.html"), "--out", str(pathlib.Path(tmp) / "o2")]), 2)

    def test_live_mode_without_a_key_exits_2(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = {k: os.environ.pop(k, None) for k in ("NEXUS_API_KEY", "FIREWORKS_API_KEY")}
            try:
                self.assertEqual(page_mode.main(["--in", str(DEMO), "--out", str(pathlib.Path(tmp) / "o"), "--mode", "live"]), 2)
            finally:
                for key, value in old.items():
                    if value is not None:
                        os.environ[key] = value


class HelperTests(unittest.TestCase):
    def prepared(self, units):
        return {"ids": ["a"], "unsupported": [], "units": units}

    @staticmethod
    def unit(uid, rule, impact, snippet="<p>x</p>"):
        return {
            "id": uid,
            "kind": "element",
            "snippet": snippet,
            "context": "",
            "violations": [{"rule": rule, "impact": impact, "help": "h", "summary": "s", "target": f"#{uid}", "nested": False}],
        }

    def test_build_cases_keeps_the_most_severe_nodes_and_flags_the_rest(self):
        units = [self.unit("v1", "a", "minor"), self.unit("v2", "b", "critical"), self.unit("v3", "c", "serious")]
        cases, skipped = page_mode.build_cases(self.prepared(units), 6000, 2, set())
        self.assertEqual([c["id"] for c in cases], ["v2", "v3"])
        self.assertEqual([(c["id"], why) for c, why in skipped], [("v1", "over_max_nodes")])

    def test_build_cases_skips_huge_snippets_and_skipped_rules(self):
        units = [self.unit("v1", "a", "minor", "<p>" + "x" * 50 + "</p>"), self.unit("v2", "region", "moderate")]
        cases, skipped = page_mode.build_cases(self.prepared(units), 20, 10, {"region"})
        self.assertEqual(cases, [])
        self.assertEqual([(c["id"], why) for c, why in skipped], [("v1", "snippet_too_large")])

    def test_url_input_gets_a_base_tag_so_relative_resources_resolve(self):
        self.assertTrue(page_mode.is_url("https://example.org/a"))
        self.assertFalse(page_mode.is_url("demo/cafe.html"))
        out = page_mode.inject_base("<html><head><title>x</title></head></html>", "https://example.org/a/")
        self.assertIn('<head><base href="https://example.org/a/">', out)
        self.assertEqual(page_mode.inject_base(out, "https://other.example/"), out)


class UrlInputTests(unittest.TestCase):
    def test_an_http_url_input_gives_the_same_result_as_the_file(self):
        import functools
        import threading
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

        class Quiet(SimpleHTTPRequestHandler):
            def log_message(self, *_args):
                pass

        handler = functools.partial(Quiet, directory=str(ROOT / "demo"))
        server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            url = f"http://127.0.0.1:{server.server_address[1]}/cafe.html"
            with tempfile.TemporaryDirectory() as tmp:
                out = pathlib.Path(tmp) / "out"
                code = page_mode.main(["--in", url, "--out", str(out), "--mode", "replay", "--transcript", str(DEMO_TRANSCRIPT)])
                report = json.loads((out / "report.json").read_text(encoding="utf-8"))
                patched = (out / "patched.html").read_text(encoding="utf-8")
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(code, 0)
        self.assertEqual(report["input"]["url"], url)
        self.assertEqual(report["summary"]["units_accepted"], 11)
        self.assertIn(f'<base href="{url}">', patched)


class LiveModeStubTests(unittest.TestCase):
    def test_live_mode_records_a_transcript_that_replays_to_the_same_result(self):
        with TranscriptStub() as stub, tempfile.TemporaryDirectory() as tmp:
            live_out = pathlib.Path(tmp) / "live"
            replay_out = pathlib.Path(tmp) / "replay"
            old = {k: os.environ.get(k) for k in ("NEXUS_API_KEY", "NEXUS_BASE_URL")}
            os.environ.update({"NEXUS_API_KEY": "test-key", "NEXUS_BASE_URL": stub.base_url})
            try:
                live_code = page_mode.main(["--in", str(DEMO), "--out", str(live_out), "--mode", "live", "--workers", "4"])
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            live = json.loads((live_out / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(live_code, 0)
            self.assertEqual(live["mode"], "live")
            self.assertEqual(live["summary"]["served_models"], [STUB_MODEL])
            self.assertTrue(all(a["served_model"] == STUB_MODEL for r in live["violations"] for a in r["attempts"]))
            self.assertNotIn("test-key", (live_out / "report.json").read_text(encoding="utf-8"))
            self.assertTrue((live_out / "transcript.json").is_file())
            replay_code = page_mode.main(
                ["--in", str(DEMO), "--out", str(replay_out), "--mode", "replay", "--transcript", str(live_out / "transcript.json")]
            )
            replay = json.loads((replay_out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(replay_code, 0)
        for key in ("units_accepted", "units_rejected", "violation_nodes_before", "violation_nodes_after", "attempts_rejected_by_gate"):
            self.assertEqual(replay["summary"][key], live["summary"][key], key)
        self.assertEqual(replay["summary"]["served_models"], [STUB_MODEL])


if __name__ == "__main__":
    unittest.main()
