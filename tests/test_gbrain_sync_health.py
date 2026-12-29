"""Tests for the funnel guard self-heal in scripts/gbrain_sync_health.py. Run: python3 tests/test_gbrain_sync_health.py"""
import importlib.util
import tempfile
import unittest
from datetime import datetime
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


class ArchiveChecks(unittest.TestCase):
    """A brief can 'succeed' and still write nothing, so the archive file is the evidence."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.rows = (("ea-brief", self.dir, (6, 45), "2026-12-03"),)

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, when):
        return health.archive_checks(datetime.strptime(when, "%Y-%m-%d %H:%M"), self.rows)

    def test_weekend_is_silent(self):
        self.assertEqual(self.check("2026-12-05 09:00"), {})  # Saturday, no file

    def test_before_deadline_is_silent(self):
        self.assertEqual(self.check("2026-12-03 06:44"), {})

    def test_missing_file_after_deadline_alerts(self):
        p = self.check("2026-12-03 06:45")
        self.assertIn("ea-brief-missing", p)
        self.assertIn("ea-brief-2026-12-03.md", p["ea-brief-missing"])

    def test_tiny_file_alerts(self):
        (self.dir / "ea-brief-2026-12-03.md").write_text("x" * 200)
        self.assertIn("ea-brief-missing", self.check("2026-12-03 07:00"))

    def test_real_brief_is_silent(self):
        (self.dir / "ea-brief-2026-12-03.md").write_text("x" * 201)
        self.assertEqual(self.check("2026-12-03 07:00"), {})

    def test_before_live_date_is_silent(self):
        self.assertEqual(self.check("2026-12-02 09:00"), {})  # Wednesday, before the job went live

    def test_row_without_live_date_is_silent(self):
        self.rows = (("cos-brief", self.dir, (7, 0), None),)
        self.assertEqual(self.check("2026-12-03 09:00"), {})

    def test_cos_row_alerts_once_live(self):
        self.rows = (("cos-brief", self.dir, (7, 0), "2026-12-03"),)
        self.assertEqual(self.check("2026-12-03 06:59"), {})
        self.assertIn("cos-brief-missing", self.check("2026-12-03 07:00"))

    def test_default_rows_cover_both_desks(self):
        self.assertEqual([(r[0], r[2]) for r in health.ARCHIVES],
                         [("ea-brief", (6, 45)), ("ea-wrap", (16, 45)),
                          ("cos-brief", (7, 0)), ("cos-wrap", (17, 45))])
        self.assertEqual(health.ARCHIVES[2][1], Path.home() / ".openclaw/workspace-cos/memory")


class DailyPage(unittest.TestCase):
    """T30: the Operator briefing no longer posts, so this alert is the only sign it failed."""

    def setUp(self):
        self.saved = {k: getattr(health, k) for k in
                      ("sql", "subprocess", "funnel_checks", "backup_checks", "archive_checks", "trips_checks")}
        git = type("R", (), {"stdout": "abc 0"})()
        health.subprocess = type("S", (), {"run": staticmethod(lambda *a, **k: git)})
        for k in ("funnel_checks", "backup_checks", "archive_checks", "trips_checks"):
            setattr(health, k, lambda *a, **k: {})

    def tearDown(self):
        for k, v in self.saved.items():
            setattr(health, k, v)

    def problems(self, page_exists, when="2026-12-07 11:00"):
        health.sql = lambda q: [["1"]] if "daily/" in q and page_exists else [["abc"]] if "last_commit" in q else []
        return health.checks(datetime.strptime(when, "%Y-%m-%d %H:%M"), fix=False)

    def test_missing_page_after_11_alerts(self):
        self.assertIn("daily-missing", self.problems(page_exists=False))

    def test_page_present_is_silent(self):
        self.assertNotIn("daily-missing", self.problems(page_exists=True))

    def test_before_11_is_silent(self):
        self.assertNotIn("daily-missing", self.problems(page_exists=False, when="2026-12-07 10:59"))


class TripChecks(unittest.TestCase):
    """A stalled import must alert, and so must the check itself failing."""

    def script(self, body):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        f = Path(d.name, "t.py")
        f.write_text(body)
        return health.trips_checks(f)

    def test_problems_are_passed_through(self):
        self.assertEqual(self.script('print(\'{"trips-missing": "1 flight"}\')'), {"trips-missing": "1 flight"})

    def test_healthy_is_empty(self):
        self.assertEqual(self.script('print("{}")'), {})

    def test_broken_check_is_a_problem(self):
        self.assertIn("boom", self.script('raise SystemExit("boom")')["trips-check-error"])


class SqlRetry(unittest.TestCase):
    def run_sql(self, outcomes):
        """outcomes: per-attempt results, an Exception to raise or stdout text. Returns (rows or error, attempts)."""
        import json, subprocess
        calls, outs = [], list(outcomes)
        def fake_run(cmd, **kw):
            calls.append(cmd)
            o = outs.pop(0)
            if isinstance(o, Exception):
                raise o
            return subprocess.CompletedProcess(cmd, 0, stdout=o, stderr="")
        real_run, real_read, real_sleep = health.subprocess.run, Path.read_text, health.time.sleep
        health.subprocess.run, health.time.sleep = fake_run, lambda s: None
        Path.read_text = lambda self, *a, **k: json.dumps({"database_url": "postgresql://x"})
        try:
            return health.sql("select 1"), len(calls)
        except Exception as e:
            return e, len(calls)
        finally:
            health.subprocess.run, Path.read_text, health.time.sleep = real_run, real_read, real_sleep

    def test_one_blip_then_success_returns_rows(self):
        import subprocess
        rows, n = self.run_sql([subprocess.CalledProcessError(2, "psql"), "a\tb\n"])
        self.assertEqual((rows, n), ([["a", "b"]], 2))

    def test_three_failures_still_raise(self):
        import subprocess
        err = subprocess.CalledProcessError(2, "psql")
        e, n = self.run_sql([err, err, err])
        self.assertIsInstance(e, subprocess.CalledProcessError)
        self.assertEqual(n, 3)

    def test_first_success_makes_one_call(self):
        rows, n = self.run_sql(["x\n"])
        self.assertEqual((rows, n), ([["x"]], 1))


if __name__ == "__main__":
    unittest.main()
