"""`.env` key loading and the nexus_check command, against local stubs only."""
import contextlib
import io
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

from stubs import STUB_MODEL, ScriptedServer, completion  # noqa: E402

from axeloop import nexus_check  # noqa: E402
from axeloop.envfile import find_api_key, load_dotenv_values, parse_dotenv  # noqa: E402
from axeloop.nexus import NexusConfig, NexusConfigError  # noqa: E402

SECRET = "fw_test_SECRET_value_123456"


@contextlib.contextmanager
def env(**values):
    """Temporarily set (or with None, unset) environment variables."""
    old = {k: os.environ.get(k) for k in values}
    for key, value in values.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
    try:
        yield
    finally:
        for key, value in old.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def run_check(argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = nexus_check.main(argv)
    return code, out.getvalue(), err.getvalue()


class DotenvParsingTests(unittest.TestCase):
    def test_parses_plain_quoted_export_and_commented_lines(self):
        text = '# comment\nNEXUS_API_KEY=abc123\nexport OTHER="quoted value"\nTHIRD=\'single\'\nBAD LINE\nSPACED = padded  # trailing\n'
        parsed = parse_dotenv(text)
        self.assertEqual(parsed["NEXUS_API_KEY"], "abc123")
        self.assertEqual(parsed["OTHER"], "quoted value")
        self.assertEqual(parsed["THIRD"], "single")
        self.assertEqual(parsed["SPACED"], "padded")

    def test_reads_utf8_bom_and_utf16_files_written_by_windows_editors(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, raw in (
                ("bom", b"\xef\xbb\xbf" + f"NEXUS_API_KEY={SECRET}\r\n".encode("utf-8")),
                ("utf16", f"NEXUS_API_KEY={SECRET}\r\n".encode("utf-16")),
                ("crlf", f"NEXUS_API_KEY={SECRET}\r\n".encode("utf-8")),
            ):
                with self.subTest(name=name):
                    path = pathlib.Path(tmp) / f"{name}.env"
                    path.write_bytes(raw)
                    self.assertEqual(load_dotenv_values(path), {"NEXUS_API_KEY": SECRET})


class DotenvKeyTests(unittest.TestCase):
    def write_env(self, tmp, text):
        path = pathlib.Path(tmp) / ".env"
        path.write_text(text, encoding="utf-8")
        return path

    def test_key_found_in_dotenv_when_the_environment_has_none(self):
        with tempfile.TemporaryDirectory() as tmp, env(NEXUS_API_KEY=None, FIREWORKS_API_KEY=None):
            path = self.write_env(tmp, f"NEXUS_API_KEY={SECRET}\n")
            self.assertEqual(find_api_key(dotenv_path=path), (SECRET, ".env"))
            config = NexusConfig.from_env(dotenv_path=path)
            self.assertEqual(config.api_key, SECRET)
            self.assertEqual(config.key_source, ".env")

    def test_environment_variable_wins_over_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp, env(NEXUS_API_KEY="from-env", FIREWORKS_API_KEY=None):
            path = self.write_env(tmp, f"NEXUS_API_KEY={SECRET}\n")
            self.assertEqual(find_api_key(dotenv_path=path), ("from-env", "environment"))

    def test_key_missing_everywhere_raises_a_config_error_that_says_where_it_looked(self):
        with tempfile.TemporaryDirectory() as tmp, env(NEXUS_API_KEY=None, FIREWORKS_API_KEY=None):
            empty = self.write_env(tmp, "NEXUS_API_KEY=\n# nothing here\n")
            self.assertEqual(find_api_key(dotenv_path=empty), (None, None))
            with self.assertRaises(NexusConfigError) as ctx:
                NexusConfig.from_env(dotenv_path=empty)
            self.assertIn(".env", str(ctx.exception))
            missing_file = pathlib.Path(tmp) / "absent.env"
            self.assertEqual(find_api_key(dotenv_path=missing_file), (None, None))

    def test_explicit_env_mapping_never_reads_the_real_dotenv(self):
        self.assertEqual(find_api_key(env={}), (None, None))
        with self.assertRaises(NexusConfigError):
            NexusConfig.from_env(env={})

    def test_the_no_dotenv_switch_and_the_path_override_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = self.write_env(tmp, f"NEXUS_API_KEY={SECRET}\n")
            with env(NEXUS_API_KEY=None, FIREWORKS_API_KEY=None, AXELOOP_DOTENV=str(path), AXELOOP_NO_DOTENV=None):
                self.assertEqual(find_api_key(), (SECRET, ".env"))
            with env(NEXUS_API_KEY=None, FIREWORKS_API_KEY=None, AXELOOP_DOTENV=str(path), AXELOOP_NO_DOTENV="1"):
                self.assertEqual(find_api_key(), (None, None))

    def test_fireworks_api_key_name_is_accepted_in_dotenv(self):
        with tempfile.TemporaryDirectory() as tmp, env(NEXUS_API_KEY=None, FIREWORKS_API_KEY=None):
            path = self.write_env(tmp, f"FIREWORKS_API_KEY={SECRET}\n")
            self.assertEqual(find_api_key(dotenv_path=path), (SECRET, ".env"))


class NexusCheckTests(unittest.TestCase):
    def test_success_prints_served_model_latency_and_tokens_and_never_the_key(self):
        with ScriptedServer([{"body": completion("OK")}]) as server, tempfile.TemporaryDirectory() as tmp:
            out_json = pathlib.Path(tmp) / "check.json"
            with env(NEXUS_API_KEY=SECRET, NEXUS_BASE_URL=server.base_url, AXELOOP_NO_DOTENV="1"):
                code, out, err = run_check(["--out", str(out_json)])
            saved = out_json.read_text(encoding="utf-8")
        self.assertEqual(code, 0, err)
        self.assertIn(f"served model: {STUB_MODEL}", out)
        self.assertIn("latency:", out)
        self.assertIn("total=18", out)
        self.assertIn("Nexus check passed", out)
        for text in (out, err, saved):
            self.assertNotIn(SECRET, text)
        self.assertEqual(json.loads(saved)["served_model"], STUB_MODEL)

    def test_key_from_dotenv_is_used_and_still_never_echoed(self):
        with ScriptedServer([{"body": completion("OK")}]) as server, tempfile.TemporaryDirectory() as tmp:
            dotenv = pathlib.Path(tmp) / ".env"
            dotenv.write_text(f"NEXUS_API_KEY={SECRET}\n", encoding="utf-8")
            with env(NEXUS_API_KEY=None, FIREWORKS_API_KEY=None, NEXUS_BASE_URL=server.base_url,
                     AXELOOP_DOTENV=str(dotenv), AXELOOP_NO_DOTENV=None):
                code, out, err = run_check([])
                status_code, status_out, status_err = run_check(["--key-status"])
        self.assertEqual(code, 0, err)
        self.assertEqual(server.requests[0]["auth"], f"Bearer {SECRET}")
        self.assertIn("found in the .env file", out)
        self.assertEqual(status_code, 0)
        self.assertIn("found in the .env file", status_out)
        for text in (out, err, status_out, status_err):
            self.assertNotIn(SECRET, text)

    def test_missing_key_exits_2_with_a_clear_message(self):
        with env(NEXUS_API_KEY=None, FIREWORKS_API_KEY=None, AXELOOP_NO_DOTENV="1"):
            code, out, err = run_check([])
            status_code, _, status_err = run_check(["--key-status"])
        self.assertEqual(code, 2)
        self.assertIn("NEXUS_API_KEY is not set", err)
        self.assertIn(".env", err)
        self.assertEqual(status_code, 2)
        self.assertIn("missing", status_err)

    def test_a_closed_model_exits_3_and_says_why(self):
        with ScriptedServer([{"body": completion("OK", model="claude-opus-5-5")}]) as server:
            with env(NEXUS_API_KEY=SECRET, NEXUS_BASE_URL=server.base_url, AXELOOP_NO_DOTENV="1"):
                code, out, err = run_check([])
        self.assertEqual(code, 3)
        self.assertIn("served-model guard", err)
        self.assertIn("closed_model", err)
        self.assertNotIn(SECRET, err)

    def test_an_echoed_auto_alias_exits_3(self):
        with ScriptedServer([{"body": completion("OK", model="auto")}]) as server:
            with env(NEXUS_API_KEY=SECRET, NEXUS_BASE_URL=server.base_url, AXELOOP_NO_DOTENV="1"):
                code, _out, err = run_check([])
        self.assertEqual(code, 3)
        self.assertIn("unresolved_served_model", err)

    def test_rejected_key_and_payment_required_exit_2_with_hints(self):
        for status, hint in ((401, "key was rejected"), (402, "payment required")):
            with self.subTest(status=status):
                with ScriptedServer([{"status": status, "body": {"error": "x"}}]) as server:
                    with env(NEXUS_API_KEY=SECRET, NEXUS_BASE_URL=server.base_url, AXELOOP_NO_DOTENV="1"):
                        code, _out, err = run_check([])
                self.assertEqual(code, 2)
                self.assertIn(hint, err)
                self.assertEqual(len(server.requests), 1)


if __name__ == "__main__":
    unittest.main()
