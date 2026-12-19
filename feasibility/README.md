# Feasibility evidence

The smallest set of inputs, scripts and saved outputs needed to reproduce the numbers in the
top-level README. Everything was measured locally on 2026-12-18 with Python 3.14, Playwright
Chromium 158.0.8127.18 and the vendored axe-core 4.4.1. Commands run from the repo root.

| Published number | Command | Saved output |
|---|---|---|
| The gate accepts 0 of 15 cheating patches and 6 of 6 honest fixes | `python feasibility/scripts/cheat_gate_spike.py` | (prints a table; exit 0 when every fixture matches its expected codes) |
| Plain axe re-scan accepts 10 of 15 cheats (raw snippets), 5 of 6 honest fixes | `python feasibility/scripts/axe_fixture_scan.py --out feasibility/out/axe_fixture_scan.json` | `out/axe_fixture_scan.json` |
| Plain axe re-scan accepts 11 of 15 cheats (wrapped in `<main>`), 6 of 6 honest fixes | `python feasibility/scripts/axe_fixture_scan.py --wrap main --out feasibility/out/axe_fixture_scan_main_wrap.json` | `out/axe_fixture_scan_main_wrap.json` |
| AccessGuru no-op control: I = 0.0908, 24 of 250 rows at zero | `python -I feasibility/scripts/noop_baseline.py <dataset.csv> feasibility/vendor/axe-core-4.4.1/package/axe.min.js out.csv` (needs `pandas`) | `out/noop_scores.csv`, `out/noop_summary.json` |
| Demo replay table (`demo/index.html`) | `python -m axeloop.build_replay` | `demo/replay.json` |

Re-running the two axe scans in this repository reproduced the saved rows exactly (same browser
version). Re-running the no-op control needs the AccessGuru dataset, which is not redistributed.

## sha256 of the inputs

See [`INPUTS.sha256`](INPUTS.sha256). It lists the fixtures, the vendored axe-core build, the
saved outputs, and the two third-party files that are *not* in this repository (the AccessGuru
CSV and the axe-core tarball) so a reader can confirm they hold the same bytes.

AccessGuru dataset source:
`https://raw.githubusercontent.com/NadeenAhmad/AccessGuruLLM/main/data/accessguru_dataset/accessguru_sampled_syntax_layout_dataset.csv`
(file `accessguru_sampled_syntax_layout_dataset.csv`; it holds 305 rows, of which the scorer uses the
250 syntax and layout rows).

## Caveats that belong next to the numbers

- The no-op CSV recount splits 184 rule-fires / 66 heuristic rows; the saved summary JSON says
  185 / 65. The headline `I = 0.0908` and the 24 zero rows agree in both.
- The scorer is a local port of AccessGuru's `syntax_layout_evaluation.py` (see the docstring of
  `scripts/noop_baseline.py` for the exact differences), not the authors' notebook.
- The 21 fixtures are hand-written and the gate was developed against them.
