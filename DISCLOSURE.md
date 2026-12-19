# Disclosure

## AI assistance in building this project

Parts of this repository were written with AI coding agents (Claude Code; DeepSeek via Freebuff).
That covers a large share of the code, the tests and the documentation, including the review
recorded in [`REVIEW.md`](REVIEW.md). The project owner chose the idea, set the requirements,
and is responsible for what is published. Where a statement here or in the README is a
measurement, it names the command that produced it; where it is not measured, it says so.

I have not tried to hide which parts are machine-written, and I do not claim hand-written
credit for them.

## Where Nexus is used

Nexus is used **at runtime**: AxeLoop sends each violating HTML node to Fireworks Nexus Auto
(`model="auto"`, OpenAI-compatible chat completions) and reads the served model from the
response `model` field for every call. See "How Nexus is used" in the README.

At the time of writing **no live Nexus call had been made from this repository**: the client,
retry logic, served-model guard and live scripts are tested against local stub servers only.
The numbers labelled "measured live" in the README stay empty until the owner runs
`scripts/live_run.ps1` (or `.sh`) with a real key. Nothing in this repository fabricates a
served model, token count or latency; replay output says it is a replay and shows no served model.

## Things in the repository that are not model output

- `demo/cafe.transcript.json` is a **hand-written** replay transcript for the demo page. Some of
  its replies are deliberate cheats so the report can show the gate rejecting them. It exists so
  the page demo runs with no key; `served_model` is `null` in it.
- `axeloop/tests/stubs.py` fakes an OpenAI-style endpoint under the made-up model name
  `stub-open-model`. It is used only by tests.
- The 21 fixtures in `feasibility/data/cheat_cases.json` are hand-written (15 cheating patches,
  6 honest fixes). The gate was developed against them, so "0 of 15 accepted, 6 of 6 accepted" is a
  regression result, not a claim of generalisation.
- `demo/page-demo/` is the output of the replay run described above, committed so it can be
  opened without running anything.

## Third-party material

- **axe-core 4.4.1** (Deque Systems, MPL-2.0) is vendored unmodified in
  `feasibility/vendor/axe-core-4.4.1/package/` with its `LICENSE` file.
- **AccessGuru** (Ahmad et al., benchmark dataset and scorer, MIT licence file; its README also
  mentions CC BY 4.0): the no-op control in `feasibility/out/noop_*` was produced with a port of its
  scorer. The dataset itself is **not** redistributed here; its sha256 and source are in
  `feasibility/README.md`.
- Playwright (Apache-2.0) is a dependency for the browser re-scan; it is not vendored.

## What the rules of the event say about voice

The demo video must have a human speaker. Nothing in this repository generates narration.
