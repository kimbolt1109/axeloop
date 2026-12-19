"""Minimal Fireworks Nexus Auto client for AxeLoop.

Documented contract (see README, "How Nexus is used"):
  - OpenAI-compatible chat completions at https://api.fireworks.ai/inference/v1
  - model "auto" with only a Fireworks/Nexus key; no provider keys or headers
  - the response `model` field names the served model
  - abort if the served model is missing, unresolved, or starts with "claude-" or "gpt-"
    (exit code 3 in the CLI)
  - HTTP 402 and every 4xx other than 429 stop the call without retry
  - 429, 5xx, timeouts and dropped connections are retried (max 4 tries per call) with
    exponential backoff plus jitter, honouring Retry-After
  - at most ``max_concurrency`` calls are in flight per client (default 8)

Only the standard library is used. The tests never touch the network; they run a
local HTTP stub that exercises the same request/response path.
"""
from __future__ import annotations

import email.utils
import http.client
import json
import os
import random
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field

from axeloop.envfile import find_api_key

DEFAULT_BASE_URL = "https://api.fireworks.ai/inference/v1"
DEFAULT_MODEL = "auto"
CLOSED_MODEL_PREFIXES = ("claude-", "gpt-")
# Open-weight model families whose names merely start with a closed prefix.
OPEN_MODEL_EXCEPTIONS = ("gpt-oss",)
# Echoing the request alias back proves nothing about which model served the call.
UNRESOLVED_MODEL_ALIASES = frozenset({"auto", "nexus/auto"})
EXIT_CLOSED_MODEL = 3
LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
MAX_TRIES = 4
DEFAULT_CONCURRENCY = 8


class NexusError(RuntimeError):
    """Base error for Nexus client failures."""


class NexusConfigError(NexusError):
    """Missing or invalid configuration (for example, no API key)."""


class NexusGuardError(NexusError):
    """The response did not prove an allowed served model."""

    def __init__(self, served_model, reason):
        self.served_model = served_model
        self.reason = reason
        super().__init__(f"served-model guard rejected {served_model!r}: {reason}")


class NexusHTTPError(NexusError):
    """Non-2xx HTTP response from the Nexus endpoint."""

    def __init__(self, status, body, retryable, retry_after=None):
        self.status = status
        self.body = body
        self.retryable = retryable
        self.retry_after = retry_after
        super().__init__(f"HTTP {status}: {body[:300]}")


class NexusTransportError(NexusError):
    """Timeout, dropped connection or unreadable body. Always retryable."""

    retryable = True

    def __init__(self, message, timeout=False):
        self.timeout = timeout
        super().__init__(message)


class NexusResponseError(NexusError):
    """A 200 response whose body is not a usable chat completion."""


def closed_prefixes_from_env(env=None):
    env = os.environ if env is None else env
    raw = env.get("AXELOOP_CLOSED_MODEL_PREFIXES")
    if raw is None:
        return CLOSED_MODEL_PREFIXES
    parsed = tuple(part.strip().lower() for part in raw.split(",") if part.strip())
    # An empty override must not silently switch the guard off.
    return parsed or CLOSED_MODEL_PREFIXES


def _segments(served_model):
    return [part for part in re.split(r"[/\s:]+", served_model.strip().lower()) if part]


def is_closed_model(served_model, prefixes=CLOSED_MODEL_PREFIXES):
    """True when the model is missing or any path segment starts with a closed prefix.

    Segment-aware so ``anthropic/claude-...`` and ``accounts/x/models/gpt-...`` are caught
    as well as bare names.
    """
    if not isinstance(served_model, str) or not served_model.strip():
        return True
    closed = tuple(prefix.lower() for prefix in prefixes)
    for segment in _segments(served_model):
        if segment.startswith(OPEN_MODEL_EXCEPTIONS):
            continue
        if segment.startswith(closed):
            return True
    return False


def guard_served_model(served_model, prefixes=CLOSED_MODEL_PREFIXES):
    if not isinstance(served_model, str) or not served_model.strip():
        raise NexusGuardError(served_model, "missing_served_model")
    if served_model.strip().lower() in UNRESOLVED_MODEL_ALIASES:
        raise NexusGuardError(served_model, "unresolved_served_model")
    if is_closed_model(served_model, prefixes):
        raise NexusGuardError(served_model, "closed_model")
    return served_model


def validate_base_url(base_url):
    parsed = urllib.parse.urlparse(str(base_url))
    host = (parsed.hostname or "").lower()
    if parsed.scheme == "https" and host:
        return
    if parsed.scheme == "http" and host in LOCAL_HOSTS:
        return
    raise NexusConfigError(
        "NEXUS_BASE_URL must be https (plain http is only allowed for localhost); "
        "the API key is sent in the Authorization header"
    )


@dataclass(frozen=True)
class NexusConfig:
    api_key: str = field(repr=False)
    base_url: str = DEFAULT_BASE_URL
    model: str = DEFAULT_MODEL
    timeout_s: float = 120.0
    closed_model_prefixes: tuple = CLOSED_MODEL_PREFIXES
    max_tries: int = MAX_TRIES
    max_concurrency: int = DEFAULT_CONCURRENCY
    backoff_base_s: float = 0.5
    backoff_max_s: float = 20.0
    max_retry_after_s: float = 60.0
    key_source: str = "environment"

    def __post_init__(self):
        validate_base_url(self.base_url)
        if self.max_tries < 1 or self.max_concurrency < 1:
            raise NexusConfigError("max_tries and max_concurrency must be at least 1")

    @classmethod
    def from_env(
        cls,
        env=None,
        api_key=None,
        base_url=None,
        model=None,
        timeout_s=None,
        dotenv_path=None,
        max_concurrency=None,
    ):
        env_map = os.environ if env is None else env
        key_source = "argument"
        key = api_key
        if key is None:
            key, key_source = find_api_key(env, dotenv_path=dotenv_path)
        if not key or not str(key).strip():
            raise NexusConfigError(
                "NEXUS_API_KEY is not set (checked the environment and the .env file in the repo root)"
            )
        key = str(key).strip()
        if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in key):
            raise NexusConfigError("the API key contains whitespace or control characters")
        resolved_base = base_url if base_url is not None else (env_map.get("NEXUS_BASE_URL") or DEFAULT_BASE_URL)
        resolved_model = model if model is not None else (env_map.get("NEXUS_MODEL") or DEFAULT_MODEL)
        raw_timeout = timeout_s if timeout_s is not None else (env_map.get("NEXUS_TIMEOUT_S") or "120")
        raw_concurrency = (
            max_concurrency if max_concurrency is not None else (env_map.get("NEXUS_MAX_CONCURRENCY") or DEFAULT_CONCURRENCY)
        )
        try:
            resolved_timeout = float(raw_timeout)
            resolved_concurrency = int(raw_concurrency)
        except (TypeError, ValueError):
            raise NexusConfigError("NEXUS_TIMEOUT_S must be a number and NEXUS_MAX_CONCURRENCY an integer") from None
        return cls(
            api_key=key,
            base_url=str(resolved_base).rstrip("/"),
            model=str(resolved_model),
            timeout_s=resolved_timeout,
            closed_model_prefixes=closed_prefixes_from_env(env_map),
            max_concurrency=resolved_concurrency,
            key_source=key_source or "environment",
        )


@dataclass
class ChatResult:
    text: str
    served_model: str
    requested_model: str
    elapsed_ms: int
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    tokens_per_second: float | None
    usage: dict
    finish_reason: str | None = None
    tries: int = 1


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Never follow redirects: urllib would forward the Authorization header to the new host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def parse_retry_after(value, now=None):
    """Seconds to wait from a Retry-After header (delta-seconds or HTTP-date); ``None`` if absent/invalid."""
    if value is None:
        return None
    value = str(value).strip()
    if not value:
        return None
    if re.fullmatch(r"\d+(?:\.\d+)?", value):
        return float(value)
    try:
        moment = email.utils.parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if moment is None:
        return None
    current = time.time() if now is None else now
    return max(0.0, moment.timestamp() - current)


def _scrub(text, secret):
    return text.replace(secret, "***") if secret else text


def _post_json(url, payload, headers, timeout_s):
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    secret = headers.get("Authorization", "").removeprefix("Bearer ").strip()
    try:
        with _OPENER.open(request, timeout=timeout_s) as response:
            raw = response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        try:
            body = _scrub(exc.read().decode("utf-8", "replace")[:2000], secret)
            status = exc.code
            retry_after = parse_retry_after(exc.headers.get("Retry-After") if exc.headers else None)
        finally:
            exc.close()
        retryable = status == 429 or 500 <= status < 600
        raise NexusHTTPError(status, body, retryable=retryable, retry_after=retry_after) from None
    except urllib.error.URLError as exc:
        timed_out = isinstance(exc.reason, TimeoutError)
        raise NexusTransportError(f"network error: {_scrub(str(exc.reason), secret)}", timeout=timed_out) from None
    except TimeoutError:
        raise NexusTransportError("request timed out", timeout=True) from None
    except (ConnectionError, http.client.HTTPException, OSError) as exc:
        raise NexusTransportError(f"connection error: {type(exc).__name__}") from None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        raise NexusTransportError("Nexus endpoint returned non-JSON (truncated or proxy page)") from None
    if not isinstance(parsed, dict):
        raise NexusResponseError("Nexus endpoint returned a non-object JSON body")
    return parsed


class NexusClient:
    """OpenAI-compatible chat-completions client with a served-model guard.

    Thread-safe: one client may be shared by many workers; ``max_concurrency`` bounds the
    number of calls in flight (a call keeps its slot while it backs off between tries).
    """

    def __init__(self, config, transport=None, sleep=time.sleep, rng=random.random):
        self.config = config
        self._transport = transport or _post_json
        self._sleep = sleep
        self._rng = rng
        self._slots = threading.BoundedSemaphore(config.max_concurrency)

    def backoff_delay(self, attempt, retry_after=None):
        """Seconds to wait after failed try number ``attempt`` (1-based); ``None`` means give up."""
        cap = self.config.max_retry_after_s
        if retry_after is not None and retry_after > cap:
            return None
        ceiling = min(self.config.backoff_max_s, self.config.backoff_base_s * (2 ** (attempt - 1)))
        delay = ceiling / 2 + self._rng() * ceiling / 2
        if retry_after is not None:
            delay = max(delay, retry_after)
        return delay

    def complete(self, messages, max_tokens=None, temperature=0.0):
        if not isinstance(messages, list) or not messages:
            raise ValueError("messages must be a non-empty list")
        payload = {
            "model": self.config.model,
            "messages": messages,
            "temperature": temperature,
        }
        if max_tokens is not None:
            payload["max_tokens"] = int(max_tokens)
        url = self.config.base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.config.api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        with self._slots:
            data, elapsed_ms, tries = self._call_with_retries(url, payload, headers)
        return self._parse(data, elapsed_ms, tries)

    def _call_with_retries(self, url, payload, headers):
        for attempt in range(1, self.config.max_tries + 1):
            started = time.perf_counter()
            try:
                data = self._transport(url, payload, headers, self.config.timeout_s)
            except (NexusHTTPError, NexusTransportError) as exc:
                if not exc.retryable or attempt == self.config.max_tries:
                    raise
                delay = self.backoff_delay(attempt, getattr(exc, "retry_after", None))
                if delay is None:
                    raise
                self._sleep(delay)
                continue
            elapsed_ms = max(0, int(round((time.perf_counter() - started) * 1000)))
            return data, elapsed_ms, attempt
        raise AssertionError("unreachable")  # pragma: no cover

    def _parse(self, data, elapsed_ms, tries):
        choices = data.get("choices")
        # The guard comes first: a closed or unproven model must abort the run even when
        # the body is otherwise unusable, instead of being swallowed as a per-case failure.
        served_model = guard_served_model(data.get("model"), self.config.closed_model_prefixes)
        if not isinstance(choices, list) or not choices:
            raise NexusResponseError("Nexus response has no choices")
        first = choices[0] if isinstance(choices[0], dict) else {}
        message = first.get("message")
        text = message.get("content") if isinstance(message, dict) else None
        if not isinstance(text, str):
            raise NexusResponseError("Nexus response is missing message content")
        usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}

        def count(name):
            value = usage.get(name)
            return value if isinstance(value, int) and not isinstance(value, bool) else None

        prompt_tokens, completion_tokens, total_tokens = count("prompt_tokens"), count("completion_tokens"), count("total_tokens")
        tokens_per_second = None
        if completion_tokens is not None and elapsed_ms > 0:
            tokens_per_second = round(completion_tokens / (elapsed_ms / 1000.0), 2)
        finish = first.get("finish_reason")
        return ChatResult(
            text=text,
            served_model=served_model,
            requested_model=self.config.model,
            elapsed_ms=elapsed_ms,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=total_tokens,
            tokens_per_second=tokens_per_second,
            usage=usage,
            finish_reason=finish if isinstance(finish, str) else None,
            tries=tries,
        )
