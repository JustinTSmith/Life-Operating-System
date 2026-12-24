"""Tests for scripts/auto_send.py (spec/SPEC-one-tap-send.md, earned auto-send). Run: python3 tests/test_auto_send.py"""
import copy
import fcntl
import json
import subprocess
import sys
import unittest
import unittest.mock
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_send_draft import CONF, Base, FakeGog, b64, draft  # noqa: E402
import auto_send  # noqa: E402
import draft_cards  # noqa: E402
import send_draft  # noqa: E402

CONF = dict(CONF, manual=["wife@home.test"])
NOON = int(datetime(2027, 1, 15, 12, 0, tzinfo=send_draft.zone()).timestamp())


def sent_mail(to="Kim <kim@x.test>", text="Can we talk Tuesday?", labels=("SENT",), at=NOON - 7200, frm="me@x.test"):
    return {"id": "s0", "threadId": "t1", "labelIds": list(labels), "internalDate": str(at * 1000), "payload": {
        "mimeType": "text/plain", "headers": [{"name": "To", "value": to}, {"name": "From", "value": frm}], "body": {"data": b64(text)}}}


class Gog(FakeGog):
    thread = None

    def __call__(self, *a):
        if a[:2] == ("thread", "get"):
            return {"thread": {"messages": copy.deepcopy(self.thread)}}
        return super().__call__(*a)


class Auto(Base):
    def setUp(self):
        super().setUp()
        self.gog = Gog(d1=self.mail())
        self.gog.thread = [sent_mail(), sent_mail(to="me@x.test", frm="Kim <kim@x.test>", text="Tuesday at 3 works.", labels=("INBOX",), at=NOON - 3600)]
        self.logs["ea"].write_text("- x | reply [scheduling] | d1\n")
        for i in range(50):
            self.old("old%d" % i)
        auto_send.switch(True, self.dir)

    def mail(self, html="<p>Tuesday at 3 it is.</p>", **kw):
        return dict(draft(html=html, plain=None, **kw), internalDate=str((NOON - 600) * 1000))

    def old(self, card, last="sent", **more):
        send_draft.log(self.dir, "carded", card, draft=card, fp="f", chat="-100", desk="ea", msg="1", sendable=True, to="a", subject="b", thread="t")
        send_draft.log(self.dir, last, card, **more)

    def scan(self, now=NOON):
        return draft_cards.run(gog=self.gog, conf=CONF, folder=self.dir, logs=self.logs, now=now,
                               send=lambda *a, **k: self.posts.append(a) or "55")

    def labels(self, i=-1):
        return [b["label"] for x in self.posts[i][2]["blocks"] for b in x["buttons"]]

    def is_auto(self, **mail):
        if mail:
            self.gog.drafts["d1"] = self.mail(**mail)
        self.scan()
        return "Cancel" in self.labels()


class Rules(Auto):
    def test_everything_right_gets_a_cancel_card(self):
        self.assertTrue(self.is_auto())
        self.assertIn("Sending at 12:10", self.posts[0][1])

    def test_off_by_default(self):
        (self.dir / "auto.json").unlink()
        self.assertFalse(self.is_auto())

    def test_needs_fifty_taps_not_counting_automatic_ones(self):
        ledger = self.dir / "ledger.jsonl"
        ledger.write_text("\n".join(ledger.read_text().split("\n")[2:]))
        self.old("a1", auto=True)
        self.assertFalse(self.is_auto())

    def test_two_percent_edited_is_too_many(self):
        self.old("e1", "edited")
        self.old("e2", "edited")
        self.assertFalse(self.is_auto())

    def test_one_edit_in_fifty_one_is_under_two_percent(self):
        self.old("e1", "edited")
        self.assertTrue(self.is_auto())

    def test_needs_the_agents_tag_on_this_draft(self):
        self.logs["ea"].write_text("- x | reply | d1\n- y | other [scheduling] | d10\n")
        self.assertFalse(self.is_auto())

    def test_one_recipient_no_copies_or_files(self):
        for kw in ({"to": "kim@x.test, sam@x.test"}, {"Cc": "sam@x.test"}, {"Bcc": "sam@x.test"}, {"Reply-To": "other@x.test"}, {"files": ["a.pdf"]}):
            with self.subTest(kw):
                self.setUp()
                self.assertFalse(self.is_auto(**kw))

    def test_he_must_have_written_to_them_in_this_thread(self):
        for first in (sent_mail(to="sam@x.test"), sent_mail(labels=("INBOX",)), sent_mail(labels=("SENT", "DRAFT"))):
            with self.subTest(first["labelIds"]):
                self.setUp()
                self.gog.thread[0] = first
                self.assertFalse(self.is_auto())

    def test_manual_list_and_airbnb(self):
        for who in ("wife@home.test", "Guest <abc@guest.airbnb.com>", "x@airbnb.com"):
            with self.subTest(who):
                self.setUp()
                self.gog.thread[0] = sent_mail(to=who)
                self.assertFalse(self.is_auto(to=who))

    def test_no_manual_list_configured_means_no(self):
        with unittest.mock.patch.dict(CONF):
            del CONF["manual"]
            self.assertFalse(self.is_auto())

    def test_money_or_legal_words_in_draft_subject_or_last_message(self):
        for word in ("$40", "40 CAD", "5k", "€9", "invoice", "refund", "contract", "NDA", "lawyer", "claim", "price", "salary", "agreement"):
            with self.subTest(word):
                self.setUp()
                self.assertFalse(self.is_auto(html="<p>About the %s.</p>" % word))
                self.setUp()
                self.gog.thread[-1] = sent_mail(text="About the %s" % word, labels=("INBOX",), at=NOON - 3600)
                self.assertFalse(self.is_auto())
        self.setUp()
        self.assertFalse(self.is_auto(Subject="Your refund"))

    def test_a_thread_it_cannot_read_means_no(self):
        self.gog.thread = [{"broken": 1}]
        self.assertFalse(self.is_auto())

    def test_only_in_the_day_and_five_a_day(self):
        self.scan(now=NOON + 9 * 3600)
        self.assertNotIn("Cancel", self.labels())
        self.setUp()
        with unittest.mock.patch.object(send_draft.time, "time", lambda: NOON - 60):
            for i in range(5):
                self.old("auto%d" % i, auto=True)
        self.assertFalse(self.is_auto())


class Window(Auto):
    def test_sends_after_ten_minutes_once_and_says_so(self):
        self.scan()
        self.scan(now=NOON + 599)
        self.assertEqual(self.gog.sent, [])
        self.scan(now=NOON + 600)
        self.scan(now=NOON + 900)
        self.assertEqual(len(self.gog.sent), 1)
        self.assertIn("Sent", self.posts[-1][1])
        self.assertTrue(self.events("sent")[-1]["auto"])

    def test_cancel_stops_it_and_switches_auto_send_off(self):
        self.scan()
        self.assertEqual(send_draft.tap(self.events("carded")[-1]["card"], "no", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)["status"], "declined")
        self.scan(now=NOON + 700)
        self.assertEqual((self.gog.sent, auto_send.is_on(self.dir)), ([], False))

    def test_switched_off_during_the_wait(self):
        self.scan()
        auto_send.switch(False, self.dir)
        self.scan(now=NOON + 700)
        self.assertEqual(self.gog.sent, [])
        self.assertIn("Send", self.labels())  # a fresh card to tap

    def test_new_reply_or_edit_during_the_wait_needs_a_tap(self):
        self.scan()
        self.gog.thread.append(sent_mail(text="Actually, what is the price?", labels=("INBOX",), at=NOON + 60))
        self.scan(now=NOON + 700)
        self.assertEqual((self.gog.sent, self.labels()), ([], ["Send", "Not this one"]))
        self.setUp()
        self.scan()
        self.gog.drafts["d1"] = self.mail(html="<p>Wednesday.</p>")
        self.scan(now=NOON + 700)
        self.assertEqual(self.gog.sent, [])

    def test_unclear_send_switches_it_off(self):
        self.scan()
        self.gog.fail_send = RuntimeError("timeout")
        self.scan(now=NOON + 700)
        self.scan(now=NOON + 1000)
        self.assertEqual((len(self.gog.sent), auto_send.is_on(self.dir)), (1, False))

    def test_a_held_card_whose_draft_is_gone_stops_waiting(self):
        self.scan()
        del self.gog.drafts["d1"]
        self.scan(now=NOON + 700)
        self.assertIn("held", [e["event"] for e in send_draft.load(self.dir)])
        self.assertIsNone(auto_send.waiting(send_draft.load(self.dir)))

    def test_the_cancel_card_makes_a_sound(self):
        loud = []
        draft_cards.run(gog=self.gog, conf=CONF, folder=self.dir, logs=self.logs, now=NOON,
                        send=lambda *a, **k: loud.append(k.get("silent", True)) or "55")
        self.assertEqual(loud, [False])

    def test_a_run_hours_late_waits_for_a_tap(self):
        self.scan()
        self.scan(NOON + 3 * 3600)
        self.assertEqual(self.gog.sent, [])
        self.assertIn("held", [e["event"] for e in send_draft.load(self.dir)])

    def test_late_run_after_hours_waits_for_a_tap(self):
        self.scan()
        self.scan(now=NOON + 9 * 3600)
        self.assertEqual(self.gog.sent, [])


class Ask(Auto):
    def test_the_old_single_question_is_no_longer_asked(self):
        (self.dir / "auto.json").unlink()
        self.scan()
        self.assertEqual([p for p in self.posts if "auto-send" in p[1].lower()], [])

    def test_a_single_question_card_already_in_the_ledger_still_works_on_his_tap_only(self):
        (self.dir / "auto.json").unlink()
        send_draft.log(self.dir, "carded", "q1", draft=auto_send.QUESTION, fp="", chat="-100", desk="ea", msg="55", sendable=False, to="", subject="", thread="")
        self.assertEqual(send_draft.tap("q1", "go", "8", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)["status"], "refused")
        self.assertFalse(auto_send.is_on(self.dir))
        send_draft.tap("q1", "go", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)
        self.assertTrue(auto_send.is_on(self.dir))

    def test_not_asked_before_it_is_earned(self):
        (self.dir / "auto.json").unlink()
        (self.dir / "ledger.jsonl").unlink()
        self.scan()
        self.assertEqual(len(self.posts), 1)


class Kinds(Auto):
    def kind(self, **mail):
        if mail:
            self.gog.drafts["d1"] = self.mail(**mail)
        return auto_send.kind_of(send_draft.read_draft("d1", self.gog), CONF, self.gog)

    def test_a_time_or_calendar_link_in_a_reply_is_scheduling(self):
        self.assertEqual(self.kind(), "scheduling")
        self.assertEqual(self.kind(html="<p>Pick one: <a href='https://calendly.com/x'>here</a></p>"), "scheduling")
        self.assertEqual(self.kind(html="<p>Thanks, that helps.</p>"), "reply")

    def test_no_earlier_send_to_the_recipient_is_first_contact(self):
        for first in (sent_mail(to="sam@x.test"), sent_mail(labels=("INBOX",)), sent_mail(labels=("SENT", "DRAFT"))):
            with self.subTest(first["labelIds"]):
                self.gog.thread[0] = first
                self.assertEqual(self.kind(), "first_contact")
        self.setUp()
        self.assertEqual(self.kind(Cc="new@x.test"), "first_contact")

    def test_airbnb_anywhere_is_guest_first(self):
        self.assertEqual(self.kind(Cc="Guest <abc@guest.airbnb.com>"), "guest")
        self.gog.thread[0] = sent_mail(to="x@airbnb.com")
        self.assertEqual(self.kind(to="x@airbnb.com"), "guest")

    def test_unreadable_or_no_recipient_is_first_contact(self):
        self.gog.thread = [{"broken": 1}]
        self.assertEqual(self.kind(), "first_contact")
        self.setUp()
        self.assertEqual(self.kind(to=""), "first_contact")

    def test_the_card_records_its_kind(self):
        self.scan()
        self.assertEqual(self.events("carded")[-1]["kind"], "scheduling")


class Leveled(Auto):
    def kinded(self, kind="scheduling", n=50):
        for i in range(n):
            send_draft.log(self.dir, "carded", "%s%d" % (kind, i), draft="%s%d" % (kind, i), fp="f", chat="-100", desk="ea", msg="1",
                           sendable=True, to="a", subject="b", thread="t", kind=kind)
            send_draft.log(self.dir, "sent", "%s%d" % (kind, i))

    def levels(self, on=True, **lv):
        (self.dir / "auto.json").write_text(json.dumps({"on": on, "levels": lv}))


class Levels(Leveled):
    def test_level_three_auto_sends_that_kind_once_it_is_earned_for_that_kind(self):
        self.kinded()
        self.levels(scheduling=3)
        self.assertTrue(self.is_auto())

    def test_the_gate_counts_only_that_kinds_cards(self):
        self.kinded("reply")
        self.levels(scheduling=3)
        self.assertFalse(self.is_auto())
        self.assertTrue(auto_send.earned(send_draft.load(self.dir), "reply"))
        self.assertFalse(auto_send.earned(send_draft.load(self.dir), "scheduling"))

    def test_a_grant_withdrawn_between_the_check_and_the_send_stops_the_send(self):
        for withdraw in (lambda: auto_send.main(["off"], self.dir), lambda: auto_send.main(["level", "scheduling", "2"], self.dir)):
            with self.subTest():
                self.setUp()
                self.kinded()
                self.levels(scheduling=3)
                self.scan()
                real = auto_send.eligible
                with unittest.mock.patch.object(auto_send, "eligible", lambda *a, **k: (real(*a, **k), withdraw())[0]):
                    self.scan(now=NOON + 700)
                self.assertEqual(self.gog.sent, [])
                self.assertIn("held", [e["event"] for e in send_draft.load(self.dir)])

    def test_the_kind_on_the_card_is_the_kind_the_rules_use(self):
        self.kinded()
        self.levels(scheduling=3)
        kinds = iter(["first_contact"])  # the first read of the thread failed; a second one would not
        with unittest.mock.patch.object(auto_send, "kind_of", lambda *a: next(kinds, "scheduling")):
            self.assertFalse(self.is_auto())
            self.assertEqual(self.events("carded")[-1]["kind"], "first_contact")

    def test_an_auto_card_from_before_kinds_is_checked_by_the_kind_of_its_draft(self):
        self.kinded()
        self.levels(scheduling=3)
        self.scan()
        ledger = self.dir / "ledger.jsonl"
        ledger.write_text(ledger.read_text().replace('"kind": "scheduling", "auto_at"', '"auto_at"'))
        self.assertNotIn("kind", [e for e in self.events("carded") if e.get("auto_at")][-1])
        self.scan(now=NOON + 700)
        self.assertEqual(len(self.gog.sent), 1)

    def test_cards_from_before_kinds_do_not_earn_a_kind(self):
        self.levels(scheduling=3)
        self.assertFalse(self.is_auto())

    def test_guest_and_first_contact_never_auto_send_without_levels_either(self):
        for kind in ("guest", "first_contact"):
            with self.subTest(kind), unittest.mock.patch.object(auto_send, "_safe", lambda *a: True), \
                    unittest.mock.patch.object(auto_send, "kind_of", lambda *a: kind):
                d = send_draft.read_draft("d1", self.gog)
                self.assertFalse(auto_send.eligible(d, send_draft.load(self.dir), self.logs, CONF, self.gog, NOON, self.dir))

    def test_edits_count_per_kind(self):
        self.kinded()
        self.kinded("reply", 1)
        send_draft.log(self.dir, "edited", "reply0")
        self.assertTrue(auto_send.earned(send_draft.load(self.dir), "scheduling"))
        send_draft.log(self.dir, "edited", "scheduling0")
        self.assertFalse(auto_send.earned(send_draft.load(self.dir), "scheduling"))

    def test_a_missing_kind_is_level_two(self):
        self.kinded()
        self.levels(reply=3)
        self.assertEqual(auto_send.level("scheduling", self.dir), 2)
        self.assertFalse(self.is_auto())
        self.assertEqual(self.labels(0), ["Send", "Not this one"])

    def test_on_is_still_the_master_switch(self):
        self.kinded()
        self.levels(on=False, scheduling=3)
        self.assertFalse(self.is_auto())

    def test_guest_and_first_contact_are_never_above_two(self):
        self.levels(guest=3, first_contact=3)
        self.assertEqual([auto_send.level(k, self.dir) for k in ("guest", "first_contact")], [2, 2])
        for kind in ("guest", "first_contact"):
            with self.subTest(kind), unittest.mock.patch.object(auto_send, "_safe", lambda *a: True), \
                    unittest.mock.patch.object(auto_send, "kind_of", lambda *a: kind):
                self.kinded(kind)
                d = send_draft.read_draft("d1", self.gog)
                self.assertFalse(auto_send.eligible(d, send_draft.load(self.dir), self.logs, CONF, self.gog, NOON, self.dir))

    def test_odd_values_count_as_two(self):
        for v in ("3", True, 9, -1, None, 2.5):
            self.levels(scheduling=v)
            self.assertEqual(auto_send.level("scheduling", self.dir), 2)

    def test_level_zero_posts_no_card(self):
        self.levels(scheduling=0)
        self.scan()
        self.assertEqual(self.posts, [])

    def test_level_one_posts_the_card_without_a_send_button(self):
        self.levels(scheduling=1)
        self.scan()
        self.assertEqual(self.posts[0][2], {"blocks": []})
        self.assertIn("No Send button", self.posts[0][1])
        self.assertFalse(self.events("carded")[-1]["sendable"])

    def test_the_command_line_sets_0_to_2_in_either_direction_never_3(self):
        for n in (1, 2, 0, 2):
            auto_send.main(["level", "reply", str(n)], self.dir)
            self.assertEqual(auto_send.level("reply", self.dir), n)
        auto_send.main(["level", "reply", "1"], self.dir)
        for args in (["level", "scheduling", "3"], ["level", "first_contact", "3"], ["level", "nope", "0"], ["level", "reply", "x"], ["on"]):
            with self.subTest(args), self.assertRaises(SystemExit):
                auto_send.main(args, self.dir)
        self.assertEqual([auto_send.level(k, self.dir) for k in ("reply", "scheduling")], [1, 2])
        self.assertTrue(auto_send.is_on(self.dir))
        auto_send.main(["off"], self.dir)
        self.assertEqual((auto_send.is_on(self.dir), auto_send.level("reply", self.dir)), (False, 1))
        self.levels(reply=3)
        with self.assertRaises(SystemExit):
            auto_send.main(["level", "reply", "3"], self.dir)
        auto_send.main(["level", "reply", "2"], self.dir)
        self.assertEqual(auto_send.level("reply", self.dir), 2)
    def test_an_off_landing_during_a_level_update_stays_off(self):
        real, other = send_draft._settings, []

        def read_then_interleave(f):
            got = real(f)
            if not other:  # another process says "off" between this update's read and its write
                with open(self.dir / "auto.lock", "w") as lock, self.assertRaises(BlockingIOError):
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                other.append(subprocess.Popen([sys.executable, "-c", "import sys, pathlib; sys.path.insert(0, sys.argv[1]); import send_draft; "
                                               "send_draft.switch(False, pathlib.Path(sys.argv[2]))", str(Path(send_draft.__file__).parent), str(self.dir)],
                                              cwd=self.dir))
            return got
        with unittest.mock.patch.object(send_draft, "_settings", read_then_interleave):
            auto_send.main(["level", "reply", "1"], self.dir)
        self.assertEqual(other[0].wait(timeout=60), 0)
        self.assertEqual((auto_send.is_on(self.dir), auto_send.level("reply", self.dir)), (False, 1))
        self.assertEqual(sorted(p.name for p in self.dir.glob("auto*")), ["auto.json", "auto.lock"])

    def tap(self, card, action="go"):
        return send_draft.tap(card, action, "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)

    def test_a_send_button_waits_while_its_kind_is_below_two(self):
        self.levels(scheduling=2)
        self.scan()
        card = self.events("carded")[-1]["card"]
        self.assertEqual(self.labels(0), ["Send", "Not this one"])
        before = len(self.events())
        for n in ("1", "0"):
            auto_send.main(["level", "scheduling", n], self.dir)
            r = self.tap(card)
            self.assertEqual(r["status"], "refused")
            self.assertIn("level", r["text"])
            self.assertEqual((self.gog.sent, len(self.events())), ([], before))
        auto_send.main(["level", "scheduling", "2"], self.dir)
        self.assertEqual(self.tap(card)["status"], "sent")

    def test_raising_a_kind_back_to_two_posts_a_card_with_send(self):
        self.levels(scheduling=1)
        self.scan()
        bare = self.events("carded")[-1]
        self.assertTrue(bare["bare"])
        self.scan(now=NOON + 60)
        self.assertEqual(len(self.posts), 1)
        auto_send.main(["level", "scheduling", "2"], self.dir)
        self.scan(now=NOON + 120)
        self.scan(now=NOON + 180)
        self.assertEqual((len(self.posts), self.labels()), (2, ["Send", "Not this one"]))
        self.assertEqual(send_draft.states(self.events())[bare["card"]], "superseded")
        self.assertNotIn("bare", self.events("carded")[-1])
        r = auto_send.report(send_draft.load(self.dir), self.dir)["kinds"]["scheduling"]
        self.assertEqual((r["edit_rate"], r["median_minutes"]), (0.0, None))
        self.assertEqual(auto_send.report(send_draft.load(self.dir), self.dir)["undecided"], 1)
        old = send_draft.tap(bare["card"], "go", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)
        self.assertEqual((old["status"], self.gog.sent), ("superseded", []))
        self.assertEqual(send_draft.tap(self.events("carded")[-1]["card"], "go", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)["status"], "sent")


class KindAsk(Leveled):
    def asks(self):
        return [e for e in self.events("carded") if e["draft"] == auto_send.QUESTION]

    def test_asks_once_per_earned_kind_and_only_his_tap_raises_it(self):
        self.kinded("reply")
        self.kinded("first_contact")
        self.scan()
        self.scan(now=NOON + 60)
        self.assertEqual([e["kind"] for e in self.asks()], ["reply"])
        card = self.asks()[0]["card"]
        self.assertEqual(send_draft.tap(card, "go", "8", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)["status"], "refused")
        self.assertEqual(auto_send.level("reply", self.dir), 2)
        send_draft.tap(card, "go", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)
        self.assertEqual((auto_send.level("reply", self.dir), auto_send.level("scheduling", self.dir)), (3, 2))
        self.assertTrue(auto_send.is_on(self.dir))

    def test_his_tap_also_turns_auto_send_on(self):
        with unittest.mock.patch.object(send_draft.time, "time", lambda: NOON):
            auto_send.switch(False, self.dir)
        self.kinded("reply")
        self.scan(now=NOON + 8 * 86400)  # the week after an off has no question
        send_draft.tap(self.asks()[0]["card"], "go", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)
        self.assertTrue(auto_send.is_on(self.dir))

    def test_keep_it_off_changes_nothing(self):
        self.kinded("reply")
        self.scan()
        send_draft.tap(self.asks()[0]["card"], "no", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)
        self.assertEqual((auto_send.level("reply", self.dir), auto_send.is_on(self.dir)), (2, True))
        self.scan(now=NOON + 60)
        self.assertEqual(len(self.asks()), 1)

    def test_declining_a_kind_holds_even_after_turning_on_an_old_single_question(self):
        (self.dir / "auto.json").unlink()
        self.kinded("reply")
        send_draft.log(self.dir, "carded", "q1", draft=auto_send.QUESTION, fp="", chat="-100", desk="ea", msg="55", sendable=False, to="", subject="", thread="")
        self.scan()
        self.assertEqual([e.get("kind") for e in self.asks()], [None, "reply"])
        send_draft.tap("q1", "go", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)
        send_draft.tap(self.asks()[1]["card"], "no", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)
        self.assertEqual((auto_send.is_on(self.dir), auto_send.level("reply", self.dir)), (True, 2))
        self.assertIn("levels", json.loads((self.dir / "auto.json").read_text()))
        self.assertFalse(self.is_auto(html="<p>Thanks, that helps.</p>"))

    def test_keep_it_off_never_raises_a_lower_level(self):
        self.kinded("reply")
        self.scan()
        auto_send.main(["level", "reply", "1"], self.dir)
        send_draft.tap(self.asks()[0]["card"], "no", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)
        self.assertEqual(auto_send.level("reply", self.dir), 1)

    def answer(self, kind, action, i=-1):
        card = [e for e in self.asks() if e.get("kind") == kind][i]["card"]
        return send_draft.tap(card, action, "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)

    def test_off_withdraws_every_grant_so_a_later_yes_turns_on_only_that_kind(self):
        self.levels(scheduling=3)
        with unittest.mock.patch.object(send_draft.time, "time", lambda: NOON):
            auto_send.main(["off"], self.dir)
        self.assertEqual((auto_send.is_on(self.dir), auto_send.level("scheduling", self.dir)), (False, 2))
        self.kinded("reply")
        self.scan(now=NOON + 8 * 86400)  # the week after an off has no question
        self.answer("reply", "go")
        self.assertEqual([auto_send.level(k, self.dir) for k in ("reply", "scheduling")], [3, 2])
        self.assertTrue(auto_send.is_on(self.dir))

    def test_cancelling_an_auto_send_also_withdraws_the_grant(self):
        self.kinded()
        self.levels(scheduling=3)
        self.scan()
        card = next(e for e in self.events("carded") if e.get("auto_at"))["card"]
        send_draft.tap(card, "no", "7", "-100", "55", gog=self.gog, conf=CONF, folder=self.dir)
        self.assertEqual((auto_send.is_on(self.dir), auto_send.level("scheduling", self.dir)), (False, 2))

    def test_a_kind_withdrawn_by_off_is_asked_again_but_a_declined_one_is_not(self):
        self.kinded("reply")
        self.kinded("scheduling")
        self.scan()
        self.answer("reply", "go")
        self.answer("scheduling", "no")
        with unittest.mock.patch.object(send_draft.time, "time", lambda: NOON):
            auto_send.main(["off"], self.dir)
        self.scan(now=NOON + 60)
        self.scan(now=NOON + 7 * 86400 - 60)
        self.assertEqual(sorted(e["kind"] for e in self.asks()), ["reply", "scheduling"])  # not in the week after he said off
        self.scan(now=NOON + 7 * 86400 + 60)
        self.scan(now=NOON + 7 * 86400 + 120)
        self.assertEqual(sorted(e["kind"] for e in self.asks()), ["reply", "reply", "scheduling"])

    def test_a_kind_lowered_from_three_by_command_also_waits_a_week(self):
        self.kinded("reply")
        self.scan()
        self.answer("reply", "go")
        with unittest.mock.patch.object(send_draft.time, "time", lambda: NOON):
            auto_send.main(["level", "reply", "2"], self.dir)
        self.scan(now=NOON + 60)
        self.assertEqual(len(self.asks()), 1)
        self.scan(now=NOON + 7 * 86400 + 60)
        self.assertEqual(len(self.asks()), 2)

    def test_a_kind_earned_for_the_first_time_also_waits_a_week_after_off(self):
        self.kinded("reply")
        with unittest.mock.patch.object(send_draft.time, "time", lambda: NOON):
            auto_send.main(["off"], self.dir)
        self.scan(now=NOON + 60)
        self.assertEqual(self.asks(), [])
        self.scan(now=NOON + 7 * 86400 + 60)
        self.assertEqual([e["kind"] for e in self.asks()], ["reply"])

    def test_not_asked_when_the_level_is_already_three(self):
        self.kinded("reply")
        self.levels(reply=3)
        self.scan()
        self.assertEqual(self.asks(), [])


DAY = 86400
LEDGER = [  # (ts, event, card, more)
    (NOON, "carded", "c1", {"draft": "d1", "kind": "reply"}), (NOON + 600, "sent", "c1", {}),
    (NOON, "carded", "c2", {"draft": "d2", "kind": "reply"}), (NOON + 1200, "edited", "c2", {}), (NOON + 9000, "gone", "c2", {}),
    (NOON + 1200, "carded", "c3", {"draft": "d2", "kind": "reply"}), (NOON + 4800, "declined", "c3", {}), (NOON + 4900, "sent", "c3", {}),  # only the first decision counts
    (NOON + 100, "carded", "c4", {"draft": "d4", "kind": "reply"}), (NOON + 200, "failed", "c4", {}),
    (NOON, "carded", "c8", {"draft": "d8", "kind": "reply"}), (NOON + 600, "sent", "c8", {"auto": True}),
    (NOON - 2 * DAY, "carded", "c5", {"draft": "d5", "kind": "scheduling"}), (NOON - DAY, "held", "c5", {}),
    (NOON - 5 * DAY, "carded", "c6", {"draft": "d6"}), (NOON - 5 * DAY + 60, "sent", "c6", {}),
    (NOON - 3 * DAY, "carded", "c7", {"draft": "d7"}),
    (NOON - 9 * DAY, "carded", "q", {"draft": auto_send.QUESTION, "kind": "reply"}),
]


class Report(Leveled):
    def setUp(self):
        super().setUp()
        (self.dir / "ledger.jsonl").write_text("".join(json.dumps(dict(ts=ts, event=ev, card=c, **more)) + "\n" for ts, ev, c, more in LEDGER))
        self.levels(reply=1)

    def test_figures_per_kind_from_a_hand_built_ledger(self):
        r = auto_send.report(send_draft.load(self.dir), self.dir)
        self.assertEqual(r["kinds"]["reply"], {"level": 1, "shown": 5, "tapped": 2, "edit_rate": 0.25, "median_minutes": 15.0})
        self.assertEqual(r["kinds"]["scheduling"], {"level": 2, "shown": 1, "tapped": 0, "edit_rate": 0.0, "median_minutes": None})
        self.assertEqual(r["kinds"]["guest"], {"level": 2, "shown": 0, "tapped": 0, "edit_rate": None, "median_minutes": None})
        self.assertEqual((r["undecided"], r["oldest"]), (3, "2027-01-12"))

    def test_only_a_drafts_latest_card_can_be_waiting(self):
        events = [dict(ts=NOON - 9 * DAY, event="carded", card="h1", draft="dh", kind="reply"), dict(ts=NOON - 9 * DAY + 900, event="held", card="h1"),
                  dict(ts=NOON - DAY, event="carded", card="h2", draft="dh", kind="reply")]
        r = auto_send.report(events, self.dir)
        self.assertEqual((r["undecided"], r["oldest"]), (1, "2027-01-14"))
        r = auto_send.report(events + [dict(ts=NOON, event="missing", card="h2")], self.dir)
        self.assertEqual(r["undecided"], 0)

    def test_cards_whose_draft_went_missing_neither_wait_nor_count_time(self):
        with open(self.dir / "ledger.jsonl", "a") as f:
            for ts, ev, c in ((NOON - 20 * DAY, "carded", "m1"), (NOON - 19 * DAY, "missing", "m1"),
                              (NOON - 20 * DAY, "carded", "m2"), (NOON - 19 * DAY, "missing", "m2"), (NOON, "sent", "m2")):
                f.write(json.dumps(dict(ts=ts, event=ev, card=c, draft=c, kind="reply")) + "\n")
        events = send_draft.load(self.dir)
        r = auto_send.report(events, self.dir)
        self.assertEqual((r["undecided"], r["oldest"], r["kinds"]["reply"]["median_minutes"]), (3, "2027-01-12", 15.0))
        self.assertIn("3 drafts are waiting", auto_send.waiting(events))

    def test_a_send_that_never_confirmed_is_not_waiting_on_a_decision(self):
        events = [dict(ts=NOON - DAY, event="carded", card="u1", draft="du", kind="reply"), dict(ts=NOON - DAY + 60, event="sending", card="u1"),
                  dict(ts=NOON - DAY + 90, event="unknown", card="u1"),
                  dict(ts=NOON - DAY, event="carded", card="u2", draft="dv", kind="reply"), dict(ts=NOON - DAY + 60, event="sending", card="u2")]
        r = auto_send.report(events, self.dir)
        self.assertEqual((r["undecided"], r["unconfirmed"]), (0, 2))
        self.assertIsNone(auto_send.waiting(events))
        self.assertIn("2 sends never confirmed", auto_send._text(r))

    def test_command_prints_text_or_json(self):
        text = auto_send.main(["report"], self.dir)
        self.assertIn("reply: level 1, 5 shown, 2 sent by tap, 25% edited, median 15 min to decide", text)
        self.assertIn("3 cards undecided; the oldest was shown Tue 12 Jan.", text)
        self.assertEqual(json.loads(auto_send.main(["report", "--json"], self.dir)), auto_send.report(send_draft.load(self.dir), self.dir))


    def test_waiting_line(self):
        self.assertEqual(auto_send.waiting(send_draft.load(self.dir)), "✍️ 3 drafts are waiting on you; the oldest was shown Tue 12 Jan.")
        self.assertIsNone(auto_send.waiting([e for e in send_draft.load(self.dir) if e["card"] in ("c1", "c6", "q")]))
        self.assertEqual(auto_send.waiting([e for e in send_draft.load(self.dir) if e["card"] == "c7"]), "✍️ 1 draft is waiting on you; the oldest was shown Tue 12 Jan.")


if __name__ == "__main__":
    unittest.main()
