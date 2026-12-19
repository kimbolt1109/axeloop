"""Prompt builder and Nexus-backed fixer for AxeLoop."""
from __future__ import annotations

from dataclasses import dataclass

from axeloop.nexus import NexusHTTPError, NexusResponseError, NexusTransportError

SYSTEM_PROMPT = (
    "You repair axe-core accessibility violations in an HTML snippet. "
    "Return exactly one <patch>...</patch> block containing the full corrected snippet, "
    "as plain HTML with no markdown code fence. "
    "Preserve all visible text, interactive elements, images, ids and references. "
    "Do not hide content from assistive technology (no aria-hidden, display:none, visibility:hidden, "
    "hidden or inert attributes, template/noscript wrappers, opacity:0, font-size:0 or clipping), "
    "do not use role=presentation on informative elements, "
    "do not remove controls or images, do not disable controls, do not add tabindex=-1, "
    "do not add scripts, event handlers or stylesheets, and do not flatten colours. "
    "Output only the <patch> block."
)

# HTTP statuses that describe this one request, not the whole run: record the
# attempt as failed and carry on. Everything else (401/402/403/404, guard errors)
# is systemic and aborts the run.
PER_CASE_HTTP_STATUSES = frozenset({400, 413, 422})


@dataclass
class FixResponse:
    text: str
    served_model: str | None = None
    elapsed_ms: int | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None
    total_tokens: int | None = None
    tokens_per_second: float | None = None
    source: str = "unknown"
    call_ok: bool = True
    error: str | None = None
    finish_reason: str | None = None


def build_messages(case, feedback=None):
    rules = case.get("rules") or [case["rule"]]
    rule_line = f"Rule: {rules[0]}\n" if len(rules) == 1 else f"Rules: {', '.join(rules)}\n"
    user = rule_line + f"Case ID: {case.get('id', '')}\n"
    details = case.get("details")
    if details:
        user += f"axe-core findings for this node:\n{details}\n"
    context = case.get("context")
    if context:
        user += f"Page context (not part of the patch):\n{context}\n"
    user += (
        "Original snippet:\n"
        f"```html\n{case['original']}\n```\n"
        "Fix every listed violation and return the complete corrected snippet inside one <patch>...</patch> block."
    )
    if feedback:
        user += f"\n\nPrevious attempt was rejected:\n{feedback}"
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": user},
    ]


class NexusFixer:
    """Sends one prompt per attempt through a NexusClient."""

    source = "nexus"

    def __init__(self, client, max_tokens=3000):
        self.client = client
        self.max_tokens = max_tokens

    def fix(self, case, feedback=None):
        messages = build_messages(case, feedback)
        try:
            result = self.client.complete(messages, max_tokens=self.max_tokens, temperature=0.0)
        except NexusHTTPError as exc:
            if exc.retryable or exc.status in PER_CASE_HTTP_STATUSES:
                return FixResponse(
                    text="", source=self.source, call_ok=False, error=f"http_{exc.status}_after_retries" if exc.retryable else f"http_{exc.status}"
                )
            raise
        except NexusTransportError as exc:
            return FixResponse(text="", source=self.source, call_ok=False, error=f"transport: {exc}"[:200])
        except NexusResponseError as exc:
            return FixResponse(text="", source=self.source, call_ok=False, error=f"response: {exc}"[:200])
        return FixResponse(
            text=result.text,
            served_model=result.served_model,
            elapsed_ms=result.elapsed_ms,
            prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            total_tokens=result.total_tokens,
            tokens_per_second=result.tokens_per_second,
            source=self.source,
            finish_reason=result.finish_reason,
        )
