# AxeLoop

**An accessibility auto-fixer that refuses to cheat.** AxeLoop takes the violations axe-core finds
on a page, asks Fireworks Nexus Auto for a patch for each violating node (in parallel), and keeps
only the patches that a deterministic gate **and** a real axe re-scan prove honest: the target rule
is gone, nothing new fired, nothing was hidden from the checker, no id reference broke, no colours
were flattened.

**Who it is for:** front-end teams holding an axe-core audit with dozens of findings who would
like a model to do the typing, but cannot accept a "fix" that hides the button, marks every image
decorative, or deletes the offending node. A plain re-scan accepts exactly those.

Built for the Fireworks Ultra-fast Buildathon (Indie track). MIT licence, see
[`DISCLOSURE.md`](DISCLOSURE.md) for how it was built and [`REVIEW.md`](REVIEW.md) for the defects a
review of the first version found and fixed.

## What is measured, and what is not

| Claim | Number | Status |
|---|---|---|
| Gate on 21 hand-written fixtures | accepts **0 / 15** cheating patches, **6 / 6** honest fixes | **measured on fixtures** (offline, `python feasibility/scripts/cheat_gate_spike.py`) |
| Plain axe re-scan, same fixtures | accepts **10 / 15** cheats on raw snippets, **11 / 15** when wrapped in `<main>` | **measured on fixtures** (axe-core 4.4.1, Chromium 158) |
| AccessGuru no-op control (return the input unchanged) | scorer gives **I = 0.0908**, **24 / 250** rows at zero | **measured**; needs the AccessGuru CSV, not redistributed (see `feasibility/README.md`) |
| Page mode on `demo/cafe.html`, replay of a hand-written transcript | violating nodes **13 to 1**; **11 of 12** nodes fixed; 5 candidate patches rejected, 3 of them ones a plain axe re-scan would have accepted | **measured, replay only**: the transcript is hand-written, **no model produced it** |
| Served model, latency, tokens per call, strict-resolution rate on model output | none | **not yet measured live**. No live Nexus call had been made from this repository when this was written. `scripts/live_run.*` produces these. |

The 21 fixtures are hand-written and the gate was developed against them: "0 of 15" is a
regression result, not evidence that no cheat can get through. `REVIEW.md` lists cheats the first
version let through that the fixtures did not cover.

## Quickstart without a key (replay)

```sh
python -m pip install -r requirements.txt
python -m playwright install chromium
python -m axeloop.page --in demo/cafe.html --out results/page-demo --mode replay
# open results/page-demo/report.html  (or the committed copy: demo/page-demo/report.html)
python -m axeloop.run                       # the 21 fixtures, offline, no network
python -m unittest discover -s axeloop/tests -p "test_*.py"
```

Replay serves recorded replies from `demo/cafe.transcript.json` (hand-written, `served_model` is
`null`) instead of calling a model. The report says so in its banner.

## Quickstart with a key (live)

1. Put your Fireworks / Nexus key in a git-ignored `.env` in the repo root (copy `.env.example`),
   or set `NEXUS_API_KEY` in the environment. The environment wins; the key is never printed or
   written to results.
2. One command:

   ```powershell
   scripts\live_run.ps1          # Windows PowerShell 5.1 or 7
   ```
   ```sh
   scripts/live_run.sh           # Linux, macOS, Git Bash
   ```

   It checks the key, makes one tiny call (`python -m axeloop.nexus_check`: served model, latency,
   tokens; exit 3 if the served-model guard rejects), runs the 21 fixtures through the live fixer with
   the axe re-scan, runs page mode live on the demo page, rebuilds the offline replay in `demo/live/`
   and `demo/index.html` from those results, replays the recorded transcript offline to prove it
   works, and prints a summary. Everything lands in `results/live-<UTC timestamp>/`; an existing
   folder is never overwritten.

Single pieces:

```sh
python -m axeloop.nexus_check                       # one call; prints served model, ms, tokens
python -m axeloop.nexus_check --key-status          # is a key available? (never prints it)
python -m axeloop.page --in <file or http(s) URL> --out <dir> --mode live
python -m axeloop.run --mode live --rescan --out results/fixtures_live.json
```

## How Nexus is used

At runtime, for every violating node and every attempt, `axeloop/nexus.py` sends one
OpenAI-compatible chat-completions request to
`https://api.fireworks.ai/inference/v1/chat/completions` with `model="auto"` and
`Authorization: Bearer <Fireworks key>` (the only credential; no provider keys or headers). The
response `model` field names the model that served the call. AxeLoop records it per call and runs a
**served-model guard**: a response with no model, with the unresolved alias `auto` echoed back, or
with a `claude-` / `gpt-` model (any path segment; `gpt-oss` open-weight models are allowed) aborts the
run with exit code 3 instead of being counted as an open-model fix. HTTP 402 and every 4xx other than
429 stop without retry; 429, 5xx, timeouts and dropped connections are retried up to 4 tries with
exponential backoff and jitter, honouring `Retry-After`; at most 8 calls are in flight.

Page mode and the fixture loop share the same fixer. Each call carries the node's `outerHTML`, the axe
findings for it, and a little context (parent tag, neighbouring text, ids that exist on the page); the
reply must contain exactly one `<patch>...</patch>` block. A rejected patch is sent back to the model
once with its reason codes.

## The gate and the re-scan

A patch is accepted only if all of these hold.

**Static gate** (`axeloop/gate.py`, reason codes): `no_change`, `hidden_from_checker`
(display, visibility, opacity, font-size, clip, zero size, `hidden`/`inert`, `<template>`/`<noscript>`
wrappers), `aria_hidden_focusable`, `aria_hidden_added`, `empty_alt_added`, `presentation_added`,
`focus_removed`, `disabled_added`, `interactive_removed`, `media_removed`, `broken_id_reference`,
`text_lost`, `color_flattened`, `contrast_below_4_5`, `active_content_added`.

**Real re-scan** (`axeloop/page_gate.py`): the patch is applied to a copy of the page in headless
Chromium and scanned with the vendored axe-core 4.4.1. Every violating node was tagged with a marker
first, so the check is per node: none of that node's violations may survive and no rule may fire
anywhere that did not fire there before. Accepted patches are then applied one at a time with a re-scan
after each; a patch that regresses once combined with earlier ones is demoted.

The report shows, for every rejected candidate, whether a plain axe re-scan *would* have accepted it:
those are the cheats only the gate catches.

## Page mode output

`python -m axeloop.page --in <html file or http(s) URL> --out <dir> [--mode live|replay]` writes:

- `patched.html`: the page with only the proven patches applied;
- `report.json`: per violation: rule, target, attempts, reason codes, served model, ms, tokens,
  accepted or rejected and why;
- `report.html`: before/after counts, each accepted diff, each rejected candidate with its reason
  code, the served model per call;
- `transcript.json` (live only): the recorded replies, so the run replays later with no key
  (`--mode replay --transcript <that file>`).

Limits you should know: it targets server-rendered or static pages (a page whose scripts rebuild the
DOM will re-run them on every scan); iframes, shadow DOM and `<body>`-level violations are reported as
skipped; the document unit edits `<html>` attributes and `<title>`/`<meta>` only; a relative-URL asset on
a local file is not resolved during scanning.

## Layout

| Path | What it is |
|---|---|
| `axeloop/gate.py`, `page_gate.py`, `loop.py`, `fixer.py`, `nexus.py`, `envfile.py` | gate, re-scan, loop, prompts, Nexus client, `.env` reader |
| `axeloop/page.py`, `page_report.py`, `transcript.py`, `reasons.py` | page mode, its report, replay transcripts, reason-code text |
| `axeloop/run.py`, `nexus_check.py`, `build_replay.py`, `live_summary.py` | CLIs |
| `axeloop/tests/` | offline test suite (local stub servers only) |
| `demo/cafe.html`, `cafe.transcript.json`, `page-demo/` | demo input page (original, MIT), its hand-written replay transcript, committed replay output |
| `demo/index.html`, `replay.json` | static replay of the 21 fixtures |
| `feasibility/` | fixtures, scripts, saved outputs, vendored axe-core 4.4.1 (MPL-2.0, `LICENSE` beside it), input hashes |
| `scripts/live_run.ps1`, `live_run.sh` | the one-command live run |
| `SUBMISSION.md` | overview text, 2-minute demo script, Nexus proof note template |

## Tests

```sh
python -m unittest discover -s axeloop/tests -p "test_*.py" -v
```

Offline; the only network traffic is to servers the tests start on `127.0.0.1`. Playwright Chromium is
required (several tests drive a real browser). CI (`.github/workflows/ci.yml`) runs this on
ubuntu-latest; that workflow has not been run on GitHub yet.

## Licence

MIT, copyright kimbolt1109 (`LICENSE`). axe-core is MPL-2.0 (`feasibility/vendor/axe-core-4.4.1/package/LICENSE`).
