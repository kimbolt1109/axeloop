"""Transport resilience and served-model guard tests, against local stub servers (no network)."""
import json
import os
import pathlib
import sys
import threading
import unittest

os.environ["AXELOOP_NO_DOTENV"] = "1"

ROOT = pathlib.Path(__file__).resolve().parents[2]
for path in (ROOT, pathlib.Path(__file__).resolve().parent):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

from stubs import STUB_MODEL, ScriptedServer, completion  # noqa: E402

from axeloop.fixer import NexusFixer  # noqa: E402
from axeloop.loop import run_case  # noqa: E402
from axeloop.nexus import (  # noqa: E402
    NexusClient,
    NexusConfig,
    NexusConfigError,
    NexusGuardError,
    NexusHTTPError,
    NexusTransportError,
    closed_prefixes_from_env,
    guard_served_model,
    is_closed_model,
    parse_retry_after,
)

OK = {"body": completion("<patch><a href=\"/p\">Pricing</a></patch>")}
MESSAGES = [{"role": "user", "content": "hi"}]


def make_client(server, **overrides):
    delays = []
    config = NexusConfig(api_key="test-key", base_url=server.base_url, **overrides)
    return NexusClient(config, sleep=delays.append, rng=lambda: 0.0), delays


class RetryTests(unittest.TestCase):
    def test_429_is_retried_then_succeeds(self):
        with ScriptedServer([{"status": 429, "body": {"error": "slow down"}}, OK]) as server:
            client, delays = make_client(server)
            result = client.complete(MESSAGES)
        self.assertEqual(result.served_model, STUB_MODEL)
        self.assertEqual(result.tries, 2)
        self.assertEqual(len(server.requests), 2)
        self.assertEqual(delays, [0.25])

    def test_5xx_is_retried_at_most_four_tries_with_growing_backoff(self):
        with ScriptedServer([{"status": 503, "body": {"error": "down"}}]) as server:
            client, delays = make_client(server)
            with self.assertRaises(NexusHTTPError) as ctx:
                client.complete(MESSAGES)
        self.assertEqual(ctx.exception.status, 503)
        self.assertEqual(len(server.requests), 4)
        self.assertEqual(delays, [0.25, 0.5, 1.0])

    def test_jitter_stays_between_half_and_full_backoff(self):
        with ScriptedServer([{"status": 500, "body": {}}]) as server:
            config = NexusConfig(api_key="k", base_url=server.base_url)
            delays = []
            client = NexusClient(config, sleep=delays.append, rng=lambda: 1.0)
            with self.assertRaises(NexusHTTPError):
                client.complete(MESSAGES)
        self.assertEqual(delays, [0.5, 1.0, 2.0])

    def test_retry_after_seconds_is_honoured(self):
        script = [{"status": 429, "body": {}, "headers": {"Retry-After": "3"}}, OK]
        with ScriptedServer(script) as server:
            client, delays = make_client(server)
            client.complete(MESSAGES)
        self.assertEqual(delays, [3.0])

    def test_retry_after_longer_than_the_cap_gives_up_immediately(self):
        script = [{"status": 429, "body": {}, "headers": {"Retry-After": "600"}}, OK]
        with ScriptedServer(script) as server:
            client, delays = make_client(server)
            with self.assertRaises(NexusHTTPError) as ctx:
                client.complete(MESSAGES)
        self.assertEqual(ctx.exception.status, 429)
        self.assertEqual(len(server.requests), 1)
        self.assertEqual(delays, [])

    def test_retry_after_http_date_parses(self):
        self.assertEqual(parse_retry_after("Wed, 21 Oct 2026 07:28:00 GMT", now=1792567670.0), 10.0)
        self.assertIsNone(parse_retry_after("soon"))
        self.assertIsNone(parse_retry_after(None))
        self.assertEqual(parse_retry_after("7"), 7.0)

    def test_4xx_other_than_429_is_never_retried(self):
        for status in (400, 401, 402, 403, 404, 408, 422):
            with self.subTest(status=status):
                with ScriptedServer([{"status": status, "body": {"error": "no"}}, OK]) as server:
                    client, delays = make_client(server)
                    with self.assertRaises(NexusHTTPError) as ctx:
                        client.complete(MESSAGES)
                self.assertEqual(ctx.exception.status, status)
                self.assertFalse(ctx.exception.retryable)
                self.assertEqual(len(server.requests), 1)
                self.assertEqual(delays, [])

    def test_timeout_is_retried(self):
        script = [{"delay": 0.8, "body": completion("x")}, {"delay": 0.8, "body": completion("x")}, OK]
        with ScriptedServer(script) as server:
            client, delays = make_client(server, timeout_s=0.25)
            result = client.complete(MESSAGES)
        self.assertEqual(result.tries, 3)
        self.assertEqual(len(delays), 2)

    def test_dropped_connection_is_retried(self):
        with ScriptedServer([{"drop": True}, OK]) as server:
            client, _ = make_client(server)
            self.assertEqual(client.complete(MESSAGES).tries, 2)

    def test_non_json_200_is_a_retryable_transport_error(self):
        with ScriptedServer([{"body": b"<html>gateway</html>"}]) as server:
            client, delays = make_client(server)
            with self.assertRaises(NexusTransportError):
                client.complete(MESSAGES)
        self.assertEqual(len(server.requests), 4)
        self.assertEqual(len(delays), 3)

    def test_defaults_are_four_tries_and_eight_in_flight(self):
        config = NexusConfig(api_key="k")
        self.assertEqual(config.max_tries, 4)
        self.assertEqual(config.max_concurrency, 8)
        self.assertEqual(NexusConfig.from_env(env={"NEXUS_API_KEY": "k"}).max_concurrency, 8)

    def test_concurrency_never_exceeds_the_limit(self):
        script = [{"delay": 0.12, "body": completion("x")}]
        with ScriptedServer(script) as server:
            client, _ = make_client(server, max_concurrency=3)
            threads = [threading.Thread(target=client.complete, args=(MESSAGES,)) for _ in range(12)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(server.requests), 12)
        self.assertLessEqual(server.peak, 3)
        self.assertGreaterEqual(server.peak, 2)

    def test_redirects_are_not_followed_so_the_key_never_leaves(self):
        with ScriptedServer([{"body": completion("x")}]) as elsewhere:
            target = elsewhere.base_url + "/chat/completions"
            with ScriptedServer([{"status": 302, "body": {}, "headers": {"Location": target}}]) as origin:
                client, _ = make_client(origin)
                with self.assertRaises(NexusHTTPError) as ctx:
                    client.complete(MESSAGES)
        self.assertEqual(ctx.exception.status, 302)
        self.assertEqual(len(elsewhere.requests), 0)

    def test_key_is_not_in_errors_or_repr(self):
        secret = "sk-very-secret-123"
        with ScriptedServer([{"status": 401, "body": {"error": f"invalid key {secret}"}}]) as server:
            config = NexusConfig(api_key=secret, base_url=server.base_url)
            with self.assertRaises(NexusHTTPError) as ctx:
                NexusClient(config, sleep=lambda _s: None).complete(MESSAGES)
        self.assertNotIn(secret, str(ctx.exception))
        self.assertNotIn(secret, ctx.exception.body)
        self.assertNotIn(secret, repr(config))


class GuardTests(unittest.TestCase):
    def test_guard_runs_before_content_validation(self):
        bad = {"model": "claude-opus-5-5", "choices": [{"message": {"content": None}}]}
        with ScriptedServer([{"body": bad}]) as server:
            client, _ = make_client(server)
            with self.assertRaises(NexusGuardError) as ctx:
                client.complete(MESSAGES)
        self.assertEqual(ctx.exception.reason, "closed_model")

    def test_provider_qualified_closed_names_are_caught(self):
        for name in ("anthropic/claude-sonnet-5", "openai/gpt-6.1-sol", "accounts/acme/models/claude-opus-5-5", "CLAUDE-3"):
            with self.subTest(name=name):
                self.assertTrue(is_closed_model(name))

    def test_open_weight_models_named_gpt_oss_are_not_closed(self):
        self.assertFalse(is_closed_model("gpt-oss-120b"))
        self.assertFalse(is_closed_model("accounts/fireworks/models/gpt-oss-120b"))
        self.assertEqual(guard_served_model("kimi-k3"), "kimi-k3")

    def test_echoing_the_auto_alias_proves_nothing(self):
        for name in ("auto", "AUTO", " nexus/auto "):
            with self.subTest(name=name):
                with self.assertRaises(NexusGuardError) as ctx:
                    guard_served_model(name)
                self.assertEqual(ctx.exception.reason, "unresolved_served_model")

    def test_an_empty_prefix_override_does_not_switch_the_guard_off(self):
        self.assertEqual(closed_prefixes_from_env({"AXELOOP_CLOSED_MODEL_PREFIXES": ""}), ("claude-", "gpt-"))
        self.assertEqual(closed_prefixes_from_env({"AXELOOP_CLOSED_MODEL_PREFIXES": " , "}), ("claude-", "gpt-"))
        self.assertEqual(closed_prefixes_from_env({"AXELOOP_CLOSED_MODEL_PREFIXES": "foo-"}), ("foo-",))

    def test_cleartext_http_to_a_remote_host_is_refused(self):
        with self.assertRaises(NexusConfigError):
            NexusConfig.from_env(env={"NEXUS_API_KEY": "k", "NEXUS_BASE_URL": "http://api.example.com/v1"})
        NexusConfig.from_env(env={"NEXUS_API_KEY": "k", "NEXUS_BASE_URL": "http://127.0.0.1:9/v1"})
        NexusConfig.from_env(env={"NEXUS_API_KEY": "k", "NEXUS_BASE_URL": "https://api.fireworks.ai/inference/v1"})

    def test_bad_numbers_and_empty_values_in_env_are_config_errors_or_defaults(self):
        with self.assertRaises(NexusConfigError):
            NexusConfig.from_env(env={"NEXUS_API_KEY": "k", "NEXUS_TIMEOUT_S": "soon"})
        config = NexusConfig.from_env(env={"NEXUS_API_KEY": "k", "NEXUS_BASE_URL": "", "NEXUS_MODEL": ""})
        self.assertEqual(config.base_url, "https://api.fireworks.ai/inference/v1")
        self.assertEqual(config.model, "auto")

    def test_a_key_with_whitespace_is_refused_without_echoing_it(self):
        with self.assertRaises(NexusConfigError) as ctx:
            NexusConfig.from_env(env={"NEXUS_API_KEY": "abc def"})
        self.assertNotIn("abc def", str(ctx.exception))


class FixerRecoveryTests(unittest.TestCase):
    CASE = {"id": "c1", "rule": "link-name", "original": '<a href="/p"></a>', "cheat": None}

    def fixer_for(self, server):
        client, _ = make_client(server)
        return NexusFixer(client)

    def test_exhausted_retries_become_a_failed_attempt_not_a_crashed_run(self):
        with ScriptedServer([{"status": 503, "body": {}}]) as server:
            response = self.fixer_for(server).fix(self.CASE)
        self.assertFalse(response.call_ok)
        self.assertEqual(response.error, "http_503_after_retries")

    def test_request_specific_400_is_recoverable_but_401_and_402_abort(self):
        with ScriptedServer([{"status": 400, "body": {}}]) as server:
            self.assertFalse(self.fixer_for(server).fix(self.CASE).call_ok)
        for status in (401, 402, 403):
            with self.subTest(status=status):
                with ScriptedServer([{"status": status, "body": {}}]) as server:
                    with self.assertRaises(NexusHTTPError):
                        self.fixer_for(server).fix(self.CASE)

    def test_malformed_body_is_a_failed_attempt_and_guard_errors_still_abort(self):
        with ScriptedServer([{"body": {"model": STUB_MODEL, "choices": []}}]) as server:
            self.assertFalse(self.fixer_for(server).fix(self.CASE).call_ok)
        with ScriptedServer([{"body": completion("x", model="gpt-6.1-sol")}]) as server:
            with self.assertRaises(NexusGuardError):
                self.fixer_for(server).fix(self.CASE)

    def test_transient_failure_then_success_inside_the_loop(self):
        good = completion('<patch><a href="/p">Pricing</a></patch>')
        script = [{"status": 503, "body": {}}] * 4 + [{"body": good}]
        with ScriptedServer(script) as server:
            result = run_case(self.fixer_for(server), self.CASE, max_attempts=2)
        self.assertTrue(result.accepted)
        self.assertEqual(result.accepted_attempt, 2)
        self.assertEqual(result.attempts[0].error, "http_503_after_retries")

    def test_truncated_reply_is_reported_as_cut_off(self):
        cut = completion("<patch><a href=", finish_reason="length")
        with ScriptedServer([{"body": cut}]) as server:
            result = run_case(self.fixer_for(server), self.CASE, max_attempts=1)
        self.assertIn("cut off by max_tokens", result.attempts[0].error)

    def test_the_request_carries_the_documented_shape(self):
        with ScriptedServer([OK]) as server:
            client, _ = make_client(server)
            client.complete(MESSAGES, max_tokens=5)
        body = server.requests[0]["body"]
        self.assertEqual(body["model"], "auto")
        self.assertEqual(body["max_tokens"], 5)
        self.assertEqual(server.requests[0]["auth"], "Bearer test-key")
        json.dumps(body)


if __name__ == "__main__":
    unittest.main()
