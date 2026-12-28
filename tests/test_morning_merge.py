import json, sys, tempfile, unittest
from datetime import datetime, timezone
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import morning_merge as m

NOW = datetime(2026, 12, 23, 13, 40, tzinfo=timezone.utc)  # 06:40 UTC-7
LIFE = """[2026-12-22 05:45:00] start
[2026-12-22 05:45:50] exit=0
⚡ OPERATOR BRIEFING — Tuesday, December 22
🎯 **THE ONE THING**
yesterday's thing
[2026-12-23 05:45:00] start
[2026-12-23 05:45:51] exit=0
⚡ OPERATOR BRIEFING — Wednesday, December 23
Mode: **RECOVERY** — keep it light.

🎯 **THE ONE THING**
Rest before the flight.

📌 **SUPPORT TASKS**
- not wanted

💪 **TRAINING**
Easy walk.
"""
EA = "**🎯 Decisions**\n1 - Pick a pool\n\nSources: Gmail ✓, Notion ✓\n---\nprivate run notes"
COS = "**🧭 Chief of Staff — Wed 23 Dec**\n\n**🔥 Today**\n1 - Call the client\n\n**🌙 Overnight**\n2 - Memo written → read it\n\nAgents: none\nFull brief: page by the cloud brief\nSources: Notion ✓ · GitHub ✗ (401, parked) · model x\n---\nnotes"


EVENTS = [{"type": "energy", "at": "2026-12-20T15:00:00+00:00", "payload": {"value": 6}, "action_text": None}]
COACH = {"events": EVENTS, "one": "", "loops": [{"status": "done", "description": "old"}]}


class Merge(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.p = {"life": d / "life.log", "ea": d / "ea-brief-2026-12-23.md", "cos": d / "cos-brief-2026-12-23.md",
                  "overnight": d / "cos-overnight-2026-12-22.md"}
        for k, t in (("life", LIFE), ("ea", EA), ("cos", COS)):
            self.p[k].write_text(t)

    def test_three_labelled_sections_in_order_without_run_notes(self):
        t, missing = m.build(self.p, NOW, lambda now: COACH)
        self.assertEqual(missing, [])
        self.assertLess(t.index("LIFEOS"), t.index("EXECUTIVE ASSISTANT"))
        self.assertLess(t.index("EXECUTIVE ASSISTANT"), t.index("CHIEF OF STAFF"))
        for want in ("Rest before the flight.", "Easy walk.", "1 - Pick a pool", "1 - Call the client"):
            self.assertIn(want, t)
        for no in ("not wanted", "yesterday's thing", "run notes", "Full brief", "🧭 Chief of Staff — Wed"):
            self.assertNotIn(no, t)

    def test_only_failing_sources_are_named(self):
        t, _ = m.build(self.p, NOW, lambda now: COACH)
        self.assertIn("GitHub ✗ (401, parked)", t)
        self.assertNotIn("Gmail ✓", t)

    def test_missing_or_stale_input_is_flagged_not_hidden(self):
        self.p["ea"].unlink()
        self.p["life"].write_text(LIFE.split("[2026-12-23")[0])  # only yesterday's run
        t, missing = m.build(self.p, NOW, lambda now: COACH)
        self.assertEqual(missing, ["life", "ea"])
        self.assertEqual(t.count("⚠️ No update"), 2)
        self.assertNotIn("yesterday's thing", t)

    def test_failed_life_run_is_missing(self):
        self.p["life"].write_text("[2026-12-23 05:45:00] start\n[2026-12-23 06:00:00] exit=124\n")
        self.assertEqual(m.build(self.p, NOW, lambda now: COACH)[1], ["life"])

    def test_overnight_is_its_own_section_and_keeps_its_numbers(self):
        t, _ = m.build(self.p, NOW, lambda now: COACH)
        self.assertEqual(t.count("Overnight") + t.count("OVERNIGHT"), 1)
        self.assertLess(t.index("🌙 OVERNIGHT"), t.index("2 - Memo written"))
        self.assertLess(t.index("2 - Memo written"), t.index("EXECUTIVE ASSISTANT"))
        self.assertIn("Agents: none", t[t.index("CHIEF OF STAFF"):])

    def test_overnight_without_a_block_reads_the_archive_or_says_it_failed(self):
        self.p["cos"].write_text("**🔥 Today**\n1 - Call the client\n---\n")
        self.assertIn("⚠️ No report", m.build(self.p, NOW, lambda now: COACH)[0])
        self.p["overnight"].write_text("Nothing suitable tonight.\n---\nprivate notes")
        t, _ = m.build(self.p, NOW, lambda now: COACH)
        self.assertIn("Nothing suitable tonight.", t)
        self.assertNotIn("private notes", t)

    def test_every_brief_reads_the_night_before_including_sunday_night(self):
        monday = datetime(2026, 12, 21, 14, 1, tzinfo=timezone.utc)
        self.assertEqual(m.paths(monday)["overnight"].name, "cos-overnight-2026-12-20.md")
        self.assertEqual(m.paths(NOW)["overnight"].name, "cos-overnight-2026-12-22.md")

    def test_coach_shows_last_check_in_and_only_open_loops(self):
        t = m.coach(COACH, NOW)
        for want in ("Not set yet.", "Sun 20 Dec (3 days ago), energy 6/10", "No evening check-in last night.", "None open."):
            self.assertIn(want, t)
        close = {"type": "evening_closed", "at": "2026-12-23T04:00:00+00:00", "payload": {"sleep": 7, "food": 5, "outcome": "done"}, "action_text": "Walk"}
        t = m.coach({"events": EVENTS + [close], "one": "Write it", "loops": [{"status": "open", "description": "Call the bank", "due_date": "2026-12-24"}]}, NOW)
        for want in ("Write it", "yesterday", "sleep 7/10, food 5/10", "• Call the bank (due 2026-12-24)"):
            self.assertIn(want, t)
        self.assertNotIn("No evening check-in", t)

    def test_three_missed_mornings_put_one_line_under_the_title(self):
        quiet = dict(COACH, events=[dict(EVENTS[0], at="2026-12-19T15:00:00+00:00")])  # 20th, 21st and 22nd missed; the 23rd isn't due yet
        lines = m.build(self.p, NOW, lambda now: quiet)[0].split("\n")
        self.assertEqual(lines[:2], ["**☀️ Morning brief — Wed 23 Dec**",
                                     "🤝 Morning check-ins unanswered for 3 days. One reply restarts them."])

    def test_two_missed_mornings_add_no_line(self):
        self.assertIsNone(m.quiet(COACH, NOW))
        self.assertNotIn("unanswered", m.build(self.p, NOW, lambda now: COACH)[0])

    def test_only_an_energy_reading_counts_as_an_answer(self):
        later = {"type": "action_set", "at": "2026-12-22T15:00:00+00:00", "payload": {}, "action_text": "x"}
        self.assertIn("for 3 days", m.quiet(dict(COACH, events=[dict(EVENTS[0], at="2026-12-19T15:00:00+00:00"), later]), NOW))

    def test_no_answer_in_the_window_is_said_as_such(self):
        self.assertEqual(m.quiet(dict(COACH, events=[]), NOW), "🤝 No morning check-in answered in the last 60 days.")

    def test_coach_never_answered(self):
        self.assertIn("No check-in answered in the last 60 days.", m.coach({"events": [], "one": "", "loops": []}, NOW))

    def test_damaged_coach_records_are_said_and_keep_the_brief(self):
        for bad in (dict(COACH, loops=[{"description": "no status"}]), dict(COACH, events=[{"type": "energy", "at": "not a date", "payload": {}}])):
            t, missing = m.build(self.p, NOW, lambda now: bad)
            self.assertIn("⚠️ Couldn't read the coach's records.", t)
            self.assertIn("1 - Pick a pool", t)
            self.assertNotIn("unanswered", t)

    def test_failed_coach_lookup_is_said_and_keeps_the_brief(self):
        def broken(now):
            raise OSError("no database")
        t, missing = m.build(self.p, NOW, broken)
        self.assertIn("⚠️ Couldn't read the coach's records.", t)
        self.assertIn("1 - Pick a pool", t)
        self.assertEqual(missing, [])

    def test_blank_line_after_every_heading_and_wider_gap_between_sections(self):
        lines = m.build(self.p, NOW, lambda now: COACH)[0].split("\n")
        heads = [i for i, l in enumerate(lines) if m.HEADING.match(l)]
        self.assertGreaterEqual(len(heads), 10)
        for i in heads:
            self.assertEqual(lines[i + 1], "", lines[i])
        for i in (i for i in heads if "━━" in lines[i]):
            self.assertEqual(lines[i - 3:i], ["", m.GAP, ""])
        self.assertFalse(m.HEADING.match("• **2:00 PM** call"))
        self.assertFalse(m.HEADING.match("Mode: **RECOVERY** today"))

    def send_all(self, broken=()):
        sent = []
        def buttons(stem, split, desk, send):
            if stem in broken:
                raise SystemExit("send failed")
            sent.append((stem, split))
            self.posted.append((stem, desk["chat"], send))
            return "sent"
        self.posted = []
        old = m.build, m.send_message, m.buttons, m.chat_for, m.paths
        m.build = lambda files, now: ("the brief", [])
        m.send_message = lambda chat, text, pres, silent=True: sent.append(text) or setattr(self, "map_first", any(self.p["ea"].parent.glob("brief-codes-*.json")))
        m.buttons, m.chat_for, m.paths = buttons, lambda a: a + "-chat", lambda now: self.p
        try:
            m.main()
        except SystemExit as e:
            sent.append("exit: %s" % e)
        finally:
            m.build, m.send_message, m.buttons, m.chat_for, m.paths = old
        return sent

    def test_both_desks_buttons_go_to_the_one_brief_chat(self):
        self.send_all()
        self.assertEqual([(s, c) for s, c, _ in self.posted], [("ea-brief", "ea-chat"), ("cos-brief", "ea-chat")])

    def test_button_labels_carry_the_items_code(self):
        sent = self.send_all()
        send = dict((s, f) for s, _, f in self.posted)
        one = lambda key: {"blocks": [{"type": "buttons", "buttons": [{"label": "Do this", "value": "do " + key}]}]}
        send["cos-brief"]("ea-chat", "1. Read the memo", one("cos-brief-2026-12-23#overnight-2"))
        send["ea-brief"]("ea-chat", "1. Pick a pool", one("ea-brief-2026-12-23#decisions-1"))
        send["ea-brief"]("ea-chat", "Tap to act on this morning's EA brief:", {"blocks": []})
        self.assertEqual(sent[-3:], ["C2. Read the memo", "E1. Pick a pool", "Tap to act on this morning's EA brief:"])

    def test_the_code_map_is_saved_for_the_agent_that_answers(self):
        self.send_all()
        saved = json.loads(next(self.p["ea"].parent.glob("brief-codes-*.json")).read_text())  # named for the day it runs
        self.assertTrue(self.map_first)  # a reply can land while buttons are still posting
        self.assertEqual(saved, {"E1": "ea-brief-2026-12-23#decisions-1", "C1": "cos-brief-2026-12-23#today-1",
                                 "C2": "cos-brief-2026-12-23#overnight-2"})

    def test_every_item_has_a_code_unique_across_desks(self):
        self.p["ea"].write_text("**🎯 Decisions**\n1 - Pick a pool\n\n**🔁 Open loops**\n1 - Chase Sam\n---\nnotes\n1 - not an item")
        t, _ = m.build(self.p, NOW, lambda now: COACH)
        for line in ("E1 - Pick a pool", "E2 - Chase Sam", "C1 - Call the client", "C2 - Memo written"):
            self.assertIn("\n" + line, t)
        self.assertNotRegex(t, r"(?m)^\d+ - ")
        self.assertEqual(m.coded(self.p["ea"].read_text(), "ea-brief-2026-12-23", "E")[1],
                         {"E1": "ea-brief-2026-12-23#decisions-1", "E2": "ea-brief-2026-12-23#open-loops-1"})

    def test_a_hint_names_its_own_item_when_numbering_restarts(self):
        text, keys = m.coded('**A**\n1 - One (reply "do 1")\n\n**B**\n1 - Two (reply "do 1")\n---\nn', "ea-brief-x", "E")
        self.assertIn('E2 - Two (reply "do E2")', text)
        self.assertEqual(keys["E2"], "ea-brief-x#b-1")

    def test_reply_hints_use_the_code_and_point_here(self):
        self.p["cos"].write_text(COS.replace("1 - Call the client", '1 - Call the client (reply "do 1")'))
        t, _ = m.build(self.p, NOW, lambda now: COACH)
        self.assertIn('(reply "do C1")', t)
        self.assertIn("tap or reply here", t)
        self.assertNotIn("Chief of Staff chat", t)

    def test_buttons_follow_the_brief_one_message_each(self):
        self.assertEqual(self.send_all(), ["the brief", ("ea-brief", True), ("cos-brief", True)])

    def test_one_failed_button_post_is_reported_and_does_not_stop_the_other(self):
        sent = self.send_all(broken=("ea-brief",))
        self.assertEqual(sent[:2], ["the brief", ("cos-brief", True)])
        self.assertIn("ea-brief buttons failed", sent[2])

    def ledger(self, *events):
        self.p["send"] = self.p["life"].parent / "ledger.jsonl"
        self.p["send"].write_text("".join(json.dumps(dict(e, card=e.get("card", "c1"), draft="d1"), ensure_ascii=False) + "\n" for e in events))  # as the real ledger is written
        return m.build(self.p, NOW, lambda now: COACH)[0]

    def test_drafts_waiting_line_tops_the_ea_section_only_when_one_is_undecided(self):
        late = int(datetime(2025, 12, 21, 23, 0, tzinfo=m.auto_send.send_draft.zone()).timestamp())  # Monday already in UTC
        shown = {"ts": late, "event": "carded", "subject": "a\u2028b"}
        t = self.ledger(shown)
        ea = t.index("EXECUTIVE ASSISTANT")
        self.assertEqual(t[ea:].split("\n")[2], "✍️ 1 draft is waiting on you; the oldest was shown Sun 21 Dec.")
        self.assertLess(t.index("✍️"), t.index("1 - Pick a pool"))
        self.assertNotIn("✍️", self.ledger(shown, {"ts": late + 60, "event": "sent"}))
        self.assertNotIn("✍️", self.ledger())

    def test_a_damaged_ledger_is_said_and_keeps_the_brief(self):
        self.ledger()
        self.p["send"].write_text("{broken\n")
        t = m.build(self.p, NOW, lambda now: COACH)[0]
        self.assertIn("⚠️ Couldn't read the drafts ledger.", t)
        self.assertIn("1 - Pick a pool", t)

    def test_paths_include_the_send_ledger(self):
        self.assertEqual(m.paths(NOW)["send"].name, "ledger.jsonl")


if __name__ == "__main__":
    unittest.main()
