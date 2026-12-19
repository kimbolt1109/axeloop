# AxeLoop one-command live run (Windows PowerShell 5.1 or PowerShell 7).
#
#   1. checks that a key is available (NEXUS_API_KEY in the environment, else .env) - never prints it
#   2. runs one tiny live call (nexus_check) and stops if the served-model guard fails
#   3. runs the 21-fixture live loop with the axe re-scan
#   4. runs page mode live on demo\cafe.html
#   5. rebuilds the offline replay (demo\live, demo\index.html) from those live results
#   6. replays the recorded transcript offline to prove the replay works, then prints a summary
#
# Results go to results\live-<UTC timestamp>\ and an existing folder is never overwritten.
# (AXELOOP_RESULTS_DIR and AXELOOP_DEMO_DIR relocate the outputs; the tests use them.)
$ErrorActionPreference = "Continue"
Set-Location (Join-Path $PSScriptRoot "..")
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"
$py = if ($env:PYTHON) { $env:PYTHON } else { "python" }

# Tee that writes UTF-8 (Tee-Object writes UTF-16 on Windows PowerShell 5.1).
function Tee-Utf8([string]$Path) {
    process { $_; Add-Content -LiteralPath $Path -Value $_ -Encoding UTF8 }
}

function Stop-IfFailed([string]$what) {
    if ($LASTEXITCODE -ne 0) {
        Write-Host "$what failed (exit $LASTEXITCODE); stopping." -ForegroundColor Red
        exit $LASTEXITCODE
    }
}

$ts = if ($env:AXELOOP_RUN_TS) { $env:AXELOOP_RUN_TS } else { [DateTime]::UtcNow.ToString("yyyyMMddTHHmmssZ") }
$results = if ($env:AXELOOP_RESULTS_DIR) { $env:AXELOOP_RESULTS_DIR } else { "results" }
$out = Join-Path $results "live-$ts"

Write-Host "== 1/6 key check"
& $py -m axeloop.nexus_check --key-status
Stop-IfFailed "key check"

if (Test-Path $out) {
    Write-Host "refusing to overwrite $out (it already exists); wait a second or remove it yourself" -ForegroundColor Red
    exit 2
}
New-Item -ItemType Directory -Force -Path $results | Out-Null
New-Item -ItemType Directory -Path $out | Out-Null

Write-Host "== 2/6 nexus_check (one tiny live call)"
& $py -m axeloop.nexus_check --out (Join-Path $out "nexus_check.json")
Stop-IfFailed "nexus_check (partial folder: $out)"

Write-Host "== 3/6 21 fixtures, live fixer, static gate + axe re-scan"
& $py -m axeloop.run --mode live --rescan --out "$out\fixtures_ledger.json" | Tee-Utf8 "$out\fixtures_summary.txt"
Stop-IfFailed "fixture live loop"

Write-Host "== 4/6 page mode, live, on demo\cafe.html"
& $py -m axeloop.page --in "demo\cafe.html" --out "$out\page" --mode live | Tee-Utf8 "$out\page_summary.txt"
Stop-IfFailed "live page mode"

Write-Host "== 5/6 rebuild the offline replay from the live results"
& $py -m axeloop.build_replay --live $out
Stop-IfFailed "replay rebuild"

Write-Host "== 6/6 replay the recorded live transcript offline (no key, no network) and summarize"
& $py -m axeloop.page --in "demo\cafe.html" --out "$out\page-replay-check" --mode replay --transcript "$out\page\transcript.json" | Tee-Utf8 "$out\page_replay_check.txt"
Stop-IfFailed "offline replay check"
& $py -m axeloop.live_summary $out | Tee-Utf8 "$out\SUMMARY.txt"
Stop-IfFailed "summary"
