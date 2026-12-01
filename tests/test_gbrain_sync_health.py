"""Tests for the funnel guard self-heal in scripts/gbrain_sync_health.py. Run: python3 -m unittest tests/test_gbrain_sync_health.py"""
import importlib.util
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "health", Path(__file__).resolve().parent.parent / "scripts/gbrain_sync_health.py")
health = importlib.util.module_from_spec(spec)
spec.loader.exec_module(health)


class GuardSelfHeal(unittest.TestCase):
    def run_case(self, probes, loaded, fix):
        """probes: successive probe results (None = answering, str = error). Returns (problems, launchctl calls)."""
        calls, probes = [], list(probes)
        health.probe_guard = lambda: probes.pop(0)
        health.launchctl = lambda *args: calls.append(args) or (0 if args[0] == "bootstrap" or loaded else 113)
        health.time.sleep = lambda s: None
        return health.guard_problem(fix), calls

    def test_answering_guard_is_healthy_and_untouched(self):
        p, calls = self.run_case([None], loaded=True, fix=True)
        self.assertEqual(p, {})
        self.assertEqual(calls, [])

    def test_unloaded_guard_is_bootstrapped_and_reported_once(self):
        p, calls = self.run_case(["refused", None], loaded=False, fix=True)
        self.assertEqual([c[0] for c in calls], ["print", "bootstrap"])
        self.assertIn("funnel-guard-reloaded", p)
        self.assertNotIn("funnel-guard-down", p)

    def test_dry_run_never_reloads(self):
        p, calls = self.run_case(["refused"], loaded=False, fix=False)
        self.assertEqual(calls, [])
        self.assertIn("funnel-guard-down", p)

    def test_loaded_but_dead_guard_is_not_rebootstrapped(self):
        p, calls = self.run_case(["refused"], loaded=True, fix=True)
        self.assertEqual([c[0] for c in calls], ["print"])
        self.assertIn("funnel-guard-down", p)

    def test_failed_reload_still_reports_down(self):
        p, calls = self.run_case(["refused", "refused"], loaded=False, fix=True)
        self.assertIn("funnel-guard-down", p)
        self.assertIn("reload attempted", p["funnel-guard-down"])


if __name__ == "__main__":
    unittest.main()
