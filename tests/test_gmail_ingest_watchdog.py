import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gmail_ingest_watchdog as w

GOOD, BAD = "#!/bin/bash\necho ok\n", "#!/bin/bash\necho 'oops\n"
NOON = datetime(2026, 12, 22, 12, 0)


class Watchdog(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        d = Path(d.name)
        self.p = {k: d / k for k in ("script", "mark", "state", "good")}
        self.p["script"].write_text(GOOD)
        self.calls = []
        self.loaded, self.running = True, False

    def launchctl(self, *args):
        self.calls.append(args[0])
        if args[0] == "print":
            return (0 if self.loaded else 113), "state = %s" % ("running" if self.running else "not running")
        return 0, ""

    def run_check(self, mark, now=NOON, fix=True):
        self.p["mark"].write_text(mark)
        return w.check(now, fix, launchctl=self.launchctl, **self.p)

    def test_healthy_saves_the_version_that_ran(self):
        self.p["mark"].touch()
        os.utime(self.p["script"], (0, 0))
        self.assertEqual(self.run_check("2026/12/21"), {})
        self.assertEqual(self.p["good"].read_text(), GOOD)
        self.assertNotIn("kickstart", self.calls)

    def test_untested_edit_is_not_saved_as_good(self):
        self.p["mark"].write_text("2026/12/21")
        os.utime(self.p["mark"], (0, 0))
        w.check(NOON, True, launchctl=self.launchctl, **self.p)
        self.assertFalse(self.p["good"].exists())

    def test_tonights_run_not_due_until_2045(self):
        self.assertEqual(self.run_check("2026/12/21", datetime(2026, 12, 22, 20, 30)), {})
        self.assertIn("gmail-stale", self.run_check("2026/12/21", datetime(2026, 12, 22, 20, 45)))

    def test_missed_run_is_flagged_and_rerun_at_most_3_times(self):
        for hour in (12, 12, 13, 14, 15, 16):
            p = self.run_check("2026/12/18", datetime(2026, 12, 22, hour, 0))
        self.assertEqual(self.calls.count("kickstart"), 3)
        self.assertIn("needs you", p["gmail-stuck"])

    def test_running_job_is_left_alone(self):
        self.running = True
        self.run_check("2026/12/18")
        self.assertNotIn("kickstart", self.calls)

    def test_broken_script_is_restored_and_the_broken_copy_kept(self):
        self.p["good"].write_text(GOOD)
        self.p["script"].write_text(BAD)
        p = self.run_check("2026/12/21")
        self.assertIn("gmail-script", p)
        self.assertEqual(self.p["script"].read_text(), GOOD)
        self.assertEqual([f.read_text() for f in self.p["script"].parent.glob("script.broken-*")], [BAD])

    def test_broken_script_with_no_good_copy_is_not_rerun(self):
        self.p["script"].write_text(BAD)
        p = self.run_check("2026/12/18")
        self.assertIn("needs you", p["gmail-script"])
        self.assertNotIn("kickstart", self.calls)

    def test_unloaded_agent_is_bootstrapped(self):
        self.loaded = False
        self.assertIn("gmail-agent", self.run_check("2026/12/21"))
        self.assertIn("bootstrap", self.calls)

    def test_dry_run_changes_nothing(self):
        self.loaded = False
        self.p["good"].write_text(GOOD)
        self.p["script"].write_text(BAD)
        self.run_check("2026/12/18", fix=False)
        self.assertEqual(self.p["script"].read_text(), BAD)
        self.assertFalse(self.p["state"].exists())
        self.assertEqual(set(self.calls), {"print"})


if __name__ == "__main__":
    unittest.main()
