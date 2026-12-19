"""scripts/live_run.{sh,ps1}: key check, no-overwrite rule, and a full run against a local stub.

The full run talks to ``TranscriptStub`` (a local HTTP server that fakes an OpenAI-style
endpoint under the made-up model name ``stub-open-model``). It proves the script's plumbing,
not Nexus. Results and the rebuilt demo go to temporary folders.
"""
import json
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
for path in (ROOT, pathlib.Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from stubs import STUB_MODEL, TranscriptStub  # noqa: E402

SECRET = "fw_test_SECRET_for_live_run_scripts"


def script_command():
    if os.name == "nt":
        shell = shutil.which("powershell") or shutil.which("pwsh")
        if not shell:
            return None
        return [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "scripts" / "live_run.ps1")]
    bash = shutil.which("bash")
    return [bash, str(ROOT / "scripts" / "live_run.sh")] if bash else None


def base_env(results, demo, **extra):
    env = {k: v for k, v in os.environ.items() if k not in {"NEXUS_API_KEY", "FIREWORKS_API_KEY", "NEXUS_BASE_URL"}}
    env.update(
        PYTHON=sys.executable,
        AXELOOP_NO_DOTENV="1",
        AXELOOP_RESULTS_DIR=str(results),
        AXELOOP_DEMO_DIR=str(demo),
        PYTHONUTF8="1",
        PYTHONIOENCODING="utf-8",
    )
    env.update(extra)
    return env


@unittest.skipIf(script_command() is None, "no PowerShell/bash available")
class LiveRunScriptTests(unittest.TestCase):
    def run_script(self, env, timeout=600):
        return subprocess.run(
            script_command(), cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout
        )

    def test_without_a_key_it_refuses_and_creates_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            results, demo = pathlib.Path(tmp) / "results", pathlib.Path(tmp) / "demo"
            proc = self.run_script(base_env(results, demo))
            self.assertNotEqual(proc.returncode, 0)
            combined = proc.stdout + proc.stderr
            self.assertIn("missing", combined)
            self.assertIn("NEXUS_API_KEY", combined)
            self.assertFalse(results.exists())

    def test_it_refuses_to_overwrite_an_earlier_result_folder(self):
        with TranscriptStub() as stub, tempfile.TemporaryDirectory() as tmp:
            results, demo = pathlib.Path(tmp) / "results", pathlib.Path(tmp) / "demo"
            earlier = results / "live-20990101T000000Z"
            earlier.mkdir(parents=True)
            (earlier / "keep.txt").write_text("precious", encoding="utf-8")
            env = base_env(results, demo, NEXUS_API_KEY=SECRET, NEXUS_BASE_URL=stub.base_url, AXELOOP_RUN_TS="20990101T000000Z")
            proc = self.run_script(env)
            self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
            self.assertIn("refusing to overwrite", proc.stdout + proc.stderr)
            self.assertEqual((earlier / "keep.txt").read_text(encoding="utf-8"), "precious")
            self.assertEqual(sorted(p.name for p in earlier.iterdir()), ["keep.txt"])
            self.assertEqual(stub.requests, 0)
            self.assertNotIn(SECRET, proc.stdout + proc.stderr)

    def test_full_run_against_the_stub_produces_every_artifact_and_never_prints_the_key(self):
        with TranscriptStub() as stub, tempfile.TemporaryDirectory() as tmp:
            results, demo = pathlib.Path(tmp) / "results", pathlib.Path(tmp) / "demo"
            demo.mkdir()
            env = base_env(results, demo, NEXUS_API_KEY=SECRET, NEXUS_BASE_URL=stub.base_url, AXELOOP_RUN_TS="20990102T030405Z")
            proc = self.run_script(env)
            output = proc.stdout + proc.stderr
            self.assertEqual(proc.returncode, 0, output)
            out = results / "live-20990102T030405Z"
            for name in (
                "nexus_check.json", "fixtures_ledger.json", "fixtures_summary.txt", "page/report.html",
                "page/report.json", "page/patched.html", "page/transcript.json", "page_replay_check.txt", "SUMMARY.txt",
            ):
                self.assertTrue((out / name).is_file(), name)
            check = json.loads((out / "nexus_check.json").read_text(encoding="utf-8"))
            self.assertEqual(check["served_model"], STUB_MODEL)
            ledger = json.loads((out / "fixtures_ledger.json").read_text(encoding="utf-8"))
            self.assertEqual(ledger["verification"], "static+axe")
            self.assertEqual(ledger["summary"]["labelled_cheats_accepted"], 0)
            self.assertEqual(ledger["summary"]["labelled_good_fixes_accepted"], 6)
            page = json.loads((out / "page" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(page["mode"], "live")
            replay_check = json.loads((out / "page-replay-check" / "report.json").read_text(encoding="utf-8"))
            self.assertEqual(replay_check["summary"]["units_accepted"], page["summary"]["units_accepted"])
            for name in ("report.html", "patched.html", "cafe.transcript.json", "fixtures_ledger.json", "nexus_check.json"):
                self.assertTrue((demo / "live" / name).is_file(), name)
            index = (demo / "index.html").read_text(encoding="utf-8")
            self.assertIn("Live Nexus run", index)
            self.assertIn(STUB_MODEL, index)
            summary = (out / "SUMMARY.txt").read_text(encoding="utf-8-sig")
            self.assertIn("served models: stub-open-model", summary)
            for path in out.rglob("*"):
                if path.is_file():
                    self.assertNotIn(SECRET, path.read_bytes().decode("utf-8", "replace").replace("\x00", ""), str(path))
            self.assertNotIn(SECRET, output)
            self.assertGreater(stub.requests, 20)


if __name__ == "__main__":
    unittest.main()
