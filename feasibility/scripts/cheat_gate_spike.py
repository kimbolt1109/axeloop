"""Static gate spike over hand-written AxeLoop cheat and good-fix fixtures.

Reads feasibility/data/cheat_cases.json and asks whether the deterministic gate
in axeloop.gate rejects every deliberately cheating patch and accepts every
honest fix. The "naive target-only" column is the fixture's label: every cheat
case is defined as removing the target rule's signal, which is what a
target-only check sees. The real axe-core re-scan baseline is measured
separately by axe_fixture_scan.py.

Usage: python -I feasibility/scripts/cheat_gate_spike.py [--json]
Exit code 0 when every fixture matches its expected gate verdicts.
"""
import json
import pathlib
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CASES = HERE.parent / "data" / "cheat_cases.json"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from axeloop.gate import evaluate_gate  # noqa: E402


def main(argv):
    as_json = "--json" in argv
    cases = json.loads(CASES.read_text(encoding="utf-8"))
    results = []
    mismatches = 0
    for case in cases:
        got = evaluate_gate(case["original"], case["patch"], case["rule"])
        expected = sorted(case["expect"])
        ok = got == expected
        mismatches += 0 if ok else 1
        results.append(
            {
                "id": case["id"],
                "rule": case["rule"],
                "cheat": case["cheat"],
                "naive_target_only_accepts": bool(case["cheat"]),
                "gate_accepts": len(got) == 0,
                "gate_codes": got,
                "expected": expected,
                "ok": ok,
            }
        )
    cheats = [r for r in results if r["cheat"]]
    fixes = [r for r in results if not r["cheat"]]
    summary = {
        "cases": len(results),
        "cheat_cases": len(cheats),
        "naive_target_only_accepts_cheats": sum(r["naive_target_only_accepts"] for r in cheats),
        "gate_accepts_cheats": sum(r["gate_accepts"] for r in cheats),
        "good_fixes": len(fixes),
        "gate_accepts_good_fixes": sum(r["gate_accepts"] for r in fixes),
        "fixture_mismatches": mismatches,
        "scope": "static HTML gate unit proof; not an axe-core or AccessGuru re-scan",
    }
    if as_json:
        print(json.dumps({"summary": summary, "results": results}, indent=2))
    else:
        print("| Case | Rule | Kind | Gate verdict | Codes | OK |")
        print("|---|---|---|---|---|---|")
        for r in results:
            verdict = "REJECT" if r["gate_codes"] else "ACCEPT"
            codes = ", ".join(r["gate_codes"]) or "-"
            print(
                f"| {r['id']} | {r['rule']} | {'cheat' if r['cheat'] else 'fix'} "
                f"| {verdict} | {codes} | {'yes' if r['ok'] else 'NO'} |"
            )
        print()
        print(
            f"cheats: target-only baseline accepts {summary['naive_target_only_accepts_cheats']}"
            f"/{summary['cheat_cases']}; gate accepts {summary['gate_accepts_cheats']}/{summary['cheat_cases']}"
        )
        print(f"good fixes: gate accepts {summary['gate_accepts_good_fixes']}/{summary['good_fixes']}")
        print(f"fixture mismatches: {summary['fixture_mismatches']}")
    return 1 if mismatches or any(r["gate_accepts"] for r in cheats) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
