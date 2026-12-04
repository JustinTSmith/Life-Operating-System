"""Tests for scripts/daily_log_bridge.py (spec/SPEC-coach-close.md). Run: python3 tests/test_daily_log_bridge.py"""
import importlib.util
import io
import json
import sqlite3
import tempfile
import unittest
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("bridge", ROOT / "scripts/daily_log_bridge.py")
bridge = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bridge)
store = bridge.store


def ev(type_, at, payload, action_text=None):
    """at: local Etc/GMT+7 time, 'YYYY-MM-DD HH:MM'."""
    return {"type": type_, "at": at.replace(" ", "T") + ":00-07:00", "payload": payload, "action_text": action_text}


DAY = [
    ev("energy", "2026-12-02 07:50", {"value": 7}),
    ev("action_set", "2026-12-02 07:50", {"action_id": "a1"}, "draft the deck"),
    ev("evening_closed", "2026-12-02 20:46", {"action_id": "a1", "outcome": "done", "note": "Skipped interview prep",
                                              "sleep": 4, "food": 6}, "draft the deck"),
    ev("progress_noted", "2026-12-02 20:46", {"text": "Built redline"}),
]


class RowFor(unittest.TestCase):
    def test_full_day(self):
        self.assertEqual(bridge.row_for("2026-12-02", DAY), {
            "date": "2026-12-02", "energy": 7, "sleep_quality": 4, "food_compliance": 6,
            "one_thing": "draft the deck", "one_thing_done": 1,
            "completed": ["Built redline"], "skipped": ["Skipped interview prep"],
            "notes": "coach: Skipped interview prep"})

    def test_close_without_scores_leaves_them_empty(self):
        day = DAY[:2] + [ev("evening_closed", "2026-12-02 20:46", {"action_id": "a1", "outcome": "no", "note": None})]
        row = bridge.row_for("2026-12-02", day)
        self.assertIsNone(row["sleep_quality"])
        self.assertIsNone(row["food_compliance"])
        self.assertEqual(row["one_thing_done"], 0)
        self.assertEqual(row["skipped"], [])
        self.assertEqual(row["notes"], "coach: ")

    def test_only_done_counts_as_done(self):
        for outcome in ("partly", "moved", "no", None):
            day = [ev("evening_closed", "2026-12-02 20:46", {"outcome": outcome})]
            self.assertEqual(bridge.row_for("2026-12-02", day)["one_thing_done"], 0, outcome)

    def test_no_close_gives_none(self):
        self.assertIsNone(bridge.row_for("2026-12-02", DAY[:2]))

    def test_local_midnight_is_the_day_boundary(self):
        late = [ev("evening_closed", "2026-12-02 23:59", {"outcome": "done", "sleep": 8})]
        after = [ev("evening_closed", "2026-12-03 00:01", {"outcome": "done", "sleep": 8})]
        self.assertEqual(bridge.row_for("2026-12-02", late)["sleep_quality"], 8)
        self.assertIsNone(bridge.row_for("2026-12-02", after))
        # The same instant written in UTC still lands on the local day.
        utc = [{"type": "evening_closed", "at": "2026-12-03T06:59:00+00:00", "payload": {"outcome": "no"}, "action_text": None}]
        self.assertIsNotNone(bridge.row_for("2026-12-02", utc))

    def test_energy_zero_is_stored_as_one(self):
        day = [ev("energy", "2026-12-02 07:00", {"value": 0}), DAY[2]]
        self.assertEqual(bridge.row_for("2026-12-02", day)["energy"], 1)


class Main(unittest.TestCase):
    NOW = datetime.fromisoformat("2026-12-03T07:30:00-07:00")

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = store.DB_PATH
        store.DB_PATH = str(Path(self.tmp.name) / "operator.db")
        store.init_db()

    def tearDown(self):
        store.DB_PATH = self.old
        self.tmp.cleanup()

    def run_main(self, events, *args):
        out = io.StringIO()
        self.refreshed = 0
        def refresh():
            self.refreshed += 1
        with redirect_stdout(out):
            code = bridge.main(list(args), now=self.NOW, fetch=lambda since: events, refresh=refresh)
        return code, out.getvalue()

    def test_refreshes_the_dashboard_only_after_a_write(self):
        self.run_main(DAY, "--dry-run")
        self.assertEqual(self.refreshed, 0)
        self.run_main(DAY)
        self.assertEqual(self.refreshed, 1)
        self.run_main(DAY)
        self.assertEqual(self.refreshed, 0)

    def rows(self):
        with sqlite3.connect(store.DB_PATH) as c:
            c.row_factory = sqlite3.Row
            return {r["date"]: dict(r) for r in c.execute("select * from daily_logs")}

    def test_writes_a_new_day(self):
        self.assertEqual(self.run_main(DAY)[0], 0)
        r = self.rows()["2026-12-02"]
        self.assertEqual((r["energy"], r["sleep_quality"], r["food_compliance"], r["one_thing_done"]), (7, 4, 6, 1))
        self.assertEqual(json.loads(r["completed"]), ["Built redline"])

    def test_never_overwrites_a_reflection_row(self):
        store.save_reflection({"date": "2026-12-02", "energy": 3, "sleep_quality": 2, "notes": ""})
        self.run_main(DAY)
        r = self.rows()["2026-12-02"]
        self.assertEqual((r["energy"], r["sleep_quality"]), (3, 2))

    def test_fills_an_empty_shell_row(self):
        store.save_reflection({"date": "2026-12-02"})
        self.run_main(DAY)
        self.assertEqual(self.rows()["2026-12-02"]["energy"], 7)

    def test_updates_its_own_row(self):
        self.run_main(DAY[:2] + [ev("evening_closed", "2026-12-02 20:46", {"outcome": "no"})])
        self.run_main(DAY)
        self.assertEqual(self.rows()["2026-12-02"]["sleep_quality"], 4)

    def test_running_twice_changes_nothing(self):
        self.run_main(DAY)
        first = self.rows()
        self.run_main(DAY)
        self.assertEqual(self.rows(), first)

    def test_dry_run_prints_and_writes_nothing(self):
        code, out = self.run_main(DAY, "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn('"2026-12-02"', out)
        self.assertEqual(self.rows(), {})

    def test_only_the_last_three_days(self):
        old = [ev("evening_closed", "2026-11-30 20:00", {"outcome": "done"})]
        self.run_main(old + DAY)
        self.assertEqual(sorted(self.rows()), ["2026-12-02"])

    def test_read_failure_exits_non_zero(self):
        def broken(since):
            raise RuntimeError("psql: connection refused")
        with redirect_stdout(io.StringIO()):
            self.assertNotEqual(bridge.main([], now=self.NOW, fetch=broken), 0)
        self.assertEqual(self.rows(), {})


if __name__ == "__main__":
    unittest.main()
