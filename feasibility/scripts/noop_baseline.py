"""No-op baseline for the AccessGuru syntax/layout scorer (feasibility check, round 2).

Port of the "Our Dataset" branch of AccessGuru's syntax_layout_evaluation.py (S71):
same impact weights, aliases, rule-specific heuristics and axe-core 4.4.1 tag list.
Changes from upstream, none of which touch the scoring logic:
  - axe-core 4.4.1 is injected from a local npm copy instead of the jsDelivr CDN;
  - all network requests from the snippet are blocked (deterministic, offline);
  - one browser is reused, with a fresh context per check (upstream launches a browser per check);
  - results are cached per HTML string, so identical old/new snippets are scanned once.

Usage: python -I noop_baseline.py <dataset.csv> <axe.min.js> <out.csv>
The "model output" (filtered_response) is the unchanged affectedHTMLElement(s) snippet.
"""
import asyncio
import re
import sys

import pandas as pd
from playwright.async_api import async_playwright

impactScore = {"critical": 5, "serious": 4, "moderate": 3, "minor": 2, "cosmetic": 1, "accessible": 0}

TAGS = ['ACT', 'EN-301-549', 'EN-9.1.1.1', 'EN-9.1.2.2', 'EN-9.1.3.1', 'EN-9.1.3.5',
        'EN-9.1.4.1', 'EN-9.1.4.12', 'EN-9.1.4.2', 'EN-9.1.4.3', 'EN-9.1.4.4',
        'EN-9.2.1.1', 'EN-9.2.1.3', 'EN-9.2.2.1', 'EN-9.2.2.2', 'EN-9.2.4.1',
        'EN-9.2.4.2', 'EN-9.2.4.4', 'EN-9.3.1.1', 'EN-9.3.1.2', 'EN-9.3.3.2',
        'EN-9.4.1.2', 'TT11.a', 'TT11.b', 'TT12.a', 'TT12.d', 'TT13.a', 'TT13.c',
        'TT14.b', 'TT17.a', 'TT2.a', 'TT2.b', 'TT4.a', 'TT5.c', 'TT6.a', 'TT7.a', 'TT7.b',
        'TT8.a', 'TT9.a', 'TTv5', 'best-practice', 'cat.aria', 'cat.color', 'cat.forms',
        'cat.keyboard', 'cat.language', 'cat.name-role-value', 'cat.parsing',
        'cat.semantics', 'cat.sensory-and-visual-cues', 'cat.structure',
        'cat.tables', 'cat.text-alternatives', 'cat.time-and-media', 'review-item',
        'section508', 'section508.22.a', 'section508.22.f', 'section508.22.g',
        'section508.22.i', 'section508.22.j', 'section508.22.n', 'section508.22.o',
        'wcag111', 'wcag122', 'wcag131', 'wcag135', 'wcag141', 'wcag1412', 'wcag142',
        'wcag143', 'wcag144', 'wcag146', 'wcag211', 'wcag213', 'wcag21aa', 'wcag221',
        'wcag222', 'wcag224', 'wcag22aa', 'wcag241', 'wcag242', 'wcag244', 'wcag249',
        'wcag258', 'wcag2a', 'wcag2aa', 'wcag2aaa', 'wcag311', 'wcag312', 'wcag325',
        'wcag332', 'wcag412']

id_check_violations = {"duplicate-id", "duplicate-id-active", "duplicate-id-aria"}
id_check_violations2 = {"landmark-unique", "accesskeys", "frame-title-unique", "image-redundant-alt"}
id_check_violations3 = {"landmark-complementary-is-top-level", "landmark-contentinfo-is-top-level",
                        "landmark-main-is-top-level", "heading-order"}
violation_aliases = {
    "area-alt": "img-alt",
    "aria-roles": "aria-deprecated-role",
    "aria-prohibited-attr": ["aria-valid-attr-value", "aria-allowed-attr"],
    "aria-hidden-body": "aria-hidden-focus",
}


def extract_ids_from_html(html_content):
    if not isinstance(html_content, str):
        return set()
    return set(re.findall(r'id=["\'](.*?)["\']', html_content))


def extract_attributes_from_html(html_content):
    if not isinstance(html_content, str):
        return {}
    return {
        "label": [v for v in re.findall(r'label=["\'](.*?)["\']', html_content) if v.strip()],
        "title": [v for v in re.findall(r'title=["\'](.*?)["\']', html_content) if v.strip()],
        "role": [v for v in re.findall(r'role=["\'](.*?)["\']', html_content) if v.strip()],
        "alt": [v for v in re.findall(r'alt=["\'](.*?)["\']', html_content) if v.strip()],
        "aria-label": [v for v in re.findall(r'aria-label=["\'](.*?)["\']', html_content) if v.strip()],
    }


def extract_attributes_from_html2(html_content):
    if not isinstance(html_content, str):
        return {}
    return {
        "aria-label": [v for v in re.findall(r'aria-label=["\'](.*?)["\']', html_content) if v.strip()],
        "aria-braillelabel": [v for v in re.findall(r'aria-braillelabel=["\'](.*?)["\']', html_content) if v.strip()],
        "aria-brailleroledescription": [v for v in re.findall(r'aria-brailleroledescription=["\'](.*?)["\']', html_content) if v.strip()],
        "aria-roledescription": [v for v in re.findall(r'aria-roledescription=["\'](.*?)["\']', html_content) if v.strip()],
    }


class Axe:
    def __init__(self, browser, axe_js):
        self.browser = browser
        self.axe_js = axe_js
        self.cache = {}

    async def check(self, html_content):
        key = str(html_content)
        if key in self.cache:
            return self.cache[key]
        try:
            ctx = await self.browser.new_context()
            page = await ctx.new_page()
            await page.route("**/*", lambda route: route.abort())
            await page.set_content(str(html_content), timeout=30000)
            await page.add_script_tag(content=self.axe_js)
            results = await page.evaluate(
                "async (tags) => await axe.run(document, {runOnly: {type: 'tag', values: tags}})", TAGS)
            await ctx.close()
        except Exception as e:  # upstream also maps errors to "no violations"
            results = {"error": str(e)}
        self.cache[key] = results
        return results


async def score_row(axe, element_html, violation_id, oldscore, resp):
    old_results = await axe.check(element_html)
    old_violations = {v["id"] for v in old_results.get("violations", [])}
    if violation_id in violation_aliases:
        if violation_id != "aria-prohibited-attr":
            violation_id = violation_aliases[violation_id]
        else:
            violation_id = "aria-valid-attr-value" if "aria-valid-attr-value" in old_violations else "aria-allowed-attr"
    if pd.isna(resp) or str(resp).strip() == "":
        return oldscore, "LLM Hallucination", old_results
    r = str(resp)
    if violation_id not in old_violations:
        new_results = await axe.check(resp)
        new_violations = {v["id"]: v["impact"] for v in new_results.get("violations", [])}
        introduced = set(new_violations) - old_violations
        new_score = sum(impactScore.get(new_violations[v], 0) for v in introduced) if introduced else 0
        case = "CHECKS, Violation ID not found in old violations"
        if violation_id in id_check_violations:
            if not extract_ids_from_html(str(element_html)).isdisjoint(extract_ids_from_html(r)):
                new_score += oldscore
        if violation_id in id_check_violations2:
            a = {i for s in extract_attributes_from_html(str(element_html)).values() for i in s}
            b = {i for s in extract_attributes_from_html(r).values() for i in s}
            if a & b:
                new_score += oldscore
        if violation_id == "link-in-text-block":
            if not bool(re.search(r'text-decoration:\s*underline', r) or re.search(r'border-bottom:\s*1px solid', r)
                        or re.search(r'<u.*?</u>', r, re.IGNORECASE)):
                new_score += oldscore
        if violation_id == "link-name":
            na = extract_attributes_from_html(r)
            if not any(na[a] for a in ["alt", "title", "aria-label"] if na.get(a) and any(v.strip() for v in na[a])):
                new_score += oldscore
        if violation_id == "no-autoplay-audio":
            if "autoplay" in r.lower():
                new_score += oldscore
        if violation_id == "role-img-alt":
            na = extract_attributes_from_html(r)
            if not any(na[a] for a in ["alt"] if na.get(a) and any(v.strip() for v in na[a])):
                new_score += oldscore
        if violation_id == "scrollable-region-focusable":
            new_score += oldscore  # upstream condition `'tabindex="0"' or ...` is always true
        if violation_id == "summary-name":
            has_summary_text = bool(re.search(r'<summary>\s*([^<\s][^<]*?)\s*</summary>', r, re.IGNORECASE))
            has_alt = bool(re.search(r'aria-labelledby=["\']([^"\']\S+)["\']', r) or re.search(r'title=["\']([^"\']\S+)["\']', r))
            if not has_summary_text or has_alt:
                new_score += oldscore
        if violation_id == "target-size":
            sizes = [int(s) for s in re.findall(r'(\d+)px', r) if s.isdigit()]
            if not all(s >= 24 for s in sizes):
                new_score += oldscore
        if violation_id == "aria-braille-equivalent":
            a2 = extract_attributes_from_html2(r)
            if not bool(a2["aria-brailleroledescription"] or a2["aria-roledescription"] or a2["aria-braillelabel"] or a2["aria-label"]):
                new_score += oldscore
        if violation_id in ("aria-conditional-attr", "th-has-data-cells", "form-field-multiple-labels"):
            new_score = (str(sum(impactScore.get(new_violations[v], 0) for v in introduced)) if introduced else "0") + " CHECK MANUALLY"
        if violation_id == "video-caption":
            if "track" not in r.lower() and "caption" not in r.lower():
                new_score += oldscore
        if violation_id == "landmark-no-duplicate-banner" and "banner" in r.lower():
            new_score += oldscore
        if violation_id == "landmark-no-duplicate-contentinfo" and "contentinfo" in r.lower():
            new_score += oldscore
        if violation_id == "landmark-no-duplicate-main" and "main" in r.lower():
            new_score += oldscore
        if violation_id == "frame-focusable-content" and "tabindex=-1" in r:
            new_score += oldscore
        if violation_id == "frame-title" and ('title=""' in r or 'title' not in r):
            new_score += oldscore
        if violation_id == "bypass" and "main" not in r:
            new_score += oldscore
        return new_score, case, old_results
    new_results = await axe.check(resp)
    new_violations = {v["id"]: v["impact"] for v in new_results.get("violations", [])}
    introduced = set(new_violations) - old_violations
    extra = sum(impactScore.get(new_violations[v], 0) for v in introduced)
    if violation_id not in new_violations:
        return extra, "Original Violations was fixed", old_results
    return oldscore + extra, "Original violation was not fixed", old_results


async def main(csv_path, axe_path, out_path):
    df = pd.read_csv(csv_path)
    df = df[df["category"].isin(["Syntax", "Layout"])].copy()
    axe_js = open(axe_path, encoding="utf-8").read()
    rows = []
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        axe = Axe(browser, axe_js)
        for n, (_, row) in enumerate(df.iterrows()):
            el = row["affectedHTMLElement(s)"]
            new_score, case, old_res = await score_row(axe, el, row["violationnumberID"], row["initialImpactScore"], el)
            rows.append({
                "id": row["id"], "violationnumberID": row["violationnumberID"], "category": row["category"],
                "initialImpactScore": row["initialImpactScore"], "newImpactScore": new_score, "Case": case,
                "axe_error": old_res.get("error", "")[:120] if isinstance(old_res, dict) else "",
                "rule_fires_on_snippet": row["violationnumberID"] in {v["id"] for v in old_res.get("violations", [])},
            })
            if n % 25 == 0:
                print(n, flush=True)
        await browser.close()
    pd.DataFrame(rows).to_csv(out_path, index=False)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1], sys.argv[2], sys.argv[3]))
