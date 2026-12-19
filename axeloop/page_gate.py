"""Page-mode verifier: deterministic gate + real axe-core re-scan.

The static gate runs first; then the original and patched markup are scanned in
headless Chromium with the vendored axe-core 4.4.1. Two levels:

* ``verify_page_patch`` (rule level): a patch is accepted only if the static gate
  reports no codes, axe reports no scan errors, the target rule no longer fires on
  the document, and no new violation id appears. Right for single-violation
  snippets such as the fixtures.
* ``verify_node_patch`` (node level): for real pages with many violations. Every
  violating node is tagged with a ``data-axeloop-id`` marker before the scan; a
  patch replaces one marked node and is accepted only if none of that node's
  violations survive and no rule fires anywhere that did not fire there before.

Playwright's sync API is bound to one thread: call everything here from the
thread that created the browser.
"""
from __future__ import annotations

import hashlib

from axeloop.gate import evaluate_gate

DOC = "doc"
MARKER_ATTR = "data-axeloop-id"

AXE_RUN = """async () => {
  const r = await axe.run(document, {elementRef: true});
  const mark = el => {
    const m = el && el.closest ? el.closest('[data-axeloop-id]') : null;
    return m ? m.getAttribute('data-axeloop-id') : null;
  };
  return r.violations.map(v => ({
    id: v.id,
    impact: v.impact || null,
    help: v.help || "",
    nodes: v.nodes.map(n => ({
      target: n.target,
      html: n.html,
      failureSummary: n.failureSummary || "",
      marker: mark(n.element)
    }))
  }));
}"""

APPLY_PATCH = """({id, kind, patch}) => {
  if (kind === 'document') {
    const parsed = new DOMParser().parseFromString(patch, 'text/html');
    const html = document.documentElement;
    for (const a of Array.from(html.attributes)) {
      if (a.name !== 'data-axeloop-id') html.removeAttribute(a.name);
    }
    for (const a of Array.from(parsed.documentElement.attributes)) html.setAttribute(a.name, a.value);
    document.head.querySelectorAll(':scope > title, :scope > meta').forEach(e => e.remove());
    const fresh = Array.from(parsed.head.children)
      .filter(c => c.tagName === 'TITLE' || c.tagName === 'META').map(c => document.importNode(c, true));
    document.head.prepend(...fresh);
    return true;
  }
  const el = document.querySelector('[data-axeloop-id="' + id + '"]');
  if (!el) return false;
  const tpl = document.createElement('template');
  tpl.innerHTML = patch;
  const nodes = Array.from(tpl.content.childNodes);
  for (const n of nodes) { if (n.nodeType === 1) n.setAttribute('data-axeloop-id', id); }
  el.replaceWith(...nodes);
  return true;
}"""

SERIALIZE = """(strip) => {
  if (strip) {
    document.querySelectorAll('[data-axeloop-id]').forEach(e => e.removeAttribute('data-axeloop-id'));
  }
  const dt = document.doctype ? new XMLSerializer().serializeToString(document.doctype) : '';
  return dt + document.documentElement.outerHTML;
}"""


def wrap_document(markup):
    """Wrap a snippet in a minimal full document (no standalone-snippet artifacts)."""
    if "<html" in markup.lower():
        return markup
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        "<title>AxeLoop page fixture</title></head><body><main>"
        f"{markup}</main></body></html>"
    )


def _scan_in_page(page, axe_js):
    # Remove the injected axe <script> afterwards so it never leaks into a serialized document.
    handle = page.add_script_tag(content=axe_js)
    try:
        return page.evaluate(AXE_RUN)
    finally:
        handle.evaluate("el => el.remove()")


def scan_page(browser, axe_js, markup):
    context = browser.new_context(viewport={"width": 1280, "height": 720})
    page = context.new_page()
    try:
        page.set_content(markup, wait_until="load")
        return _scan_in_page(page, axe_js)
    except Exception as exc:  # recorded as data; never silently hidden
        return [{"id": "__axe_error__", "impact": None, "nodes": [], "error": str(exc)[:300]}]
    finally:
        context.close()


def verify_page_patch(browser, axe_js, original, patch, rule, scanner=None):
    static_codes = evaluate_gate(original, patch, rule)
    scan = scanner.scan if scanner is not None else (lambda markup: scan_page(browser, axe_js, markup))
    before = scan(original)
    after = scan(patch)
    errors = [v for v in before + after if v.get("id") == "__axe_error__"]
    before_ids = {v["id"] for v in before if v.get("id") != "__axe_error__"}
    after_ids = {v["id"] for v in after if v.get("id") != "__axe_error__"}
    target_before = rule in before_ids
    target_after = rule in after_ids
    introduced = sorted(after_ids - before_ids)
    accepted = (not static_codes) and (not errors) and (not target_after) and (not introduced)
    return {
        "rule": rule,
        "accepted": accepted,
        "static_codes": static_codes,
        "axe_before_ids": sorted(before_ids),
        "axe_after_ids": sorted(after_ids),
        "target_fires_before": target_before,
        "target_fires_after": target_after,
        "introduced_after": introduced,
        "axe_errors": errors,
    }


def violation_map(violations):
    """``{marker: {rule ids}}``; nodes with no marked ancestor are attributed to ``DOC``."""
    result = {}
    for violation in violations:
        if violation.get("id") == "__axe_error__":
            continue
        for node in violation.get("nodes", []):
            result.setdefault(node.get("marker") or DOC, set()).add(violation["id"])
    return result


def count_nodes(violations):
    return sum(len(v.get("nodes", [])) for v in violations if v.get("id") != "__axe_error__")


class PageScanner:
    """Caches axe scans of whole documents and scans single-patch candidates."""

    def __init__(self, browser, axe_js):
        self.browser = browser
        self.axe_js = axe_js
        self._cache = {}
        self.scans = 0

    def scan(self, markup):
        key = hashlib.sha256(markup.encode("utf-8")).hexdigest()
        if key not in self._cache:
            self._cache[key] = scan_page(self.browser, self.axe_js, markup)
            self.scans += 1
        return self._cache[key]

    def scan_patched(self, base_doc, marker, kind, patch):
        """Apply ``patch`` to the marked node of ``base_doc`` and scan the result.

        Returns ``(violations, applied, serialized_doc_or_None)``.
        """
        context = self.browser.new_context(viewport={"width": 1280, "height": 720})
        page = context.new_page()
        try:
            page.set_content(base_doc, wait_until="load")
            applied = bool(page.evaluate(APPLY_PATCH, {"id": marker, "kind": kind, "patch": patch}))
            if not applied:
                return [], False, None
            violations = _scan_in_page(page, self.axe_js)
            serialized = page.evaluate(SERIALIZE, False)
            self.scans += 1
            return violations, True, serialized
        except Exception as exc:
            return (
                [{"id": "__axe_error__", "impact": None, "nodes": [], "error": str(exc)[:300]}],
                False,
                None,
            )
        finally:
            context.close()

    def serialize(self, markup, strip=True):
        context = self.browser.new_context(viewport={"width": 1280, "height": 720})
        page = context.new_page()
        try:
            page.set_content(markup, wait_until="load")
            return page.evaluate(SERIALIZE, strip)
        finally:
            context.close()


def verify_node_patch(scanner, base_doc, base_map, unit, patch, static_codes):
    """Node-level verification; returns ``(codes, details)``. Empty ``codes`` accepts."""
    marker = unit["marker"]
    after, applied, serialized = scanner.scan_patched(base_doc, marker, unit["kind"], patch)
    errors = [v for v in after if v.get("id") == "__axe_error__"]
    after_map = violation_map(after)
    remaining = sorted(after_map.get(marker, set()) & base_map.get(marker, set()))
    introduced = sorted(
        {rule for key, rules in after_map.items() for rule in rules - base_map.get(key, set())}
    )
    codes = list(static_codes)
    if not applied and not errors:
        codes.append("patch_not_applicable")
    if errors:
        codes.append("axe_scan_error")
    codes += [f"axe_target_remains:{rule}" for rule in remaining]
    codes += [f"axe_introduced:{rule}" for rule in introduced]
    details = {
        "applied": applied,
        "axe_remaining": remaining,
        "axe_introduced": introduced,
        "axe_errors": [e.get("error", "") for e in errors],
        "plain_axe_would_accept": bool(applied and not errors and not remaining and not introduced),
        "static_codes": list(static_codes),
        "serialized": serialized,
    }
    return codes, details
