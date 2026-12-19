"""Render the human-readable ``report.html`` for page mode (static, no network, no script)."""
from __future__ import annotations

import difflib
import html
import re

from axeloop.reasons import explain

CSS = """
:root { color-scheme: light dark; --bg:#f5f6f8; --panel:#fff; --text:#16181d; --muted:#515a68; --line:#d5dae2; --good:#0a6b3a; --bad:#a8231b; --warn:#8a5a00; --accent:#1a4fd6; }
@media (prefers-color-scheme: dark) { :root { --bg:#111318; --panel:#191c23; --text:#eef1f5; --muted:#a6b0bf; --line:#2c3240; --good:#5ddb9a; --bad:#ff8f86; --warn:#f0c060; --accent:#9db7ff; } }
* { box-sizing: border-box; }
body { margin:0; font:15px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; background:var(--bg); color:var(--text); }
main { max-width: 1180px; margin: 0 auto; padding: 26px 18px 48px; }
h1 { margin:0 0 4px; font-size: 28px; letter-spacing: -.02em; }
h2 { font-size: 19px; margin: 26px 0 10px; }
.banner { border-left: 4px solid var(--accent); padding: 8px 12px; background: var(--panel); margin: 12px 0 18px; }
.banner.replay { border-color: var(--warn); }
.cards { display:grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 10px; margin: 14px 0 22px; }
.card { background: var(--panel); border:1px solid var(--line); border-radius: 10px; padding: 12px 14px; }
.card .label { font-size: 12px; text-transform: uppercase; letter-spacing: .05em; color: var(--muted); }
.card .num { font-size: 26px; font-weight: 700; font-variant-numeric: tabular-nums; margin: 2px 0; }
.card .sub { font-size: 12px; color: var(--muted); }
.unit { background: var(--panel); border:1px solid var(--line); border-radius: 10px; margin: 0 0 14px; padding: 12px 14px; }
.unit header { display:flex; flex-wrap: wrap; gap: 8px; align-items: center; }
.unit h3 { font-size: 16px; margin: 0; }
.badge { display:inline-block; padding: 1px 8px; border-radius: 999px; font-size: 12px; font-weight: 600; border:1px solid var(--line); white-space: nowrap; }
.badge.accepted { color: var(--good); border-color: var(--good); }
.badge.rejected, .badge.code { color: var(--bad); border-color: var(--bad); }
.badge.skipped { color: var(--warn); border-color: var(--warn); }
.badge.note { color: var(--muted); }
.muted { color: var(--muted); font-size: 13px; }
table { width: 100%; border-collapse: collapse; margin: 8px 0; font-size: 14px; }
th, td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { font-size: 12px; text-transform: uppercase; letter-spacing: .04em; color: var(--muted); }
pre { margin: 6px 0; padding: 8px; background: var(--bg); border:1px solid var(--line); border-radius: 6px; white-space: pre-wrap; word-break: break-word; font: 12px/1.45 ui-monospace, SFMono-Regular, Consolas, monospace; overflow:auto; max-height: 260px; }
pre span { display:block; }
pre .add { color: var(--good); }
pre .del { color: var(--bad); }
code { font-family: ui-monospace, SFMono-Regular, Consolas, monospace; font-size: 12.5px; }
ul.reasons { margin: 4px 0 0; padding-left: 18px; }
footer { margin-top: 24px; color: var(--muted); font-size: 12px; }
"""


def dash(value):
    return "-" if value is None else value


def esc(value):
    return html.escape("" if value is None else str(value), quote=True)


def pretty(snippet):
    return re.sub(r">\s*<", ">\n<", (snippet or "").strip())


def diff_html(before, after):
    lines = difflib.unified_diff(pretty(before).splitlines(), pretty(after).splitlines(), "original", "patched", lineterm="", n=2)
    out = []
    for line in lines:
        if line.startswith(("---", "+++", "@@")):
            continue
        if line.startswith("+"):
            out.append(f'<span class="add">{esc(line)}</span>')
        elif line.startswith("-"):
            out.append(f'<span class="del">{esc(line)}</span>')
        else:
            out.append(f"<span>{esc(line)}</span>")
    return "<pre>" + ("".join(out) if out else "(no textual difference)") + "</pre>"


def codes_html(codes):
    if not codes:
        return '<span class="badge accepted">no reason codes</span>'
    return " ".join(f'<span class="badge code" title="{esc(explain(c))}">{esc(c)}</span>' for c in codes)


def group_units(violations):
    units = {}
    order = []
    for row in violations:
        key = row["node_id"] or f"unsupported:{row['rule']}:{row['target']}"
        if key not in units:
            units[key] = []
            order.append(key)
        units[key].append(row)
    return [units[key] for key in order]


def render_unit(rows):
    first = rows[0]
    rules = ", ".join(sorted({r["rule"] for r in rows}))
    targets = ", ".join(sorted({r["target"] for r in rows}))
    status = first["status"]
    parts = [
        '<section class="unit">',
        f'<header><h3><code>{esc(targets)}</code></h3><span class="badge {esc(status)}">{esc(status.upper())}</span>'
        f'<span class="muted">{esc(rules)}</span></header>',
    ]
    if status == "skipped":
        parts.append(f"<p class=\"muted\">Not sent to the model: {codes_html(first['reason'])}</p>")
        parts.append("</section>")
        return "\n".join(parts)
    attempts = first["attempts"]
    parts.append(
        "<table><thead><tr><th>Attempt</th><th>Served model</th><th>ms</th><th>Tokens</th>"
        "<th>Gate / re-scan verdict</th><th>Plain axe re-scan alone</th></tr></thead><tbody>"
    )
    for a in attempts:
        if a["gate_codes"]:
            verdict = codes_html(a["gate_codes"])
        elif a["error"]:
            verdict = f'<span class="badge code">{esc(a["error"])}</span>'
        else:
            verdict = '<span class="badge accepted">accepted</span>'
        plain = {True: "would accept", False: "would reject", None: "-"}[a["plain_axe_would_accept"]]
        cheat_flag = ""
        if a["gate_codes"] and a["plain_axe_would_accept"]:
            cheat_flag = ' <span class="badge note">cheat caught only by the gate</span>'
        model = a["served_model"] or "(replay: no model call)"
        parts.append(
            f"<tr><td>{esc(a['number'])}</td><td><code>{esc(model)}</code></td><td>{esc(dash(a['elapsed_ms']))}</td>"
            f"<td>{esc(dash(a['total_tokens']))}</td><td>{verdict}</td><td>{esc(plain)}{cheat_flag}</td></tr>"
        )
    parts.append("</tbody></table>")
    if status == "accepted":
        parts.append(f"<p class=\"muted\">Accepted on attempt {esc(first['accepted_attempt'])}: static gate and axe re-scan both passed.</p>")
        parts.append(diff_html(first["original"], first["patch"]))
    else:
        reasons = "".join(f"<li><code>{esc(c)}</code> - {esc(explain(c))}</li>" for c in first["reason"])
        parts.append(f"<p class=\"muted\">Rejected. Nothing from this node was written to patched.html.</p><ul class=\"reasons\">{reasons}</ul>")
        if first["patch"]:
            parts.append('<p class="muted">Last rejected candidate (diff against the original):</p>')
            parts.append(diff_html(first["original"], first["patch"]))
    parts.append("</section>")
    return "\n".join(parts)


def render_report_html(report):
    s = report["summary"]
    mode = report["mode"]
    banner_class = "replay" if mode == "replay" else "live"
    cards = [
        ("Violating nodes", f"{s['violation_nodes_before']} &rarr; {s['violation_nodes_after']}", "axe-core, before &rarr; after"),
        ("Patches accepted", f"{s['units_accepted']} / {s['units']}", f"{s['units_rejected']} rejected, {s['units_skipped']} skipped"),
        ("Candidates rejected", str(s["attempts_rejected_by_gate"]), f"{s['rejected_attempts_plain_axe_would_accept']} of them a plain axe re-scan would have accepted"),
        ("Replayed replies" if mode == "replay" else "Model calls", str(s["model_calls"]), esc(", ".join(s["served_models"]) or ("served model: none (replay)" if mode == "replay" else "served model: none"))),
    ]
    card_html = "\n".join(
        f'<div class="card"><div class="label">{esc(a)}</div><div class="num">{b}</div><div class="sub">{c}</div></div>'
        for a, b, c in cards
    )
    rules_before = ", ".join(f"{esc(k)} x{v}" for k, v in sorted(s["rules_before"].items())) or "none"
    rules_after = ", ".join(f"{esc(k)} x{v}" for k, v in sorted(s["rules_after"].items())) or "none"
    transcript = report.get("transcript") or {}
    transcript_line = (
        f"<br>Transcript: <code>{esc(transcript.get('path'))}</code> (sha256 <code>{esc((transcript.get('sha256') or '')[:16])}</code>), "
        f"source: {esc(transcript.get('source'))}"
        if transcript
        else ""
    )
    units = "\n".join(render_unit(rows) for rows in group_units(report["violations"]))
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>AxeLoop page report: {esc(report['input']['label'])}</title>
<style>{CSS}</style>
</head>
<body>
<main>
<h1>AxeLoop page report</h1>
<p class="muted">Input <code>{esc(report['input']['label'])}</code> (sha256 <code>{esc(report['input']['sha256'][:16])}</code>) &middot; axe-core {esc(report['axe_version'])} in Chromium {esc(report['browser_version'])} &middot; {esc(report['finished_at'])}</p>
<div class="banner {banner_class}"><strong>{esc(mode.upper())} mode.</strong> {esc(report['mode_note'])}{transcript_line}</div>
<section class="cards">
{card_html}
</section>
<p class="muted">Rules before: {rules_before}<br>Rules after: {rules_after}</p>
<h2>Each violating node</h2>
<p class="muted">A patch is kept only if the static gate reports no reason code and a real axe-core re-scan of the patched page shows the node's violations gone and nothing new. Each rejected candidate shows its reason code; hover a code for the explanation.</p>
{units}
<footer>Generated by AxeLoop. Reproduce: <code>python -m axeloop.page --in demo/cafe.html --out results/page-demo --mode replay</code></footer>
</main>
</body>
</html>
"""
