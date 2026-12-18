"""The dashboard's scope note comes from pulse_config.json when a deployment
sets one, and is the demo wording otherwise."""

import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import generate_dashboard
import github_status_pull as gsp
from test_dashboard_render import _gh, _render


class LoadScopeNoteTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = os.path.join(self.dir.name, "pulse_config.json")

    def _write(self, obj):
        with open(self.path, "w") as f:
            json.dump(obj, f)

    def test_absent_means_none(self):
        self._write({"tracked_repos": ["a/b"]})
        self.assertIsNone(gsp.load_scope_note(self.path))

    def test_a_set_note_is_returned_stripped(self):
        self._write({"tracked_repos": ["a/b"], "scope_note": "  One repository.  "})
        self.assertEqual(gsp.load_scope_note(self.path), "One repository.")

    def test_bad_values_are_errors_not_a_fallback(self):
        for bad in ("", "   ", 5, ["x"], {"a": 1}, "x" * (gsp.SCOPE_NOTE_MAX_CHARS + 1)):
            with self.subTest(bad=bad):
                self._write({"tracked_repos": ["a/b"], "scope_note": bad})
                with self.assertRaises(ValueError):
                    gsp.load_scope_note(self.path)

    def test_the_limit_itself_is_allowed(self):
        self._write({"tracked_repos": ["a/b"], "scope_note": "x" * gsp.SCOPE_NOTE_MAX_CHARS})
        self.assertEqual(len(gsp.load_scope_note(self.path)), gsp.SCOPE_NOTE_MAX_CHARS)

    def test_a_missing_file_is_an_error(self):
        with self.assertRaises(FileNotFoundError):
            gsp.load_scope_note(os.path.join(self.dir.name, "nope.json"))


class ScopeNoteOnThePageTests(unittest.TestCase):
    def test_the_page_uses_the_configs_note_or_else_the_demo_wording(self):
        # True for any deployment's config, so this test holds in a copy that
        # sets its own note as well as in the demo, which sets none.
        self.assertEqual(generate_dashboard.SCOPE_NOTE,
                         gsp.load_scope_note() or generate_dashboard.DEFAULT_SCOPE_NOTE)

    def test_a_config_without_a_note_gives_the_demo_wording(self):
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "pulse_config.json")
            with open(path, "w") as f:
                json.dump({"tracked_repos": ["a/b"]}, f)
            self.assertEqual(gsp.load_scope_note(path) or generate_dashboard.DEFAULT_SCOPE_NOTE,
                             generate_dashboard.DEFAULT_SCOPE_NOTE)
        self.assertIn("five public open-source repositories", generate_dashboard.DEFAULT_SCOPE_NOTE)

    def test_a_deployments_note_replaces_the_demo_wording_on_the_page(self):
        out = _render([_gh("a/a")], note="Single-repository trial: one public repository.")
        self.assertIn("Single-repository trial: one public repository.", out)
        self.assertNotIn("five public open-source repositories", out)

    def test_the_note_is_escaped(self):
        out = _render([_gh("a/a")], note="<script>alert(1)</script> & more")
        self.assertNotIn("<script>alert(1)</script>", out)
        self.assertIn("&lt;script&gt;", out)
        self.assertIn("&amp; more", out)


if __name__ == "__main__":
    unittest.main()
