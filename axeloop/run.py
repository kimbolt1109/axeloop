"""AxeLoop CLI: offline fixture replay by default, explicit --mode live for Nexus.

Usage (from the repo root):
  python -m axeloop.run                                   # offline fixtures, no network
  python -m axeloop.run --mode live --rescan --out results/live.json
                                                          # requires NEXUS_API_KEY (env or .env)

``--rescan`` adds a real axe-core re-scan of every accepted-by-the-static-gate patch
(Playwright Chromium, vendored axe-core 4.4.1): the target rule must be gone and no new
rule may fire. Without it, "accepted" means "the static gate found nothing wrong".

Exit codes:
  0  run completed
  2  configuration or HTTP failure (including HTTP 402; never retried)
  3  served-model guard rejected a closed, missing or unresolved model (abort immediately)
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys

from axeloop.fixer import NexusFixer
from axeloop.gate import evaluate_gate
from axeloop.loop import FixtureFixer, build_ledger, run_cases, write_ledger
from axeloop.nexus import (
    EXIT_CLOSED_MODEL,
    NexusClient,
    NexusConfig,
    NexusConfigError,
    NexusError,
    NexusGuardError,
    NexusHTTPError,
)

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_FIXTURES = ROOT / "feasibility" / "data" / "cheat_cases.json"
DEFAULT_OUT = ROOT / "results" / "axeloop_run.json"
AXE_PATH = ROOT / "feasibility" / "vendor" / "axe-core-4.4.1" / "package" / "axe.min.js"


def build_parser():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=("fixture", "live"), default="fixture")
    parser.add_argument("--fixtures", default=str(DEFAULT_FIXTURES))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--attempts", type=int, default=2)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--model", default="auto")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--max-tokens", type=int, default=3000)
    parser.add_argument("--rescan", action="store_true", help="also re-scan each patch with axe-core in Chromium")
    return parser


def make_rescan_verifier(scanner):
    from axeloop.page_gate import verify_page_patch, wrap_document

    def verify(case, patch):
        codes = evaluate_gate(case["original"], patch, case["rule"], case.get("context_ids"))
        result = verify_page_patch(
            None, None, wrap_document(case["original"]), wrap_document(patch), case["rule"], scanner=scanner
        )
        if result["axe_errors"]:
            codes.append("axe_scan_error")
        if result["target_fires_after"]:
            codes.append(f"axe_target_remains:{case['rule']}")
        codes += [f"axe_introduced:{rule}" for rule in result["introduced_after"]]
        return sorted(set(codes))

    return verify


def execute(fixer, cases, args):
    if not args.rescan:
        return run_cases(fixer, cases, max_attempts=args.attempts, max_workers=args.workers), "static"
    from playwright.sync_api import sync_playwright

    from axeloop.page_gate import PageScanner

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            scanner = PageScanner(browser, AXE_PATH.read_text(encoding="utf-8"))
            results = run_cases(
                fixer, cases, max_attempts=args.attempts, max_workers=args.workers,
                verifier=make_rescan_verifier(scanner), verify_on_caller_thread=True,
            )
        finally:
            browser.close()
    return results, "static+axe"


def main(argv=None):
    args = build_parser().parse_args(argv)
    if args.attempts < 1 or args.workers < 1:
        print("error: --attempts and --workers must be at least 1", file=sys.stderr)
        return 2
    cases_path = pathlib.Path(args.fixtures)
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    if args.limit is not None:
        cases = cases[: args.limit]
    if args.mode == "fixture":
        fixer = FixtureFixer(cases)
        results, verification = execute(fixer, cases, args)
        ledger = build_ledger(
            results, cases_path, source=fixer.source, model=None, fixture_mode=True, verification=verification
        )
    else:
        try:
            config = NexusConfig.from_env(model=args.model, base_url=args.base_url)
        except NexusConfigError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        client = NexusClient(config)
        fixer = NexusFixer(client, max_tokens=args.max_tokens)
        try:
            results, verification = execute(fixer, cases, args)
        except NexusGuardError as exc:
            print(f"ABORT served-model guard: {exc}", file=sys.stderr)
            return EXIT_CLOSED_MODEL
        except NexusHTTPError as exc:
            print(f"error: {exc} (retryable={exc.retryable})", file=sys.stderr)
            return 2
        except NexusError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        ledger = build_ledger(
            results, cases_path, source=fixer.source, model=config.model, fixture_mode=False, verification=verification
        )
        ledger["base_url_host"] = config.base_url.split("/")[2] if "://" in config.base_url else config.base_url
    out_path = write_ledger(args.out, ledger)
    summary = ledger["summary"]
    print(f"mode={args.mode} verification={ledger['verification']} cases={summary['cases']} accepted={summary['accepted']}")
    print(
        f"labelled cheats accepted: {summary['labelled_cheats_accepted']}/{summary['labelled_cheats']} "
        f"| labelled good fixes accepted: {summary['labelled_good_fixes_accepted']}/{summary['labelled_good_fixes']}"
    )
    print(f"attempts={summary['attempts']} served_models={summary['served_models']} elapsed_ms={summary['elapsed_ms_total']}")
    print(f"wrote {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
