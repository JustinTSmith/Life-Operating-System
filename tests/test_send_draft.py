"""Tests for scripts/send_draft.py and draft_cards.py (spec/SPEC-one-tap-send.md). Run: python3 tests/test_send_draft.py"""
import base64
import copy
import json
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import draft_cards  # noqa: E402
import send_draft  # noqa: E402

CONF = {"ea": "-100", "cos": "-200", "owner": "7"}
NOW = 1_800_000_000


def b64(s):
    return base64.urlsafe_b64encode(s.encode()).decode()


def draft(html="<p>Hi Kim,</p><p>See <a href='https://x.test/a'>the plan</a>.</p>", plain="Hi Kim,\n\nSee the plan (https://x.test/a).",
          to="Kim <kim@x.test>", labels=("DRAFT", "Label_259"), mid="m1", files=(), **headers):
    parts = [{"mimeType": "text/plain", "body": {"data": b64(plain)}}] if plain is not None else []
    parts += [{"mimeType": "text/html", "body": {"data": b64(html)}}]
    body = {"mimeType": "multipart/alternative", "parts": parts}
    attached = [{"mimeType": "application/pdf", "filename": f, "body": {"size": 2048, "attachmentId": "a"},
               "headers": [{"name": "Content-Disposition", "value": 'attachment; filename="%s"' % f}]} for f in files]
    hs = [{"name": "To", "value": to}, {"name": "Subject", "value": "Plan"}] + [{"name": k, "value": v} for k, v in headers.items()]
    return {"id": mid, "threadId": "t1", "labelIds": list(labels), "internalDate": str((NOW - 600) * 1000),
            "payload": {"mimeType": "multipart/mixed", "headers": hs, "parts": [body] + attached} if files else dict(body, headers=hs)}


class FakeGog:
    def __init__(self, **drafts):
        self.drafts, self.sent, self.fail_send, self.fail_get, self.labels, self.swap = drafts, [], None, None, ["SENT"], None

    def __call__(self, *a):
        if a[:2] == ("drafts", "list"):
            return {"drafts": [{"id": k} for k in self.drafts]}
        if a[:2] == ("drafts", "get"):
            if self.fail_get:
                raise self.fail_get
            if a[2] not in self.drafts:
                raise send_draft.Gone("404")
            return {"draft": {"id": a[2], "message": copy.deepcopy(self.drafts[a[2]])}}
        if a[:2] == ("drafts", "send"):
            self.sent.append(self.swap or self.drafts[a[2]])
            if self.fail_send:
                raise self.fail_send
            del self.drafts[a[2]]
            return {"messageId": "s1"}
        if a[0] == "get":
            return {"message": dict(copy.deepcopy(self.sent[-1]), id=a[1], labelIds=self.labels)}
        raise AssertionError(a)


class Base(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        (self.dir / "since").write_text(str(NOW - 3600))
        self.logs = {"ea": self.dir / "ea.md", "cos": self.dir / "cos.md"}
        self.posts = []
        self.gog = FakeGog(d1=draft())

    def cards(self, **kw):
        return draft_cards.run(gog=self.gog, conf=CONF, folder=self.dir, logs=self.logs, now=NOW,
                               send=lambda *a, **k: self.posts.append(a) or "55", **kw)

    def tap(self, card=None, action="go", by="7", chat="-100", msg="55"):
        return send_draft.tap(card or self.events("carded")[-1]["card"], action, by, chat, msg,
                              gog=self.gog, conf=CONF, folder=self.dir)

    def events(self, kind=None):
        return [e for e in send_draft.load(self.dir) if kind in (None, e["event"])]


class Hours(Base):
    """Cards wait for the hours in conf["hours"] (his decision blocks); with none set they post at once, as before."""
    def at(self, now, gog=None):  # NOW is 01:00 at UTC-7
        return draft_cards.run(gog=gog or self.gog, conf=dict(CONF, hours=[7, 16]), folder=self.dir, logs=self.logs, now=now,
                               send=lambda *a, **k: self.posts.append(a) or "55")

    def test_a_draft_outside_the_hours_waits_and_posts_in_the_next_one(self):
        self.assertEqual(self.at(NOW), "no new drafts")
        self.assertEqual((self.posts, self.events("carded")), ([], []))
        self.assertTrue(self.at(NOW + 6 * 3600 + 600).startswith("card "))  # 07:10
        self.assertEqual(len(self.posts), 1)

    def test_a_waiting_draft_costs_no_thread_lookup(self):
        seen = []
        self.at(NOW, lambda *a: seen.append(a[0]) or self.gog(*a))
        self.assertNotIn("thread", seen)

    def test_a_guest_draft_does_not_wait(self):
        self.assertTrue(self.at(NOW, FakeGog(d1=draft(to="Guest <abc@guest.airbnb.com>"))).startswith("card "))

    def test_asking_for_one_draft_by_id_does_not_wait(self):
        out = draft_cards.run(only="d1", gog=self.gog, conf=dict(CONF, hours=[7, 16]), folder=self.dir, logs=self.logs, now=NOW,
                              send=lambda *a, **k: self.posts.append(a) or "55")
        self.assertTrue(out.startswith("card "))


class Send(Base):
    def setUp(self):
        super().setUp()
        self.cards()

    def test_a_tap_sends_the_carded_draft_and_confirms_it(self):
        r = self.tap()
        self.assertEqual((r["status"], len(self.gog.sent)), ("sent", 1))
        self.assertIn("Sent", r["text"])

    def test_second_tap_sends_nothing(self):
        card = self.events("carded")[0]["card"]
        self.tap(card)
        self.gog.drafts["d1"] = draft()
        self.assertEqual(self.tap(card)["status"], "sent")
        self.assertEqual(len(self.gog.sent), 1)

    def test_any_change_after_the_card_stops_the_send(self):
        changes = {"body": draft(html="<p>Other</p>", mid="m2"), "plain part only": draft(plain="Other", mid="m2"),
                   "to": draft(to="eve@x.test", mid="m2"), "cc": draft(Cc="eve@x.test", mid="m2"),
                   "bcc": draft(Bcc="eve@x.test", mid="m2"), "reply-to": draft(**{"Reply-To": "eve@x.test"}),
                   "file": draft(files=["a.pdf"], mid="m2")}
        for name, d in changes.items():
            with self.subTest(name):
                self.setUp()
                self.gog.drafts["d1"] = d
                self.assertEqual(self.tap()["status"], "edited")
                self.assertEqual(self.gog.sent, [])

    def test_a_swapped_attachment_of_the_same_name_and_size_stops_the_send(self):
        self.gog.drafts["d2"] = draft(files=["a.pdf"], mid="m5")
        self.cards()
        self.gog.drafts["d2"] = draft(files=["a.pdf"], mid="m6")
        self.assertEqual(self.tap()["status"], "edited")

    def test_same_content_resaved_by_gmail_still_sends(self):
        self.gog.drafts["d1"] = draft(mid="m9")
        self.assertEqual(self.tap()["status"], "sent")

    def test_only_justin_in_the_cards_own_chat(self):
        for who in ({"by": "8"}, {"by": ""}, {"chat": "-200"}, {"chat": "-999"}, {"msg": "56"}, {"msg": ""}):
            self.assertEqual(self.tap(**who)["status"], "refused")
        self.assertEqual(self.gog.sent, [])

    def test_unknown_card_and_action_are_refused(self):
        self.assertEqual(self.tap("nope")["status"], "refused")
        self.assertEqual(self.tap(action="rm")["status"], "refused")
        self.assertEqual(self.gog.sent, [])

    def test_declined_card_never_sends(self):
        self.assertEqual(self.tap(action="no")["status"], "declined")
        self.assertEqual(self.tap()["status"], "declined")
        self.assertEqual(self.gog.sent, [])

    def test_unclear_send_is_never_retried(self):
        self.gog.fail_send = RuntimeError("timeout")
        self.assertEqual(self.tap()["status"], "unknown")
        self.gog.fail_send = None
        self.assertEqual(self.tap()["status"], "unknown")
        self.assertEqual(len(self.gog.sent), 1)

    def test_send_without_the_sent_label_is_not_called_sent(self):
        self.gog.labels = ["DRAFT"]
        self.assertEqual(self.tap()["status"], "unknown")

    def test_crash_in_the_middle_of_a_send_blocks_the_next_tap(self):
        c = self.events("carded")[0]["card"]
        send_draft.log(self.dir, "sending", c)
        self.assertEqual(self.tap(c)["status"], "unknown")
        self.assertEqual(self.gog.sent, [])

    def test_unreadable_draft_can_be_tapped_again(self):
        self.gog.fail_get = RuntimeError("network")
        self.assertEqual(self.tap()["status"], "retry")
        self.gog.fail_get = None
        self.assertEqual(self.tap()["status"], "sent")

    def test_draft_already_gone(self):
        self.gog.drafts.clear()
        self.assertEqual(self.tap()["status"], "gone")

    def test_a_damaged_ledger_stops_everything(self):
        with open(self.dir / "ledger.jsonl", "a") as f:
            f.write("{broken\n")
        with self.assertRaises(ValueError):
            self.tap("x")


    def test_a_card_from_before_kinds_is_classified_on_tap_and_waits_below_level_two(self):
        ledger = self.dir / "ledger.jsonl"
        ledger.write_text("".join(json.dumps({k: v for k, v in e.items() if k != "kind"}) + "\n" for e in self.events()))
        self.assertNotIn("kind", self.events("carded")[0])
        send_draft.switch(None, self.dir, first_contact=1)  # this fake Gmail can't read threads: unreadable is first_contact
        before = len(self.events())
        r = self.tap()
        self.assertEqual((r["status"], self.gog.sent, len(self.events())), ("refused", [], before))
        self.assertIn("first contact", r["text"])
        send_draft.switch(None, self.dir, first_contact=2)
        self.assertEqual(self.tap()["status"], "sent")

    def test_edit_that_slips_in_during_the_send_is_reported(self):
        self.gog.swap = draft(html="<p>Slipped</p>")
        r = self.tap()
        self.assertEqual(r["status"], "sent")
        self.assertIn("differs from the card", r["text"])
        self.assertNotIn("differs", FakeResult.normal(self))

    def test_card_from_a_chat_no_longer_configured_is_refused(self):
        with unittest.mock.patch.dict(CONF, {"ea": "-300"}):
            self.assertEqual(self.tap()["status"], "refused")

    def test_unclear_send_blocks_every_card_for_the_same_text(self):
        first = self.events("carded")[0]
        self.gog.fail_send = RuntimeError("timeout")
        self.tap()
        send_draft.log(self.dir, "carded", "twin", **{k: v for k, v in first.items() if k not in ("ts", "event", "card")})
        self.gog.fail_send = None
        self.assertEqual(self.tap("twin")["status"], "unknown")
        self.assertEqual(len(self.gog.sent), 1)

    def test_failed_read_is_logged(self):
        self.gog.fail_get = RuntimeError("network")
        self.tap()
        self.assertEqual(self.events("failed")[0]["error"], "network")

    def test_odd_line_separators_do_not_break_the_ledger(self):
        send_draft.log(self.dir, "carded", "z", subject="a\u2028b")
        self.assertEqual(self.events()[-1]["subject"], "a\u2028b")


    def test_a_repeat_tap_leaves_the_card_alone(self):
        card = self.events("carded")[0]["card"]
        self.assertNotIn("again", self.tap(card))
        self.assertTrue(self.tap(card)["again"])

    def test_sent_files_are_not_claimed_as_checked(self):
        self.gog.drafts["d2"] = draft(files=["a.pdf"], mid="m5")
        self.cards()
        self.assertIn("files weren't re-checked", self.tap()["text"])


    def test_unclear_send_blocks_the_draft_even_after_an_edit(self):
        self.gog.fail_send = RuntimeError("timeout")
        self.tap()
        self.gog.drafts["d1"] = draft(html="<p>New</p>", plain="New")
        self.cards()
        self.assertEqual(self.posts[-1][2]["blocks"], [])
        self.assertIn("never confirmed", self.posts[-1][1])


class FakeResult:
    @staticmethod
    def normal(case):
        case.setUp()
        return case.tap()["text"]


class Cards(Base):
    def values(self, i=0):
        return [b["value"] for bl in self.posts[i][2]["blocks"] for b in bl.get("buttons", [])]

    def test_card_shows_everything_and_has_both_buttons(self):
        self.gog.drafts["d1"] = draft(files=["a.pdf"], Cc="lee@x.test", Bcc="bo@x.test")
        self.cards()
        chat, text, _ = self.posts[0]
        self.assertEqual(chat, "-100")
        for s in ("Kim <kim@x.test>", "lee@x.test", "bo@x.test", "Plan", "Hi Kim,", "the plan <https://x.test/a>", "a.pdf"):
            self.assertIn(s, text)
        card = self.events("carded")[0]["card"]
        self.assertEqual(self.values(), ["send:go." + card, "send:no." + card])

    def test_one_card_per_draft_until_it_changes(self):
        self.cards()
        self.cards()
        self.assertEqual(len(self.posts), 1)
        self.gog.drafts["d1"] = draft(html="<p>New</p>", plain="New")
        self.cards()
        self.assertEqual(len(self.posts), 2)
        self.assertEqual(len(self.events("edited")), 1)

    def test_no_card_for_his_own_old_or_half_written_drafts(self):
        old, fresh = draft(), draft()
        old["internalDate"] = str((NOW - 7200) * 1000)
        fresh["internalDate"] = str((NOW - 30) * 1000)
        self.gog.drafts = {"mine": draft(labels=["DRAFT"]), "old": old, "fresh": fresh}
        self.cards()
        self.assertEqual(self.posts, [])

    def test_logged_chief_of_staff_draft_goes_to_its_chat(self):
        self.logs["cos"].write_text("- x | follow-up | draft r123\n")
        self.gog.drafts = {"r123": draft(labels=["DRAFT"]), "r12": draft(labels=["DRAFT"], mid="m2")}
        self.cards()
        self.assertEqual([p[0] for p in self.posts], ["-200"])

    def test_no_send_button_when_it_cannot_be_shown_faithfully(self):
        for name, d in {"long": draft(html="<p>%s</p>" % ("word " * 900), plain=None),
                        "parts differ": draft(plain="Something else entirely"), "no recipient": draft(to="")}.items():
            with self.subTest(name):
                self.setUp()
                self.gog.drafts["d1"] = d
                self.cards()
                self.assertEqual(self.values(), [])
                self.assertIn("mail.google.com", self.posts[0][1])

    def test_email_text_cannot_break_out_of_the_code_block(self):
        self.gog.drafts["d1"] = draft(html="<p>a ``` b</p>", plain=None)
        self.cards()
        self.assertTrue(self.posts[0][1].rstrip().endswith("````"))

    def test_versions_that_differ_in_amount_or_link_get_no_send_button(self):
        for html, plain in (("Pay $100", "Pay -$100"), ("Pay $100", "Pay 100"), ("<a href='https://a.test'>x</a>", "x https://b.test")):
            with self.subTest(plain):
                self.setUp()
                self.gog.drafts["d1"] = draft(html=html, plain=plain)
                self.cards()
                self.assertEqual(self.values(), [])

    def test_addresses_and_bracketed_text_must_match_too(self):
        for html, plain in (("mail sam+billing@x.test", "mail sam.billing@x.test"), ("Hi", "Hi [image pay 100]"), ("Pay $100", "Pay - $100"), ("Pay &lt;100", "Pay >100"), ("$100", "($100)"), ("Fee: $100", "Fee:\n- $100"),
                            ("<a href='https://a.test/a_'>x</a>", "x https://a.test/a"),
                            ("<a href='https://a.test'>A</a> <a href='https://b.test'>B</a>", "A https://b.test B https://a.test")):
            with self.subTest(plain):
                self.setUp()
                self.gog.drafts["d1"] = draft(html=html, plain=plain)
                self.cards()
                self.assertEqual(self.values(), [])

    def test_text_after_a_block_starts_a_new_line(self):
        for tag in ("div", "p", "blockquote", "h2", "pre"):
            self.assertNotIn("$100", send_draft.html_text("<%s>Pay $10</%s>0" % (tag, tag))[0])

    def test_plain_version_may_leave_links_out(self):
        self.gog.drafts["d1"] = draft(plain="Hi Kim,\n\nSee the plan.")
        self.cards()
        self.assertEqual(len(self.values()), 2)

    def test_direction_tricks_anywhere_get_no_send_button(self):
        for d in (draft(html="", plain="a\u202eb"), draft(to="a\u202eb <kim@x.test>"), draft(files=["a\u202efdp.exe"]),
                  draft(html="<p>a\u202eb</p>", plain=None), draft(html="<p>a\u200fb</p>", plain=None), draft(html="<p>a\u061cb</p>", plain=None)):
            self.setUp()
            self.gog.drafts["d1"] = d
            self.cards()
            self.assertEqual(self.values(), [])

    def test_part_added_after_the_card_stops_the_send(self):
        self.cards()
        self.gog.drafts["d1"]["payload"]["parts"].append({"mimeType": "text/calendar", "body": {"size": 9}})
        self.assertEqual(self.tap()["status"], "edited")

    def test_bold_and_bullets_in_the_plain_version_still_match(self):
        self.gog.drafts["d1"] = draft(html="<p><b>Hi there</b>, Kim</p><ul><li>One</li></ul>", plain="*Hi there*, Kim\n\n* One")
        self.cards()
        self.assertEqual(len(self.values()), 2)

    def test_ordinary_email_styling_keeps_the_send_button(self):
        self.gog.drafts["d1"] = draft(plain=None, html="<div dir='ltr' style='font-family:Arial,sans-serif;font-size:12pt;color:rgb(34, 34, 34)'>"
                                      "Hi <a style='color:#1155cc;text-decoration:underline' href='https://x.test'>there</a></div>")
        self.cards()
        self.assertEqual(len(self.values()), 2)

    def test_every_link_target_is_printed(self):
        self.assertIn("<https://x.test/new>", send_draft.html_text("<a href='https://x.test/new'>https://x.test/old")[0])
        self.assertIn("<https://x.test/>", send_draft.html_text("<a href='https://x.test/'>https://x.test</a>")[0])
        self.assertIn("<https://a.test>", send_draft.html_text("<a href='https://a.test'>a <a href='https://b.test'>b</a>")[0])

    def test_body_it_cannot_decode_gets_no_send_button(self):
        for data, charset in ((b"Pay \xa3100", "utf-8"), (b"Pay \xa3100", "iso-8859-1")):
            with self.subTest(charset):
                self.setUp()
                d = draft(plain=None)
                d["payload"]["parts"][0].update(body={"data": base64.urlsafe_b64encode(data).decode()},
                                                headers=[{"name": "Content-Type", "value": 'text/html; charset="%s"' % charset}])
                self.gog.drafts["d1"] = d
                self.cards()
                self.assertEqual(self.values(), [])

    def test_missing_message_id_is_an_error_and_not_repeated(self):
        with self.assertRaises(SystemExit):
            draft_cards.run(gog=self.gog, conf=CONF, folder=self.dir, logs=self.logs, now=NOW, send=lambda *a, **k: None)
        self.cards()
        self.assertEqual(self.posts, [])

    def test_altered_linkedin_address_in_plain_sight(self):
        self.gog.drafts["d1"] = draft(html="<p>https://www.linkedin.com/in/justintsmith?utm_source=x</p>", plain=None)
        self.cards()
        self.assertEqual(self.values(), [])

    def test_unclosed_head_does_not_hide_the_body(self):
        self.assertIn("Pay", send_draft.html_text("<html><head><title>Hi</title><body>Pay $100</body></html>")[0])
        self.assertFalse(send_draft.html_text("<p>x</p><head>Pay")[1])

    def test_parts_the_card_does_not_show_get_no_send_button(self):
        d = draft()
        d["payload"]["parts"].append({"mimeType": "text/calendar", "body": {"data": b64("BEGIN:VCALENDAR")}})
        self.gog.drafts["d1"] = d
        self.cards()
        self.assertEqual(self.values(), [])

    def test_text_that_grows_when_escaped_counts_at_its_full_size(self):
        self.gog.drafts["d1"] = draft(html="<p>%s</p>" % ("&amp; " * 1000), plain=None)
        self.cards()
        self.assertEqual(self.values(), [])

    def test_no_owner_configured_stops_before_any_card(self):
        with unittest.mock.patch.dict(CONF):
            del CONF["owner"]
            with self.assertRaises(KeyError):
                self.cards()
        self.assertEqual(self.posts, [])

    def test_body_gmail_did_not_inline_gets_no_send_button(self):
        d = draft(plain=None)
        d["payload"]["parts"].append({"mimeType": "text/plain", "filename": "", "body": {"attachmentId": "a", "size": 500000}})
        self.gog.drafts["d1"] = d
        self.cards()
        self.assertEqual(self.values(), [])

    def test_wrong_linkedin_link_gets_no_send_button(self):
        good = "https://www.linkedin.com/in/justintsmith"
        for url, buttons in ((good, 2), ("https://www.google.com/url?q=" + good, 0), (good + "?utm_source=x", 0), (good + "/", 0), (good + "(x)", 0)):
            with self.subTest(url):
                self.setUp()
                self.gog.drafts["d1"] = draft(html="<a href='%s'>My LinkedIn</a>" % url, plain=None)
                self.cards()
                self.assertEqual(len(self.values()), buttons)

    def test_changed_draft_never_goes_to_an_old_chat(self):
        self.cards()
        self.gog.drafts["d1"] = draft(html="<p>New</p>", plain=None, labels=["DRAFT"])
        with unittest.mock.patch.dict(CONF, {"ea": "-300"}):
            self.cards()
        self.assertEqual([p[0] for p in self.posts], ["-100", "-300"])

    def test_one_broken_draft_does_not_stop_the_others(self):
        self.gog.drafts = {"bad": {"id": "x"}, "d1": draft()}
        self.assertIn("could not read 1", self.cards())
        self.assertEqual(len(self.posts), 1)

    def test_scan_does_not_overwrite_a_tap_made_while_it_ran(self):
        self.cards()
        card = self.events("carded")[0]["card"]
        self.gog.drafts["d1"] = draft(html="<p>New</p>", plain="New")
        draft_cards.run(gog=self.gog, conf=CONF, folder=self.dir, logs=self.logs, now=NOW,
                        send=lambda *a, **k: send_draft.log(self.dir, "unknown", card) or "56")
        self.assertEqual(send_draft.states(send_draft.load(self.dir))[card], "unknown")

    def test_table_cells_and_preformatted_text_stay_apart(self):
        self.gog.drafts["d1"] = draft(html="<table><tr><td>10</td><td>20</td></tr></table><pre>a  b\nc</pre>", plain=None)
        self.cards()
        self.assertRegex(self.posts[0][1], r"10 \| 20")
        self.assertIn("a  b\nc", self.posts[0][1])

    def test_markup_the_card_cannot_show_gets_no_send_button(self):
        for html in ("<s>50</s> 60", "10<sup>2</sup>", "<style>p{display:none}</style><p>x</p>", "<p style='display: none'>x</p>",
                     "<p style='text-decoration:line-through'>x</p>", "$10<span style='display:block'>0</span>",
                     "<span style='color:transparent'>x</span>", "<span style='color:#fff'>x</span>", "<font color='white'>x</font>",
                     "<span style='font-size:1px'>x</span>", "<p dir='rtl'>x</p>", "a\u202eb", "$10<center>0</center>",
                     "<html><head><title>S</title>Pay $100<body>Hi</body></html>", "<p style='margin-left:-999px'>x</p>"):
            with self.subTest(html):
                self.setUp()
                self.gog.drafts["d1"] = draft(html=html, plain=None)
                self.cards()
                self.assertEqual(self.values(), [])

    def test_draft_changed_back_gets_a_new_card(self):
        a, b = draft(), draft(html="<p>B</p>", plain="B")
        for d in (b, a):
            self.cards()
            self.gog.drafts["d1"] = d
        self.cards()
        self.assertEqual(len(self.posts), 3)
        self.assertEqual(self.tap()["status"], "sent")

    def test_overlapping_scans_post_one_card(self):
        posts = []

        def slow(*a, **k):
            time.sleep(0.05)
            posts.append(a)
            return "55"
        with ThreadPoolExecutor(3) as pool:
            runs = [pool.submit(draft_cards.run, gog=self.gog, conf=CONF, folder=self.dir, logs=self.logs, now=NOW, send=slow) for _ in range(3)]
            [r.result() for r in runs]  # raises if a scan failed
        self.assertEqual(len(posts), 1)
        self.assertEqual(self.tap()["status"], "sent")

    def test_a_card_that_fails_to_post_does_not_stop_the_others(self):
        self.gog.drafts["d2"] = draft(mid="m2")
        self.logs["cos"].write_text("d1")

        def send(chat, *a):
            if chat == "-200":
                raise SystemExit("chat gone")
            self.posts.append(a)
            return "55"
        with self.assertRaisesRegex(SystemExit, "chat gone"):
            draft_cards.run(gog=self.gog, conf=CONF, folder=self.dir, logs=self.logs, now=NOW, send=send)
        self.assertEqual([e["draft"] for e in self.events("carded")], ["d2"])

    def test_a_gap_left_for_justin_gets_no_send_button(self):
        self.gog.drafts["d1"] = draft(html="<p>I'll send it by [JUSTIN: date].</p>", plain=None)
        self.cards()
        self.assertEqual(self.values(), [])
        self.assertIn("[JUSTIN:", self.posts[0][1].split("```")[0])

    def test_encoded_direction_tricks_images_and_code_blocks_get_no_send_button(self):
        for html in ("Total: &#x202e;001$&#x202c;", "<a href='https://x.test/&#x202e;a'>x</a>", "Hi <img src='https://x.test/price.png' alt='logo'>",
                     "<pre>if ok:\n    pay()</pre>"):
            with self.subTest(html):
                self.setUp()
                self.gog.drafts["d1"] = draft(html=html, plain=None)
                self.cards()
                self.assertEqual(self.values(), [])

    def test_links_must_be_the_same_in_both_versions(self):
        self.assertFalse(send_draft.matches("Pay <https://b.test/pay?account=123>", "Pay https://b.test/pay ?account=123"))
        self.assertFalse(send_draft.matches("Pay https://b.test/pay?a=1", "Pay https://b.test/pay ?a=1"))
        self.assertTrue(send_draft.matches("Pay <https://b.test/pay?a=1>.", "Pay (https://b.test/pay?a=1)."))

    def test_a_slow_send_does_not_hold_up_another_draft(self):
        self.gog.drafts["d2"] = draft(mid="m2")
        self.cards()
        slow, other = [e["card"] for e in sorted(self.events("carded"), key=lambda e: e["draft"])]
        reached, release, real = threading.Event(), threading.Event(), self.gog

        def gog(*a):
            if a[:2] == ("drafts", "send"):
                reached.set()
                release.wait(5)
            return real(*a)
        with ThreadPoolExecutor(2) as pool:
            first = pool.submit(send_draft.tap, slow, "go", "7", "-100", "55", gog=gog, conf=CONF, folder=self.dir)
            reached.wait(5)
            second = pool.submit(self.tap, other, "no")
            try:
                self.assertEqual(second.result(timeout=2)["status"], "declined")
            finally:
                release.set()
            self.assertEqual(first.result()["status"], "sent")

    def test_an_empty_header_does_not_break_the_card(self):
        self.gog.drafts["d1"]["payload"]["headers"].append({"name": "Cc"})  # Gmail leaves out an empty value
        self.cards()
        self.assertEqual(len(self.values()), 2)

    def test_only_a_plain_email_layout_gets_a_send_button(self):
        text = {"mimeType": "text/plain", "body": {"data": b64("Hi")}}
        html = {"mimeType": "text/html", "body": {"data": b64("<p>Hi</p>")}}
        named = dict(html, filename="terms.html", headers=[{"name": "Content-Disposition", "value": "inline; filename=terms.html"}])
        alt, mixed = "multipart/alternative", "multipart/mixed"
        for parts, ok in (((alt, [text, html]), True), ((mixed, [{"mimeType": alt, "parts": [text, html]}]), True), ((mixed, [html]), True),
                          ((alt, [text, text]), False), ((mixed, [text, text]), False), ((mixed, [html, html]), False), ((alt, [html, text]), False),
                          ((mixed, [html, named]), False), ((mixed, [html, {"mimeType": "message/rfc822", "filename": "x.eml", "parts": [text]}]), False)):
            with self.subTest(parts):
                self.setUp()
                self.gog.drafts["d1"]["payload"].update(mimeType=parts[0], parts=parts[1])
                self.cards()
                self.assertEqual(len(self.values()), 2 if ok else 0)

    def test_html_outside_the_short_list_gets_no_send_button(self):
        for html in ("<html><title>Do not </title><body>pay $100</body></html>", "Pay $10<!--[if mso]>0<![endif]-->", "<![CDATA[x]]>Hi",
                     "<span style='padding-right:40px'>$10</span>0", "<ol><li value='2'>Postpone</li></ol>", "<ol reversed><li>a</li></ol>",
                     "<ol type='a'><li>a</li></ol>", "<a href='https://a.test' href='https://b.test'>x</a>", "<p style='line-height:0'>x</p>",
                     "<p style='font-family:Wingdings'>x</p>", "<p style='margin-left:9999px'>x</p>", "<p onclick='x'>x</p>",
                     "<div style='mso-hide:all'>Do not</div>pay $100", "<a href='https://x.test'>Pay $10</a>0",
                     "<a href='https://x.test'>Pay $10</a><b>0</b>", "Pay $10</br>0", "<table><tr><td>1</td></tr></table>", "<p style='margin:calc(0px)'>x</p>"):
            with self.subTest(html):
                self.setUp()
                self.gog.drafts["d1"] = draft(html=html, plain=None)
                self.cards()
                self.assertEqual(self.values(), [])

    def test_spaces_inside_amounts_and_addresses_count(self):
        self.assertFalse(send_draft.matches("Price $1.50", "Price $1 .50"))
        self.assertFalse(send_draft.matches("kim@example.com", "kim@example .com"))
        self.assertTrue(send_draft.matches("See the plan <https://x.test/a>.", "See the plan https://x.test/a."))

    def test_pending_card_moves_when_the_desk_chat_changes(self):
        self.cards()
        old = self.events("carded")[-1]["card"]
        with unittest.mock.patch.dict(CONF, ea="-300"):
            self.cards()
            self.cards()
            self.assertEqual([p[0] for p in self.posts], ["-100", "-300"])
            self.assertEqual(self.tap(chat="-300")["status"], "sent")
        self.assertEqual(send_draft.states(self.events())[old], "edited")

    def test_empty_html_version_or_flowed_text_gets_no_send_button(self):
        fp = send_draft.read_draft("d1", FakeGog(d1=draft(html="", plain="Hi")))["fp"]
        only = draft(plain="Hi")
        only["payload"]["parts"].pop()
        self.assertNotEqual(fp, send_draft.read_draft("d1", FakeGog(d1=only))["fp"])
        flowed = copy.deepcopy(only)
        flowed["payload"]["parts"][0]["headers"] = [{"name": "Content-Type", "value": "text/plain; charset=UTF-8; format=flowed; delsp=yes"}]
        for d, buttons in ((draft(html="", plain="Hi"), 0), (flowed, 0), (only, 2)):
            self.setUp()
            self.gog.drafts["d1"] = d
            self.cards()
            self.assertEqual(len(self.values()), buttons)

    def test_resaved_chief_of_staff_draft_stays_in_its_chat(self):
        self.logs["cos"].write_text("m1")
        self.cards()
        self.gog.drafts["d1"] = draft(html="<p>New</p>", plain="New", mid="m2")
        self.cards()
        self.assertEqual([p[0] for p in self.posts], ["-200", "-200"])

    def test_unclear_send_says_why(self):
        self.cards()
        self.gog.fail_send = RuntimeError("quota exceeded")
        self.assertIn("quota exceeded", self.tap()["text"])

    def test_two_taps_at_once_send_once(self):
        self.cards()
        with ThreadPoolExecutor(4) as pool:
            got = [r.result()["status"] for r in [pool.submit(self.tap) for _ in range(4)]]
        self.assertEqual((got, len(self.gog.sent)), (["sent"] * 4, 1))

    def test_numbered_lists_match_the_plain_version(self):
        self.gog.drafts["d1"] = draft(html="<ol><li>One</li><li>Two</li></ol><ul><li>Dot</li></ul>", plain="1. One\n2. Two\n- Dot")
        self.cards()
        self.assertIn("1. One\n2. Two", self.posts[0][1])
        self.assertEqual(len(self.values()), 2)

    def test_wrapped_google_links_are_flagged(self):
        self.gog.drafts["d1"] = draft(html="<a href='https://www.google.com/url?q=https://x.test'>plan</a>", plain=None)
        self.cards()
        self.assertIn("Google redirect", self.posts[0][1].split("```")[0])

    def test_dry_run_posts_and_logs_nothing(self):
        self.assertIn("kim@x.test", self.cards(dry=True))
        self.assertEqual((self.posts, self.events()), ([], []))

    def test_first_run_only_sets_the_start_time(self):
        (self.dir / "since").unlink()
        self.cards()
        self.assertEqual(self.posts, [])
        self.assertTrue((self.dir / "since").exists())


class Missing(Base):
    def setUp(self):
        super().setUp()
        self.cards()
        self.card = self.events("carded")[0]["card"]
        send_draft.log(self.dir, "carded", "q", draft=send_draft.QUESTION, fp="", chat="-100", desk="ea", msg="9", sendable=False)
        self.kept = self.gog.drafts.pop("d1")

    def test_a_card_whose_draft_left_the_list_is_marked_once(self):
        self.cards()
        self.cards()
        self.assertEqual([e["card"] for e in self.events("missing")], [self.card])

    def test_not_marked_on_dry_or_single_draft_runs(self):
        self.cards(dry=True)
        self.cards(only="d1")
        self.assertEqual(self.events("missing"), [])

    def test_not_marked_when_the_list_call_fails(self):
        real = self.gog

        def broken(*a):
            if a[:2] == ("drafts", "list"):
                raise RuntimeError("network")
            return real(*a)
        self.gog = broken
        with self.assertRaises(RuntimeError):
            self.cards()
        self.assertEqual(self.events("missing"), [])

    def test_a_tap_after_missing_behaves_as_before(self):
        self.cards()
        self.assertEqual(send_draft.states(self.events())[self.card], "carded")
        self.assertEqual(self.tap(self.card)["status"], "gone")
        self.setUp()
        self.cards()
        self.gog.drafts["d1"] = self.kept  # the list was wrong
        self.assertEqual(self.tap(self.card)["status"], "sent")

    def test_a_decided_card_is_not_marked(self):
        self.gog.drafts["d1"] = self.kept
        self.assertEqual(self.tap(self.card)["status"], "sent")  # Gmail drops a sent draft from the list
        self.cards()
        self.assertEqual(self.events("missing"), [])

    def test_a_draft_listed_again_is_found_once_and_waits_again_from_when_it_was_shown(self):
        import auto_send
        shown = self.events("carded")[0]["ts"]
        self.cards()
        self.assertEqual(auto_send._decisions(self.events())[2], [])
        self.gog.drafts["d1"] = self.kept
        self.cards()
        self.cards()
        self.assertEqual([e["event"] for e in self.events() if e["event"] in ("missing", "found")], ["missing", "found"])
        self.assertEqual([e["ts"] for e in auto_send._decisions(self.events())[2]], [shown])
        del self.gog.drafts["d1"]
        self.cards()
        self.gog.drafts["d1"] = self.kept
        self.cards()
        self.assertEqual([e["event"] for e in self.events() if e["event"] in ("missing", "found")], ["missing", "found", "missing", "found"])
        self.assertEqual(send_draft.states(self.events())[self.card], "carded")

    def test_a_reappearing_draft_gets_no_second_card(self):
        self.cards()
        self.gog.drafts["d1"] = self.kept
        self.cards()
        self.assertEqual(len([e for e in self.events("carded") if e["draft"] == "d1"]), 1)


if __name__ == "__main__":
    unittest.main()
