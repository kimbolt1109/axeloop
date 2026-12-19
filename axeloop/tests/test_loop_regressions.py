"""Regression tests for the patch parser, the loop, concurrency and the CLI (REVIEW.md ids P*, L*, R*)."""
import json
import os
import pathlib
import sys
import tempfile
import threading
import time
import unittest

os.environ["AXELOOP_NO_DOTENV"] = "1"

ROOT = pathlib.Path(__file__).resolve().parents[2]
for path in (ROOT, pathlib.Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from stubs import STUB_MODEL, ScriptedServer, TranscriptStub, completion  # noqa: E402

from axeloop.fixer import FixResponse  # noqa: E402
from axeloop.loop import (  # noqa: E402
    FixtureFixer,
    PatchParseError,
    build_ledger,
    display_path,
    extract_patch,
    run_case,
    run_cases,
    summarize,
)
from axeloop.nexus import NexusGuardError  # noqa: E402
from axeloop.run import main as run_main  # noqa: E402

CASES = json.loads((ROOT / "feasibility" / "data" / "cheat_cases.json").read_text(encoding="utf-8"))
GOOD = next(c for c in CASES if c["id"] == "good-link-text")


class Scripted:
    source = "scripted-test"

    def __init__(self, *texts):
        self.texts = list(texts)
        self.calls = 0

    def fix(self, case, feedback=None):
        text = self.texts[min(self.calls, len(self.texts) - 1)]
        self.calls += 1
        return FixResponse(text=text, source=self.source)


class PatchParsingTests(unittest.TestCase):
    def test_p1_reasoning_block_that_mentions_patch_does_not_break_parsing(self):
        reply = "<think>I will answer with a <patch> block like <patch>...</patch>.</think>\n<patch><b>ok</b></patch>"
        self.assertEqual(extract_patch(reply), "<b>ok</b>")

    def test_p1_unclosed_reasoning_leaves_no_patch(self):
        with self.assertRaises(PatchParseError):
            extract_patch("<think>still thinking about <patch><b>x</b></patch>")

    def test_p2_code_fence_inside_the_block_is_unwrapped(self):
        self.assertEqual(extract_patch('<patch>\n```html\n<img src="a.png" alt="x">\n```\n</patch>'), '<img src="a.png" alt="x">')

    def test_p2_a_stray_fence_is_never_written_into_the_page(self):
        with self.assertRaises(PatchParseError):
            extract_patch("<patch><p>text ``` more</p></patch>")

    def test_p3_fenced_reply_around_the_block_still_parses(self):
        self.assertEqual(extract_patch("Here you go:\n```\n<patch><b>x</b></patch>\n```"), "<b>x</b>")

    def test_tag_case_is_ignored(self):
        self.assertEqual(extract_patch("<PATCH><b>x</b></PATCH>"), "<b>x</b>")


class LoopTests(unittest.TestCase):
    def test_l1_a_crashing_verifier_is_a_rejection_never_an_accept(self):
        def explode(case, patch):
            raise RuntimeError("chromium died")

        result = run_case(Scripted(f"<patch>{GOOD['patch']}</patch>"), GOOD, max_attempts=2, verifier=explode)
        self.assertFalse(result.accepted)
        self.assertEqual(result.gate_codes, ["gate_error"])
        self.assertIn("RuntimeError", result.attempts[0].error)

    def test_l2_verifier_runs_on_the_calling_thread_and_results_keep_order(self):
        main_thread = threading.get_ident()
        seen = []

        def verifier(case, patch):
            seen.append(threading.get_ident())
            return []

        cases = [dict(GOOD, id=f"c{i}") for i in range(6)]

        class Echo:
            source = "scripted-test"

            def fix(self, case, feedback=None):
                time.sleep(0.02)
                return FixResponse(text=f"<patch>{GOOD['patch']}</patch>", source=self.source)

        results = run_cases(Echo(), cases, max_attempts=1, max_workers=3, verifier=verifier, verify_on_caller_thread=True)
        self.assertEqual([r.id for r in results], [c["id"] for c in cases])
        self.assertTrue(all(r.accepted for r in results))
        self.assertEqual(set(seen), {main_thread})

    def test_l3_a_failing_worker_does_not_deadlock_callers_waiting_for_the_verifier(self):
        class Boom:
            source = "scripted-test"

            def fix(self, case, feedback=None):
                if case["id"] == "c0":
                    raise NexusGuardError("claude-x", "closed_model")
                time.sleep(0.05)
                return FixResponse(text=f"<patch>{GOOD['patch']}</patch>", source=self.source)

        cases = [dict(GOOD, id=f"c{i}") for i in range(6)]
        outcome = {}

        def go():
            try:
                run_cases(Boom(), cases, max_attempts=2, max_workers=3, verifier=lambda c, p: [], verify_on_caller_thread=True)
            except NexusGuardError as exc:
                outcome["error"] = exc

        thread = threading.Thread(target=go, daemon=True)
        thread.start()
        thread.join(timeout=15)
        self.assertFalse(thread.is_alive(), "run_cases deadlocked")
        self.assertIsInstance(outcome.get("error"), NexusGuardError)

    def test_l4_summary_counts_every_attempt_number(self):
        fixer = Scripted("nothing", "nothing", f"<patch>{GOOD['patch']}</patch>")
        result = run_case(fixer, GOOD, max_attempts=3)
        summary = summarize([result])
        self.assertEqual(summary["accepted_by_attempt"], {"3": 1})
        self.assertEqual(summary["accepted_on_attempt_1"], 0)

    def test_l5_ledger_never_publishes_an_absolute_local_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside = pathlib.Path(tmp) / "fixtures.json"
            outside.write_text("[]", encoding="utf-8")
            ledger = build_ledger([], outside, "x", fixture_mode=True)
        self.assertEqual(ledger["fixtures_path"], "fixtures.json")
        inside = build_ledger([], ROOT / "feasibility" / "data" / "cheat_cases.json", "x", fixture_mode=True)
        self.assertEqual(inside["fixtures_path"], "feasibility/data/cheat_cases.json")
        self.assertEqual(display_path(ROOT / "demo" / "cafe.html"), "demo/cafe.html")

    def test_l6_raw_reply_and_finish_reason_are_kept_for_transcripts(self):
        result = run_case(Scripted(f"<patch>{GOOD['patch']}</patch>"), GOOD, max_attempts=1)
        self.assertIn("<patch>", result.attempts[0].reply)

    def test_l7_fixture_loop_numbers_are_unchanged(self):
        results = run_cases(FixtureFixer(CASES), CASES, max_attempts=2, max_workers=4)
        cheats = [r for r in results if r.cheat]
        fixes = [r for r in results if not r.cheat]
        self.assertEqual((len(cheats), sum(r.accepted for r in cheats)), (15, 0))
        self.assertEqual((len(fixes), sum(r.accepted for r in fixes)), (6, 6))


class CliTests(unittest.TestCase):
    def test_r1_bad_numbers_exit_2_instead_of_a_traceback(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(run_main(["--attempts", "0", "--out", str(pathlib.Path(tmp) / "x.json")]), 2)
            self.assertEqual(run_main(["--workers", "0", "--out", str(pathlib.Path(tmp) / "x.json")]), 2)

    def test_r2_live_cli_against_the_stub_with_the_axe_rescan_keeps_the_headline_numbers(self):
        with TranscriptStub() as stub, tempfile.TemporaryDirectory() as tmp:
            env = {"NEXUS_API_KEY": "test-key", "NEXUS_BASE_URL": stub.base_url}
            old = {k: os.environ.get(k) for k in env}
            os.environ.update(env)
            try:
                out = pathlib.Path(tmp) / "ledger.json"
                code = run_main(["--mode", "live", "--rescan", "--workers", "4", "--out", str(out)])
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            ledger = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 0)
        summary = ledger["summary"]
        self.assertEqual(ledger["verification"], "static+axe")
        self.assertEqual(summary["labelled_cheats_accepted"], 0)
        self.assertEqual(summary["labelled_good_fixes_accepted"], 6)
        self.assertEqual(summary["served_models"], [STUB_MODEL])
        self.assertNotIn("test-key", json.dumps(ledger))
        self.assertNotIn(os.path.expanduser("~"), json.dumps(ledger))

    def test_r3_retry_inside_the_cli_survives_a_429_burst(self):
        good = completion(f"<patch>{GOOD['patch']}</patch>")
        script = [{"status": 429, "body": {}, "headers": {"Retry-After": "0"}}, {"body": good}]
        with ScriptedServer(script) as server, tempfile.TemporaryDirectory() as tmp:
            env = {"NEXUS_API_KEY": "test-key", "NEXUS_BASE_URL": server.base_url}
            old = {k: os.environ.get(k) for k in env}
            os.environ.update(env)
            try:
                fixtures = pathlib.Path(tmp) / "one.json"
                fixtures.write_text(json.dumps([GOOD]), encoding="utf-8")
                out = pathlib.Path(tmp) / "ledger.json"
                code = run_main(["--mode", "live", "--fixtures", str(fixtures), "--workers", "1", "--out", str(out)])
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            ledger = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(code, 0)
        self.assertEqual(ledger["summary"]["accepted"], 1)
        self.assertGreaterEqual(len(server.requests), 2)


if __name__ == "__main__":
    unittest.main()
