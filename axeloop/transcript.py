"""Recorded model replies for key-free replay of page mode.

A transcript is JSON: ``{"schema": "axeloop-transcript-v1", "source": "...", "entries": [...]}``.
Each entry holds the node's targets and rules, the sha256 of the snippet the model was
shown, and the ordered replies (attempt 1, attempt 2, ...). ``ReplayFixer`` hands those
replies back as if they were model calls, with whatever ``served_model`` was recorded
(``null`` for hand-written transcripts: no model produced them).
"""
from __future__ import annotations

import hashlib
import json
import pathlib
import threading

from axeloop.fixer import FixResponse

SCHEMA = "axeloop-transcript-v1"


def snippet_sha256(snippet):
    return hashlib.sha256(snippet.encode("utf-8")).hexdigest()


def unit_key(targets, rules):
    return "|".join(sorted(set(targets))) + "::" + ",".join(sorted(set(rules)))


def build_entries(cases, results):
    """Turn live results into transcript entries (one per unit, replies in attempt order)."""
    entries = []
    for case, result in zip(cases, results):
        if result is None:
            continue
        replies = []
        for attempt in result.attempts:
            reply = {
                "served_model": attempt.served_model,
                "elapsed_ms": attempt.elapsed_ms,
                "prompt_tokens": attempt.prompt_tokens,
                "completion_tokens": attempt.completion_tokens,
                "total_tokens": attempt.total_tokens,
                "finish_reason": attempt.finish_reason,
            }
            if attempt.reply is not None:
                reply["text"] = attempt.reply
            else:
                reply["error"] = attempt.error or "call_failed"
            replies.append(reply)
        entries.append(
            {
                "key": unit_key(case["targets"], case["rules"]),
                "targets": sorted(set(case["targets"])),
                "rules": list(case["rules"]),
                "snippet_sha256": snippet_sha256(case["original"]),
                "replies": replies,
            }
        )
    return entries


def write_transcript(path, source, input_sha256, entries, extra=None):
    payload = {"schema": SCHEMA, "source": source, "input_sha256": input_sha256}
    payload.update(extra or {})
    payload["entries"] = entries
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def load_transcript(path):
    data = json.loads(pathlib.Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != SCHEMA or not isinstance(data.get("entries"), list):
        raise ValueError(f"{path} is not an {SCHEMA} transcript")
    return data


class ReplayFixer:
    """Serves recorded replies; never touches the network."""

    source = "replay"

    def __init__(self, transcript):
        self.transcript = transcript
        self._entries = {entry["key"]: entry for entry in transcript["entries"]}
        self._counters = {}
        self._lock = threading.Lock()

    def fix(self, case, feedback=None):
        key = unit_key(case["targets"], case["rules"])
        entry = self._entries.get(key)
        if entry is None:
            return FixResponse(text="", source=self.source, call_ok=False, error="replay: no recorded reply for this node")
        if entry.get("snippet_sha256") and entry["snippet_sha256"] != snippet_sha256(case["original"]):
            return FixResponse(
                text="", source=self.source, call_ok=False, error="replay: transcript is stale (the node changed since it was recorded)"
            )
        with self._lock:
            index = self._counters.get(key, 0)
            self._counters[key] = index + 1
        replies = entry["replies"]
        if index >= len(replies):
            return FixResponse(text="", source=self.source, call_ok=False, error="replay: transcript exhausted for this node")
        reply = replies[index]
        if "text" not in reply:
            return FixResponse(
                text="", source=self.source, call_ok=False, error=f"replay: recorded call failed ({reply.get('error', 'unknown')})"
            )
        return FixResponse(
            text=reply["text"],
            served_model=reply.get("served_model"),
            elapsed_ms=reply.get("elapsed_ms"),
            prompt_tokens=reply.get("prompt_tokens"),
            completion_tokens=reply.get("completion_tokens"),
            total_tokens=reply.get("total_tokens"),
            source=self.source,
            finish_reason=reply.get("finish_reason"),
        )
