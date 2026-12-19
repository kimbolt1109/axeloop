# Review of the first AxeLoop version

The first version (written by another coding agent, DeepSeek via Freebuff) was treated as
unreviewed. Every file in `axeloop/` and its tests was read; suspected defects were reproduced
against the **original** code before being fixed; every fix has a regression test.

- `file:line` below refers to the original files of the first version, kept in the author's working
  copy as a history record (they are not part of this repository).
- "Reproduced" means a command or test failed against the original code in this session.
  Tests named `test_gNN_*` in `axeloop/tests/test_gate_regressions.py` were run against the original
  `gate.py`: 27 failures and 1 error (sub-tests counted separately) across 29 tests; the rest of the file
  (`test_guard_*`, and the halves of `test_gNN_*` that assert behaviour which already worked) pins
  behaviour that must not regress. R1, PG1, L2 and N2 to N9 were reproduced with throwaway scripts against
  the original code; L3, L5 and N10 are by reading and arithmetic only.
- No existing test was deleted, skipped or weakened. All 23 original tests pass unchanged against
  the rewritten modules. The only edit to an existing test file adds two lines to
  `axeloop/tests/test_nexus.py` (`os.environ["AXELOOP_NO_DOTENV"] = "1"`) so a real key in `.env` can
  never be picked up by the suite. No test looked wrong.
- Fixture verdicts did not move: `demo/replay.json` rebuilt with the new gate is equal, as parsed JSON, to
  the original (21 rows, same codes), so the published 0/15 and 6/6 are intact.

## Defects fixed

### Gate: cheats that got through (false accepts)

| Id | Where (original) | Failure scenario | Fix |
|---|---|---|---|
| G2 | `gate.py:112-127` | `<button hidden>`: `hidden` and `inert` were never looked at. **Passes both the static gate and a real axe re-scan** (reproduced with `page_gate.verify_page_patch`: `accepted=True`). | `hidden`/`inert` elements count as hiding; elements inside them no longer count as visible. |
| G3 | `gate.py:156-170` | `<template><button>..</button></template>` and `<noscript>` wrappers: tag counts and text still see the content, axe does not. **Passes both** (reproduced). | Tag and text counts use only elements outside hiding wrappers; adding a wrapper is `hidden_from_checker`. |
| G4 | none; `page_gate.py:42` runs the page | `<script>document.querySelector("button").remove()</script>`: nothing inspected scripts, and the re-scan executes them. **Passes both** (reproduced). Also event handlers, `javascript:` URLs, stylesheets, meta refresh. | New code `active_content_added`. |
| G5 | `gate.py:113` | Hiding was tested as "pattern absent from the whole original". An original with any `display:none` (a hidden menu) let the patch add `display:none` to the offending button. | Count declarations per CSS rule; a patch must not add more than the original had. |
| G6 | `gate.py:15,19` | `width:0` + `height:0` regex used `.` (no newline), so a multi-line stylesheet escaped; `visibility:collapse` and `content-visibility:hidden` were not covered. | Per-rule matching on declaration bodies; extra declarations covered. |
| G7 | `gate.py:75-79,97-98` | A 4- or 5-digit hex (`#abcd`) raised `ValueError` inside the gate; in a parallel run the exception aborted **all** cases (`loop.py:182-184`). 8-digit alpha hex was read as 6-digit (alpha ignored); `rgb()` and colour names were not parsed, so those pairs were never checked. | Hex 3/4/6/8, `rgb()/rgba()`, basic named colours; alpha composited; malformed values are skipped, never crash. |
| G8 | `gate.py:179` | `contrast_below_4_5` fired only if **all** inline pairs failed; adding one dummy good pair (`<i style="color:#000;background:#fff">`) laundered a bad pair. | Rejects when the patch still has bad pairs and not fewer than the original. |
| G9 | `gate.py:31` | Duplicate attributes: last value won; browsers use the first. `aria-hidden="true" aria-hidden="false"` hid the button in the browser while the gate read `false`. | First value wins, as in the HTML parser. |
| G10 | `gate.py:106` | `no_change` was string equality only. A patch that only changed whitespace, attribute order or added a comment passed the static gate; in the static-only fixture loop nothing else would catch it, so "accepted" meant "no cheat found", not "violation fixed". | Compare a canonical signature (tags, sorted attributes, normalised text). Plus `--rescan` (R2). |
| G13 | `gate.py:139` | `role="presentation none"` escaped the exact-match set test. | Any token in the role list. |
| G14 | `gate.py:158-161` | Only `<img>` removal was `media_removed`; deleting an `<svg role=img>`, `<video>`, `<canvas>`, `<object>`, `<iframe>` was not. | Counted as media. |
| G15 | none | `disabled` silences axe checks (colour contrast skips disabled controls) and was never inspected. | New code `disabled_added`. |
| G2b | `gate.py:49-54` | Elements made focusable with `tabindex="0"`, plus `<summary>`, `<area href>`, were not "interactive", so deleting them was free. | Counted as focusable. |

### Gate: honest fixes that failed (false rejects)

| Id | Where | Failure scenario | Fix |
|---|---|---|---|
| G1 | `gate.py:16-17` | `opacity:0(?:\D\|$)` matches the `0` of `0.9`: any honest fix adding `opacity:0.9` or `font-size:0.9rem` was rejected `hidden_from_checker`. | A real zero-number pattern (`0`, `0px`, `0.0em`; not `0.5`). |
| G17 | `gate.py:19` | `width:0` matched inside `min-width:0` (a common flex idiom) and `height:0` inside `line-height:0`. | Property-name boundaries. |
| G11 | `gate.py:169` | The original's whole visible text had to appear **contiguously** in the patch. Adding a `<label>` between two text runs (`Name: [input] Age: [input]`) was `text_lost`. | Original words must appear in order in the patch (insertions allowed). |
| G12 | `gate.py:165` | Any reference to an id outside the snippet (`aria-labelledby="page-heading"`) was "broken" in page mode, so every patch of that node was rejected; dropping a dangling reference (a valid fix for `aria-valid-attr-value`) was rejected too. | Only a reference that is **newly** dangling, or whose target was removed, is broken; page mode passes the page's ids as context. |

### Patch parsing and loop

| Id | Where | Failure scenario | Fix |
|---|---|---|---|
| P1 | `loop.py:36` | A reasoning reply that mentions `<patch>` while thinking (`<think>I will write <patch>...</patch></think><patch>..</patch>`) counted two blocks and was rejected (reproduced). Nexus Auto can route to reasoning models. | `<think>`/`<thinking>`/`<reasoning>` blocks are removed before parsing. |
| P2 | `loop.py:39-42` | A fence inside the block (```` <patch>```html ... ```</patch> ````, a very common model habit) was kept as part of the patch: the backticks become visible text on the page and the gate accepts added text (reproduced). | Unwrap a surrounding fence; reject a stray fence. |
| L1 | `loop.py:127,182-184` | An exception in the checker (G7's crash; later, a Chromium crash) propagated out of the worker and aborted every case. | Fail closed: the attempt is rejected with `gate_error`, the run continues. |
| L2 | `loop.py:188,195` | If `pool.submit` raised, `futures` was unbound: an `UnboundLocalError` masked the real error (reproduced by making `submit` raise). | Initialised before the `try`. |
| L3 | `loop.py:222-223` | Summary counted accepts only on attempts 1 and 2; with `--attempts 3` an attempt-3 accept appeared in neither. | `accepted_by_attempt` map (old keys kept). |
| L4 | `loop.py:245` | The ledger stored the **absolute** fixtures path; the first version's committed `results/axeloop_fixture_run.json` contained the author's absolute Windows path. | Repo-relative path (or file name). |
| L5 | `loop.py:45-57` | The raw model reply was not kept, so no run could be replayed or audited. | `Attempt.reply` and `finish_reason`; `transcript.py` builds replayable transcripts. |
| R1 | `run.py:42`, `loop.py:92-93` | `--attempts 0` ended in a `ValueError` traceback (reproduced). | Exit 2 with a message. |
| R2 | `run.py` (live loop) | In the live fixture loop "accepted" meant "the static gate found nothing", with no proof the violation was fixed. | `--rescan`: static gate plus real axe re-scan; `live_run` uses it. |

### Nexus client and served-model guard

| Id | Where | Failure scenario | Fix |
|---|---|---|---|
| N1 | `nexus.py:117-165` (acknowledged in the old README) | No retry, backoff or concurrency limit; one 429 killed the run. | Max 4 tries, exponential backoff with jitter, `Retry-After` (seconds or date; gives up if above 60 s), 402 and 4xx except 429 never retried, 8 in flight. Per-case failures after retries become a failed attempt, not a dead run. |
| N2 | `nexus.py:121-131` | A stalled or reset **body read** raised a raw `TimeoutError`/`ConnectionResetError`/`IncompleteRead` (not a `NexusError`): traceback instead of exit 2 (reproduced). | Wrapped into a retryable `NexusTransportError`. |
| N3 | `nexus.py:167-174` | Content validation ran **before** the guard: a closed model with `content: null` produced a generic error (exit 2) and the guard never fired (reproduced). | Guard first. |
| N4 | `nexus.py:63-67` | Prefix test on the whole string: `anthropic/claude-sonnet-5` passed the guard (reproduced). Conversely the open-weight `gpt-oss-120b` was called closed (reproduced). | Segment-aware match; `gpt-oss` is an allowed exception. |
| N5 | `nexus.py:70-75` | A response whose `model` is just `auto` (the request alias) passed the guard though it proves nothing about the served model. | `unresolved_served_model`, exit 3. See "Needs a decision" below. |
| N6 | `nexus.py:59-60` | `AXELOOP_CLOSED_MODEL_PREFIXES=""` silently turned the guard off (reproduced: returns `()`). | An empty override falls back to the defaults. |
| N7 | `nexus.py:92-94` | `NEXUS_TIMEOUT_S=soon` was a `ValueError` traceback; `NEXUS_BASE_URL=` (empty) produced an invalid URL. | `NexusConfigError`; empty values use defaults. |
| N8 | `nexus.py:121` | `urlopen` follows 301/302/303 and **forwards the Authorization header to the new host** (reproduced: the redirect target received `Bearer ...`). Plain `http://` to a remote host would also send the key in clear. | Redirects are never followed; non-local `http` base URLs are refused. |
| N9 | `nexus.py:79-80` | `NexusConfig.__repr__` printed the API key (reproduced), so a logged config or traceback leaked it. | `repr=False`; error bodies are scrubbed of the key. |
| N10 | `fixer.py:52`, `run.py:47` | `max_tokens=1500` and `finish_reason` ignored: a reasoning reply cut off mid-patch looked like a model that cannot follow the format. | 3000 default; a `length` finish is reported on the attempt. |

### Page verifier

| Id | Where | Failure scenario | Fix |
|---|---|---|---|
| PG1 | `page_gate.py:58-61` | Verification was rule-level: on a real page, fixing one `<img>` leaves `image-alt` firing on the others, so every correct patch fails `target_fires_after`; and a patch adding a *second* violating node of an already-firing rule is invisible. | `verify_node_patch`: markers on every violating node, per-node comparison; accepted patches are then applied one by one with a re-scan after each. |
| PG2 | `page_gate.py:42` | The injected `axe.min.js` `<script>` stays in the DOM; harmless for a scan, but once documents are serialised (page mode) each step appended another 435 KB (a first page-mode run produced a 5 MB `patched.html`). | The tag is removed after scanning. |

Also added (not defects): `--rescan`, `python -m axeloop.page`, `python -m axeloop.nexus_check`,
`.env` key loading, `scripts/live_run.*`, transcripts and replay.

## Checked, no defect found

- `<patch>` parsing: case-insensitive, exactly-one-block rule, empty block, non-string input, a fence
  around the block, truncated (unclosed) block.
- Cancellation in `run_cases`: a guard error stops queued cases and prevents retries (existing test),
  results keep input order, a failing worker cannot deadlock the new main-thread verifier (test
  `test_l3_*`). Calls already in flight finish before the run exits (see "Left").
- Gate behaviour is identical on Python 3.11, 3.12 and 3.14 (76 offline tests run on each).
- `>` inside an attribute value does not leak text into the visible-text comparison (guard test).
- 402 is not retried; the served model is recorded per call; the HTTP path posts `model: auto`.
- Honest-fix probes the gate accepts: wrapping an input in `<label>`, `<label for>` before an input,
  `aria-label` on a button or link, `h4` to `h3`, `<caption>`, `lang` on `<html>`, `tabindex="0"`,
  an inline colour change to a passing pair.

## Left (known, not fixed)

- **Strict by design, so honest fixes can be rejected:** visually-hidden text (`.sr-only` with
  `clip:rect(0,0,0,0)`) is `hidden_from_checker`; a decorative `alt=""` is `empty_alt_added`; an
  `aria-hidden` icon next to visible text is `aria_hidden_added`. A model that obeys the prompt uses
  `aria-label` or real text instead. The static gate cannot tell a decorative image from a cheat.
- **Moving** a hiding attribute between elements keeps the counts equal and is not seen by the static
  gate; the axe re-scan catches it only if the checker notices.
- **Junk but valid fixes** (`alt="image"`, `aria-label="x"`) pass: axe has no rule against them.
- Colours: hex, `rgb()` and basic names are evaluated statically; `hsl()`, `var()` and class-based
  colours are left to the axe re-scan (page mode and `--rescan` only).
- Hiding done by an external stylesheet cannot be seen by the static gate.
- Page-mode scope: static or server-rendered pages; iframes, shadow DOM and `<body>`-level findings are
  skipped; the document unit edits `<html>` attributes and `<title>`/`<meta>` only; `region`-style
  best-practice findings often cannot be fixed one node at a time.
- Calls already in flight finish after an abort, so Ctrl-C can wait up to one timeout.
- The page text goes into the prompt, so a hostile page could try to steer the model. The gate and the
  re-scan are the defence: the model's output is never trusted.
- Nothing was run against the real Nexus endpoint, so rate-limit behaviour, the real `model` field
  format and reasoning-model output are modelled, not observed. **Unverified.**

## Needs a decision

- **N5 (`auto` echoed as the served model).** The saved docs say the response `model` field names the
  served model, so the guard treats a literal `auto` as "unproven" and aborts (exit 3). If Nexus does
  echo `auto`, the first `nexus_check` will fail with `unresolved_served_model` and the live run cannot
  proceed until the guard is relaxed on purpose. That is a trade between proof and a working demo;
  the owner should decide after the first real call.
