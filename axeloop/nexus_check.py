"""One tiny live Nexus call: prints the served model, latency and tokens.

    python -m axeloop.nexus_check [--out result.json]
    python -m axeloop.nexus_check --key-status     # only report whether a key is available

The key comes from NEXUS_API_KEY (or FIREWORKS_API_KEY) in the environment, else from a
git-ignored ``.env`` file in the repo root. The key itself is never printed or written.

Exit codes: 0 call succeeded and the served-model guard passed; 2 missing key, HTTP or
network failure; 3 the served-model guard rejected the response (missing, unresolved or
closed model).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time
import urllib.parse

from axeloop.envfile import find_api_key
from axeloop.nexus import (
    EXIT_CLOSED_MODEL,
    NexusClient,
    NexusConfig,
    NexusConfigError,
    NexusError,
    NexusGuardError,
    NexusHTTPError,
    NexusResponseError,
    NexusTransportError,
)

MISSING_KEY_HELP = (
    "NEXUS_API_KEY is not set. Put the line NEXUS_API_KEY=<your Fireworks key> in the file .env "
    "in the repo root (copy .env.example), or set the environment variable, then run this again."
)


def key_status(env=None, dotenv_path=None):
    key, source = find_api_key(env, dotenv_path=dotenv_path)
    return {"available": bool(key), "source": source}


def run_check(config, client=None):
    client = client or NexusClient(config)
    result = client.complete(
        [{"role": "user", "content": "Reply with the single word OK."}], max_tokens=64, temperature=0.0
    )
    parsed = urllib.parse.urlparse(config.base_url)
    return {
        "ok": True,
        "checked_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": parsed.netloc,
        "requested_model": result.requested_model,
        "served_model": result.served_model,
        "latency_ms": result.elapsed_ms,
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "total_tokens": result.total_tokens,
        "tokens_per_second": result.tokens_per_second,
        "tries": result.tries,
        "reply_chars": len(result.text),
        "key_source": config.key_source,
    }


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--key-status", action="store_true", help="only report whether a key is available")
    parser.add_argument("--out", default=None, help="also write the result as JSON (never contains the key)")
    parser.add_argument("--model", default="auto")
    parser.add_argument("--base-url", default=None)
    return parser


def main(argv=None, client=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    if args.key_status:
        status = key_status()
        if status["available"]:
            where = "the environment" if status["source"] == "environment" else "the .env file"
            print(f"key: found in {where} (value not shown)")
            return 0
        print(f"key: missing. {MISSING_KEY_HELP}", file=sys.stderr)
        return 2
    try:
        config = NexusConfig.from_env(model=args.model, base_url=args.base_url)
    except NexusConfigError as exc:
        message = MISSING_KEY_HELP if "not set" in str(exc) else str(exc)
        print(f"error: {message}", file=sys.stderr)
        return 2
    try:
        result = run_check(config, client=client)
    except NexusGuardError as exc:
        print(f"FAIL served-model guard: {exc}", file=sys.stderr)
        print(
            "The response did not prove an open model. Do not record the demo or run the live loop until this passes.",
            file=sys.stderr,
        )
        return EXIT_CLOSED_MODEL
    except NexusHTTPError as exc:
        if exc.status in (401, 403):
            hint = "the key was rejected; check that it is a Fireworks key from your Nexus account"
        elif exc.status == 402:
            hint = "payment required or credits exhausted; stop and check the account"
        else:
            hint = f"retryable={exc.retryable}"
        print(f"error: HTTP {exc.status}: {hint}", file=sys.stderr)
        return 2
    except (NexusTransportError, NexusResponseError, NexusError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    where = "the environment" if result["key_source"] == "environment" else "the .env file"
    print("Nexus check passed")
    print(f"  key:          found in {where} (value not shown)")
    print(f"  endpoint:     {result['host']}")
    print(f"  requested:    {result['requested_model']}")
    print(f"  served model: {result['served_model']}")
    print(f"  latency:      {result['latency_ms']} ms (tries: {result['tries']})")
    print(
        f"  tokens:       prompt={result['prompt_tokens']} completion={result['completion_tokens']} "
        f"total={result['total_tokens']}"
    )
    print("  guard:        PASS (served model is present, resolved and not claude-/gpt-)")
    if args.out:
        out = pathlib.Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(f"  wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
