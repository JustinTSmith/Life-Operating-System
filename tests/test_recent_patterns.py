import sys, tempfile, unittest
from datetime import datetime, timedelta
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from memory import store


def ago(n):
    return (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")


class RecentPatterns(unittest.TestCase):
    def setUp(self):
        self.old = store.DB_DIR, store.DB_PATH
        store.DB_DIR = tempfile.mkdtemp()
        store.DB_PATH = store.DB_DIR + "/operator.db"

    def tearDown(self):
        store.DB_DIR, store.DB_PATH = self.old

    def test_old_check_ins_are_not_this_week(self):
        for n in range(19, 27):
            store.save_reflection({"date": ago(n), "energy": 3})
        p = store.analyze_patterns(7)
        self.assertFalse(p["has_data"])
        self.assertIsNone(p["avg_energy"])
        mode = store.determine_mode(p)
        self.assertEqual(mode["mode"], "RECOVERY")
        self.assertIn("No check-ins in the last 7 days", mode["reason"])

    def test_window_is_seven_calendar_days_including_today(self):
        for n, energy in ((-1, 1), (0, 8), (6, 6), (7, 1)):  # -1: a mistyped future date
            store.save_reflection({"date": ago(n), "energy": energy})
        self.assertEqual(store.analyze_patterns(7)["avg_energy"], 7.0)

    def test_days_without_an_energy_score_are_said_plainly(self):
        store.save_reflection({"date": ago(1), "food_compliance": 6})
        reason = store.determine_mode(store.analyze_patterns(7))["reason"]
        self.assertNotIn("None", reason)
        self.assertIn("No energy score in the last 7 days", reason)


if __name__ == "__main__":
    unittest.main()
