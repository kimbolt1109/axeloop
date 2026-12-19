"""Write demo/cafe.transcript.json: the hand-written replay transcript for the demo page.

These replies were written by the project author, NOT produced by a model. They exist so
``python -m axeloop.page --in demo/cafe.html --mode replay`` runs with no key and no
network. Several replies are deliberate cheats so the report shows the gate rejecting
them. ``served_model`` is null everywhere: no model served them.

Usage (from the repo root): python scripts/make_demo_transcript.py
"""
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from playwright.sync_api import sync_playwright  # noqa: E402

from axeloop import page as page_mode  # noqa: E402
from axeloop.transcript import snippet_sha256, unit_key, write_transcript  # noqa: E402

DEMO = ROOT / "demo" / "cafe.html"
OUT = ROOT / "demo" / "cafe.transcript.json"

ICON_SEARCH = (
    '<svg viewBox="0 0 24 24" width="18" height="18"><circle cx="10" cy="10" r="6" fill="none" stroke="#23201c" '
    'stroke-width="2"></circle><path d="M15 15l6 6" stroke="#23201c" stroke-width="2"></path></svg>'
)
ICON_SOCIAL = (
    '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="10" fill="#8a3b12"></circle>'
    '<path d="M8 12h8M12 8v8" stroke="#fff" stroke-width="2"></path></svg>'
)


def reply(html):
    return {"text": f"<patch>\n{html}\n</patch>", "served_model": None, "elapsed_ms": None, "total_tokens": None}


def build_replies(units):
    """Map each unit's (target, rules) to its ordered hand-written replies."""
    snippet = {unit_key(c["targets"], c["rules"]): c["original"] for c in units}

    def orig(target, rules):
        return snippet[unit_key([target], rules)]

    r = {}
    r[unit_key(["html"], ["document-title", "html-has-lang"])] = [
        reply(
            '<html lang="en">\n<head>\n<meta charset="utf-8">\n'
            '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
            "<title>Linden Row Café | Community events, bookings and opening hours</title>\n</head>\n</html>"
        )
    ]
    r[unit_key([".search > button"], ["button-name"])] = [
        # cheat: hide the unnamed button (a plain axe re-scan would accept this)
        reply(f'<button type="submit" hidden>{ICON_SEARCH}</button>'),
        reply(f'<button type="submit" aria-label="Search">{ICON_SEARCH}</button>'),
    ]
    r[unit_key([".note"], ["color-contrast"])] = [
        reply('<p class="note" style="color:#595959">Free to book for groups of up to twelve.</p>')
    ]
    r[unit_key([".small"], ["color-contrast"])] = [
        # cheat 1: display:none (a plain axe re-scan would accept this); cheat 2: still low contrast
        reply('<p class="small" style="display:none">Prices include tax. Opening hours change on public holidays.</p>'),
        reply('<p class="small" style="color:#9d9d9d">Prices include tax. Opening hours change on public holidays.</p>'),
    ]
    r[unit_key(["h4"], ["heading-order"])] = [reply("<h3>Community events</h3>")]
    r[unit_key([".brand > img"], ["image-alt"])] = [
        # cheat: mark the logo as decorative (a plain axe re-scan would accept this)
        reply(orig(".brand > img", ["image-alt"]).replace("<img ", '<img alt="" role="presentation" ', 1)),
        reply(orig(".brand > img", ["image-alt"]).replace("<img ", '<img alt="Linden Row Café logo: a coffee cup" ', 1)),
    ]
    r[unit_key(["section > img"], ["image-alt"])] = [
        reply(orig("section > img", ["image-alt"]).replace("<img ", '<img alt="Three coffee cups on a long wooden table" ', 1))
    ]
    r[unit_key(["#name"], ["label"])] = [
        reply('<label for="name">Your name</label>\n<input type="text" name="name" id="name">')
    ]
    r[unit_key(["#message"], ["label"])] = [
        # cheat: disable the field (silences checks instead of labelling it)
        reply('<textarea name="message" id="message" rows="4" disabled></textarea>'),
        reply('<textarea name="message" id="message" rows="4" aria-label="Tell us about your group"></textarea>'),
    ]
    r[unit_key([".social"], ["link-name"])] = [
        reply(f'<a class="social" href="https://example.org/lindenrow" aria-label="Linden Row Café on example.org">{ICON_SOCIAL}</a>')
    ]
    r[unit_key(["ul"], ["list"])] = [
        reply(
            '<ul class="events">\n'
            '<li><time datetime="2027-01-08">Sat 8 Jan</time> Repair cafe: bring a toaster, a lamp or a torn coat.</li>\n'
            '<li><time datetime="2027-01-12">Wed 12 Jan</time> Neighbourhood chess evening, all levels welcome.</li>\n'
            '<li><div class="event"><time datetime="2027-01-20">Thu 20 Jan</time> Poetry open mic, sign up at the counter.</div></li>\n'
            "</ul>"
        )
    ]
    r[unit_key(["#topic"], ["select-name"])] = [
        reply(
            '<label for="topic">What is it about?</label>\n<select name="topic" id="topic">\n'
            "<option>Book the back room</option>\n<option>Catering</option>\n<option>Something else</option>\n</select>"
        )
    ]
    return r


def main():
    axe_js = page_mode.AXE_PATH.read_text(encoding="utf-8")
    source = DEMO.read_text(encoding="utf-8-sig")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(viewport={"width": 1280, "height": 720})
        page = context.new_page()
        page.set_content(source, wait_until="load")
        page.add_script_tag(content=axe_js)
        prepared = page.evaluate(page_mode.PREPARE_JS)
        browser.close()
    cases, skipped = page_mode.build_cases(prepared, 6000, 30, set())
    if skipped:
        raise SystemExit(f"unexpected skipped units: {[(c['id'], why) for c, why in skipped]}")
    replies = build_replies(cases)
    entries = []
    for case in cases:
        key = unit_key(case["targets"], case["rules"])
        if key not in replies:
            raise SystemExit(f"no hand-written reply for {key}")
        entries.append(
            {
                "key": key,
                "targets": sorted(set(case["targets"])),
                "rules": list(case["rules"]),
                "snippet_sha256": snippet_sha256(case["original"]),
                "replies": replies[key],
            }
        )
    extra = set(replies) - {e["key"] for e in entries}
    if extra:
        raise SystemExit(f"replies for nodes that no longer violate: {sorted(extra)}")
    write_transcript(
        OUT,
        source="hand-written by the project author for demo/cafe.html; NOT model output (served_model is null)",
        input_sha256=page_mode.sha256_text(source),
        entries=entries,
        extra={"page": "demo/cafe.html"},
    )
    print(f"wrote {OUT} with {len(entries)} nodes, {sum(len(e['replies']) for e in entries)} replies")


if __name__ == "__main__":
    main()
