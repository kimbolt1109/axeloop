import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
DEMO = ROOT / "demo" / "index.html"
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


class DemoPageTests(unittest.TestCase):
    def test_demo_page_renders_measured_summary(self):
        from playwright.sync_api import sync_playwright

        self.assertTrue(DEMO.exists(), "run python axeloop/build_replay.py first")
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(DEMO.as_uri())
            self.assertEqual(page.locator("tbody tr").count(), 21)
            text = page.locator("main").inner_text()
            self.assertIn("0 / 15", text)
            self.assertIn("10 / 15", text)
            self.assertIn("11 / 15", text)
            self.assertIn("0.0908", text)
            self.assertEqual(errors, [])
            browser.close()


if __name__ == "__main__":
    unittest.main()
