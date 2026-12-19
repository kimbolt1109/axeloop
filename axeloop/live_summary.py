"""Print a short summary of a ``results/live-<timestamp>`` folder (used by live_run)."""
from __future__ import annotations

import json
import pathlib
import sys


def summarize_live(live_dir):
    d = pathlib.Path(live_dir)
    check = json.loads((d / "nexus_check.json").read_text(encoding="utf-8"))
    ledger = json.loads((d / "fixtures_ledger.json").read_text(encoding="utf-8"))
    report = json.loads((d / "page" / "report.json").read_text(encoding="utf-8"))
    fx, pg = ledger["summary"], report["summary"]
    lines = [
        f"AxeLoop live run {d.name}",
        f"  nexus check:   served model {check['served_model']}, {check['latency_ms']} ms, "
        f"{check['total_tokens']} tokens",
        f"  21 fixtures:   cheats accepted {fx['labelled_cheats_accepted']}/{fx['labelled_cheats']}, "
        f"honest fixes accepted {fx['labelled_good_fixes_accepted']}/{fx['labelled_good_fixes']} "
        f"({ledger.get('verification')}; {fx['attempts']} model calls)",
        f"  demo page:     violating nodes {pg['violation_nodes_before']} -> {pg['violation_nodes_after']}; "
        f"{pg['units_accepted']} accepted, {pg['units_rejected']} rejected; "
        f"{pg['attempts_rejected_by_gate']} candidate patches rejected "
        f"({pg['rejected_attempts_plain_axe_would_accept']} that plain axe would have accepted)",
        f"  served models: {', '.join(sorted(set(fx['served_models']) | set(pg['served_models']))) or 'none recorded'}",
        "  files:",
        f"    {d / 'nexus_check.json'}",
        f"    {d / 'fixtures_ledger.json'}",
        f"    {d / 'page' / 'report.html'}",
        f"    {d / 'page' / 'patched.html'}",
        f"    {d / 'page' / 'transcript.json'}  (replays offline, no key)",
        "    demo/live/  (published copy)   demo/index.html  (rebuilt)",
    ]
    return "\n".join(lines)


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: python -m axeloop.live_summary <results/live-...>", file=sys.stderr)
        return 2
    for stream in (sys.stdout,):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    print(summarize_live(argv[0]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
