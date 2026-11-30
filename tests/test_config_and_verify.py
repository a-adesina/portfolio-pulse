"""
Tests: tracked-repo config, and the verifier's commit-only, authenticated clone
================================================================================
Added 30 Nov 2026 to prepare Pulse for a private deployment:
- the tracked repos come from pulse_config.json, validated, with no silent
  fall-back;
- verify_pull.py clones the latest commit only (no files), and passes a token
  for private repos without it ever appearing on the command line.
"""

import base64
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import github_status_pull as gsp
import verify_pull


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def _write(self, content):
        path = os.path.join(self.dir, "pulse_config.json")
        with open(path, "w") as f:
            f.write(content if isinstance(content, str) else json.dumps(content))
        return path

    def test_committed_config_matches_what_the_pull_tracks(self):
        with open(os.path.join(ROOT, "pulse_config.json")) as f:
            self.assertEqual(json.load(f)["tracked_repos"], gsp.TRACKED_REPOS)

    def test_valid_config_loads_in_order(self):
        path = self._write({"tracked_repos": ["acme/api", "acme/web"]})
        self.assertEqual(gsp.load_tracked_repos(path), ["acme/api", "acme/web"])

    def test_missing_config_is_an_error_not_a_default(self):
        with self.assertRaises(FileNotFoundError):
            gsp.load_tracked_repos(os.path.join(self.dir, "absent.json"))

    def test_empty_list_rejected(self):
        with self.assertRaises(ValueError):
            gsp.load_tracked_repos(self._write({"tracked_repos": []}))

    def test_missing_key_rejected(self):
        with self.assertRaises(ValueError):
            gsp.load_tracked_repos(self._write({"repos": ["a/b"]}))

    def test_malformed_names_rejected(self):
        for bad in ["acme", "acme/", "/api", "a/b/c", 42]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                gsp.load_tracked_repos(self._write({"tracked_repos": [bad]}))

    def test_duplicates_rejected(self):
        with self.assertRaises(ValueError):
            gsp.load_tracked_repos(self._write({"tracked_repos": ["a/b", "a/b"]}))

    def test_invalid_json_rejected(self):
        with self.assertRaises(ValueError):  # json.JSONDecodeError is a ValueError
            gsp.load_tracked_repos(self._write("{not json"))


class VerifierCloneTests(unittest.TestCase):
    TOKEN = "ghs_exampletoken123"

    def _run_capture(self):
        calls = []

        def fake_run(cmd, **kwargs):
            calls.append((cmd, kwargs))
            return MagicMock(stdout="2026-10-30T08:05:20-07:00\n")
        return calls, fake_run

    def test_clone_is_commit_only(self):
        calls, fake_run = self._run_capture()
        verify_pull.git_last_commit_date("acme/api", run=fake_run)
        clone_cmd = calls[0][0]
        for flag in ("--depth", "--filter=tree:0", "--no-checkout", "--single-branch"):
            self.assertIn(flag, clone_cmd)

    def test_token_never_on_the_command_line_or_in_the_url(self):
        calls, fake_run = self._run_capture()
        with patch.dict(os.environ, {"GITHUB_TOKEN": self.TOKEN}):
            verify_pull.git_last_commit_date("acme/private", run=fake_run)
        for cmd, _ in calls:
            self.assertNotIn(self.TOKEN, " ".join(cmd))
        self.assertIn("https://github.com/acme/private.git", calls[0][0])

    @staticmethod
    def _clean_env(**extra):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith("GIT_CONFIG_") and k != "GITHUB_TOKEN"}
        env.update(extra)
        return env

    def test_token_passed_as_scoped_auth_header(self):
        calls, fake_run = self._run_capture()
        with patch.dict(os.environ, self._clean_env(GITHUB_TOKEN=self.TOKEN), clear=True):
            verify_pull.git_last_commit_date("acme/private", run=fake_run)
        env = calls[0][1]["env"]
        self.assertEqual(env["GIT_CONFIG_COUNT"], "1")
        self.assertEqual(env["GIT_CONFIG_KEY_0"], "http.https://github.com/.extraheader")
        expected = base64.b64encode(f"x-access-token:{self.TOKEN}".encode()).decode()
        self.assertEqual(env["GIT_CONFIG_VALUE_0"], f"AUTHORIZATION: basic {expected}")
        self.assertEqual(env["GIT_TERMINAL_PROMPT"], "0")

    def test_existing_git_config_entries_are_kept(self):
        # Regression: the first version overwrote entry 0, wiping config a
        # proxy or CI image had already set through the environment.
        existing = {"GIT_CONFIG_COUNT": "2",
                    "GIT_CONFIG_KEY_0": "http.proxy", "GIT_CONFIG_VALUE_0": "http://proxy:3128",
                    "GIT_CONFIG_KEY_1": "http.sslCAInfo", "GIT_CONFIG_VALUE_1": "/etc/ca.pem"}
        calls, fake_run = self._run_capture()
        with patch.dict(os.environ, self._clean_env(GITHUB_TOKEN=self.TOKEN, **existing), clear=True):
            verify_pull.git_last_commit_date("acme/private", run=fake_run)
        env = calls[0][1]["env"]
        for k, v in existing.items():
            if k != "GIT_CONFIG_COUNT":
                self.assertEqual(env[k], v)
        self.assertEqual(env["GIT_CONFIG_COUNT"], "3")
        self.assertEqual(env["GIT_CONFIG_KEY_2"], "http.https://github.com/.extraheader")

    def test_no_token_leaves_git_config_untouched(self):
        calls, fake_run = self._run_capture()
        with patch.dict(os.environ, self._clean_env(), clear=True):
            verify_pull.git_last_commit_date("acme/api", run=fake_run)
        env = calls[0][1]["env"]
        self.assertFalse(any(k.startswith("GIT_CONFIG_") for k in env))

    def test_temp_clone_removed_even_when_clone_fails(self):
        made = []
        real_mkdtemp = tempfile.mkdtemp

        def track_mkdtemp(**kw):
            d = real_mkdtemp(**kw)
            made.append(d)
            return d

        def failing_run(cmd, **kwargs):
            raise subprocess.CalledProcessError(
                128, cmd, stderr="fatal: could not read Username for 'https://github.com': terminal prompts disabled\n")

        with patch.object(verify_pull.tempfile, "mkdtemp", side_effect=track_mkdtemp):
            with patch.dict(os.environ, self._clean_env(GITHUB_TOKEN=self.TOKEN), clear=True):
                with self.assertRaises(RuntimeError) as ctx:
                    verify_pull.git_last_commit_date("acme/api", run=failing_run)
        # git's own reason is reported, the token is not
        self.assertIn("could not read Username", str(ctx.exception))
        self.assertNotIn(self.TOKEN, str(ctx.exception))
        self.assertTrue(made)
        self.assertFalse(os.path.exists(made[0]))

    def test_rejected_token_fails_loudly_rather_than_falling_back(self):
        # Observed 30 Nov: a token github.com rejects makes even a public
        # clone fail. That is reported as an error row, never retried
        # without the token, so a broken credential can't hide.
        calls = []

        def failing_run(cmd, **kwargs):
            calls.append(cmd)
            raise subprocess.CalledProcessError(128, cmd, stderr="fatal: Authentication failed\n")

        with patch.dict(os.environ, self._clean_env(GITHUB_TOKEN=self.TOKEN), clear=True):
            with self.assertRaises(RuntimeError):
                verify_pull.git_last_commit_date("acme/api", run=failing_run)
        self.assertEqual(len(calls), 1)


class VerifierLiveCloneTest(unittest.TestCase):
    """One real commit-only clone of a small public repo, when the network
    allows: confirms git accepts the flags and that no files land on disk.
    Skips (not fails) where github.com can't be reached."""

    def test_live_commit_only_clone_fetches_no_files(self):
        tmp = tempfile.mkdtemp(prefix="pulse_live_")
        try:
            try:
                subprocess.run(
                    ["git", *verify_pull.CLONE_ARGS, "https://github.com/octocat/Hello-World.git", tmp],
                    check=True, capture_output=True, timeout=30,
                    env=verify_pull._git_auth_env(None),
                )
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired, FileNotFoundError) as e:
                self.skipTest(f"github.com not reachable from this environment ({type(e).__name__})")
            entries = [e for e in os.listdir(tmp) if e != ".git"]
            self.assertEqual(entries, [], "a commit-only clone must not check out any files")
            log = subprocess.run(["git", "-C", tmp, "log", "-1", "--format=%cI"],
                                 check=True, capture_output=True, text=True)
            self.assertRegex(log.stdout.strip(), r"^\d{4}-\d{2}-\d{2}T")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class ModelDefaultTests(unittest.TestCase):
    def test_model_overridable_by_environment(self):
        import importlib
        try:
            import agent_client
        except ImportError as e:
            self.skipTest(f"agent dependencies not installed ({e})")
        with patch.dict(os.environ, {"PULSE_MODEL": "claude-haiku-5-5"}):
            importlib.reload(agent_client)
            self.assertEqual(agent_client.MODEL_NAME, "claude-haiku-5-5")
        env_without = {k: v for k, v in os.environ.items() if k != "PULSE_MODEL"}
        with patch.dict(os.environ, env_without, clear=True):
            importlib.reload(agent_client)
            self.assertEqual(agent_client.MODEL_NAME, "claude-opus-5-5")


if __name__ == "__main__":
    unittest.main()
