"""
Tests: run_tests.py covers every test module
=============================================
CI runs `python3 run_tests.py`. If that runner loads a fixed list, a new test
file is silently left out of both the test report and CI. This compares what
the runner loads with the test files on disk.
"""

import glob
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import run_tests


def _modules_in(suite):
    found = set()
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            found |= _modules_in(test)
        else:
            found.add(type(test).__module__)
    return found


class RunnerCoverageTests(unittest.TestCase):
    def test_runner_loads_every_test_module_on_disk(self):
        on_disk = {"tests." + os.path.basename(p)[:-3]
                   for p in glob.glob(os.path.join(ROOT, "tests", "test_*.py"))}
        loaded = _modules_in(run_tests.build_suite())
        self.assertEqual(sorted(on_disk - loaded), [], "test modules the runner would skip")

    def test_the_two_modules_once_left_out_are_loaded(self):
        loaded = _modules_in(run_tests.build_suite())
        self.assertIn("tests.test_pulse_health", loaded)
        self.assertIn("tests.test_dashboard_render", loaded)
