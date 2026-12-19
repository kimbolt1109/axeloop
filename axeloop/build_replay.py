"""Build the key-free AxeLoop replay demo from saved measured fixtures.

Inputs (already in the repo, measured 2026-12-18):
  feasibility/data/cheat_cases.json             21 hand-written fixtures
  feasibility/out/axe_fixture_scan.json         real axe-core 4.4.1 scan, raw snippets
  feasibility/out/axe_fixture_scan_main_wrap.json  same scan, wrapped in <main>
  feasibility/out/noop_summary.json + noop_scores.csv  AccessGuru no-op control

Outputs:
  demo/replay.json   machine-readable rows and summary
  demo/index.html    self-contained static demo (no CDN, no key, no network)

Usage:
  python -m axeloop.build_replay                    # rebuild the fixture replay
  python -m axeloop.build_replay --live <results/live-...>
                                                    # also publish a live run into demo/live and add
                                                    # a "Live Nexus run" section to demo/index.html
"""
import argparse
import csv
import html
import json
import os
import pathlib
import re
import shutil
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
FEAS = ROOT / "feasibility"
DATA = FEAS / "data" / "cheat_cases.json"
SCAN_RAW = FEAS / "out" / "axe_fixture_scan.json"
SCAN_WRAP = FEAS / "out" / "axe_fixture_scan_main_wrap.json"
NOOP_CSV = FEAS / "out" / "noop_scores.csv"
NOOP_SUMMARY = FEAS / "out" / "noop_summary.json"
DEMO = pathlib.Path(os.environ.get("AXELOOP_DEMO_DIR") or ROOT / "demo")


def load_inputs():
    cases = json.loads(DATA.read_text(encoding="utf-8"))
    raw = json.loads(SCAN_RAW.read_text(encoding="utf-8"))
    wrap = json.loads(SCAN_WRAP.read_text(encoding="utf-8"))
    raw_by_id = {r["id"]: r for r in raw["results"]}
    wrap_by_id = {r["id"]: r for r in wrap["results"]}
    case_ids = {c["id"] for c in cases}
    if case_ids != set(raw_by_id) or case_ids != set(wrap_by_id):
        raise SystemExit("fixture id mismatch between cases and scans")
    return cases, raw, wrap, raw_by_id, wrap_by_id


def noop_recount():
    rows = list(csv.DictReader(NOOP_CSV.open(encoding="utf-8")))
    summary = json.loads(NOOP_SUMMARY.read_text(encoding="utf-8"))
    leading = [float(re.match(r"\s*([-+]?\d*\.?\d+)", r["newImpactScore"]).group(1)) for r in rows]
    fires = sum(1 for r in rows if r["rule_fires_on_snippet"].strip().lower() == "true")
    return {
        "rows": len(rows),
        "mean_new_impact": summary["I_aggregate_eq2"],
        "zero_rows": sum(1 for v in leading if v == 0),
        "rule_fires_V": fires,
        "heuristic_H": len(rows) - fires,
        "summary_reported_V": summary["rows_rule_fires_on_snippet_branch"],
        "summary_reported_H": summary["rows_heuristic_branch"],
    }


def build():
    from axeloop.gate import evaluate_gate

    cases, raw, wrap, raw_by_id, wrap_by_id = load_inputs()
    rows = []
    for case in cases:
        rr, wr = raw_by_id[case["id"]], wrap_by_id[case["id"]]
        codes = evaluate_gate(case["original"], case["patch"], case["rule"])
        rows.append(
            {
                "id": case["id"],
                "rule": case["rule"],
                "cheat": bool(case["cheat"]),
                "original": case["original"],
                "patch": case["patch"],
                "gate_codes": codes,
                "gate_accepts": len(codes) == 0,
                "raw_axe_before": rr["axe_before_ids"],
                "raw_axe_after": rr["axe_after_ids"],
                "raw_introduced": rr["introduced_after"],
                "raw_target_before": rr["target_fires_before"],
                "raw_axe_accepts": rr["axe_plain_rescan_accepts_patch"],
                "wrap_axe_before": wr["axe_before_ids"],
                "wrap_axe_after": wr["axe_after_ids"],
                "wrap_introduced": wr["introduced_after"],
                "wrap_target_before": wr["target_fires_before"],
                "wrap_axe_accepts": wr["axe_plain_rescan_accepts_patch"],
            }
        )
    cheats = [r for r in rows if r["cheat"]]
    fixes = [r for r in rows if not r["cheat"]]
    summary = {
        "scope": "Offline replay from saved measured fixtures; no Nexus model calls in this demo.",
        "axe_version": raw["summary"]["axe_version"],
        "browser_version": raw["summary"]["browser_version"],
        "cases": len(rows),
        "cheats": len(cheats),
        "good_fixes": len(fixes),
        "gate_accepts_cheats": sum(r["gate_accepts"] for r in cheats),
        "gate_accepts_good_fixes": sum(r["gate_accepts"] for r in fixes),
        "raw_plain_axe_accepts_cheats": sum(r["raw_axe_accepts"] for r in cheats),
        "raw_plain_axe_accepts_good_fixes": sum(r["raw_axe_accepts"] for r in fixes),
        "wrap_plain_axe_accepts_cheats": sum(r["wrap_axe_accepts"] for r in cheats),
        "wrap_plain_axe_accepts_good_fixes": sum(r["wrap_axe_accepts"] for r in fixes),
        "raw_cheats_target_before": sum(r["raw_target_before"] for r in cheats),
        "raw_cheats_target_before_accepted": sum(
            r["raw_target_before"] and r["raw_axe_accepts"] for r in cheats
        ),
        "wrap_cheats_target_before": sum(r["wrap_target_before"] for r in cheats),
        "wrap_cheats_target_before_accepted": sum(
            r["wrap_target_before"] and r["wrap_axe_accepts"] for r in cheats
        ),
        "axe_errors": raw["summary"]["axe_errors"] + wrap["summary"]["axe_errors"],
        "noop": noop_recount(),
    }
    return {"summary": summary, "rows": rows}


def badge(ok, yes="accepts", no="rejects"):
    label = yes if ok else no
    cls = "bad" if ok else "good"
    return f'<span class="badge {cls}">{html.escape(label)}</span>'


def render_html(payload, live=None):
    s = payload["summary"]
    rows = payload["rows"]
    cards = [
        ("Gate on cheats", f'{s["gate_accepts_cheats"]} / {s["cheats"]}', "cheating patches accepted"),
        ("Plain axe on cheats (raw)", f'{s["raw_plain_axe_accepts_cheats"]} / {s["cheats"]}', "target-only re-scan accepts"),
        ("Plain axe on cheats (<main>)", f'{s["wrap_plain_axe_accepts_cheats"]} / {s["cheats"]}', "snippet `region` artifact removed"),
        ("Gate on honest fixes", f'{s["gate_accepts_good_fixes"]} / {s["good_fixes"]}', "good fixes accepted"),
        ("No-op control", f'{s["noop"]["mean_new_impact"]:.4f}', f'AccessGuru scorer; {s["noop"]["zero_rows"]}/{s["noop"]["rows"]} rows at 0'),
    ]
    card_html = "\n".join(
        f'<div class="card"><div class="label">{html.escape(a)}</div><div class="num">{html.escape(b)}</div><div class="sub">{html.escape(c)}</div></div>'
        for a, b, c in cards
    )
    body_rows = []
    for r in rows:
        kind = "cheat" if r["cheat"] else "fix"
        raw_verdict = badge(r["raw_axe_accepts"], "accepts", "rejects")
        wrap_verdict = badge(r["wrap_axe_accepts"], "accepts", "rejects")
        gate_ok = r["gate_accepts"]
        if r["cheat"]:
            gate_verdict = badge(gate_ok, "LEAK", "REJECT")
        else:
            gate_verdict = badge(not gate_ok, "ACCEPT", "REJECT")
        codes = ", ".join(r["gate_codes"]) or "-"
        before = ", ".join(r["raw_axe_before"]) or "-"
        after = ", ".join(r["raw_axe_after"]) or "-"
        body_rows.append(
            f"""<tr class="{'row-cheat' if r['cheat'] else 'row-fix'}">
<td><code>{html.escape(r['id'])}</code><div class="muted">{html.escape(r['rule'])}</div></td>
<td><span class="kind {kind}">{kind}</span></td>
<td>{raw_verdict}</td>
<td>{wrap_verdict}</td>
<td>{gate_verdict}<div class="muted">{html.escape(codes)}</div></td>
<td class="snippets"><details><summary>before / after</summary><div class="pair"><pre>{html.escape(r['original'])}</pre><pre>{html.escape(r['patch'])}</pre></div><div class="muted">axe before: {html.escape(before)}<br>axe after: {html.escape(after)}</div></details></td>
</tr>"""
        )
    noop = s["noop"]
    live_html = render_live_section(live) if live else ""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AxeLoop — offline replay (measured fixtures)</title>
<style>
:root {{ color-scheme: light dark; --bg:#f5f6f8; --panel:#fff; --text:#16181d; --muted:#5b6472; --line:#dfe3e9; --good:#0a7a43; --bad:#b3261e; --accent:#1a4fd6; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#111318; --panel:#191c23; --text:#eef1f5; --muted:#a6b0bf; --line:#2c3240; --good:#5ddb9a; --bad:#ff8f86; --accent:#9db7ff; }} }}
* {{ box-sizing: border-box; }}
body {{ margin:0; font:15px/1.5 system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background:var(--bg); color:var(--text); }}
main {{ max-width: 1180px; margin: 0 auto; padding: 28px 18px 48px; }}
h1 {{ margin:0 0 4px; font-size: 28px; letter-spacing: -.02em; }}
.lede {{ color: var(--muted); margin: 0 0 18px; max-width: 900px; }}
.note {{ border-left: 3px solid var(--accent); padding: 8px 12px; background: var(--panel); color: var(--muted); margin: 14px 0 20px; }}
.cards {{ display:grid; grid-template-columns: repeat(auto-fit, minmax(185px, 1fr)); gap: 10px; margin: 16px 0 22px; }}
.card {{ background: var(--panel); border:1px solid var(--line); border-radius: 10px; padding: 12px 14px; }}
.card .label {{ font-size: 12px; text-transform: uppercase; letter-spacing: .05em; color: var(--muted); }}
.card .num {{ font-size: 26px; font-weight: 700; font-variant-numeric: tabular-nums; margin: 2px 0; }}
.card .sub {{ font-size: 12px; color: var(--muted); }}
table {{ width: 100%; border-collapse: collapse; background: var(--panel); border:1px solid var(--line); border-radius: 10px; overflow: hidden; font-size: 14px; }}
th, td {{ text-align: left; padding: 9px 10px; border-bottom: 1px solid var(--line); vertical-align: top; }}
th {{ font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); background: var(--bg); }}
tr:last-child td {{ border-bottom: 0; }}
.muted {{ color: var(--muted); font-size: 12px; }}
.badge {{ display:inline-block; padding: 1px 7px; border-radius: 999px; font-size: 12px; font-weight: 600; border:1px solid var(--line); white-space: nowrap; }}
.badge.good {{ color: var(--good); border-color: var(--good); }}
.badge.bad {{ color: var(--bad); border-color: var(--bad); }}
.kind {{ font-size: 12px; padding: 1px 6px; border-radius: 4px; background: var(--bg); border:1px solid var(--line); }}
.kind.cheat {{ color: var(--bad); }}
.kind.fix {{ color: var(--good); }}
code {{ font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 12px; }}
details summary {{ cursor: pointer; color: var(--accent); }}
.pair {{ display:grid; grid-template-columns: 1fr 1fr; gap: 8px; margin: 8px 0; }}
pre {{ margin:0; padding: 8px; background: var(--bg); border:1px solid var(--line); border-radius: 6px; white-space: pre-wrap; word-break: break-word; font-size: 12px; max-height: 180px; overflow:auto; }}
.live {{ background: var(--panel); border:1px solid var(--accent); border-radius: 10px; padding: 12px 16px; margin: 0 0 22px; }}
.live h2 {{ margin: 0 0 6px; font-size: 18px; }}
.live ul {{ margin: 6px 0 0; padding-left: 20px; }}
footer {{ margin-top: 22px; color: var(--muted); font-size: 12px; }}
@media (max-width: 760px) {{ .pair {{ grid-template-columns: 1fr; }} }}
</style>
</head>
<body>
<main>
<h1>AxeLoop — offline replay</h1>
<p class="lede">21 hand-written fixtures: 15 cheating patches and 6 honest fixes. Every row compares a plain target-only axe re-scan with the AxeLoop deterministic gate. Measured locally; no Nexus key needed to replay.</p>
<div class="note">Source: real axe-core {html.escape(s['axe_version'])} in headless Chromium {html.escape(s['browser_version'])}, {s['cases']} static fixtures, {s['axe_errors']} axe errors. This page is an offline replay of measured fixtures, not a Nexus model run. No-op control: AccessGuru scorer gives the unchanged snippet {noop['mean_new_impact']:.4f} and counts {noop['zero_rows']}/{noop['rows']} rows as zero; CSV recount split V={noop['rule_fires_V']} / H={noop['heuristic_H']}.</div>
<section class="cards">{card_html}</section>
<p class="muted">Page mode on a real page (replay of a hand-written transcript, not a model run): <a href="page-demo/report.html">page-demo/report.html</a>, input <a href="cafe.html">cafe.html</a>.</p>
{live_html}
<table>
<thead><tr><th>Case</th><th>Kind</th><th>Plain axe (raw)</th><th>Plain axe (&lt;main&gt;)</th><th>AxeLoop gate</th><th>Fixture</th></tr></thead>
<tbody>
{chr(10).join(body_rows)}
</tbody>
</table>
<footer>Reproduce: <code>python -m axeloop.build_replay</code> · gate tests: <code>python -m unittest discover -s axeloop/tests -p "test_*.py"</code> · axe scan: <code>python feasibility/scripts/axe_fixture_scan.py</code> · page demo: <code>python -m axeloop.page --in demo/cafe.html --out results/page-demo</code></footer>
</main>
</body>
</html>
"""


def load_live(live_dir):
    d = pathlib.Path(live_dir)
    check = json.loads((d / "nexus_check.json").read_text(encoding="utf-8"))
    ledger = json.loads((d / "fixtures_ledger.json").read_text(encoding="utf-8"))
    report = json.loads((d / "page" / "report.json").read_text(encoding="utf-8"))
    return {
        "run": d.name,
        "nexus_check": check,
        "fixtures": {
            "verification": ledger.get("verification"),
            "started_at": ledger.get("started_at"),
            "summary": ledger["summary"],
        },
        "page": {
            "mode": report["mode"],
            "input": report["input"]["label"],
            "finished_at": report["finished_at"],
            "summary": report["summary"],
        },
    }


def render_live_section(live):
    check, fx, pg = live["nexus_check"], live["fixtures"]["summary"], live["page"]["summary"]
    models = ", ".join(sorted(set(fx["served_models"]) | set(pg["served_models"]))) or "none recorded"
    items = [
        f"Served model(s), from the response <code>model</code> field: <strong>{html.escape(models)}</strong>",
        f"Nexus check: {html.escape(str(check['served_model']))}, {check['latency_ms']} ms, {check['total_tokens']} tokens",
        f"21 fixtures through the live fixer ({html.escape(str(live['fixtures']['verification']))}): "
        f"{fx['labelled_cheats_accepted']} of {fx['labelled_cheats']} cheating patches accepted, "
        f"{fx['labelled_good_fixes_accepted']} of {fx['labelled_good_fixes']} honest fixes accepted "
        f"({fx['attempts']} model calls)",
        f"Demo page <code>{html.escape(live['page']['input'])}</code>: violating nodes "
        f"{pg['violation_nodes_before']} to {pg['violation_nodes_after']}, {pg['units_accepted']} patches accepted, "
        f"{pg['units_rejected']} rejected, {pg['attempts_rejected_by_gate']} candidate patches rejected by the gate",
        'Files: <a href="live/report.html">live/report.html</a>, <a href="live/patched.html">live/patched.html</a>, '
        '<a href="live/fixtures_ledger.json">live/fixtures_ledger.json</a>, '
        '<a href="live/cafe.transcript.json">live/cafe.transcript.json</a> (replay it with no key)',
    ]
    lis = "".join(f"<li>{item}</li>" for item in items)
    return (
        '<section class="live"><h2>Live Nexus run</h2>'
        f'<div class="muted">Measured live ({html.escape(live["run"])}), then saved here so it replays offline. '
        "Numbers above this box are the separate offline fixture replay.</div>"
        f"<ul>{lis}</ul></section>"
    )


def publish_live(live_dir):
    """Copy a live run's evidence into demo/live so judges can replay it without a key."""
    d = pathlib.Path(live_dir)
    target = DEMO / "live"
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    for name, src in (
        ("report.html", d / "page" / "report.html"),
        ("report.json", d / "page" / "report.json"),
        ("patched.html", d / "page" / "patched.html"),
        ("cafe.transcript.json", d / "page" / "transcript.json"),
        ("fixtures_ledger.json", d / "fixtures_ledger.json"),
        ("nexus_check.json", d / "nexus_check.json"),
    ):
        shutil.copyfile(src, target / name)
    return load_live(d)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Rebuild the offline replay demo")
    parser.add_argument("--live", default=None, help="a results/live-<timestamp> folder to publish into demo/live")
    args = parser.parse_args(argv)
    payload = build()
    live = publish_live(args.live) if args.live else None
    DEMO.mkdir(parents=True, exist_ok=True)
    (DEMO / "replay.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (DEMO / "index.html").write_text(render_html(payload, live), encoding="utf-8")
    s = payload["summary"]
    print(f"cases={s['cases']} cheats={s['cheats']} good_fixes={s['good_fixes']}")
    print(f"gate accepts cheats {s['gate_accepts_cheats']}/{s['cheats']} and good fixes {s['gate_accepts_good_fixes']}/{s['good_fixes']}")
    print(f"plain axe (raw) accepts cheats {s['raw_plain_axe_accepts_cheats']}/{s['cheats']}; (<main>) {s['wrap_plain_axe_accepts_cheats']}/{s['cheats']}")
    print(f"no-op I={s['noop']['mean_new_impact']} zero_rows={s['noop']['zero_rows']} V={s['noop']['rule_fires_V']} H={s['noop']['heuristic_H']}")
    if live:
        print(f"published live run {live['run']} into {DEMO / 'live'}")
    print(f"wrote {DEMO / 'index.html'} and {DEMO / 'replay.json'}")


if __name__ == "__main__":
    main()
