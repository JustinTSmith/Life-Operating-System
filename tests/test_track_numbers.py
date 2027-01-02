import json, sqlite3, sys, tempfile, unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import project_status as p
import track_numbers as t

SUN = datetime(2026, 12, 27, 16, 0, tzinfo=timezone.utc)  # Sunday 09:00 UTC-7: the week is Dec 20 to Dec 26
GOALS = {"buyers": "buyer-calls", "lights_out": "lights-out"}


def at(day, hour=12):
    return datetime(2026, 12, day, hour, tzinfo=t.TZ).timestamp()


def card(n, ts, draft=None):
    return {"event": "carded", "card": "c%s" % n, "draft": draft or "d%s" % n, "kind": "reply", "ts": ts}


def event(kind, n, ts):
    return {"event": kind, "card": "c%s" % n, "ts": ts}


def entry(project, minutes, billable):
    return {"project": project, "minutes": minutes, "billable": billable}


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def db(self, *rows):
        f = self.dir / "operator.db"
        c = sqlite3.connect(f)
        c.execute("CREATE TABLE goal_checkins (goal_id TEXT, date TEXT, value REAL)")
        c.executemany("INSERT INTO goal_checkins VALUES (?, ?, ?)", rows)
        c.commit()
        c.close()
        return f

    def queue(self, day="2026-12-27", monday="2026-12-28", not_pulled=(), **counts):
        (self.dir / ("week-queue-%s.json" % day)).write_text(json.dumps({"week": {"monday": monday}, "not_pulled": list(not_pulled), "counts": counts}))


class Week(unittest.TestCase):
    def test_seven_full_days_ending_the_day_before_the_audit(self):
        self.assertEqual(t.week(SUN), ("2026-12-20", "2026-12-26"))

    def test_a_late_run_covers_the_same_week(self):
        self.assertEqual(t.week(SUN + timedelta(days=3)), ("2026-12-20", "2026-12-26"))

    def test_weeks_meet_without_a_gap_or_an_overlap(self):
        self.assertEqual(t.week(SUN + timedelta(days=7))[0], "2026-12-27")


class Checkins(Base):
    def test_buyers_counts_this_weeks_checkins_for_that_goal_only(self):
        f = self.db(("buyer-calls", "2026-12-20", 1), ("buyer-calls", "2026-12-26", 1), ("buyer-calls", "2026-12-19", 1),
                    ("buyer-calls", "2026-12-27", 1), ("other", "2026-12-22", 1))
        self.assertEqual(t.buyers(SUN, GOALS, f), "2 logged")

    def test_a_checkin_of_zero_is_not_a_conversation(self):
        db = self.db(("buyer-calls", "2026-12-21", 0), ("buyer-calls", "2026-12-22", 1))
        self.assertEqual(t.buyers(SUN, GOALS, db), "1 logged")

    def test_no_checkins_is_not_logged_never_zero(self):
        for pull in (t.buyers, t.lights_out):
            with self.assertRaises(t.NotLogged):
                pull(SUN, GOALS, self.dir / "x.db" if pull is t.lights_out else self.db())

    def test_a_goal_without_an_id_is_not_logged(self):
        with self.assertRaises(t.NotLogged):
            t.buyers(SUN, {}, self.db(("buyer-calls", "2026-12-22", 1)))

    def test_lights_out_counts_nights_once_and_says_how_many_were_logged(self):
        f = self.db(("lights-out", "2026-12-21", 1), ("lights-out", "2026-12-21", 1), ("lights-out", "2026-12-22", 0), ("lights-out", "2026-12-23", None))
        self.assertEqual(t.lights_out(SUN, GOALS, f), "1 of 2 nights logged")

    def test_a_corrected_night_uses_the_last_checkin(self):
        f = self.db(("lights-out", "2026-12-21", 1), ("lights-out", "2026-12-21", 0))
        self.assertEqual(t.lights_out(SUN, GOALS, f), "0 of 1 night logged")

    def test_reading_never_creates_the_database(self):
        with self.assertRaises(t.NotLogged):
            t.buyers(SUN, GOALS, self.dir / "none.db")
        self.assertFalse((self.dir / "none.db").exists())


class Hours(unittest.TestCase):
    LOG = {"from": "2026-12-20", "to": "2026-12-26", "entries": [entry("Alpha", 90, True), entry("Alpha", 30, True), entry("Beta", 45, True),
           entry("Admin", 60, False), entry("Gamma", 60, False), entry(None, 15, True)]}

    def test_billable_hours_by_engagement_most_first_with_unassigned_named(self):
        self.assertEqual(t.engagements(self.LOG), "Alpha 2h, Beta 0.75h, unassigned 0.25h")

    def test_hours_are_rounded(self):
        self.assertEqual(t.admin({"entries": [entry("Admin", 20, False)]}), "0.33h")
        self.assertEqual(t.admin({"entries": [entry("Admin", 100, False)]}), "1.67h")

    def test_admin_hours(self):
        self.assertEqual(t.admin(self.LOG), "1h")

    def test_nothing_of_that_kind_is_not_logged(self):
        for pull in (t.engagements, t.admin):
            with self.assertRaises(t.NotLogged):
                pull({"entries": [entry("Gamma", 60, False)]})


class Decisions(unittest.TestCase):
    def test_within_a_day_counts_late_and_undecided_do_not(self):
        events = [card(1, at(21)), event("sent", 1, at(21, 15)), card(2, at(21)), event("declined", 2, at(23)), card(3, at(22))]
        self.assertEqual(t.decisions(events, SUN), "1 of 3 email drafts within 24 hours")

    def test_a_reshown_draft_is_one_decision_timed_from_the_first_card(self):
        events = [card(1, at(21), "d"), card(2, at(23), "d"), event("sent", 2, at(23, 13))]
        self.assertEqual(t.decisions(events, SUN), "0 of 1 email draft within 24 hours")

    def test_a_changed_draft_is_still_waiting_on_him(self):
        events = [card(1, at(21), "d"), event("edited", 1, at(21, 14)), card(2, at(21, 14), "d")]
        self.assertEqual(t.decisions(events, SUN), "0 of 1 email draft within 24 hours")
        self.assertEqual(t.decisions(events + [event("sent", 2, at(25))], SUN), "0 of 1 email draft within 24 hours")
        self.assertEqual(t.decisions(events + [event("sent", 2, at(21, 20))], SUN), "1 of 1 email draft within 24 hours")

    def test_a_changed_draft_that_left_gmails_list_is_left_out(self):
        with self.assertRaises(t.NotLogged):
            t.decisions([card(1, at(21), "d"), event("edited", 1, at(21, 14)), card(2, at(21, 14), "d"), event("missing", 2, at(21, 15))], SUN)

    def test_the_limit_is_24_hours(self):
        self.assertEqual(t.decisions([card(1, at(21)), event("sent", 1, at(22, 12))], SUN), "1 of 1 email draft within 24 hours")
        self.assertEqual(t.decisions([card(1, at(21)), event("sent", 1, at(22, 13))], SUN), "0 of 1 email draft within 24 hours")

    def test_a_draft_counts_in_the_week_its_day_ran_out(self):
        events = [card(1, at(26)), card(2, at(19)), event("sent", 2, at(19, 13))]  # the first runs out on Dec 27
        self.assertEqual(t.decisions(events, SUN), "1 of 1 email draft within 24 hours")
        self.assertEqual(t.decisions(events, SUN + timedelta(days=7)), "0 of 1 email draft within 24 hours")

    def test_question_cards_and_missing_drafts_are_left_out(self):
        with self.assertRaises(t.NotLogged):
            t.decisions([card(1, at(21), t.auto_send.QUESTION), card(2, at(21)), event("missing", 2, at(22))], SUN)


class Waiting(Base):
    def test_the_total_of_this_weeks_queue(self):
        self.queue(task=21, approval=3, prep=2, loop=0)
        self.assertEqual(t.waiting(SUN, self.dir), "26")

    def test_a_missing_source_makes_it_at_least(self):
        self.queue(task=2, not_pulled=[{"source": "notion"}])
        self.assertEqual(t.waiting(SUN, self.dir), "at least 2")

    def test_nothing_read_is_an_error_never_at_least_zero(self):
        self.queue(task=0, not_pulled=[{"source": "notion"}])
        with self.assertRaises(t.NotPulled):
            t.waiting(SUN, self.dir)

    def test_another_weeks_queue_is_not_used(self):
        self.queue(day="2026-12-20", monday="2026-12-21", task=9)
        with self.assertRaises(t.NotLogged):
            t.waiting(SUN, self.dir)


class Section(Base):
    def lines(self, **over):
        pulls = {k: (lambda: "1") for k, _ in t.LINES}
        pulls.update(over)
        return t.render(pulls).split("\n")

    def test_six_lines_under_one_heading(self):
        self.assertEqual(len(self.lines()), 7)

    def test_a_failing_source_costs_only_its_line(self):
        def none(): raise t.NotLogged()
        def boom(): raise OSError("private detail")
        out = "\n".join(self.lines(admin=none, buyers=boom))
        self.assertIn("Admin hours:** not logged", out)
        self.assertIn("Buyer conversations:** not pulled: OSError", out)
        self.assertNotIn("private detail", out)
        self.assertEqual(out.count(":** 1"), 4)

    def test_each_line_reads_its_own_source(self):
        db = self.db(("buyer-calls", "2026-12-21", 1), ("buyer-calls", "2026-12-22", 1), ("lights-out", "2026-12-21", 1),
                     ("lights-out", "2026-12-22", 0), ("lights-out", "2026-12-23", 1))
        self.queue(task=7)
        config = self.dir / "c.json"
        config.write_text(json.dumps({"track_goals": GOALS}))
        log = {"from": "2026-12-20", "to": "2026-12-26", "entries": [entry("Alpha", 90, True), entry("Admin", 60, False)]}
        real = {"buyers": t.buyers, "lights_out": t.lights_out, "waiting": t.waiting}
        with mock.patch.multiple(t, CONFIG=config, time_log=lambda now: log, ledger=lambda: [card(1, at(21)), event("sent", 1, at(21, 15))],
                                 buyers=lambda n, g: real["buyers"](n, g, db), lights_out=lambda n, g: real["lights_out"](n, g, db),
                                 waiting=lambda n: real["waiting"](n, self.dir)):
            out = t.section(SUN)
        self.assertEqual(out.split("\n"), ["🔢 **Numbers, last 7 days**", "**Buyer conversations:** 2 logged", "**Hours per engagement:** Alpha 1.5h",
                         "**Decisions on time:** 1 of 1 email draft within 24 hours", "**Admin hours:** 1h",
                         "**Lights out by 10pm:** 2 of 3 nights logged", "**Waiting on you:** 7"])

    def test_no_time_log_command_is_not_logged(self):
        with mock.patch.object(t, "TIME_LOG", self.dir / "none"), self.assertRaises(t.NotLogged):
            t.time_log(SUN)

    def test_a_time_log_for_other_days_is_refused(self):
        done = mock.Mock(stdout=json.dumps({"from": "2026-12-21", "to": "2026-12-27", "entries": []}))
        with mock.patch.object(t, "TIME_LOG", self.dir), mock.patch.object(t.subprocess, "run", return_value=done), self.assertRaises(ValueError):
            t.time_log(SUN)


class InTheReview(unittest.TestCase):
    def test_the_numbers_follow_the_projects_even_when_those_were_not_pulled(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(p.DESKS["ea"], folder=Path(d)), mock.patch.object(p.track_numbers, "section", return_value="NUMBERS"):
            out = p.main(dry=True)
        self.assertTrue(out.startswith("📁 **Projects:** not pulled"))
        self.assertTrue(out.endswith("\n\nNUMBERS"))


if __name__ == "__main__":
    unittest.main()
