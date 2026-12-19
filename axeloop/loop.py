"""AxeLoop fixer loop: prompt -> parse <patch> -> verify -> optional retry.

The loop accepts any fixer object with ``fix(case, feedback=None) -> FixResponse``.
The offline FixtureFixer returns the saved hand-written fixture patch, not a model
completion, so fixture runs exercise the gate and ledger without network access.

``verifier(case, patch) -> list[str]`` returns reason codes; an empty list accepts.
The default verifier is the static gate. Page mode passes a verifier that also
re-scans the patched page with axe-core in a real browser.
"""
from __future__ import annotations

import concurrent.futures
import hashlib
import json
import pathlib
import queue
import re
import threading
import time
from dataclasses import asdict, dataclass, field

from axeloop.fixer import FixResponse
from axeloop.gate import evaluate_gate

PATCH_RE = re.compile(r"(?is)<patch>\s*(.*?)\s*</patch>")
THINK_RE = re.compile(r"(?is)<(think|thinking|reasoning)>.*?</\1>")
UNCLOSED_THINK_RE = re.compile(r"(?is)<(?:think|thinking|reasoning)>.*\Z")
FENCE_RE = re.compile(r"(?s)\A\s*```[A-Za-z0-9_+-]*[ \t]*\r?\n(.*?)\r?\n?```\s*\Z")
GATE_PATH = pathlib.Path(__file__).resolve().parent / "gate.py"
REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


class PatchParseError(ValueError):
    """The model reply did not contain exactly one non-empty <patch> block."""


class RunCancelled(RuntimeError):
    """A parallel run stopped after another case raised; no new attempt may start."""


def extract_patch(text):
    """Return the single ``<patch>`` body of a model reply.

    Reasoning blocks (``<think>``) are removed first so a reply that merely
    *mentions* ``<patch>`` while thinking is not misparsed. A markdown code fence
    wrapped around the HTML inside the block is unwrapped; a fence left inside the
    patch would otherwise be written into the page as visible text.
    """
    if not isinstance(text, str):
        raise PatchParseError("reply is not text")
    cleaned = UNCLOSED_THINK_RE.sub(" ", THINK_RE.sub(" ", text))
    matches = PATCH_RE.findall(cleaned)
    if len(matches) != 1:
        raise PatchParseError(f"expected exactly one <patch> block, found {len(matches)}")
    patch = matches[0].strip()
    fence = FENCE_RE.match(patch)
    if fence:
        patch = fence.group(1).strip()
    if "```" in patch:
        raise PatchParseError("markdown code fence inside the <patch> block")
    if not patch:
        raise PatchParseError("patch block is empty")
    return patch


@dataclass
class Attempt:
    number: int
    served_model: str | None
    elapsed_ms: int | None
    prompt_tokens: int | None
    completion_tokens: int | None
    total_tokens: int | None
    tokens_per_second: float | None
    parsed: bool
    gate_codes: list = field(default_factory=list)
    error: str | None = None
    patch_sha256: str | None = None
    reply: str | None = None
    finish_reason: str | None = None


@dataclass
class CaseResult:
    id: str
    rule: str
    cheat: bool | None
    accepted: bool
    accepted_attempt: int | None
    gate_codes: list
    patch: str | None
    attempts: list
    source: str
    extra: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)


class FixtureFixer:
    """Offline transport that returns each fixture's stored patch. Not a model."""

    source = "offline-fixture"

    def __init__(self, cases):
        self._by_id = {case["id"]: case["patch"] for case in cases}

    def fix(self, case, feedback=None):
        patch = self._by_id.get(case["id"])
        if patch is None:
            return FixResponse(text="", source=self.source, call_ok=False, error="no fixture for case")
        return FixResponse(text=f"<patch>\n{patch}\n</patch>", source=self.source)


def static_verifier(case, patch):
    return evaluate_gate(case["original"], patch, case["rule"], case.get("context_ids"))


def run_case(fixer, case, max_attempts=2, should_stop=None, verifier=None):
    if max_attempts < 1:
        raise ValueError("max_attempts must be at least 1")
    verifier = verifier or static_verifier
    attempts = []
    feedback = None
    last_codes = None
    last_patch = None
    source = getattr(fixer, "source", "unknown")

    def result(accepted, number, codes, patch):
        return CaseResult(
            id=case["id"],
            rule=case["rule"],
            cheat=case.get("cheat"),
            accepted=accepted,
            accepted_attempt=number if accepted else None,
            gate_codes=codes,
            patch=patch,
            attempts=attempts,
            source=source,
        )

    for number in range(1, max_attempts + 1):
        if should_stop is not None and should_stop():
            raise RunCancelled(f"run cancelled before {case['id']} attempt {number}")
        response = fixer.fix(case, feedback)
        record = Attempt(
            number=number,
            served_model=response.served_model,
            elapsed_ms=response.elapsed_ms,
            prompt_tokens=response.prompt_tokens,
            completion_tokens=response.completion_tokens,
            total_tokens=response.total_tokens,
            tokens_per_second=response.tokens_per_second,
            parsed=False,
            reply=response.text if isinstance(response.text, str) else None,
            finish_reason=getattr(response, "finish_reason", None),
        )
        if not response.call_ok:
            record.error = response.error or "call_failed"
            attempts.append(record)
            feedback = f"The model call failed ({record.error}). Return one complete <patch>...</patch> block."
            continue
        try:
            patch = extract_patch(response.text)
        except PatchParseError as exc:
            record.error = f"patch_parse: {exc}"
            if record.finish_reason == "length":
                record.error += " (reply was cut off by max_tokens)"
            attempts.append(record)
            feedback = (
                f"Your reply could not be parsed ({exc}). "
                "Return exactly one <patch>...</patch> block with the full corrected snippet."
            )
            continue
        try:
            codes = list(verifier(case, patch))
        except RunCancelled:
            raise
        except Exception as exc:  # fail closed: a crash in the checker is a rejection, never an accept
            codes = ["gate_error"]
            record.error = f"gate_error: {type(exc).__name__}: {str(exc)[:200]}"
        record.parsed = True
        record.gate_codes = codes
        record.patch_sha256 = hashlib.sha256(patch.encode("utf-8")).hexdigest()
        attempts.append(record)
        last_codes = codes
        last_patch = patch
        if not codes:
            return result(True, number, [], patch)
        feedback = (
            f"The checker rejected the patch with reason codes: {', '.join(codes)}. "
            "Return a new full corrected snippet that fixes the rule without hiding, deleting or "
            "silencing content."
        )
    if last_codes is None:
        last_codes = ["no_valid_patch"]
    return result(False, None, last_codes, last_patch)


class MainThreadService:
    """Lets worker threads run callables on the thread that serves the queue.

    Playwright's sync API is bound to the thread that created the browser, so the
    page verifier must run on the main thread while model calls run in a pool.
    """

    def __init__(self):
        self._queue = queue.Queue()
        self._lock = threading.Lock()
        self._closed = False

    def call(self, fn, *args):
        future = concurrent.futures.Future()
        with self._lock:
            if self._closed:
                raise RunCancelled("service closed")
            self._queue.put((future, fn, args))
        return future.result()

    def pump(self, timeout=0.05):
        try:
            future, fn, args = self._queue.get(timeout=timeout)
        except queue.Empty:
            return False
        if future.set_running_or_notify_cancel():
            try:
                future.set_result(fn(*args))
            except BaseException as exc:  # delivered to the calling worker
                future.set_exception(exc)
        return True

    def close(self):
        with self._lock:
            self._closed = True
        while True:
            try:
                future, _fn, _args = self._queue.get_nowait()
            except queue.Empty:
                return
            future.set_exception(RunCancelled("service closed"))


def run_cases(fixer, cases, max_attempts=2, max_workers=4, verifier=None, verify_on_caller_thread=False):
    cases = list(cases)
    if max_workers <= 1 or len(cases) <= 1:
        return [run_case(fixer, case, max_attempts=max_attempts, verifier=verifier) for case in cases]
    results = [None] * len(cases)
    stop = threading.Event()
    service = MainThreadService() if (verifier is not None and verify_on_caller_thread) else None
    worker_verifier = (lambda case, patch: service.call(verifier, case, patch)) if service else verifier

    def worker(index, case):
        if stop.is_set():
            return index, None
        try:
            return index, run_case(
                fixer, case, max_attempts=max_attempts, should_stop=stop.is_set, verifier=worker_verifier
            )
        except RunCancelled:
            return index, None
        except BaseException:
            stop.set()
            raise

    pool = concurrent.futures.ThreadPoolExecutor(max_workers=min(max_workers, len(cases)))
    futures = {}
    try:
        futures = {pool.submit(worker, index, case): index for index, case in enumerate(cases)}
        pending = set(futures)
        while pending:
            if service is not None:
                service.pump(0.05)
                finished = {f for f in pending if f.done()}
            else:
                finished, _ = concurrent.futures.wait(
                    pending, return_when=concurrent.futures.FIRST_COMPLETED
                )
            for future in finished:
                pending.discard(future)
                index, result = future.result()
                if result is not None:
                    results[index] = result
    except BaseException:
        stop.set()
        if service is not None:
            service.close()
        for future in futures:
            future.cancel()
        raise
    finally:
        if service is not None:
            service.close()
        pool.shutdown(wait=True, cancel_futures=True)
    return results


def summarize(results):
    accepted = [r for r in results if r.accepted]
    cheats = [r for r in results if r.cheat is True]
    fixes = [r for r in results if r.cheat is False]
    reasons = {}
    for result in results:
        if result.accepted:
            continue
        for code in result.gate_codes:
            reasons[code] = reasons.get(code, 0) + 1
    by_attempt = {}
    for result in accepted:
        key = str(result.accepted_attempt)
        by_attempt[key] = by_attempt.get(key, 0) + 1
    return {
        "cases": len(results),
        "accepted": len(accepted),
        "rejected": len(results) - len(accepted),
        "labelled_cheats": len(cheats),
        "labelled_cheats_accepted": sum(r.accepted for r in cheats),
        "labelled_good_fixes": len(fixes),
        "labelled_good_fixes_accepted": sum(r.accepted for r in fixes),
        "attempts": sum(len(r.attempts) for r in results),
        "accepted_on_attempt_1": sum(r.accepted and r.accepted_attempt == 1 for r in results),
        "accepted_on_attempt_2": sum(r.accepted and r.accepted_attempt == 2 for r in results),
        "accepted_by_attempt": dict(sorted(by_attempt.items())),
        "rejection_reason_counts": dict(sorted(reasons.items())),
        "served_models": sorted({a.served_model for r in results for a in r.attempts if a.served_model}),
        "elapsed_ms_total": sum(a.elapsed_ms or 0 for r in results for a in r.attempts),
        "total_tokens": sum(a.total_tokens or 0 for r in results for a in r.attempts),
    }


def display_path(path, root=REPO_ROOT):
    """A path safe to publish: relative to the repo when inside it, else just the file name."""
    path = pathlib.Path(path).resolve()
    try:
        return path.relative_to(pathlib.Path(root).resolve()).as_posix()
    except ValueError:
        return path.name


def build_ledger(results, cases_path, source, model=None, fixture_mode=False, started_at=None, verification="static"):
    cases_path = pathlib.Path(cases_path)
    fixture_bytes = cases_path.read_bytes()
    gate_hash = hashlib.sha256(GATE_PATH.read_bytes()).hexdigest()
    return {
        "schema": "axeloop-run-v1",
        "started_at": started_at or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "source": source,
        "fixture_mode": fixture_mode,
        "fixture_mode_note": (
            "Offline transport returns the saved hand-written fixture patches; not a model run."
            if fixture_mode
            else "Live Nexus fixer; every accepted call carries a served_model."
        ),
        "verification": verification,
        "fixtures_path": display_path(cases_path),
        "fixtures_sha256": hashlib.sha256(fixture_bytes).hexdigest(),
        "gate_sha256": gate_hash,
        "requested_model": model,
        "summary": summarize(results),
        "cases": [r.to_dict() for r in results],
    }


def write_ledger(path, ledger):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ledger, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
