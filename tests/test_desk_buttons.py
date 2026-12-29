"""Tests for scripts/desk_buttons.py (spec/SPEC-claude-surface.md, Telegram addition). Run: python3 tests/test_desk_buttons.py"""
import importlib.util
import json
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
spec = importlib.util.spec_from_file_location("buttons", ROOT / "scripts/desk_buttons.py")
buttons = importlib.util.module_from_spec(spec)
spec.loader.exec_module(buttons)

NOW = datetime.fromisoformat("2026-12-04T06:05:00-07:00")

BRIEF = """**🎯 Decisions**
1 - Two unsent drafts: send both.
2 - Rental floor price with Jo.

**📅 Today**
• **1:30** Jeanell Greene, Meet

**🔁 Open loops**
1 - Email Kim about the three-way call.

---
run notes
"""

ACTIONS = "- 2026-12-04 09:25 | telegram | ea-brief-2026-12-04#decisions-1 | Sent | r1\n"


class Buttons(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = Path(self.tmp.name)
        self.desk = dict(buttons.DESKS["ea"], folder=self.mem, chat="-100")
        (self.mem / "ea-brief-2026-12-04.md").write_text(BRIEF)
        self.sent = []

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, stem="ea-brief", dry=False):
        return buttons.run(stem, NOW, desk=self.desk, dry=dry, send=lambda *a: self.sent.append(a))

    def test_buttons_for_open_items_in_actionable_sections_only(self):
        self.run_it()
        (chat, text, pres), = self.sent
        self.assertEqual(chat, "-100")
        self.assertTrue(all(len(x["buttons"]) == 1 for x in pres["blocks"]))  # one per row
        labels = [(b["label"], b["value"]) for x in pres["blocks"] for b in x["buttons"]]
        self.assertEqual(labels, [("1. Review Two unsent drafts", "do ea-brief-2026-12-04#decisions-1"),
                                  ("2. Review Rental floor price with Jo", "do ea-brief-2026-12-04#decisions-2"),
                                  ("3. Review Email Kim about the three-way call", "do ea-brief-2026-12-04#open-loops-1")])
        self.assertEqual(text, "Tap to act on this morning's EA brief:")

    def test_written_labels_are_used_and_capped_at_ten_words(self):
        (self.mem / "ea-brief-2026-12-04.md").write_text(
            BRIEF + "button decisions-1: Send Sam and Lee drafts.\nbutton open-loops-1: Email Kim per Robin's ask about the spring rental rate today please\n")
        self.run_it()
        labels = [b["label"] for x in self.sent[0][2]["blocks"] for b in x["buttons"]]
        self.assertEqual(labels, ["1. Send Sam and Lee drafts", "2. Review Rental floor price with Jo",
                                  "3. Email Kim per Robin's ask about the spring rental rate"])

    def test_fallback_label_strips_markup_and_markers(self):
        self.assertEqual(buttons.describe("💰 **Acme and Co** holds $120 [(source)](https://x) for you"), "Review Acme and Co holds $120 for you")

    def test_label_never_ends_on_a_dangling_connector(self):
        self.assertEqual(buttons.describe("Tap Send on the SOW card for Ana and then tell me about the next step"), "Review Tap Send on the SOW card for Ana")
        self.assertEqual(buttons.describe("x", "Review 3:30 PM leave for"), "Review 3:30 PM leave")
        self.assertEqual(buttons.describe("x", "Open SOW send card"), "Open SOW send card")

    def test_shortened_section_name_still_finds_the_written_label(self):
        labels = {"to-do-3": "Draft yes to Pat", "open-loops-1": "Remind about Lee"}
        self.assertEqual(buttons.find_label(labels, "tomorrow-s-to-do", 3), "Draft yes to Pat")
        self.assertEqual(buttons.find_label(labels, "open-loops", 1), "Remind about Lee")
        self.assertIsNone(buttons.find_label(labels, "tomorrow-s-to-do", 4))
        self.assertIsNone(buttons.find_label(labels, "decisions", 3))

    def test_done_items_get_no_button(self):
        (self.mem / "ea-actions.md").write_text(ACTIONS)
        self.run_it()
        values = [b["value"] for x in self.sent[0][2]["blocks"] for b in x["buttons"]]
        self.assertNotIn("do ea-brief-2026-12-04#decisions-1", values)
        self.assertEqual(len(values), 2)

    def test_value_over_telegram_limit_is_skipped(self):
        (self.mem / "ea-brief-2026-12-04.md").write_text(
            "**🎯 Decisions with a very long section title that runs on**\n1 - x\n")
        self.assertEqual(self.run_it(), "nothing open")
        self.assertEqual(self.sent, [])

    def test_split_sends_one_button_per_message(self):
        out = buttons.run("ea-brief", NOW, desk=self.desk, send=lambda *a: self.sent.append(a), split=True)
        self.assertIn("single-button", out)
        self.assertEqual(self.sent[0][2], {"blocks": []})  # header, no buttons
        for msg in self.sent[1:]:
            self.assertEqual(len(msg[2]["blocks"]), 1)
            self.assertEqual(len(msg[2]["blocks"][0]["buttons"]), 1)
            self.assertTrue(msg[2]["blocks"][0]["buttons"][0]["value"].startswith("do "))

    def test_nothing_open_sends_nothing(self):
        (self.mem / "ea-actions.md").write_text(
            ACTIONS + "- 2026-12-04 09:30 | telegram | ea-brief-2026-12-04#decisions-2 | x | -\n"
            "- 2026-12-04 09:31 | telegram | ea-brief-2026-12-04#open-loops-1 | x | -\n")
        self.assertEqual(self.run_it(), "nothing open")
        self.assertEqual(self.sent, [])

    def test_missing_archive_sends_nothing(self):
        (self.mem / "ea-brief-2026-12-04.md").unlink()
        self.assertIn("no archive", self.run_it())
        self.assertEqual(self.sent, [])

    def test_dry_run_prints_and_does_not_send(self):
        out = self.run_it(dry=True)
        self.assertEqual(self.sent, [])
        self.assertEqual(json.loads(out)["chat"], "-100")

    def test_cos_desk_sections(self):
        self.assertIn("needs-you", buttons.DESKS["cos"]["sections"])

    def test_chat_ids_come_from_the_local_file(self):
        f = self.mem / "chats.json"
        f.write_text('{"ea": "-1", "cos": "-2"}')
        self.assertEqual(buttons.chat_for("cos", f), "-2")
        with self.assertRaises(SystemExit):
            buttons.chat_for("ea", self.mem / "missing.json")


if __name__ == "__main__":
    unittest.main()
