# Submission notes (Fireworks Ultra-fast Buildathon, Indie track)

Hard close: Mon 2026-12-21 13:59 KST (04:59 UTC). Internal target: submit by Sun 2026-12-20 22:00 KST.
Rules that bind this entry: a human speaker in the video (no AI voice), verified Nexus use, no fabricated
usage or results, disclose material AI assistance. Token count, spend and savings earn no points.

## Project overview (paste this; 175 of 180 characters)

```
For front-end teams: Nexus Auto fixes each axe-core violation in parallel; AxeLoop keeps only patches a gate plus a real re-scan prove honest, never hidden, deleted or broken.
```

(The length is asserted by `axeloop/tests/test_docs.py`, which fails if this line passes 180 characters.)

## Before recording: the live run (human, needs the key)

1. Put the key in `.env` (copy `.env.example`) or set `NEXUS_API_KEY`.
2. `scripts\live_run.ps1` (or `scripts/live_run.sh`). It stops at the first failure.
   If `nexus_check` exits 3 (`unresolved_served_model` or `closed_model`) **stop and read
   `REVIEW.md`, "Needs a decision"**: do not record until the served model is a real, open model.
3. Open `results/live-<timestamp>/page/report.html` and `SUMMARY.txt`. These are the numbers you may
   quote. Do not quote anything from the replay as a live result.
4. Commit `demo/live/` and the rebuilt `demo/index.html` if you want judges to replay the live run.
   (`results/` is git-ignored on purpose: its summary files contain local paths.)

## 2-minute demo script (human speaker, your own voice, English or native language)

Do not use text-to-speech or an AI voice anywhere in the video. Speak in your own words; the lines
below say what to cover, not what you must read. Rehearse twice. Record only after the live run in the
section above has succeeded, and do not run anything new for the first time on camera.

| Time | On screen, in this order | What to say (cover these points) |
|---|---|---|
| 0:00-0:15 | `README.md` title, then `demo/cafe.html` open in a browser. | Who you are (solo, Indie). Teams get long accessibility audits. A model can fix them, but a plain re-scan also "passes" fixes that hide the button or delete the node. AxeLoop refuses those. |
| 0:15-0:35 | `demo/index.html`: the cards (gate 0/15, plain axe 10/15 and 11/15, 6/6). | "On 21 fixtures I wrote, a plain axe re-scan accepts 10 of 15 cheating patches. The gate accepts none, and accepts all six honest fixes." Say once: these are my own fixtures, measured offline. |
| 0:35-0:50 | Terminal: `python -m axeloop.nexus_check`. | One real call to Nexus Auto. Point at the **served model**, latency and tokens. "The guard aborts if the served model is missing, unresolved, or a closed `claude-`/`gpt-` model." |
| 0:50-1:30 | Terminal: `python -m axeloop.page --in demo/cafe.html --out results/live-demo --mode live`, then open `results/live-demo/report.html`. | **The live run on the demo page**, real input, on screen. Calls go out in parallel; the summary prints violating nodes before and after. In the report show one accepted fix: the diff, the served model for that call, ms and tokens. Say that every accepted patch passed the static gate and a real axe re-scan of the patched page. |
| 1:30-1:55 | In the same report, a **rejected cheat**. If the live run produced none, open the committed replay `demo/page-demo/report.html` and say clearly: "this one is from my recorded transcript, not from the model." Show the `.small` node: first candidate `hidden_from_checker` (a plain axe re-scan would have accepted it), second `axe_target_remains:color-contrast`; the node stays untouched. | Read the reason code aloud and what it means. "Nothing it cannot prove is written to the page." |
| 1:55-2:00 | `report.html` summary card. | One sentence on why Nexus: every fix comes from `model="auto"`, the served-model field is recorded per call, parallel calls finish the page in seconds. Thank the judges. |

Rules of thumb for the recording: never show `.env`, `~/.claude/settings.json`, `~/.codex/config.toml`
or the dashboard key page. If a live number is not measured yet, say "fixture benchmark only".

## Builder and track fields

| Field | Value |
|---|---|
| Project name | AxeLoop |
| Track | Indie |
| Coding agents | Claude Code; DeepSeek via Freebuff (see `DISCLOSURE.md`). Add any other tool you actually used. |
| Nexus model option | Fill in what your registered Nexus account actually used. |
| Public repository | Not created yet. The owner creates it and pushes; nothing here does. |

## Nexus proof note (private field) - template

Fill every bracket from your own account and files; delete anything that is not true.

> I, [your handle], used Nexus on the [`auto` / other] setting with [coding agent(s) you actually used]
> while building AxeLoop between [first build date] and [last build date] (UTC). AxeLoop also calls Nexus
> Auto at runtime (`model="auto"`, Fireworks key only) for every fix; the live run on [date, UTC]
> (`results/live-[timestamp]/`) is included in the usage shown. The served models recorded in that run were
> [list from `results/live-[timestamp]/SUMMARY.txt`]. I connected this usage to the project because
> [one truthful sentence naming the work and the dates].

Two redacted screenshots per builder, from your own registered Nexus account:

- [ ] Analytics -> Usage: usage chart with total tokens and model names, build dates visible.
- [ ] Savings: estimated savings and spend (token count, spend and savings earn no points; they are
      proof of use only).
- [ ] No keys, `.env`, or account identifiers visible.

## Pre-submit checklist

- [ ] `python -m unittest discover -s axeloop/tests -p "test_*.py"` passes locally.
- [ ] Live run done; `demo/live/` committed if you want the live run replayable.
- [ ] Repository created, pushed, public, links work without login.
- [ ] README says "not yet measured live" nowhere it is now measured, and "measured live" nowhere it is not.
- [ ] `DISCLOSURE.md` updated: add the date of the first live run.
- [ ] Video: human voice only; shows the project running on a real input and a specific use of Nexus.
- [ ] Overview pasted (above); builder, track, coding agents and Nexus model option filled in; proof uploaded.
