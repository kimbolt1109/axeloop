"""Real-page mode: scan a page, fix each violating node, keep only proven patches.

    python -m axeloop.page --in <html file or http(s) URL> --out <dir> [--mode live|replay]

Pipeline (one run):
  1. scan the page with the vendored axe-core in headless Chromium;
  2. tag every outermost violating node with a ``data-axeloop-id`` marker;
  3. send each node (outerHTML plus minimal context) to the fixer, in parallel;
  4. gate every candidate with the static gate AND a real axe re-scan of the patched page;
  5. apply only accepted patches, one at a time, re-scanning after each (combined check);
  6. write ``patched.html``, ``report.json``, ``report.html`` (and ``transcript.json`` for live runs).

``--mode replay`` (default) serves recorded replies from a transcript, so tests and judges
need no key and no network. ``--mode live`` calls Nexus Auto and needs ``NEXUS_API_KEY``
(environment or the git-ignored ``.env``).

Exit codes: 0 completed; 2 configuration, input or HTTP failure; 3 served-model guard abort.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re
import sys
import time

from axeloop.fixer import NexusFixer
from axeloop.gate import evaluate_gate
from axeloop.loop import display_path, run_cases
from axeloop.nexus import (
    EXIT_CLOSED_MODEL,
    NexusClient,
    NexusConfig,
    NexusConfigError,
    NexusError,
    NexusGuardError,
    NexusHTTPError,
)
from axeloop.page_gate import (
    PageScanner,
    count_nodes,
    verify_node_patch,
    violation_map,
)
from axeloop.transcript import ReplayFixer, build_entries, load_transcript, snippet_sha256, write_transcript

ROOT = pathlib.Path(__file__).resolve().parent.parent
AXE_PATH = ROOT / "feasibility" / "vendor" / "axe-core-4.4.1" / "package" / "axe.min.js"
IMPACT_ORDER = {"critical": 0, "serious": 1, "moderate": 2, "minor": 3, None: 4}

PREPARE_JS = """async () => {
  const r = await axe.run(document, {elementRef: true});
  const html = document.documentElement, body = document.body;
  const items = [], unsupported = [];
  for (const v of r.violations) {
    for (const n of v.nodes) {
      const ok = n.target.length === 1 && typeof n.target[0] === 'string' && n.element;
      if (!ok || n.element === body) {
        unsupported.push({rule: v.id, impact: v.impact || null, target: JSON.stringify(n.target), help: v.help || ''});
        continue;
      }
      items.push({el: n.element, rule: v.id, impact: v.impact || null, help: v.help || '',
                  summary: n.failureSummary || '', target: n.target[0]});
    }
  }
  const els = Array.from(new Set(items.map(i => i.el).filter(e => e !== html)));
  const outer = els.filter(e => !els.some(o => o !== e && o.contains(e)));
  const idOf = new Map();
  outer.forEach((e, i) => { const id = 'v' + (i + 1); idOf.set(e, id); e.setAttribute('data-axeloop-id', id); });
  if (items.some(i => i.el === html)) html.setAttribute('data-axeloop-id', 'doc');
  const units = new Map();
  for (const it of items) {
    const id = it.el === html ? 'doc' : it.el.closest('[data-axeloop-id]').getAttribute('data-axeloop-id');
    if (!units.has(id)) units.set(id, {id, kind: id === 'doc' ? 'document' : 'element', violations: []});
    units.get(id).violations.push({rule: it.rule, impact: it.impact, help: it.help, summary: it.summary,
                                   target: it.target, nested: it.el !== html && idOf.get(it.el) !== id});
  }
  const clean = s => s.replace(/ data-axeloop-id="[^"]*"/g, '');
  const squash = s => (s || '').trim().replace(/\\s+/g, ' ').slice(0, 160);
  const out = [];
  for (const u of units.values()) {
    if (u.kind === 'document') {
      const h = html.cloneNode(false);
      h.removeAttribute('data-axeloop-id');
      const open = h.outerHTML.replace(/<\\/html>\\s*$/, '');
      const metas = Array.from(document.head ? document.head.children : [])
        .filter(c => c.tagName === 'TITLE' || c.tagName === 'META').map(c => clean(c.outerHTML));
      u.snippet = open + '\\n<head>\\n' + metas.join('\\n') + (metas.length ? '\\n' : '') + '</head>\\n</html>';
      u.context = 'Only the <html> attributes and the <title> and <meta> elements of <head> are shown and can be changed; the rest of the document is kept as it is.';
    } else {
      const el = document.querySelector('[data-axeloop-id="' + u.id + '"]');
      u.snippet = clean(el.outerHTML);
      const lines = [], p = el.parentElement;
      if (p) {
        const pc = p.cloneNode(false);
        pc.removeAttribute('data-axeloop-id');
        lines.push('Parent opening tag: ' + clean(pc.outerHTML.replace(/<\\/[^>]+>\\s*$/, '')));
      }
      if (el.previousElementSibling) lines.push('Previous sibling text: ' + JSON.stringify(squash(el.previousElementSibling.textContent)));
      if (el.nextElementSibling) lines.push('Next sibling text: ' + JSON.stringify(squash(el.nextElementSibling.textContent)));
      if (p) lines.push('Parent text (truncated): ' + JSON.stringify(squash(p.textContent)));
      u.context = lines.join('\\n');
    }
    out.push(u);
  }
  const ids = Array.from(document.querySelectorAll('[id]')).map(e => e.id).filter(Boolean);
  return {units: out, ids, unsupported, title: document.title, nodes: items.length + unsupported.length};
}"""


class PageModeError(RuntimeError):
    """Bad input or an environment problem; the CLI turns it into exit code 2."""


def is_url(text):
    return re.match(r"(?i)^https?://", text) is not None


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def load_source(spec, browser):
    """Return ``(html, label, url_or_None)`` for a file path or an http(s) URL."""
    if is_url(spec):
        context = browser.new_context(viewport={"width": 1280, "height": 720})
        page = context.new_page()
        try:
            page.goto(spec, wait_until="load", timeout=45000)
            html = page.content()
        except Exception as exc:
            raise PageModeError(f"could not load {spec}: {str(exc)[:200]}") from None
        finally:
            context.close()
        return inject_base(html, spec), spec, spec
    path = pathlib.Path(spec)
    if not path.is_file():
        raise PageModeError(f"input file not found: {spec}")
    return path.read_text(encoding="utf-8-sig"), display_path(path), None


def inject_base(html, url):
    if re.search(r"(?i)<base\b", html):
        return html
    tag = f'<base href="{url}">'
    if re.search(r"(?i)<head\b[^>]*>", html):
        return re.sub(r"(?i)(<head\b[^>]*>)", lambda m: m.group(1) + tag, html, count=1)
    return tag + html


def build_cases(prepared, max_snippet_chars, max_nodes, skip_rules):
    """Turn the PREPARE_JS result into fixer cases plus skipped-unit records."""
    cases, skipped = [], []
    ids = prepared["ids"]
    units = []
    for unit in prepared["units"]:
        unit["violations"] = [v for v in unit["violations"] if v["rule"] not in skip_rules]
        if unit["violations"]:
            units.append(unit)

    def severity(unit):
        return min(IMPACT_ORDER.get(v["impact"], 4) for v in unit["violations"])

    order = {unit["id"]: index for index, unit in enumerate(units)}
    ranked = sorted(units, key=lambda u: (severity(u), order[u["id"]]))
    keep = {u["id"] for u in ranked[:max_nodes]}
    for unit in units:
        rules = []
        for violation in unit["violations"]:
            if violation["rule"] not in rules:
                rules.append(violation["rule"])
        details = "\n".join(
            f"- {v['rule']} ({v['impact'] or 'unrated'}): {v['help']}. "
            + re.sub(r"\s+", " ", v["summary"]).strip()[:400]
            for v in unit["violations"]
        )
        case = {
            "id": unit["id"],
            "rule": rules[0],
            "rules": rules,
            "original": unit["snippet"],
            "context": unit["context"],
            "details": details,
            "cheat": None,
            "context_ids": ids,
            "kind": unit["kind"],
            "marker": unit["id"],
            "targets": [v["target"] for v in unit["violations"]],
            "violations": unit["violations"],
        }
        if unit["id"] not in keep:
            skipped.append((case, "over_max_nodes"))
        elif len(unit["snippet"]) > max_snippet_chars:
            skipped.append((case, "snippet_too_large"))
        else:
            cases.append(case)
    return cases, skipped


def static_codes_for(case, patch):
    codes = set()
    for rule in case["rules"]:
        codes.update(evaluate_gate(case["original"], patch, rule, case.get("context_ids")))
    return sorted(codes)


class PageVerifier:
    """Static gate + node-level axe re-scan. Runs on the thread that owns the browser."""

    def __init__(self, scanner, base_doc, base_map):
        self.scanner = scanner
        self.base_doc = base_doc
        self.base_map = base_map
        self.details = {}

    def __call__(self, case, patch):
        static = static_codes_for(case, patch)
        codes, details = verify_node_patch(self.scanner, self.base_doc, self.base_map, case, patch, static)
        details.pop("serialized", None)
        self.details[(case["id"], snippet_sha256(patch))] = details
        return codes


def commit_patches(scanner, base_doc, base_map, cases, results):
    """Apply accepted patches one by one; demote any that regress once combined."""
    running, running_map = base_doc, base_map
    for case, result in zip(cases, results):
        if result is None or not result.accepted:
            continue
        marker = case["marker"]
        violations, applied, serialized = scanner.scan_patched(running, marker, case["kind"], result.patch)
        errors = [v for v in violations if v.get("id") == "__axe_error__"]
        after_map = violation_map(violations)
        remaining = sorted(after_map.get(marker, set()) & running_map.get(marker, set()))
        introduced = sorted({r for k, rules in after_map.items() for r in rules - running_map.get(k, set())})
        if applied and not errors and not remaining and not introduced:
            running, running_map = serialized, after_map
            continue
        codes = []
        if not applied or errors:
            codes.append("patch_not_applicable")
        codes += [f"combined_regression:axe_target_remains:{r}" for r in remaining]
        codes += [f"combined_regression:axe_introduced:{r}" for r in introduced]
        result.accepted = False
        result.accepted_attempt = None
        result.gate_codes = codes or ["combined_regression"]
        result.extra["demoted_in_commit"] = True
    return running


def rule_counts(violations):
    return {v["id"]: len(v["nodes"]) for v in violations if v.get("id") != "__axe_error__"}


def build_report(*, mode, label, input_sha, source_url, browser_version, cases, results, skipped, unsupported,
                 verifier, before, after, requested_model, transcript_meta, started, finished, max_attempts):
    rows = []
    for case, result in zip(cases, results):
        attempts = []
        for attempt in result.attempts:
            info = verifier.details.get((case["id"], attempt.patch_sha256)) if attempt.patch_sha256 else None
            attempts.append(
                {
                    "number": attempt.number,
                    "served_model": attempt.served_model,
                    "elapsed_ms": attempt.elapsed_ms,
                    "prompt_tokens": attempt.prompt_tokens,
                    "completion_tokens": attempt.completion_tokens,
                    "total_tokens": attempt.total_tokens,
                    "parsed": attempt.parsed,
                    "gate_codes": attempt.gate_codes,
                    "error": attempt.error,
                    "patch_sha256": attempt.patch_sha256,
                    "plain_axe_would_accept": info["plain_axe_would_accept"] if info else None,
                }
            )
        for violation in case["violations"]:
            rows.append(
                {
                    "node_id": case["id"],
                    "rule": violation["rule"],
                    "target": violation["target"],
                    "impact": violation["impact"],
                    "status": "accepted" if result.accepted else "rejected",
                    "accepted_attempt": result.accepted_attempt,
                    "reason": result.gate_codes,
                    "attempts": attempts,
                    "served_models": sorted({a["served_model"] for a in attempts if a["served_model"]}),
                    "total_ms": sum(a["elapsed_ms"] or 0 for a in attempts),
                    "total_tokens": sum(a["total_tokens"] or 0 for a in attempts),
                    "original": case["original"],
                    "patch": result.patch,
                }
            )
    for case, reason in skipped:
        for violation in case["violations"]:
            rows.append(
                {
                    "node_id": case["id"],
                    "rule": violation["rule"],
                    "target": violation["target"],
                    "impact": violation["impact"],
                    "status": "skipped",
                    "accepted_attempt": None,
                    "reason": [reason],
                    "attempts": [],
                    "served_models": [],
                    "total_ms": 0,
                    "total_tokens": 0,
                    "original": case["original"],
                    "patch": None,
                }
            )
    for item in unsupported:
        rows.append(
            {
                "node_id": None,
                "rule": item["rule"],
                "target": item["target"],
                "impact": item["impact"],
                "status": "skipped",
                "accepted_attempt": None,
                "reason": ["unsupported_target"],
                "attempts": [],
                "served_models": [],
                "total_ms": 0,
                "total_tokens": 0,
                "original": None,
                "patch": None,
            }
        )
    all_attempts = [a for r in results for a in r.attempts]
    rejected_attempts = [
        a for r in results for a in r.attempts if a.parsed and a.gate_codes
    ]
    cheats_caught = [
        a
        for case, r in zip(cases, results)
        for a in r.attempts
        if a.parsed and a.gate_codes
        and (verifier.details.get((case["id"], a.patch_sha256)) or {}).get("plain_axe_would_accept")
    ]
    accepted_units = sum(1 for r in results if r.accepted)
    summary = {
        "violation_nodes_before": count_nodes(before),
        "violation_nodes_after": count_nodes(after),
        "rules_before": rule_counts(before),
        "rules_after": rule_counts(after),
        "units": len(cases) + len(skipped),
        "units_accepted": accepted_units,
        "units_rejected": len(results) - accepted_units,
        "units_skipped": len(skipped),
        "unsupported_violations": len(unsupported),
        "model_calls": sum(1 for a in all_attempts if a.reply is not None or a.error),
        "attempts_rejected_by_gate": len(rejected_attempts),
        "rejected_attempts_plain_axe_would_accept": len(cheats_caught),
        "served_models": sorted({a.served_model for a in all_attempts if a.served_model}),
        "elapsed_ms_model_calls": sum(a.elapsed_ms or 0 for a in all_attempts),
        "total_tokens": sum(a.total_tokens or 0 for a in all_attempts),
    }
    return {
        "schema": "axeloop-page-report-v1",
        "mode": mode,
        "mode_note": (
            "Replies come from a recorded transcript; no model was called in this run."
            if mode == "replay"
            else "Every reply came from a Nexus Auto call; served_model is the response model field."
        ),
        "input": {"label": label, "sha256": input_sha, "url": source_url},
        "axe_version": "4.4.1",
        "browser_version": browser_version,
        "requested_model": requested_model,
        "max_attempts": max_attempts,
        "transcript": transcript_meta,
        "started_at": started,
        "finished_at": finished,
        "summary": summary,
        "violations": rows,
    }


def run_page(*, input_spec, out_dir, mode, transcript_path=None, attempts=2, workers=8, max_nodes=30,
             max_snippet_chars=6000, skip_rules=(), model="auto", base_url=None, max_tokens=3000,
             log=print, fixer_override=None, config=None):
    from playwright.sync_api import sync_playwright

    from axeloop.page_report import render_report_html

    out_dir = pathlib.Path(out_dir)
    axe_js = AXE_PATH.read_text(encoding="utf-8")
    transcript = None
    transcript_meta = None
    requested_model = None
    if fixer_override is not None:
        fixer = fixer_override
    elif mode == "replay":
        if transcript_path is None:
            default = pathlib.Path(input_spec).with_suffix(".transcript.json") if not is_url(input_spec) else None
            transcript_path = default
        if transcript_path is None or not pathlib.Path(transcript_path).is_file():
            raise PageModeError("replay mode needs --transcript <file> (none found next to the input)")
        transcript = load_transcript(transcript_path)
        raw = pathlib.Path(transcript_path).read_bytes()
        transcript_meta = {
            "path": display_path(transcript_path),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "source": transcript.get("source"),
        }
        fixer = ReplayFixer(transcript)
    else:
        cfg = config or NexusConfig.from_env(model=model, base_url=base_url)
        fixer = NexusFixer(NexusClient(cfg), max_tokens=max_tokens)
        requested_model = cfg.model

    started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            source_html, label, source_url = load_source(input_spec, browser)
            input_sha = sha256_text(source_html)
            scanner = PageScanner(browser, axe_js)
            context = browser.new_context(viewport={"width": 1280, "height": 720})
            page = context.new_page()
            try:
                page.set_content(source_html, wait_until="load")
                axe_tag = page.add_script_tag(content=axe_js)
                prepared = page.evaluate(PREPARE_JS)
                axe_tag.evaluate("el => el.remove()")
                base_doc = page.evaluate("() => (document.doctype ? new XMLSerializer().serializeToString(document.doctype) : '') + document.documentElement.outerHTML")
            finally:
                context.close()
            before = scanner.scan(base_doc)
            before_errors = [v for v in before if v.get("id") == "__axe_error__"]
            if before_errors:
                raise PageModeError(f"axe-core could not scan the input page: {before_errors[0].get('error')}")
            base_map = violation_map(before)
            cases, skipped = build_cases(prepared, max_snippet_chars, max_nodes, set(skip_rules))
            log(f"scanned {label}: {count_nodes(before)} violating nodes, {len(cases)} to fix, {len(skipped)} skipped")
            verifier = PageVerifier(scanner, base_doc, base_map)
            results = run_cases(
                fixer, cases, max_attempts=attempts, max_workers=workers,
                verifier=verifier, verify_on_caller_thread=True,
            ) if cases else []
            final_running = commit_patches(scanner, base_doc, base_map, cases, results) if cases else base_doc
            final_doc = scanner.serialize(final_running, strip=True)
            after = scanner.scan(final_doc)
            browser_version = browser.version
        finally:
            browser.close()
    finished = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    report = build_report(
        mode=mode, label=label, input_sha=input_sha, source_url=source_url, browser_version=browser_version,
        cases=cases, results=results, skipped=skipped, unsupported=prepared["unsupported"], verifier=verifier,
        before=before, after=after, requested_model=requested_model, transcript_meta=transcript_meta,
        started=started, finished=finished, max_attempts=attempts,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "patched.html").write_text(final_doc, encoding="utf-8")
    (out_dir / "report.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (out_dir / "report.html").write_text(render_report_html(report), encoding="utf-8")
    if mode == "live":
        write_transcript(
            out_dir / "transcript.json",
            source=f"recorded from a live Nexus Auto run on {started}",
            input_sha256=input_sha,
            entries=build_entries(cases, results),
            extra={"requested_model": requested_model, "page": label},
        )
    return report


def build_parser():
    parser = argparse.ArgumentParser(prog="python -m axeloop.page", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--in", dest="input", required=True, help="HTML file or http(s) URL")
    parser.add_argument("--out", required=True, help="output directory")
    parser.add_argument("--mode", choices=("replay", "live"), default="replay")
    parser.add_argument("--transcript", default=None, help="replay transcript (default: <input>.transcript.json)")
    parser.add_argument("--attempts", type=int, default=2)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--max-nodes", type=int, default=30)
    parser.add_argument("--max-snippet-chars", type=int, default=6000)
    parser.add_argument("--skip-rules", default="", help="comma-separated axe rule ids to leave alone")
    parser.add_argument("--model", default="auto")
    parser.add_argument("--base-url", default=None)
    parser.add_argument("--max-tokens", type=int, default=3000)
    parser.add_argument("--force", action="store_true", help="write into a non-empty output directory")
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    out_dir = pathlib.Path(args.out)
    if out_dir.exists() and any(out_dir.iterdir()) and not args.force:
        print(f"error: {out_dir} is not empty (use --force to overwrite)", file=sys.stderr)
        return 2
    if args.attempts < 1 or args.workers < 1 or args.max_nodes < 1:
        print("error: --attempts, --workers and --max-nodes must be at least 1", file=sys.stderr)
        return 2
    try:
        report = run_page(
            input_spec=args.input, out_dir=out_dir, mode=args.mode, transcript_path=args.transcript,
            attempts=args.attempts, workers=args.workers, max_nodes=args.max_nodes,
            max_snippet_chars=args.max_snippet_chars,
            skip_rules={r.strip() for r in args.skip_rules.split(",") if r.strip()},
            model=args.model, base_url=args.base_url, max_tokens=args.max_tokens,
        )
    except NexusConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except NexusGuardError as exc:
        print(f"ABORT served-model guard: {exc}", file=sys.stderr)
        return EXIT_CLOSED_MODEL
    except NexusHTTPError as exc:
        print(f"error: {exc} (retryable={exc.retryable})", file=sys.stderr)
        return 2
    except NexusError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except PageModeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    s = report["summary"]
    print(f"mode={report['mode']} violating nodes {s['violation_nodes_before']} -> {s['violation_nodes_after']}")
    print(
        f"units: {s['units_accepted']} accepted, {s['units_rejected']} rejected, {s['units_skipped']} skipped; "
        f"{s['attempts_rejected_by_gate']} candidate patches rejected "
        f"({s['rejected_attempts_plain_axe_would_accept']} of them a plain axe re-scan would have accepted)"
    )
    print(f"served models: {s['served_models'] or 'none (replay)'}")
    print(f"wrote {out_dir / 'patched.html'}, {out_dir / 'report.json'}, {out_dir / 'report.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
