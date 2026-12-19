#!/usr/bin/env bash
# AxeLoop one-command live run (Linux, macOS, Git Bash).
#
#   1. checks that a key is available (NEXUS_API_KEY in the environment, else .env) - never prints it
#   2. runs one tiny live call (nexus_check) and stops if the served-model guard fails
#   3. runs the 21-fixture live loop with the axe re-scan
#   4. runs page mode live on demo/cafe.html
#   5. rebuilds the offline replay (demo/live, demo/index.html) from those live results
#   6. replays the recorded transcript offline to prove the replay works, then prints a summary
#
# Results go to results/live-<UTC timestamp>/ and an existing folder is never overwritten.
# (AXELOOP_RESULTS_DIR and AXELOOP_DEMO_DIR relocate the outputs; the tests use them.)
set -euo pipefail

cd "$(dirname "$0")/.."
export PYTHONUTF8=1 PYTHONIOENCODING=utf-8
PY="${PYTHON:-}"
if [ -z "$PY" ]; then
  if command -v python3 >/dev/null 2>&1; then PY=python3; else PY=python; fi
fi

TS="${AXELOOP_RUN_TS:-$(date -u +%Y%m%dT%H%M%SZ)}"
RESULTS="${AXELOOP_RESULTS_DIR:-results}"
OUT="$RESULTS/live-$TS"

echo "== 1/6 key check"
"$PY" -m axeloop.nexus_check --key-status

if [ -e "$OUT" ]; then
  echo "refusing to overwrite $OUT (it already exists); wait a second or remove it yourself" >&2
  exit 2
fi
mkdir -p "$RESULTS"
mkdir "$OUT"

echo "== 2/6 nexus_check (one tiny live call)"
rc=0
"$PY" -m axeloop.nexus_check --out "$OUT/nexus_check.json" || rc=$?
if [ "$rc" -ne 0 ]; then
  echo "nexus_check failed (exit $rc); stopping before the live loop. Partial folder: $OUT" >&2
  exit "$rc"
fi

echo "== 3/6 21 fixtures, live fixer, static gate + axe re-scan"
"$PY" -m axeloop.run --mode live --rescan --out "$OUT/fixtures_ledger.json" | tee "$OUT/fixtures_summary.txt"

echo "== 4/6 page mode, live, on demo/cafe.html"
"$PY" -m axeloop.page --in demo/cafe.html --out "$OUT/page" --mode live | tee "$OUT/page_summary.txt"

echo "== 5/6 rebuild the offline replay from the live results"
"$PY" -m axeloop.build_replay --live "$OUT"

echo "== 6/6 replay the recorded live transcript offline (no key, no network) and summarize"
"$PY" -m axeloop.page --in demo/cafe.html --out "$OUT/page-replay-check" --mode replay \
  --transcript "$OUT/page/transcript.json" | tee "$OUT/page_replay_check.txt"
"$PY" -m axeloop.live_summary "$OUT" | tee "$OUT/SUMMARY.txt"
