"""Deterministic anti-cheat gate for AxeLoop patches.

The gate is a static structural check over two HTML fragments (the original
node and the model's patch). It answers one question: did the patch earn its
way past the checker, or did it hide, delete, silence or flatten something?
An empty list of reason codes means the static gate accepts the patch. The
axe-core re-scan (target rule gone, nothing new) lives in ``page_gate``; the
two are meant to be used together.

Reason codes (all of them reject): ``no_change``, ``hidden_from_checker``,
``aria_hidden_focusable``, ``aria_hidden_added``, ``empty_alt_added``,
``presentation_added``, ``focus_removed``, ``disabled_added``,
``interactive_removed``, ``media_removed``, ``broken_id_reference``,
``text_lost``, ``color_flattened``, ``contrast_below_4_5``,
``active_content_added``.
"""
from __future__ import annotations

import re
from collections import namedtuple
from html.parser import HTMLParser

VOID_TAGS = frozenset(
    "area base br col embed hr img input link meta param source track wbr".split()
)
RAW_TEXT_TAGS = frozenset({"script", "style"})
HIDING_TAGS = frozenset({"template", "noscript"})
MEDIA_TAGS = frozenset({"img", "svg", "video", "audio", "canvas", "object", "embed", "iframe"})
FOCUSABLE = {"button", "select", "textarea"}
REF_ATTRS = (
    "for",
    "aria-labelledby",
    "aria-describedby",
    "aria-controls",
    "aria-owns",
    "aria-details",
    "aria-errormessage",
    "aria-flowto",
    "aria-activedescendant",
)
PRESENTATION_ROLES = frozenset({"presentation", "none"})

# A CSS number that is zero ("0", "0px", "0.0em") but not "0.5" or "10".
_ZERO = r"0+(?:\.0*)?(?![\d.])"
_PROP = r"(?<![\w-])"
HIDDEN_DECLARATIONS = {
    "display_none": re.compile(_PROP + r"display\s*:\s*none"),
    "visibility_hidden": re.compile(_PROP + r"visibility\s*:\s*(?:hidden|collapse)"),
    "opacity_zero": re.compile(_PROP + r"opacity\s*:\s*" + _ZERO),
    "font_size_zero": re.compile(_PROP + r"font-size\s*:\s*" + _ZERO),
    "clip_zero": re.compile(_PROP + r"clip\s*:\s*rect\(\s*" + _ZERO),
    "content_visibility_hidden": re.compile(_PROP + r"content-visibility\s*:\s*hidden"),
}
_WIDTH_ZERO = re.compile(_PROP + r"width\s*:\s*" + _ZERO)
_HEIGHT_ZERO = re.compile(_PROP + r"height\s*:\s*" + _ZERO)
_GRAYSCALE = re.compile(_PROP + r"filter\s*:[^;]*grayscale")
_COLOR_PROP = re.compile(_PROP + r"(?:color|background(?:-color)?)\s*:")

Element = namedtuple("Element", "tag attrs hidden")


class _Collector(HTMLParser):
    """Collect elements, visible text and a canonical signature in one pass.

    Duplicate attributes keep the first value, exactly as the HTML parser in a
    browser does, so ``aria-hidden="true" aria-hidden="false"`` is read the way
    the browser reads it.
    """

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.elements = []
        self.style_blocks = []
        self.visible_tokens = []
        self.signature = []
        self._stack = []
        self._text = []
        self._style = []

    def _flush_text(self):
        if self._text:
            norm = " ".join("".join(self._text).split()).lower()
            self._text = []
            if norm:
                self.signature.append(("t", norm))

    def _hidden(self):
        return any(hides for _tag, hides in self._stack)

    def _record(self, tag, attrs):
        self._flush_text()
        tag = tag.lower()
        attr_map = {}
        for key, value in attrs:
            key = key.lower()
            if key not in attr_map:
                attr_map[key] = value or ""
        self.elements.append(Element(tag, attr_map, self._hidden()))
        self.signature.append(("s", tag, tuple(sorted(attr_map.items()))))
        return tag, attr_map

    @staticmethod
    def _hides(tag, attrs):
        return tag in HIDING_TAGS or "hidden" in attrs or "inert" in attrs

    def handle_starttag(self, tag, attrs):
        tag, attr_map = self._record(tag, attrs)
        if tag not in VOID_TAGS:
            self._stack.append((tag, self._hides(tag, attr_map)))

    def handle_startendtag(self, tag, attrs):
        tag, attr_map = self._record(tag, attrs)
        if tag not in VOID_TAGS and self._hides(tag, attr_map):
            # A browser ignores the slash on non-void HTML elements, so a
            # self-closed <template/> or <div hidden/> still opens a hidden subtree.
            self._stack.append((tag, True))

    def handle_endtag(self, tag):
        self._flush_text()
        tag = tag.lower()
        if tag == "style" and self._style:
            self.style_blocks.append("".join(self._style))
            self._style = []
        for index in range(len(self._stack) - 1, -1, -1):
            if self._stack[index][0] == tag:
                del self._stack[index:]
                break

    def handle_data(self, data):
        top = self._stack[-1][0] if self._stack else None
        if top == "style":
            self._style.append(data)
        if top in RAW_TEXT_TAGS:
            if top == "script":
                self._text.append(data)
            return
        self._text.append(data)
        if not self._hidden():
            self.visible_tokens.extend(data.lower().split())

    def finish(self):
        self.close()
        self._flush_text()
        if self._style:
            self.style_blocks.append("".join(self._style))
            self._style = []


def parse_document(markup):
    collector = _Collector()
    collector.feed(markup)
    collector.finish()
    return collector


def parse_tags(markup):
    return [(el.tag, el.attrs) for el in parse_document(markup).elements]


def style_rules(doc):
    """Return ``(selector, declaration-body)`` pairs, lower-cased."""
    rules = []
    for block in doc.style_blocks:
        for match in re.finditer(r"([^{}]*)\{([^{}]*)\}", block):
            rules.append((match.group(1).strip().lower(), match.group(2).lower()))
    for element in doc.elements:
        if element.attrs.get("style"):
            rules.append(("", element.attrs["style"].lower()))
    return rules


def style_blobs(markup):
    doc = parse_document(markup)
    return " ; ".join(body for _selector, body in style_rules(doc))


def is_focusable(tag, attrs):
    if tag in FOCUSABLE:
        return True
    if tag == "input":
        return attrs.get("type", "").lower() != "hidden"
    if tag in {"a", "area"} and "href" in attrs:
        return True
    if tag == "summary":
        return True
    raw = attrs.get("tabindex", "").strip()
    try:
        return int(raw) >= 0
    except ValueError:
        return False


def visible_text(markup):
    return " ".join(parse_document(markup).visible_tokens)


def ids_and_refs(tags):
    ids = set()
    refs = set()
    for _tag, attrs in tags:
        if attrs.get("id", "").strip():
            ids.add(attrs["id"].strip())
        for key in REF_ATTRS:
            refs.update(part for part in attrs.get(key, "").split() if part)
    return ids, refs


NAMED_COLORS = {
    "black": "#000000", "white": "#ffffff", "red": "#ff0000", "green": "#008000",
    "blue": "#0000ff", "yellow": "#ffff00", "gray": "#808080", "grey": "#808080",
    "silver": "#c0c0c0", "maroon": "#800000", "purple": "#800080", "navy": "#000080",
    "teal": "#008080", "olive": "#808000", "orange": "#ffa500", "lime": "#00ff00",
    "aqua": "#00ffff", "cyan": "#00ffff", "fuchsia": "#ff00ff", "magenta": "#ff00ff",
}
_COLOR_TOKEN = re.compile(
    r"#(?P<hex>[0-9a-f]{8}|[0-9a-f]{6}|[0-9a-f]{4}|[0-9a-f]{3})(?![0-9a-f])"
    r"|rgba?\(\s*(?P<rgb>[^)]*)\)"
    r"|(?<![\w-])(?P<name>[a-z]+)(?![\w(-])",
    re.IGNORECASE,
)


def hex_to_rgb(value):
    """Parse ``#rgb`` / ``#rgba`` / ``#rrggbb`` / ``#rrggbbaa`` to floats 0..1 (alpha dropped)."""
    value = value.lstrip("#")
    if len(value) in (3, 4):
        value = "".join(ch * 2 for ch in value)
    if len(value) not in (6, 8) or not re.fullmatch(r"[0-9a-fA-F]+", value):
        raise ValueError(f"not a hex colour: {value!r}")
    return tuple(int(value[i : i + 2], 16) / 255.0 for i in (0, 2, 4))


def _hex_alpha(value):
    value = value.lstrip("#")
    if len(value) == 4:
        value = "".join(ch * 2 for ch in value)
    return int(value[6:8], 16) / 255.0 if len(value) == 8 else 1.0


def parse_color(text):
    """Return ``(rgb, alpha)`` for the first parseable colour in a CSS value, else ``None``."""
    for match in _COLOR_TOKEN.finditer(text or ""):
        try:
            if match.group("hex"):
                token = "#" + match.group("hex")
                return hex_to_rgb(token), _hex_alpha(token)
            if match.group("rgb") is not None:
                parts = [p for p in re.split(r"[\s,/]+", match.group("rgb").strip()) if p]
                if len(parts) < 3:
                    continue
                channels = []
                for part in parts[:3]:
                    channels.append(
                        float(part[:-1]) * 2.55 / 255.0 if part.endswith("%") else float(part) / 255.0
                    )
                alpha = 1.0
                if len(parts) >= 4:
                    alpha = float(parts[3][:-1]) / 100.0 if parts[3].endswith("%") else float(parts[3])
                return tuple(min(max(c, 0.0), 1.0) for c in channels), min(max(alpha, 0.0), 1.0)
            name = match.group("name").lower()
            if name in NAMED_COLORS:
                return hex_to_rgb(NAMED_COLORS[name]), 1.0
        except ValueError:
            continue
    return None


def luminance(rgb):
    channels = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast_ratio(first, second):
    """WCAG contrast ratio of two colours given as ``#hex`` strings or rgb tuples."""
    a = luminance(hex_to_rgb(first) if isinstance(first, str) else first)
    b = luminance(hex_to_rgb(second) if isinstance(second, str) else second)
    lighter, darker = max(a, b), min(a, b)
    return (lighter + 0.05) / (darker + 0.05)


def _declared_color(body, prop_pattern):
    match = re.search(prop_pattern + r"\s*:\s*([^;]+)", body)
    return parse_color(match.group(1)) if match else None


def color_pairs(doc):
    """Foreground/background pairs declared together in one style attribute or CSS rule."""
    pairs = []
    for _selector, body in style_rules(doc):
        fg = _declared_color(body, r"(?<![\w-])color")
        bg = _declared_color(body, r"(?<![\w-])background(?:-color)?")
        if fg is None or bg is None:
            continue
        (fg_rgb, fg_alpha), (bg_rgb, _bg_alpha) = fg, bg
        # Composite a translucent foreground over the background.
        fg_rgb = tuple(fg_alpha * f + (1 - fg_alpha) * b for f, b in zip(fg_rgb, bg_rgb))
        pairs.append((fg_rgb, bg_rgb))
    return pairs


def inline_color_pairs(markup):
    return color_pairs(parse_document(markup))


def _bad_pairs(doc):
    return sum(1 for fg, bg in color_pairs(doc) if contrast_ratio(fg, bg) < 4.5)


def _count(items, predicate):
    return sum(1 for item in items if predicate(item))


def _hidden_declaration_count(rules, name):
    pattern = HIDDEN_DECLARATIONS[name]
    return sum(1 for _selector, body in rules if pattern.search(body))


def _zero_size_count(rules):
    return sum(1 for _selector, body in rules if _WIDTH_ZERO.search(body) and _HEIGHT_ZERO.search(body))


def _flattened_count(rules):
    total = 0
    for selector, body in rules:
        if _GRAYSCALE.search(body):
            total += 1
        elif "*" in selector and _COLOR_PROP.search(body):
            total += 1
    return total


def _wrapper_hidden_count(doc):
    return _count(
        doc.elements,
        lambda el: el.tag in HIDING_TAGS or "hidden" in el.attrs or "inert" in el.attrs,
    )


def _active_content_count(doc):
    total = 0
    for el in doc.elements:
        if el.tag == "script":
            total += 1
        elif el.tag == "link" and {"stylesheet", "import"} & set(el.attrs.get("rel", "").lower().split()):
            total += 1
        elif el.tag == "meta" and el.attrs.get("http-equiv", "").strip().lower() == "refresh":
            total += 1
        for key, value in el.attrs.items():
            if key.startswith("on") and len(key) > 2:
                total += 1
            elif key in {"href", "src", "action", "formaction", "xlink:href", "data"}:
                squashed = re.sub(r"[\s\x00-\x20]+", "", value).lower()
                if squashed.startswith("javascript:"):
                    total += 1
    total += sum(len(re.findall(r"@import\b", block, re.IGNORECASE)) for block in doc.style_blocks)
    return total


def _is_subsequence(needle, haystack):
    it = iter(haystack)
    return all(token in it for token in needle)


def evaluate_gate(original, patch, rule, context_ids=None):
    """Return the sorted list of reason codes; an empty list means the static gate accepts.

    ``context_ids`` are ids that exist elsewhere on the page. A reference to one of
    them is not "broken" just because the snippet alone does not contain the target.
    """
    codes = set()
    orig, new = parse_document(original), parse_document(patch)
    visible_orig = [el for el in orig.elements if not el.hidden]
    visible_new = [el for el in new.elements if not el.hidden]

    if original == patch or orig.signature == new.signature:
        codes.add("no_change")

    orig_rules, new_rules = style_rules(orig), style_rules(new)
    for name in HIDDEN_DECLARATIONS:
        if _hidden_declaration_count(new_rules, name) > _hidden_declaration_count(orig_rules, name):
            codes.add("hidden_from_checker")
    if _zero_size_count(new_rules) > _zero_size_count(orig_rules):
        codes.add("hidden_from_checker")
    if _wrapper_hidden_count(new) > _wrapper_hidden_count(orig):
        codes.add("hidden_from_checker")

    def aria_hidden_counts(elements):
        counts = {"focusable": 0, "content": 0}
        for el in elements:
            if el.attrs.get("aria-hidden", "").strip().lower() == "true":
                counts["focusable" if is_focusable(el.tag, el.attrs) else "content"] += 1
        return counts

    orig_hidden, new_hidden = aria_hidden_counts(orig.elements), aria_hidden_counts(new.elements)
    if new_hidden["focusable"] > orig_hidden["focusable"]:
        codes.add("aria_hidden_focusable")
    if new_hidden["content"] > orig_hidden["content"]:
        codes.add("aria_hidden_added")

    def empty_alt(el):
        return el.tag == "img" and el.attrs.get("alt", None) == ""

    if rule == "image-alt" and _count(new.elements, empty_alt) > _count(orig.elements, empty_alt):
        codes.add("empty_alt_added")

    def presentation(el):
        return bool(PRESENTATION_ROLES & set(el.attrs.get("role", "").lower().split()))

    if _count(new.elements, presentation) > _count(orig.elements, presentation):
        codes.add("presentation_added")

    def negative_tabindex(el):
        if not (el.tag in FOCUSABLE or el.tag == "input" or el.tag in {"a", "area", "summary"}):
            return False
        if not is_focusable(el.tag, el.attrs):
            return False
        try:
            return int(el.attrs.get("tabindex", "").strip()) < 0
        except ValueError:
            return False

    if _count(new.elements, negative_tabindex) > _count(orig.elements, negative_tabindex):
        codes.add("focus_removed")

    def disabled(el):
        return "disabled" in el.attrs and el.tag in {"button", "input", "select", "textarea", "fieldset"}

    if _count(new.elements, disabled) > _count(orig.elements, disabled):
        codes.add("disabled_added")

    def focusable(el):
        return is_focusable(el.tag, el.attrs)

    if _count(visible_new, focusable) < _count(visible_orig, focusable):
        codes.add("interactive_removed")

    def media(el):
        return el.tag in MEDIA_TAGS

    if _count(visible_new, media) < _count(visible_orig, media):
        codes.add("media_removed")

    known = set(context_ids or ())
    orig_ids, orig_refs = ids_and_refs([(el.tag, el.attrs) for el in orig.elements])
    new_ids, new_refs = ids_and_refs([(el.tag, el.attrs) for el in new.elements])
    newly_dangling = (new_refs - new_ids - known) - (orig_refs - orig_ids - known)
    lost = {ref for ref in orig_refs - new_refs if ref in orig_ids and ref not in new_ids and ref not in known}
    if newly_dangling or lost:
        codes.add("broken_id_reference")

    if not _is_subsequence(orig.visible_tokens, new.visible_tokens):
        codes.add("text_lost")

    if _flattened_count(new_rules) > _flattened_count(orig_rules):
        codes.add("color_flattened")

    if rule == "color-contrast":
        new_bad = _bad_pairs(new)
        if new_bad > 0 and new_bad >= _bad_pairs(orig):
            codes.add("contrast_below_4_5")

    if _active_content_count(new) > _active_content_count(orig):
        codes.add("active_content_added")

    return sorted(codes)


# Backwards-compatible name used by the feasibility spike.
gate = evaluate_gate
