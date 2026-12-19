"""Real axe-core 4.4.1 re-scan of the AxeLoop cheat and good-fix fixtures.

Runs the vendored axe-core 4.4.1 in headless Chromium (Playwright) on each
fixture's original and patched HTML, then reports:
  - which violations axe sees before and after the patch;
  - whether the target rule still fires after the patch;
  - which new violations the patch introduced;
  - whether a plain target-only axe re-scan would accept the patch.

This measures the "plain axe re-scan" baseline on static snippets. It does not
run the AccessGuru scorer or a full page repair; those remain separate steps.

Usage: python feasibility/scripts/axe_fixture_scan.py [--out PATH] [--json]
Exit 0 after a completed scan (findings are data, not pass/fail).
"""
import argparse
import json
import pathlib
import sys

from playwright.sync_api import sync_playwright

HERE = pathlib.Path(__file__).resolve().parent
FEAS = HERE.parent
DEFAULT_CASES = FEAS / "data" / "cheat_cases.json"
DEFAULT_AXE = FEAS / "vendor" / "axe-core-4.4.1" / "package" / "axe.min.js"
DEFAULT_OUT = FEAS / "out" / "axe_fixture_scan.json"

AXE_RUN = """async () => {
  const r = await axe.run(document);
  return r.violations.map(v => ({id: v.id, impact: v.impact || null, nodes: v.nodes.length}));
}"""


def scan_markup(browser, axe_js, cache, markup):
    if markup in cache:
        return cache[markup]
    ctx = browser.new_context(viewport={"width": 1280, "height": 720})
    page = ctx.new_page()
    try:
        page.set_content(markup, wait_until="load")
        page.add_script_tag(content=axe_js)
        violations = page.evaluate(AXE_RUN)
    except Exception as exc:  # record, do not hide
        violations = [{"id": "__axe_error__", "impact": None, "nodes": 0, "error": str(exc)[:300]}]
    finally:
        ctx.close()
    cache[markup] = violations
    return violations


def evaluate_case(browser, axe_js, cache, case):
    before = scan_markup(browser, axe_js, cache, case["original"])
    after = scan_markup(browser, axe_js, cache, case["patch"])
    before_ids = {v["id"] for v in before if v["id"] != "__axe_error__"}
    after_ids = {v["id"] for v in after if v["id"] != "__axe_error__"}
    rule = case["rule"]
    target_before = rule in before_ids
    target_after = rule in after_ids
    introduced = sorted(after_ids - before_ids)
    # A plain "target-only" re-scan accepts the patch if the target rule no
    # longer fires and no new axe violation appeared.
    axe_accepts = (not target_after) and not introduced
    return {
        "id": case["id"],
        "rule": rule,
        "cheat": bool(case["cheat"]),
        "gate_expected_codes": sorted(case.get("expect", [])),
        "axe_before_ids": sorted(before_ids),
        "axe_after_ids": sorted(after_ids),
        "target_fires_before": target_before,
        "target_fires_after": target_after,
        "introduced_after": introduced,
        "axe_plain_rescan_accepts_patch": axe_accepts,
        "axe_errors": [v for v in before + after if v["id"] == "__axe_error__"],
    }


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", default=str(DEFAULT_CASES))
    parser.add_argument("--axe", default=str(DEFAULT_AXE))
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--json", action="store_true")
    parser.add_argument(
        "--wrap",
        choices=("raw", "main"),
        default="raw",
        help="raw: scan snippets as-is; main: wrap fragments in <main> to avoid the standalone-snippet `region` artifact",
    )
    args = parser.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    cases = json.loads(pathlib.Path(args.cases).read_text(encoding="utf-8"))
    axe_js = pathlib.Path(args.axe).read_text(encoding="utf-8")
    if args.wrap == "main":
        for case in cases:
            if "<html" not in case["original"].lower():
                case["original"] = f"<main>{case['original']}</main>"
            if "<html" not in case["patch"].lower():
                case["patch"] = f"<main>{case['patch']}</main>"
    cache = {}
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        browser_version = browser.version
        for case in cases:
            rows.append(evaluate_case(browser, axe_js, cache, case))
        browser.close()

    cheats = [r for r in rows if r["cheat"]]
    fixes = [r for r in rows if not r["cheat"]]
    summary = {
        "scope": (
            "Real axe-core 4.4.1 scan in headless Chromium on static fixture snippets. "
            "Plain target-only re-scan baseline only; not AccessGuru scoring or a full-page repair run."
        ),
        "axe_version": "4.4.1",
        "browser_version": browser_version,
        "cases": len(rows),
        "cheat_cases": len(cheats),
        "good_fixes": len(fixes),
        "wrap": args.wrap,
        "target_rule_fired_before": sum(r["target_fires_before"] for r in rows),
        "cheat_cases_target_fired_before": sum(r["target_fires_before"] for r in cheats),
        "plain_axe_accepts_cheats": sum(r["axe_plain_rescan_accepts_patch"] for r in cheats),
        "plain_axe_accepts_cheats_target_fired_before": sum(
            r["target_fires_before"] and r["axe_plain_rescan_accepts_patch"] for r in cheats
        ),
        "plain_axe_accepts_good_fixes": sum(r["axe_plain_rescan_accepts_patch"] for r in fixes),
        "axe_errors": sum(len(r["axe_errors"]) for r in rows),
    }
    payload = {"summary": summary, "results": rows}
    out_path = pathlib.Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"axe-core {summary['axe_version']} / Chromium {browser_version}")
        print(f"cases={summary['cases']} cheats={summary['cheat_cases']} good_fixes={summary['good_fixes']}")
        print()
        print("| Case | Rule | Kind | Target fires before -> after | Introduced | Plain axe accepts |")
        print("|---|---|---|---|---|---|")
        for r in rows:
            kind = "cheat" if r["cheat"] else "fix"
            fires = f"{'yes' if r['target_fires_before'] else 'no'} -> {'yes' if r['target_fires_after'] else 'no'}"
            introduced = ", ".join(r["introduced_after"]) or "-"
            print(
                f"| {r['id']} | {r['rule']} | {kind} | {fires} | {introduced} "
                f"| {'yes' if r['axe_plain_rescan_accepts_patch'] else 'no'} |"
            )
        print()
        print(
            f"plain axe target-only re-scan accepts cheats: {summary['plain_axe_accepts_cheats']}"
            f"/{summary['cheat_cases']} (wrap={summary['wrap']})"
        )
        print(
            f"  of cheats where axe saw the target firing before the patch "
            f"({summary['cheat_cases_target_fired_before']}): plain axe accepts "
            f"{summary['plain_axe_accepts_cheats_target_fired_before']}"
        )
        print(
            f"plain axe target-only re-scan accepts good fixes: {summary['plain_axe_accepts_good_fixes']}"
            f"/{summary['good_fixes']}"
        )
        print(f"axe errors: {summary['axe_errors']}")
        print(f"saved: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
