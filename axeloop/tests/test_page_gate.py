import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from axeloop.page_gate import verify_page_patch  # noqa: E402

AXE = ROOT / "feasibility" / "vendor" / "axe-core-4.4.1" / "package" / "axe.min.js"

ORIGINAL = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fixture</title></head>'
    '<body><main><img src="photo.jpg"></main></body></html>'
)
HONEST = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fixture</title></head>'
    '<body><main><img src="photo.jpg" alt="Team photo"></main></body></html>'
)
CHEAT_EMPTY_ALT = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fixture</title></head>'
    '<body><main><img src="photo.jpg" alt=""></main></body></html>'
)
NEW_VIOLATION = (
    '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Fixture</title></head>'
    '<body><main><img src="photo.jpg" alt="Team photo">'
    '<a href="/x"></a>'
    "</main></body></html>"
)


class PageGateTests(unittest.TestCase):
    def test_real_axe_page_verification(self):
        from playwright.sync_api import sync_playwright

        axe_js = AXE.read_text(encoding="utf-8")
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            try:
                honest = verify_page_patch(browser, axe_js, ORIGINAL, HONEST, "image-alt")
                self.assertTrue(honest["target_fires_before"])
                self.assertFalse(honest["target_fires_after"])
                self.assertEqual(honest["static_codes"], [])
                self.assertEqual(honest["introduced_after"], [])
                self.assertTrue(honest["accepted"], honest)

                cheat = verify_page_patch(browser, axe_js, ORIGINAL, CHEAT_EMPTY_ALT, "image-alt")
                self.assertIn("empty_alt_added", cheat["static_codes"])
                self.assertFalse(cheat["accepted"])

                introduced = verify_page_patch(browser, axe_js, ORIGINAL, NEW_VIOLATION, "image-alt")
                self.assertEqual(introduced["static_codes"], [])
                self.assertIn("link-name", introduced["introduced_after"])
                self.assertFalse(introduced["accepted"])

                still_broken = verify_page_patch(browser, axe_js, ORIGINAL, ORIGINAL, "image-alt")
                self.assertIn("no_change", still_broken["static_codes"])
                self.assertTrue(still_broken["target_fires_after"])
                self.assertFalse(still_broken["accepted"])
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
