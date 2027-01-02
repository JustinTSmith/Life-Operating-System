import json, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import project_status as p

PAGE = "https://app.example.com/p/%032x"


def projects(*names):
    return json.dumps({"results": [{"url": PAGE % i, "Project name": n, "Priority": None} for i, n in enumerate(names, 1)], "has_more": False})


def row(*ids, **over):
    r = {"Project": json.dumps([PAGE % i for i in ids]), "open": 0, "blocked": 0, "overdue": None, "done": 0, "last_done": None,
         "next": None, "needs": None, "need": None}
    r.update(over)
    return r


def tasks(*rows):
    return json.dumps({"results": list(rows), "has_more": False})


def lines(names, *rows):
    return p.render(p.status(projects(*names), tasks(*rows))).split("\n\n")[1:]


class Status(unittest.TestCase):
    def test_an_overdue_task_makes_a_project_stuck_even_if_something_was_finished(self):
        [l] = lines(["Alpha"], row(1, open=3, overdue=1, done=1, last_done="2026-12-22|Ship it", next="1|2026-12-20|Call back"))
        self.assertEqual(l, "🔴 **Alpha:** stuck, 1 overdue. Moved: Ship it. Next: Call back.")

    def test_every_open_task_blocked_is_stuck_but_some_blocked_is_not(self):
        self.assertTrue(lines(["A"], row(1, open=2, blocked=2))[0].startswith("🔴 **A:** stuck, 2 of 2 open tasks blocked."))
        self.assertTrue(lines(["A"], row(1, open=3, blocked=2))[0].startswith("💤 **A:** quiet, nothing finished."))

    def test_a_finished_task_is_on_track_and_the_count_shows_when_there_were_more(self):
        [l] = lines(["A"], row(1, open=4, done=3, last_done="2026-12-22|Ship it", next="2|9999-12-31|Then this", needs=2, need="1|Approve it"))
        self.assertEqual(l, "✅ **A:** on track. Moved: 3 finished, latest Ship it. Next: Then this. Needs you: 2, first Approve it.")

    def test_a_project_with_no_tasks_says_so(self):
        self.assertEqual(lines(["A"]), ["💤 **A:** quiet, no open tasks in Notion."])

    def test_only_listed_projects_appear_once_each_stuck_first(self):
        out = lines(["Quiet", "Stuck", "Good"], row(1, open=1), row(2, open=1, overdue=1), row(3, open=1, done=1, last_done="2026-12-22|x"), row(99, open=5, overdue=5))
        self.assertEqual([l[:1] for l in out], ["🔴", "✅", "💤"])

    def test_a_task_in_two_projects_counts_for_both_and_rows_add_up(self):
        got = p.status(projects("A", "B"), tasks(row(1, open=1, next="3|9999-12-31|Later"), row(1, 2, open=2, next="1|9999-12-31|Now", needs=1, need="2|Me")))
        self.assertEqual([(s["name"], s["open"], s["next"], s["needs"]) for s in got], [("A", 3, "Now", 1), ("B", 2, "Now", 1)])

    def test_a_pipe_in_a_task_name_survives(self):
        self.assertIn("Next: this | that.", lines(["A"], row(1, open=1, next="1|9999-12-31|this | that"))[0])

    def test_ids_match_whether_or_not_the_link_has_dashes_or_a_query(self):
        for tail in ("00000000-0000-0000-0000-000000000001?pvs=4", "Alpha-beta-00000000000000000000000000000001", "00000000000000000000000000000001/"):
            self.assertEqual(p.status(projects("A"), tasks(row(1, open=1, Project=json.dumps(["https://www.example.com/" + tail]))))[0]["open"], 1, tail)

    def test_a_link_without_an_id_is_an_error_not_a_lost_task(self):
        with self.assertRaises(p.NotPulled):
            p.status(projects("A"), tasks(row(1, Project='["https://www.example.com/alpha"]')))

    def test_a_malformed_relation_is_an_error_not_a_lost_task(self):
        with self.assertRaises(p.NotPulled):
            p.status(projects("A"), tasks(row(1, overdue=1, Project="{}")))

    def test_tasks_in_no_project_are_skipped(self):
        self.assertEqual(p.status(projects("A"), tasks(row(1, open=1), row(open=4, Project=None)))[0]["open"], 1)

    def test_a_task_with_no_title_still_counts(self):
        [l] = lines(["A"], row(1, open=2, done=1, needs=1))
        self.assertEqual(l, "✅ **A:** on track. Moved: (untitled). Next: none set. Needs you: 1, first (untitled).")

    def test_a_shortened_name_does_not_end_in_a_doubled_stop(self):
        self.assertNotIn("….", lines(["A"], row(1, open=1, next="1|9999-12-31|" + "t" * 90, needs=1, need="1|" + "u" * 90))[0])

    def test_the_card_shortens_long_names_and_the_full_copy_does_not(self):
        got = p.status(projects("N" * 90), tasks(row(1, open=1, next="1|9999-12-31|" + "t" * 90)))
        self.assertNotIn("t" * 61, p.render(got))
        self.assertIn("N" * 90, p.render(got, full=True))
        self.assertIn("t" * 90, p.render(got, full=True))


class NotPulled(unittest.TestCase):
    def test_missing_cut_off_refused_or_malformed_files_are_not_pulled(self):
        good = projects("A")
        for bad in (None, "", "{}", '{"results": {}}', '{"not_pulled": "refused"}', '{"results": [], "has_more": true}', json.dumps([row(1)] * 100)):
            for pair in ((bad, tasks()), (good, bad)):
                with self.assertRaises(Exception, msg=repr(pair)):
                    p.status(*pair)

    def test_a_row_missing_its_counts_is_an_error_not_a_quiet_project(self):
        with self.assertRaises(KeyError):
            p.status(projects("A"), tasks({"Project": json.dumps([PAGE % 1])}))

    def test_no_projects_in_progress_is_said_plainly(self):
        self.assertIn("none in progress", p.render([]))


class Main(unittest.TestCase):
    def setUp(self):
        numbers = mock.patch.object(p.track_numbers, "section", return_value="NUMBERS")  # never the live sources
        numbers.start()
        self.addCleanup(numbers.stop)
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        self.sent, self.fail = [], set()
        for a in (mock.patch.object(p, "OUT", self.dir), mock.patch.object(p, "CONFIG", self.dir / "c.json"),
                  mock.patch.dict(p.DESKS, {"ea": {"folder": self.dir}}), mock.patch.object(p.subprocess, "run", self.run_)):
            a.start()
            self.addCleanup(a.stop)
        self.day = p.audit_day(p.datetime.now(p.timezone.utc))

    def run_(self, cmd, **kw):
        if cmd[0] in self.fail:
            raise OSError("down")
        self.sent.append(cmd)

    def files(self):
        (self.dir / ("week-projects-notion-%s.json" % self.day)).write_text(projects("Alpha"))
        (self.dir / ("week-project-tasks-notion-%s.json" % self.day)).write_text(tasks(row(1, open=1)))

    def tools(self):
        return [c[0] for c in self.sent]

    def test_no_email_goes_out_until_an_address_is_configured(self):
        self.files()
        self.assertIn("Alpha", p.main())
        self.assertEqual(self.tools(), ["gbrain"])

    def test_email_goes_only_to_the_configured_address_and_once_a_day(self):
        self.files()
        (self.dir / "c.json").write_text('{"project_status_email": "me@example.com"}')
        p.main(), p.main()
        mails = [c for c in self.sent if c[0] == "gog"]
        self.assertEqual(len(mails), 1)
        self.assertEqual(mails[0][mails[0].index("--to") + 1], "me@example.com")

    def test_the_numbers_are_on_the_card_and_in_the_saved_copy(self):
        self.files()
        self.assertTrue(p.main().endswith("\n\nNUMBERS"))
        self.assertTrue((self.dir / ("project-status-%s.md" % self.day)).read_text().endswith("\n\nNUMBERS\n"))

    def test_a_failed_copy_is_named_and_the_section_still_prints(self):
        self.files()
        (self.dir / "c.json").write_text('{"project_status_email": "me@example.com"}')
        self.fail = {"gbrain", "gog"}
        out = p.main()
        self.assertIn("Alpha", out)
        self.assertIn("Copy not saved: Claude, email.", out)

    def test_an_unwritable_folder_is_named_and_the_other_copies_still_go(self):
        self.files()
        with mock.patch.object(p, "OUT", self.dir / "missing"):
            out = p.main()
        self.assertIn("Alpha", out)
        self.assertIn("Copy not saved: file.", out)
        self.assertEqual(self.tools(), ["gbrain"])

    def test_no_email_when_the_once_only_marker_cannot_be_saved(self):
        self.files()
        (self.dir / "c.json").write_text('{"project_status_email": "me@example.com"}')
        with mock.patch.object(p, "OUT", self.dir / "missing"):
            self.assertIn("Copy not saved: file, email.", p.main())
        self.assertEqual(self.tools(), ["gbrain"])

    def test_a_failed_email_is_tried_again_but_one_that_timed_out_is_not(self):
        self.files()
        (self.dir / "c.json").write_text('{"project_status_email": "me@example.com"}')
        self.fail = {"gog"}
        p.main()
        self.fail = set()
        p.main()
        self.assertEqual(self.tools().count("gog"), 1)
        next(self.dir.glob("*.emailed")).unlink()
        with mock.patch.object(p.subprocess, "run", side_effect=p.subprocess.TimeoutExpired("gog", 90)):
            p.main()
        p.main()
        self.assertEqual(self.tools().count("gog"), 1)

    def test_copies_carry_the_date_of_the_audit_not_of_the_run(self):
        self.files()
        with mock.patch.object(p, "audit_day", return_value="2026-12-20"):
            for n in ("week-projects", "week-project-tasks"):
                (self.dir / (n + "-notion-%s.json" % self.day)).rename(self.dir / (n + "-notion-2026-12-20.json"))
            p.main()
        self.assertTrue((self.dir / "project-status-2026-12-20.md").exists())

    def test_dry_run_changes_nothing(self):
        self.files()
        before = sorted(self.dir.iterdir())
        self.assertIn("Alpha", p.main(dry=True))
        self.assertEqual((sorted(self.dir.iterdir()), self.sent), (before, []))

    def test_without_the_audit_files_it_says_not_pulled_and_copies_nothing(self):
        self.assertEqual(p.main(), "📁 **Projects:** not pulled: no file from the Sunday audit\n\nNUMBERS")
        self.assertEqual(self.sent, [])


if __name__ == "__main__":
    unittest.main()
