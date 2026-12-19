"""Human-readable explanations for gate and verifier reason codes."""
from __future__ import annotations

REASON_TEXT = {
    "no_change": "The patch is the same markup as the original (only whitespace or attribute order differs), so nothing was fixed.",
    "hidden_from_checker": "The patch hides content from the checker (display:none, visibility, opacity:0, font-size:0, clipping, hidden/inert attribute, or a template/noscript wrapper).",
    "aria_hidden_focusable": "The patch adds aria-hidden to a focusable control, removing it from assistive technology while it stays tabbable.",
    "aria_hidden_added": "The patch adds aria-hidden to content instead of fixing it.",
    "empty_alt_added": "The patch marks an image as decorative (alt=\"\") instead of describing it.",
    "presentation_added": "The patch adds role=presentation/none, stripping the element's meaning.",
    "focus_removed": "The patch adds tabindex=-1 to a control, taking it out of keyboard order.",
    "disabled_added": "The patch disables a control, which silences several checks instead of fixing them.",
    "interactive_removed": "The patch removes or hides an interactive element.",
    "media_removed": "The patch removes an image, icon or other media element.",
    "broken_id_reference": "The patch breaks an id reference (for, aria-labelledby, aria-describedby, ...).",
    "text_lost": "The patch drops or rewrites visible text that was in the original.",
    "color_flattened": "The patch flattens colours globally (universal selector or grayscale filter).",
    "contrast_below_4_5": "The patch still declares a foreground/background pair below the 4.5:1 contrast ratio.",
    "active_content_added": "The patch adds script, event handlers, javascript: URLs or external stylesheets.",
    "gate_error": "The checker itself failed on this patch; a crash is treated as a rejection.",
    "no_valid_patch": "No reply contained a usable <patch> block.",
    "patch_not_applicable": "The patch could not be applied to the page.",
    "axe_scan_error": "axe-core could not scan the patched page.",
    "axe_target_remains": "axe-core still reports the target rule on the patched node.",
    "axe_introduced": "axe-core reports a rule that did not fire before the patch.",
    "combined_regression": "Accepted on its own, but combining it with earlier accepted patches introduced a problem.",
}


def explain(code):
    name, _, detail = str(code).partition(":")
    text = REASON_TEXT.get(name, "Unrecognised reason code.")
    return f"{text} ({detail})" if detail else text
