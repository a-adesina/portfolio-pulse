"""
Tests: the live agent eval's wiring
====================================
What these tests can and cannot show, stated plainly. They check the parts of
the live eval that do not need a model: that the workflow exists and can only
be started by hand, that it uses the API key only from a repository secret,
that it uploads its report even when the run fails, that an empty PULSE_MODEL
falls back to the default, and that the report says which model produced it.
They do NOT show that a live model answers correctly. No live model has been
run through this system, and nothing here changes that; only running the
workflow does.
"""

import importlib
import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import agent_client
import grounding_eval

try:
    import yaml
except ImportError:  # PyYAML is not in requirements.txt; the text checks below still run.
    yaml = None

WORKFLOW = os.path.join(ROOT, ".github", "workflows", "live-agent-eval.yml")


def _workflow_text():
    with open(WORKFLOW, encoding="utf-8") as f:
        return f.read()


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.text = _workflow_text()

    def test_it_can_only_be_started_by_hand(self):
        self.assertIn("workflow_dispatch:", self.text)
        for trigger in ("push:", "pull_request", "schedule:", "pull_request_target", "workflow_run"):
            self.assertNotIn(trigger, self.text, f"live eval must not run on {trigger}")

    def test_the_key_comes_only_from_a_repository_secret(self):
        self.assertIn("${{ secrets.ANTHROPIC_API_KEY }}", self.text)
        self.assertNotIn("sk-ant", self.text)

    def test_the_key_is_never_echoed(self):
        for line in self.text.splitlines():
            if "echo" in line:
                self.assertNotIn("ANTHROPIC_API_KEY", line.replace("::error::The repository secret ANTHROPIC_API_KEY is not set", ""))

    def test_it_stops_early_when_the_secret_is_missing(self):
        self.assertIn('if [ -z "$ANTHROPIC_API_KEY" ]', self.text)

    def test_it_runs_the_grounding_eval(self):
        self.assertIn("python3 grounding_eval.py", self.text)

    def test_the_report_is_uploaded_even_when_the_run_fails(self):
        i = self.text.index("actions/upload-artifact")
        step = self.text[self.text.rfind("- name:", 0, i):i]
        self.assertIn("if: always()", step)
        self.assertIn("GROUNDING_EVAL_REPORT.md", self.text)
        self.assertIn("grounding_eval_raw.json", self.text)

    def test_token_permissions_are_read_only(self):
        self.assertIn("contents: read", self.text)
        self.assertNotIn("contents: write", self.text)

    def test_it_is_valid_yaml_with_one_job(self):
        if yaml is None:
            return
        doc = yaml.safe_load(self.text)
        self.assertEqual(list(doc["jobs"]), ["live-agent-eval"])


class ModelSettingTests(unittest.TestCase):
    def tearDown(self):
        importlib.reload(agent_client)

    def _model_with(self, value):
        env = {k: v for k, v in os.environ.items() if k != "PULSE_MODEL"}
        if value is not None:
            env["PULSE_MODEL"] = value
        with mock.patch.dict(os.environ, env, clear=True):
            return importlib.reload(agent_client).MODEL_NAME

    def test_unset_uses_the_default(self):
        self.assertEqual(self._model_with(None), "claude-opus-5-5")

    def test_empty_uses_the_default_not_an_empty_model_name(self):
        # A workflow passing an empty repository variable sets PULSE_MODEL to "".
        self.assertEqual(self._model_with(""), "claude-opus-5-5")

    def test_a_value_overrides_the_default(self):
        self.assertEqual(self._model_with("claude-haiku-5-5"), "claude-haiku-5-5")


class ReportHeaderTests(unittest.TestCase):
    RESULT = [{"id": "q", "question": "Q?", "trap": None, "answer": "A.", "tool_calls_made": 1,
               "unverified_numbers": [], "unverified_statuses": [], "grounded": True}]

    def test_the_report_names_the_model_and_the_time(self):
        out = grounding_eval.render_summary(self.RESULT, model="claude-opus-5-5",
                                            generated_at="2027-01-02 10:00 UTC")
        self.assertIn("Model: claude-opus-5-5. Run: 2027-01-02 10:00 UTC.", out)

    def test_old_callers_still_work_without_a_model(self):
        out = grounding_eval.render_summary(self.RESULT)
        self.assertIn("1/1 questions passed grounding.", out)
        self.assertNotIn("Model:", out)

    def test_the_report_says_how_to_read_a_fail(self):
        out = grounding_eval.render_summary(self.RESULT)
        self.assertIn("How to read a FAIL", out)
        self.assertIn("Read each failed answer against its tool output", out)


if __name__ == "__main__":
    unittest.main()
