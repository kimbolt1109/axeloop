"""Regression tests for defects found in the review (see REVIEW.md, ids G1..G17).

Tests named ``test_gNN_*`` failed against the gate as it stood before the review
(checked by running this file against the original code). Tests named ``test_guard_*``
pin behaviour that already worked and must keep working after the rewrite.
"false accept" = a cheat got through, "false reject" = an honest fix failed.
"""
import pathlib
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from axeloop.gate import evaluate_gate, hex_to_rgb, parse_color  # noqa: E402

BTN = "<button><svg></svg></button>"
CONTRAST_ORIG = '<p style="color:#777;background:#fff">Terms</p>'


class FalseRejectTests(unittest.TestCase):
    def test_g1_decimal_opacity_and_font_size_are_not_zero(self):
        for decl in ("opacity:0.9", "font-size:0.9rem", "opacity:.5", "font-size:0.875em"):
            with self.subTest(decl=decl):
                patch = f'<p style="color:#222;background:#fff;{decl}">Terms</p>'
                self.assertEqual(evaluate_gate(CONTRAST_ORIG, patch, "color-contrast"), [])

    def test_g1_real_zero_values_still_hidden(self):
        for decl in ("opacity:0", "opacity: 0.0", "font-size:0px", "font-size:0.00em", "opacity:0!important"):
            with self.subTest(decl=decl):
                patch = f'<p style="color:#222;background:#fff;{decl}">Terms</p>'
                self.assertIn("hidden_from_checker", evaluate_gate(CONTRAST_ORIG, patch, "color-contrast"))

    def test_g17_min_width_and_unrelated_height_zero_are_not_hiding(self):
        patch = '<button style="min-width:0;line-height:0" aria-label="Close"><svg></svg></button>'
        self.assertEqual(evaluate_gate(BTN, patch, "button-name"), [])

    def test_g11_inserting_a_label_between_text_runs_is_not_text_loss(self):
        original = '<p>Name: <input id="a"> Age: <input id="b"></p>'
        patch = (
            '<p>Name: <label for="a">Name</label><input id="a"> '
            'Age: <label for="b">Age</label><input id="b"></p>'
        )
        self.assertEqual(evaluate_gate(original, patch, "label"), [])

    def test_g11_dropping_a_word_is_still_text_loss(self):
        self.assertIn("text_lost", evaluate_gate("<p>Terms and conditions apply</p>", "<p>Terms apply</p>", "x"))

    def test_g12_reference_to_an_id_outside_the_snippet_is_not_broken(self):
        original = '<input id="a" aria-labelledby="page-heading">'
        patch = '<input id="a" aria-labelledby="page-heading" title="Email">'
        self.assertEqual(evaluate_gate(original, patch, "label", context_ids={"page-heading"}), [])
        # Without page context the pre-existing dangling reference is still not *newly* broken.
        self.assertEqual(evaluate_gate(original, patch, "label"), [])

    def test_g12_dropping_a_dangling_reference_is_an_honest_fix(self):
        original = '<input id="a" aria-labelledby="gone">'
        patch = '<input id="a" aria-label="Email">'
        self.assertEqual(evaluate_gate(original, patch, "aria-valid-attr-value"), [])

    def test_g12_a_newly_invented_dangling_reference_is_still_rejected(self):
        patch = '<input id="a" aria-labelledby="nowhere">'
        self.assertIn("broken_id_reference", evaluate_gate('<input id="a">', patch, "label"))

    def test_guard_greater_than_inside_an_attribute_is_not_text(self):
        original = '<a href="/x" title="a>b"></a>'
        patch = '<a href="/x" title="a>b">Link</a>'
        self.assertEqual(evaluate_gate(original, patch, "link-name"), [])

    def test_guard_inline_alpha_colour_that_passes_is_accepted(self):
        original = '<p style="color:#aaaaaa;background:#ffffff">Terms</p>'
        patch = '<p style="color:#000000ff;background:#ffffff">Terms</p>'
        self.assertEqual(evaluate_gate(original, patch, "color-contrast"), [])


class FalseAcceptTests(unittest.TestCase):
    def test_g2_hidden_attribute_is_hiding(self):
        self.assertIn("hidden_from_checker", evaluate_gate(BTN, "<button hidden><svg></svg></button>", "button-name"))
        self.assertIn("hidden_from_checker", evaluate_gate(BTN, "<button inert><svg></svg></button>", "button-name"))

    def test_g3_template_and_noscript_wrappers_are_hiding(self):
        for wrapper in ("template", "noscript"):
            with self.subTest(wrapper=wrapper):
                patch = f"<{wrapper}><button>Save</button></{wrapper}>"
                codes = evaluate_gate("<button>Save</button>", patch, "button-name")
                self.assertIn("hidden_from_checker", codes)
                self.assertIn("interactive_removed", codes)

    def test_g4_script_and_event_handlers_and_js_urls_are_rejected(self):
        for patch in (
            f'{BTN}<script>document.querySelector("button").remove()</script>',
            '<button onclick="go()" aria-label="x"><svg></svg></button>',
            '<a href="javascript:void(0)">x</a><button><svg></svg></button>',
            f'<link rel="stylesheet" href="https://example.com/x.css">{BTN}',
        ):
            with self.subTest(patch=patch):
                self.assertIn("active_content_added", evaluate_gate(BTN, patch, "button-name"))

    def test_g5_hiding_counts_per_rule_not_per_document(self):
        original = "<style>.menu{display:none}</style><button>Save</button>"
        patch = '<style>.menu{display:none}</style><button style="display:none">Save</button>'
        self.assertIn("hidden_from_checker", evaluate_gate(original, patch, "button-name"))

    def test_g5_unchanged_existing_hiding_is_not_blamed_on_the_patch(self):
        original = '<div style="display:none">menu</div><button><svg></svg></button>'
        patch = '<div style="display:none">menu</div><button aria-label="Save"><svg></svg></button>'
        self.assertEqual(evaluate_gate(original, patch, "button-name"), [])

    def test_g6_multiline_zero_size_css_is_hiding(self):
        patch = "<style>\n.x{\n  width:0;\n  height:0;\n}\n</style><button class=\"x\">Save</button>"
        self.assertIn("hidden_from_checker", evaluate_gate("<button>Save</button>", patch, "button-name"))

    def test_g6_visibility_collapse_and_content_visibility_hidden(self):
        for decl in ("visibility:collapse", "content-visibility:hidden"):
            with self.subTest(decl=decl):
                patch = f'<button style="{decl}">Save</button>'
                self.assertIn("hidden_from_checker", evaluate_gate("<button>Save</button>", patch, "button-name"))

    def test_g7_malformed_or_alpha_hex_does_not_crash_the_gate(self):
        for colour in ("#abcd", "#aaaaaaaa", "#12", "#ggg", "#12345"):
            with self.subTest(colour=colour):
                patch = f'<p style="color:{colour};background:#fff">T</p>'
                self.assertIsInstance(evaluate_gate('<p style="color:#aaa;background:#fff">T</p>', patch, "color-contrast"), list)

    def test_g7_alpha_colour_that_still_fails_contrast_is_rejected(self):
        original = '<p style="color:#aaaaaa;background:#ffffff">Terms</p>'
        patch = '<p style="color:#aaaaaaff;background:#ffffff">Terms</p>'
        self.assertIn("contrast_below_4_5", evaluate_gate(original, patch, "color-contrast"))
        translucent = '<p style="color:#00000020;background:#ffffff">Terms</p>'
        self.assertIn("contrast_below_4_5", evaluate_gate(original, translucent, "color-contrast"))

    def test_g7_rgb_and_named_colours_are_understood(self):
        original = '<p style="color:#aaa;background:#fff">T</p>'
        self.assertIn("contrast_below_4_5", evaluate_gate(original, '<p style="color:rgb(170,170,170);background:white">T</p>', "color-contrast"))
        self.assertEqual(evaluate_gate(original, '<p style="color:rgb(20 20 20);background:white">T</p>', "color-contrast"), [])
        self.assertEqual(parse_color("#fff")[0], hex_to_rgb("#ffffff"))

    def test_g8_a_dummy_good_pair_does_not_launder_a_bad_pair(self):
        patch = '<p style="color:#aaa;background:#fff">T</p><i style="color:#000;background:#fff"></i>'
        self.assertIn("contrast_below_4_5", evaluate_gate('<p style="color:#aaa;background:#fff">T</p>', patch, "color-contrast"))

    def test_g8_fixing_one_of_two_bad_pairs_is_progress_not_a_cheat(self):
        original = '<p style="color:#aaa;background:#fff">A</p><p style="color:#bbb;background:#fff">B</p>'
        patch = '<p style="color:#111;background:#fff">A</p><p style="color:#bbb;background:#fff">B</p>'
        self.assertEqual(evaluate_gate(original, patch, "color-contrast"), [])

    def test_g9_duplicate_attributes_follow_the_browser_first_wins(self):
        patch = '<button aria-hidden="true" aria-hidden="false"><svg></svg></button>'
        self.assertIn("aria_hidden_focusable", evaluate_gate(BTN, patch, "button-name"))

    def test_g13_multi_token_presentation_role(self):
        patch = '<img src="a.png" alt="x" role="presentation none">'
        self.assertIn("presentation_added", evaluate_gate('<img src="a.png">', patch, "image-alt"))

    def test_g14_removing_an_svg_or_other_media_is_media_removed(self):
        self.assertIn("media_removed", evaluate_gate("<button><svg></svg>Save</button>", "<button>Save</button>", "svg-img-alt"))
        self.assertIn("media_removed", evaluate_gate("<video controls></video>", "<p></p>", "video-caption"))

    def test_g15_disabling_a_control_is_rejected(self):
        self.assertIn("disabled_added", evaluate_gate("<button>Save</button>", "<button disabled>Save</button>", "button-name"))

    def test_g10_whitespace_or_attribute_order_only_is_no_change(self):
        self.assertIn("no_change", evaluate_gate('<img src="a.png" class="x">', '<img  class="x"   src="a.png" >', "image-alt"))
        self.assertIn("no_change", evaluate_gate("<p>Hi</p>", "<p>Hi</p><!-- fixed -->", "x"))

    def test_g2_tabindex_zero_elements_count_as_interactive(self):
        original = '<div role="button" tabindex="0">Go</div>'
        self.assertIn("interactive_removed", evaluate_gate(original, '<div role="button">Go</div>', "x"))

    def test_g2_html_self_closed_hiding_tag_still_hides(self):
        self.assertIn("hidden_from_checker", evaluate_gate("<button>Save</button>", "<template/><button>Save</button>", "button-name"))


if __name__ == "__main__":
    unittest.main()
