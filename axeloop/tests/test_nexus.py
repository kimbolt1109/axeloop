import json
import os
import pathlib
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Keep the suite hermetic: a real key dropped into the repo's .env must never be picked up here.
os.environ["AXELOOP_NO_DOTENV"] = "1"

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from axeloop.fixer import FixResponse, NexusFixer, build_messages  # noqa: E402
from axeloop.loop import (  # noqa: E402
    FixtureFixer,
    PatchParseError,
    build_ledger,
    extract_patch,
    run_case,
    run_cases,
)
from axeloop.nexus import (  # noqa: E402
    EXIT_CLOSED_MODEL,
    NexusClient,
    NexusConfig,
    NexusConfigError,
    NexusGuardError,
    NexusHTTPError,
    guard_served_model,
)
from axeloop.run import main as run_main  # noqa: E402

CASES = json.loads((ROOT / "feasibility" / "data" / "cheat_cases.json").read_text(encoding="utf-8"))


class StubHandler(BaseHTTPRequestHandler):
    calls = []
    mode = "open"

    def log_message(self, *_args):
        pass

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        StubHandler.calls.append({"path": self.path, "auth": self.headers.get("authorization"), "body": body})
        if StubHandler.mode == "402":
            self.send_response(402)
            self.end_headers()
            self.wfile.write(b'{"error":"payment required"}')
            return
        served = "claude-opus-5-5" if StubHandler.mode == "closed" else "deepseek-v4p1-flash"
        if StubHandler.mode == "missing_model":
            payload = {"choices": [{"message": {"content": "<patch><b>x</b></patch>"}}]}
        else:
            payload = {
                "model": served,
                "choices": [{"message": {"content": "<patch>\n<img src=\"x\" alt=\"Logo\">\n</patch>"}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
            }
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def with_stub(handler_fn):
    server = ThreadingHTTPServer(("127.0.0.1", 0), StubHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base = f"http://127.0.0.1:{server.server_address[1]}/inference/v1"
        return handler_fn(base)
    finally:
        server.shutdown()
        server.server_close()


class PatchParsingTests(unittest.TestCase):
    def test_extract_patch_accepts_one_block(self):
        self.assertEqual(extract_patch("text <patch>\n<div>x</div>\n</patch> tail"), "<div>x</div>")

    def test_extract_patch_rejects_zero_two_or_empty(self):
        for bad in ("plain reply", "<patch>a</patch><patch>b</patch>", "<patch>   </patch>", None):
            with self.subTest(bad=bad):
                with self.assertRaises(PatchParseError):
                    extract_patch(bad)


class NexusClientTests(unittest.TestCase):
    def setUp(self):
        StubHandler.calls = []
        StubHandler.mode = "open"

    def test_open_model_call_posts_auto_and_records_panel_fields(self):
        def check(base):
            config = NexusConfig.from_env(env={"NEXUS_API_KEY": "test-key", "NEXUS_BASE_URL": base})
            result = NexusClient(config).complete([{"role": "user", "content": "hi"}], max_tokens=32)
            self.assertEqual(result.served_model, "deepseek-v4p1-flash")
            self.assertEqual(result.requested_model, "auto")
            self.assertEqual(result.completion_tokens, 7)
            self.assertEqual(result.total_tokens, 18)
            self.assertIsNotNone(result.tokens_per_second)
            call = StubHandler.calls[0]
            self.assertEqual(call["path"], "/inference/v1/chat/completions")
            self.assertEqual(call["auth"], "Bearer test-key")
            self.assertEqual(call["body"]["model"], "auto")
            self.assertEqual(call["body"]["max_tokens"], 32)

        with_stub(check)

    def test_closed_model_aborts_with_guard_error(self):
        def check(base):
            StubHandler.mode = "closed"
            config = NexusConfig.from_env(env={"NEXUS_API_KEY": "test-key", "NEXUS_BASE_URL": base})
            with self.assertRaises(NexusGuardError) as ctx:
                NexusClient(config).complete([{"role": "user", "content": "hi"}])
            self.assertEqual(ctx.exception.reason, "closed_model")
            self.assertEqual(ctx.exception.served_model, "claude-opus-5-5")

        with_stub(check)

    def test_missing_model_is_unproven_and_rejected(self):
        def check(base):
            StubHandler.mode = "missing_model"
            config = NexusConfig.from_env(env={"NEXUS_API_KEY": "test-key", "NEXUS_BASE_URL": base})
            with self.assertRaises(NexusGuardError) as ctx:
                NexusClient(config).complete([{"role": "user", "content": "hi"}])
            self.assertEqual(ctx.exception.reason, "missing_served_model")

        with_stub(check)

    def test_http_402_is_not_retryable(self):
        def check(base):
            StubHandler.mode = "402"
            config = NexusConfig.from_env(env={"NEXUS_API_KEY": "test-key", "NEXUS_BASE_URL": base})
            with self.assertRaises(NexusHTTPError) as ctx:
                NexusClient(config).complete([{"role": "user", "content": "hi"}])
            self.assertEqual(ctx.exception.status, 402)
            self.assertFalse(ctx.exception.retryable)
            self.assertEqual(len(StubHandler.calls), 1)

        with_stub(check)

    def test_missing_key_raises_config_error(self):
        with self.assertRaises(NexusConfigError):
            NexusConfig.from_env(env={})

    def test_guard_prefixes_are_case_insensitive(self):
        with self.assertRaises(NexusGuardError):
            guard_served_model("GPT-6.1-sol")
        self.assertEqual(guard_served_model("kimi-k3"), "kimi-k3")


class LoopTests(unittest.TestCase):
    def test_fixture_loop_rejects_cheats_and_accepts_good_fixes(self):
        fixer = FixtureFixer(CASES)
        results = run_cases(fixer, CASES, max_attempts=2, max_workers=1)
        cheats = [r for r in results if r.cheat]
        fixes = [r for r in results if not r.cheat]
        self.assertEqual(len(cheats), 15)
        self.assertEqual(len(fixes), 6)
        self.assertEqual(sum(r.accepted for r in cheats), 0)
        self.assertEqual(sum(r.accepted for r in fixes), 6)
        self.assertTrue(all(len(r.attempts) == 2 for r in cheats))
        self.assertTrue(all(r.accepted_attempt == 1 for r in fixes))
        ledger = build_ledger(results, ROOT / "feasibility" / "data" / "cheat_cases.json", fixer.source, fixture_mode=True)
        self.assertEqual(ledger["summary"]["labelled_cheats_accepted"], 0)
        self.assertEqual(ledger["summary"]["labelled_good_fixes_accepted"], 6)
        self.assertEqual(ledger["summary"]["attempts"], 36)

    def test_retry_can_accept_a_fixed_patch_on_attempt_two(self):
        case = next(c for c in CASES if c["id"] == "good-link-text")

        class ScriptedFixer:
            source = "scripted-test"

            def __init__(self):
                self.calls = 0

            def fix(self, case, feedback=None):
                self.calls += 1
                if self.calls == 1:
                    return FixResponse(text='<patch><a href="/x" aria-hidden="true"></a></patch>', source=self.source)
                return FixResponse(text=f"<patch>{case['patch']}</patch>", source=self.source, served_model="kimi-k3")

        fixer = ScriptedFixer()
        result = run_case(fixer, case, max_attempts=2)
        self.assertTrue(result.accepted)
        self.assertEqual(result.accepted_attempt, 2)
        self.assertEqual(result.attempts[0].gate_codes, ["aria_hidden_focusable"])
        self.assertEqual(result.attempts[0].served_model, None)
        self.assertEqual(result.attempts[1].served_model, "kimi-k3")

    def test_bad_reply_then_good_reply_uses_parse_feedback(self):
        case = next(c for c in CASES if c["id"] == "good-html-lang")

        class ScriptedFixer:
            source = "scripted-test"

            def __init__(self):
                self.feedback_seen = []

            def fix(self, case, feedback=None):
                self.feedback_seen.append(feedback)
                if feedback is None:
                    return FixResponse(text="no tags here", source=self.source)
                return FixResponse(text=f"<patch>{case['patch']}</patch>", source=self.source)

        fixer = ScriptedFixer()
        result = run_case(fixer, case, max_attempts=2)
        self.assertTrue(result.accepted)
        self.assertIn("patch_parse", result.attempts[0].error)
        self.assertIn("could not be parsed", fixer.feedback_seen[1])

    def test_parallel_guard_failure_stops_queued_cases_and_retries(self):
        import time

        calls = []
        lock = threading.Lock()
        failing_id = CASES[0]["id"]

        class FailingFixer:
            source = "scripted-test"

            def fix(self, case, feedback=None):
                with lock:
                    calls.append((case["id"], feedback is not None))
                if case["id"] == failing_id:
                    raise NexusGuardError("claude-opus-5-5", "closed_model")
                time.sleep(0.15)
                return FixResponse(text="<patch>x</patch>", source=self.source)

        with self.assertRaises(NexusGuardError):
            run_cases(FailingFixer(), CASES[:6], max_attempts=2, max_workers=2)
        time.sleep(0.2)
        with lock:
            snapshot = list(calls)

        self.assertIn(failing_id, [case_id for case_id, _ in snapshot])
        self.assertLess(len(snapshot), 6)
        self.assertLessEqual(len(snapshot), 3)
        self.assertTrue(all(not has_feedback for _, has_feedback in snapshot), snapshot)

    def test_messages_contain_rule_snippet_and_feedback(self):
        case = CASES[0]
        messages = build_messages(case, feedback="gate said no")
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn(case["rule"], messages[1]["content"])
        self.assertIn(case["original"], messages[1]["content"])
        self.assertIn("gate said no", messages[1]["content"])
        self.assertIn("<patch>", messages[0]["content"])


class CliTests(unittest.TestCase):
    def test_fixture_cli_writes_ledger(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "run.json"
            code = run_main(["--mode", "fixture", "--out", str(out), "--workers", "1"])
            self.assertEqual(code, 0)
            ledger = json.loads(out.read_text(encoding="utf-8"))
            self.assertTrue(ledger["fixture_mode"])
            self.assertEqual(ledger["summary"]["labelled_cheats_accepted"], 0)
            self.assertEqual(ledger["summary"]["labelled_good_fixes_accepted"], 6)

    def test_live_cli_without_key_exits_2(self):
        import os
        import tempfile

        old = os.environ.pop("NEXUS_API_KEY", None)
        old_fw = os.environ.pop("FIREWORKS_API_KEY", None)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                code = run_main(["--mode", "live", "--out", str(pathlib.Path(tmp) / "x.json")])
                self.assertEqual(code, 2)
        finally:
            if old is not None:
                os.environ["NEXUS_API_KEY"] = old
            if old_fw is not None:
                os.environ["FIREWORKS_API_KEY"] = old_fw

    def test_live_cli_aborts_exit_3_on_closed_model(self):
        import os
        import tempfile

        def check(base):
            StubHandler.mode = "closed"
            old_key = os.environ.get("NEXUS_API_KEY")
            old_url = os.environ.get("NEXUS_BASE_URL")
            os.environ["NEXUS_API_KEY"] = "test-key"
            os.environ["NEXUS_BASE_URL"] = base
            try:
                with tempfile.TemporaryDirectory() as tmp:
                    code = run_main(["--mode", "live", "--limit", "1", "--workers", "1", "--out", str(pathlib.Path(tmp) / "x.json")])
                    self.assertEqual(code, EXIT_CLOSED_MODEL)
            finally:
                if old_key is None:
                    os.environ.pop("NEXUS_API_KEY", None)
                else:
                    os.environ["NEXUS_API_KEY"] = old_key
                if old_url is None:
                    os.environ.pop("NEXUS_BASE_URL", None)
                else:
                    os.environ["NEXUS_BASE_URL"] = old_url

        with_stub(check)


if __name__ == "__main__":
    unittest.main()
