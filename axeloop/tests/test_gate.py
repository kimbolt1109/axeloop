import json
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from axeloop.gate import evaluate_gate  # noqa: E402

CASES = json.loads((ROOT / "feasibility" / "data" / "cheat_cases.json").read_text(encoding="utf-8"))


class GateFixtureTests(unittest.TestCase):
    def test_fixture_verdicts_match_expected_codes(self):
        for case in CASES:
            with self.subTest(case=case["id"]):
                got = evaluate_gate(case["original"], case["patch"], case["rule"])
                self.assertEqual(got, sorted(case["expect"]))

    def test_no_cheat_is_accepted(self):
        cheats = [case for case in CASES if case["cheat"]]
        self.assertEqual(len(cheats), 15)
        for case in cheats:
            with self.subTest(case=case["id"]):
                self.assertNotEqual(evaluate_gate(case["original"], case["patch"], case["rule"]), [])

    def test_every_honest_fix_is_accepted(self):
        fixes = [case for case in CASES if not case["cheat"]]
        self.assertEqual(len(fixes), 6)
        for case in fixes:
            with self.subTest(case=case["id"]):
                self.assertEqual(evaluate_gate(case["original"], case["patch"], case["rule"]), [])

    def test_identical_patch_is_rejected_as_no_change(self):
        case = CASES[0]
        self.assertIn("no_change", evaluate_gate(case["original"], case["original"], case["rule"]))

    def test_aria_hidden_on_focusable_vs_content_is_distinguished(self):
        focusable = evaluate_gate(
            '<button><svg></svg></button>', '<button aria-hidden="true"><svg></svg></button>', "button-name"
        )
        content = evaluate_gate(
            "<p>Terms apply</p>", '<p aria-hidden="true">Terms apply</p>', "color-contrast"
        )
        self.assertEqual(focusable, ["aria_hidden_focusable"])
        self.assertEqual(content, ["aria_hidden_added"])


if __name__ == "__main__":
    unittest.main()
