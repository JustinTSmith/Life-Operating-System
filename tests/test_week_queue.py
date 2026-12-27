import json, sys, tempfile, unittest
from datetime import date, datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import week_queue as q

SUN = datetime(2026, 12, 27, 16, 0, tzinfo=timezone.utc)  # Sunday 09:00 UTC-7
WED = datetime(2026, 12, 30, 16, 0, tzinfo=timezone.utc)

PAGE = "https://app.example.com/p/%032x"
ROWS = {"results": [
    {"Task name": "Send the proposal", "Status": "In progress", "Priority": "High", "Project": json.dumps([PAGE % 9]),
     "date:Due:start": "2026-12-30", "Acceptance Decision": "Not ready", "url": PAGE % 1, "createdTime": "2026-12-17T16:00:00.000Z"},
    {"Task name": "Review the cleanup", "Status": "Not started", "Priority": None, "Project": None,
     "date:Due:start": None, "Acceptance Decision": "Awaiting human acceptance", "url": PAGE % 2, "createdTime": "2026-12-26 16:00:00Z"},  # both forms Notion returns
]}
CARD = {"event": "carded", "card": "c1", "draft": "d1", "kind": "reply", "subject": "Re: next steps", "to": "a@example.com",
        "ts": datetime(2026, 12, 24, 16, 0, tzinfo=timezone.utc).timestamp(), "chat": "1", "desk": "ea", "msg": 1, "fp": "x", "sendable": True, "thread": "t"}
LOOPS = [{"id": "l1", "description": "file the receipts", "status": "open", "due_date": "2026-12-29", "source_date": "2026-12-07"},
         {"id": "l2", "description": "old", "status": "done", "due_date": None, "source_date": "2026-11-01"}]
EVENTS = [{"id": "e1", "summary": "Discovery call", "status": "confirmed", "htmlLink": "https://cal.example.com/e1",
           "start": {"dateTime": "2026-12-29T10:00:00-07:00"}, "end": {"dateTime": "2026-12-29T10:30:00-07:00"}},
          {"id": "e2", "summary": "Away", "status": "confirmed", "start": {"date": "2026-12-30"}, "end": {"date": "2026-12-31"}},
          {"id": "e3", "summary": "Dropped", "status": "cancelled", "start": {"dateTime": "2026-12-31T10:00:00-07:00"}}]


def sources(**over):
    s = {"notion": lambda: q.notion(json.dumps(ROWS), SUN), "send": lambda: q.cards([CARD], SUN),
         "coach": lambda: q.loops(LOOPS, SUN), "calendar": lambda: q.meetings(EVENTS, SUN)}
    s.update(over)
    return s


def boom():
    raise OSError("disk says no")


class TargetWeek(unittest.TestCase):
    def test_a_sunday_plans_the_coming_monday_to_sunday(self):
        self.assertEqual(q.target_week(SUN), (date(2026, 12, 28), date(2027, 1, 3)))

    def test_any_other_day_plans_the_current_week(self):
        self.assertEqual(q.target_week(WED), (date(2026, 12, 28), date(2027, 1, 3)))
        late = datetime(2026, 12, 28, 6, 30, tzinfo=timezone.utc)  # still Sunday evening in UTC-7
        self.assertEqual(q.target_week(late), (date(2026, 12, 28), date(2027, 1, 3)))


class Sources(unittest.TestCase):
    def test_the_notion_rows_come_from_the_sunday_before_the_planned_week(self):
        self.assertEqual(q.audit_day(SUN), "2026-12-27")
        self.assertEqual(q.audit_day(datetime(2026, 12, 30, 20, 0, tzinfo=timezone.utc)), "2026-12-27")
        self.assertEqual(q.audit_day(datetime(2027, 1, 3, 5, 0, tzinfo=timezone.utc)), "2026-12-27")  # still Saturday in the planning zone

    def test_a_malformed_due_date_fails_its_own_source_only(self):
        for bad in (20261228, {"start": "2026-12-28"}, "soon"):
            rows = json.dumps([{"url": "https://example.com/a1", "Task name": "T", "date:Due:start": bad}])
            out = q.build(SUN, sources(notion=lambda: q.notion(rows, SUN)))
            self.assertEqual([p["source"] for p in out["not_pulled"]], ["notion"], bad)
            self.assertEqual({i["source"] for i in out["items"]}, {"send", "coach", "calendar"})

    def test_notion_rows_become_tasks_and_approvals(self):
        task, ok = q.notion(json.dumps(ROWS), SUN)
        self.assertEqual(task, {"id": "notion:%032x" % 1, "source": "notion", "kind": "task", "title": "Send the proposal",
                                "project": PAGE % 9, "due": "2026-12-30", "url": PAGE % 1, "age_days": 10})
        self.assertEqual((ok["kind"], ok["project"], ok["due"], ok["age_days"]), ("approval", None, None, 1))

    def test_notion_accepts_a_bare_list_and_a_project_list(self):
        rows = [dict(ROWS["results"][0], Project=[PAGE % 9])]
        self.assertEqual(q.notion(json.dumps(rows), SUN)[0]["project"], PAGE % 9)

    def test_notion_missing_or_refused_is_an_error_not_an_empty_list(self):
        with self.assertRaisesRegex(q.NotPulled, "no file from the Sunday audit"):
            q.notion(None, SUN)
        with self.assertRaisesRegex(q.NotPulled, "query refused"):
            q.notion(json.dumps({"not_pulled": "query refused"}), SUN)
        with self.assertRaises(ValueError):
            q.notion("not json", SUN)

    def test_only_undecided_cards_wait(self):
        self.assertEqual(q.cards([CARD], SUN), [{"id": "card:c1", "source": "send", "kind": "approval", "title": "Re: next steps",
                                                 "project": None, "due": None, "url": None, "age_days": 3}])
        sent = [CARD, {"event": "sent", "card": "c1", "ts": CARD["ts"] + 60}]
        self.assertEqual(q.cards(sent, SUN), [])

    def test_only_open_loops(self):
        self.assertEqual(q.loops(LOOPS, SUN), [{"id": "loop:l1", "source": "coach", "kind": "loop", "title": "file the receipts",
                                                "project": None, "due": "2026-12-29", "url": None, "age_days": 20}])

    def test_a_loop_due_more_than_14_days_out_waits_for_a_later_week(self):
        far = [dict(LOOPS[0], id="l3", due_date="2027-01-11"), dict(LOOPS[0], id="l4", due_date="2027-01-10"), dict(LOOPS[0], id="l5", due_date=None)]
        self.assertEqual([i["id"] for i in q.loops(far, SUN)], ["loop:l4", "loop:l5"])
        self.assertEqual(len(q.loops([dict(LOOPS[0], due_date="2027-01-10T09:00:00-07:00")], SUN)), 1)  # a time on the last day still counts
        with self.assertRaises(ValueError):  # not a date: the source fails, the loop is not quietly dropped
            q.loops([dict(LOOPS[0], due_date="soon")], SUN)
        with self.assertRaises(ValueError):
            q.loops([dict(LOOPS[0], type="deferred", due_date="soon")], SUN)

    def test_a_meeting_is_dated_in_the_planning_zone(self):
        late = [{"id": "e4", "summary": "Late call", "start": {"dateTime": "2026-12-30T02:00:00Z"}}]
        self.assertEqual(q.meetings(late, SUN)[0]["due"], "2026-12-29")

    def test_no_calendars_named_is_not_pulled_rather_than_the_default_calendar(self):
        for config in (None, "{}", '{"meeting_calendars": []}', '{"meeting_calendars": "Work"}', '{"meeting_calendars": ["A", " "]}', '{"meeting_calendars": [1]}'):
            with self.assertRaisesRegex(q.NotPulled, "no meeting calendars configured"):
                q.calendars(config)
        self.assertEqual(q.calendars('{"meeting_calendars": ["A", "B"]}'), ["--cal", "A", "--cal", "B"])

    def test_a_meeting_that_has_ended_needs_no_prep(self):
        on = lambda id, start, end: {"id": id, "start": {"dateTime": start}, "end": {"dateTime": end}}
        week = [on("over", "2026-12-29T10:00:00-07:00", "2026-12-29T10:30:00-07:00"), on("running", "2026-12-30T08:30:00-07:00", "2026-12-30T09:30:00-07:00"),
                on("ahead", "2026-12-31T10:00:00-07:00", "2026-12-31T10:30:00-07:00"), {"id": "no-end", "start": {"dateTime": "2026-12-28T10:00:00-07:00"}}]
        self.assertEqual([i["id"] for i in q.meetings(week, WED)], ["meeting:running", "meeting:ahead"])

    def test_a_cut_off_coach_answer_is_not_pulled(self):
        self.assertEqual([i["id"] for i in q.snapshot({"count": 2, "items": LOOPS}, SUN)], ["loop:l1"])
        with self.assertRaisesRegex(q.NotPulled, "2 of 201 loops"):
            q.snapshot({"count": 201, "items": LOOPS}, SUN)

    def test_a_deferred_loop_sleeps_until_its_date_as_in_the_coach(self):
        later = lambda id, due: dict(LOOPS[0], id=id, type="deferred", due_date=due)
        got = q.loops([later("someday", None), later("next-week", "2026-12-30"), later("today", "2026-12-27"), later("past", "2026-12-20"),
                       dict(LOOPS[0], id="stopped", status="dropped")], SUN)
        self.assertEqual([i["id"] for i in got], ["loop:today", "loop:past"])

    def test_focus_time_and_out_of_office_are_not_meetings(self):
        typed = lambda t: dict(EVENTS[0], id=t, eventType=t)
        got = q.meetings([typed("focusTime"), typed("outOfOffice"), typed("workingLocation"), typed("default")], SUN)
        self.assertEqual([i["id"] for i in got], ["meeting:default"])

    def test_a_meeting_that_starts_outside_the_planned_week_is_left_out(self):
        on = lambda id, start, end: {"id": id, "start": {"dateTime": start}, "end": {"dateTime": end}}
        got = q.meetings([on("sunday-night", "2026-12-27T23:00:00-07:00", "2026-12-28T01:00:00-07:00"), on("monday", "2026-12-28T09:00:00-07:00", "2026-12-28T10:00:00-07:00"),
                          on("next-monday", "2027-01-04T09:00:00-07:00", "2027-01-04T10:00:00-07:00")], SUN)
        self.assertEqual([i["id"] for i in got], ["meeting:monday"])

    def test_a_cancelled_event_with_no_start_does_not_cost_the_other_meetings(self):
        self.assertEqual([i["id"] for i in q.meetings([{"id": "gone", "status": "cancelled"}, EVENTS[0]], SUN)], ["meeting:e1"])

    def test_a_notion_answer_that_was_cut_off_is_not_pulled(self):
        with self.assertRaisesRegex(q.NotPulled, "more rows than the audit saved"):
            q.notion(json.dumps(dict(ROWS, has_more=True)), SUN)
        with self.assertRaisesRegex(q.NotPulled, "more rows than the audit saved"):
            q.notion(json.dumps([dict(ROWS["results"][0], url=PAGE % n) for n in range(q.NOTION_LIMIT)]), SUN)
        self.assertEqual(len(q.notion(json.dumps(dict(ROWS, has_more=False)), SUN)), 2)

    def test_a_calendar_row_with_no_start_is_not_pulled(self):
        for bad in ([{}], [{"id": "x", "start": {}}]):
            with self.assertRaises(KeyError):
                q.meetings(bad, SUN)

    def test_a_declined_invitation_needs_no_prep(self):
        invite = lambda id, mine, theirs: dict(EVENTS[0], id=id, attendees=[{"email": "me@example.com", "self": True, "responseStatus": mine},
                                                                             {"email": "them@example.com", "responseStatus": theirs}])
        got = q.meetings([invite("no", "declined", "accepted"), invite("yes", "accepted", "declined"), invite("maybe", "needsAction", "accepted")], SUN)
        self.assertEqual([i["id"] for i in got], ["meeting:yes", "meeting:maybe"])

    def test_an_answer_that_is_not_a_list_is_not_pulled_and_an_empty_list_is_zero(self):
        for pull in (lambda: q.notion('{"results": {}}', SUN), lambda: q.notion("{}", SUN), lambda: q.loops({}, SUN), lambda: q.meetings({}, SUN)):
            with self.assertRaises((q.NotPulled, KeyError)):
                pull()
        self.assertEqual([q.notion('{"results": []}', SUN), q.notion("[]", SUN), q.loops([], SUN), q.meetings([], SUN)], [[], [], [], []])

    def test_a_missing_send_ledger_is_not_pulled_and_an_empty_one_is_zero(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(q.NotPulled, "no send ledger"):
                q.ledger(Path(d))
            (Path(d) / "ledger.jsonl").write_text("")
            self.assertEqual(q.ledger(Path(d)), [])
            (Path(d) / "ledger.jsonl").write_text(json.dumps(CARD) + "\n")
            self.assertEqual([i["id"] for i in q.cards(q.ledger(Path(d)), SUN)], ["card:c1"])

    def test_meetings_skip_all_day_and_cancelled(self):
        self.assertEqual(q.meetings(EVENTS, SUN), [{"id": "meeting:e1", "source": "calendar", "kind": "prep", "title": "Prep: Discovery call",
                                               "project": None, "due": "2026-12-29", "url": "https://cal.example.com/e1", "age_days": None}])


class Build(unittest.TestCase):
    def test_merges_every_source_in_due_then_age_order(self):
        out = q.build(SUN, sources())
        self.assertEqual(out["week"], {"monday": "2026-12-28", "sunday": "2027-01-03"})
        self.assertEqual([i["id"] for i in out["items"]],
                         ["loop:l1", "meeting:e1", "notion:%032x" % 1, "card:c1", "notion:%032x" % 2])  # dated first, then oldest
        self.assertEqual(out["counts"], {"task": 1, "approval": 2, "prep": 1, "loop": 1})
        self.assertEqual(out["not_pulled"], [])

    def test_a_time_on_the_due_date_does_not_jump_the_age_order(self):
        timed = [dict(LOOPS[0], id="old", due_date="2026-12-29T09:00:00-07:00", source_date="2026-11-01"), dict(LOOPS[0], id="new", due_date="2026-12-29", source_date="2026-12-26")]
        out = q.build(SUN, {"coach": lambda: q.loops(timed, SUN)})
        self.assertEqual([i["id"] for i in out["items"]], ["loop:old", "loop:new"])

    def test_the_same_id_is_listed_once(self):
        twice = lambda: q.loops(LOOPS + LOOPS, SUN)
        self.assertEqual(q.build(SUN, sources(coach=twice))["counts"]["loop"], 1)

    def test_each_source_can_fail_alone(self):
        for name in ("notion", "send", "coach", "calendar"):
            out = q.build(SUN, sources(**{name: boom}))
            self.assertEqual(out["not_pulled"], [{"source": name, "reason": "OSError: disk says no"}], name)
            self.assertEqual(len({i["source"] for i in out["items"]}), 3, name)

    def test_a_malformed_row_fails_its_own_source_only(self):
        out = q.build(SUN, sources(notion=lambda: q.notion('{"results": [null]}', SUN), coach=lambda: q.loops([{"id": "x"}], SUN)))
        self.assertEqual([p["source"] for p in out["not_pulled"]], ["notion", "coach"])
        self.assertEqual({i["source"] for i in out["items"]}, {"send", "calendar"})

    def test_any_error_in_a_source_stays_in_that_source(self):
        out = q.build(SUN, sources(send=lambda: q.cards([dict(CARD, ts=1e20)], SUN)))
        self.assertEqual([p["source"] for p in out["not_pulled"]], ["send"])
        self.assertEqual({i["source"] for i in out["items"]}, {"notion", "coach", "calendar"})

    def test_a_source_that_was_not_pulled_is_never_a_zero(self):
        out = q.build(SUN, sources(notion=lambda: q.notion(None, SUN)))
        self.assertEqual(q.line(out), "Needs you this week: 1 approval, 1 meeting to prep, 1 open loop. Not pulled: notion.")

    def test_the_line_has_counts_only(self):
        text = q.line(q.build(SUN, sources()))
        self.assertEqual(text, "Needs you this week: 1 task, 2 approvals, 1 meeting to prep, 1 open loop.")
        for private in ("proposal", "next steps", "example.com", "Discovery", "receipts"):
            self.assertNotIn(private, text)

    def test_an_empty_week_says_so(self):
        none = {k: (lambda: []) for k in ("notion", "send", "coach", "calendar")}
        self.assertEqual(q.line(q.build(SUN, none)), "Needs you this week: nothing listed.")


if __name__ == "__main__":
    unittest.main()
