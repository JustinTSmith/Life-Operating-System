"""Tests for scripts/desk_mcp.py (spec/SPEC-claude-surface.md). Run: python3 tests/test_desk_mcp.py"""
import importlib.util
import io
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("desk", ROOT / "scripts/desk_mcp.py")
desk = importlib.util.module_from_spec(spec)
spec.loader.exec_module(desk)

NOW = datetime.fromisoformat("2026-12-03T09:00:00-07:00")

BRIEF = """**🎯 Decisions**
1 - 💰 Acme and Co still holds $120.00 for you.
2 - Vendor found no December charge.

**📅 Today**
• **11:00** Sam Example research interview, Zoom, 20 min.
• **5:00** School pickup is yours.

**✅ Tomorrow's to-do**
1 - Call the bank

---

Run notes
1 - not an item
"""

ACTIONS = """# EA action log

2. After acting, append ONE line: `- YYYY-MM-DD HH:MM | telegram|claude | <key> | ...`
   e.g. `ea-brief-2026-11-11#decisions-2`.

## Log
- 2026-12-03 09:25 | telegram | ea-brief-2026-12-03#decisions-1 | Drafted reply to Pat | r334
"""


class Parse(unittest.TestCase):
    def test_sections_items_and_keys(self):
        secs = desk.parse_archive(BRIEF, "ea-brief-2026-12-03")
        self.assertEqual([s["title"] for s in secs], ["🎯 Decisions", "📅 Today", "✅ Tomorrow's to-do"])
        self.assertEqual([s["slug"] for s in secs], ["decisions", "today", "tomorrow-s-to-do"])
        d = secs[0]["items"]
        self.assertEqual([(i["n"], i["key"]) for i in d],
                         [(1, "ea-brief-2026-12-03#decisions-1"), (2, "ea-brief-2026-12-03#decisions-2")])
        self.assertEqual(d[0]["text"], "💰 Acme and Co still holds $120.00 for you.")

    def test_bullets_are_numbered_by_position(self):
        today = desk.parse_archive(BRIEF, "ea-brief-2026-12-03")[1]["items"]
        self.assertEqual([i["key"] for i in today], ["ea-brief-2026-12-03#today-1", "ea-brief-2026-12-03#today-2"])
        self.assertEqual(today[0]["text"], "**11:00** Sam Example research interview, Zoom, 20 min.")

    def test_heading_with_a_note_in_brackets_starts_a_section(self):
        secs = desk.parse_archive("**🎯 Decisions**\n1 - Pick one\n\n**📅 Today** (Eastern, on the road)\n• **2:00 PM** call", "x")
        self.assertEqual([(s["slug"], len(s["items"])) for s in secs], [("decisions", 1), ("today", 1)])

    def test_run_notes_below_the_rule_are_ignored(self):
        texts = [i["text"] for s in desk.parse_archive(BRIEF, "x") for i in s["items"]]
        self.assertNotIn("not an item", texts)

    def test_done_keys_reads_only_log_lines(self):
        self.assertEqual(desk.done_keys(ACTIONS), {"ea-brief-2026-12-03#decisions-1"})

    def test_done_keys_needs_all_fields(self):
        self.assertEqual(desk.done_keys("- 09:00 | telegram | ea-brief-2026-12-03#decisions-1\n"), set())


class Today(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = Path(self.tmp.name)
        self.desks = (("ea", self.mem, ("ea-brief", "ea-wrap"), "ea-actions.md"),)

    def tearDown(self):
        self.tmp.cleanup()

    def test_marks_done_and_reports_missing(self):
        (self.mem / "ea-brief-2026-12-03.md").write_text(BRIEF)
        (self.mem / "ea-actions.md").write_text(ACTIONS)
        out = desk.desk_today(NOW, self.desks)
        self.assertEqual(out["date"], "2026-12-03")
        brief, wrap = out["desks"][0]["archives"]
        self.assertEqual(brief["name"], "ea-brief-2026-12-03")
        self.assertEqual([i["done"] for i in brief["sections"][0]["items"]], [True, False])
        self.assertEqual(wrap, {"name": "ea-wrap-2026-12-03", "missing": True})

    def test_local_day_is_gmt_minus_7(self):
        # 07:30Z is 00:30 on 4 Dec at UTC-7 but 23:30 on 3 Dec at UTC-8 (stale Vancouver tzdata)
        self.assertEqual(desk.desk_today(datetime.fromisoformat("2026-12-04T07:30:00+00:00"), self.desks)["date"], "2026-12-04")
        self.assertEqual(desk.desk_today(datetime.fromisoformat("2026-12-04T06:59:00+00:00"), self.desks)["date"], "2026-12-03")

    def test_no_actions_file_means_nothing_done(self):
        (self.mem / "ea-brief-2026-12-03.md").write_text(BRIEF)
        items = desk.desk_today(NOW, self.desks)["desks"][0]["archives"][0]["sections"][0]["items"]
        self.assertEqual([i["done"] for i in items], [False, False])


class Act(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.mem = Path(self.tmp.name)
        self.desks = (("ea", self.mem, ("ea-brief", "ea-wrap"), "ea-actions.md"),)
        (self.mem / "ea-brief-2026-12-03.md").write_text(BRIEF)
        (self.mem / "ea-actions.md").write_text(ACTIONS)
        self.calls = []

    def tearDown(self):
        self.tmp.cleanup()

    def act(self, key, note=None):
        def run(argv):
            self.calls.append(argv)
            return "Drafted the reply."
        return desk.desk_act(key, note, NOW, self.desks, run)

    def test_open_item_goes_to_its_agent(self):
        out = self.act("ea-brief-2026-12-03#decisions-2", "keep it short")
        self.assertEqual(out, {"ok": True, "agent": "ea", "key": "ea-brief-2026-12-03#decisions-2",
                               "reply": "Drafted the reply."})
        argv, = self.calls
        self.assertEqual(argv[:6], [desk.OPENCLAW, "agent", "--agent", "ea", "--session-key", "agent:ea:desk-2026-12-03"])
        self.assertEqual(argv[-1], "From the Claude desk: do ea-brief-2026-12-03#decisions-2. keep it short")

    def test_done_item_is_refused(self):
        out = self.act("ea-brief-2026-12-03#decisions-1")
        self.assertFalse(out["ok"])
        self.assertIn("already done", out["error"])
        self.assertEqual(self.calls, [])

    def test_unknown_key_is_refused(self):
        for key in ("ea-brief-2026-12-03#decisions-9", "ea-brief-2026-12-02#decisions-2", "rm -rf"):
            self.assertFalse(self.act(key)["ok"], key)
        self.assertEqual(self.calls, [])

    def test_ambiguous_key_is_refused(self):
        (self.mem / "ea-brief-2026-12-03.md").write_text("**Decisions**\n1 - a\n1 - b\n")
        out = self.act("ea-brief-2026-12-03#decisions-1")
        self.assertIn("ambiguous", out["error"])
        self.assertEqual(self.calls, [])

    def test_note_is_one_bounded_line_and_timeout_is_seconds(self):
        self.act("ea-brief-2026-12-03#decisions-2", "line one\nline two  " + "x" * 900)
        argv = self.calls[0]
        self.assertNotIn("\n", argv[-1])
        self.assertLessEqual(len(argv[-1]), 60 + desk.NOTE_MAX)
        self.assertEqual(argv[argv.index("--timeout") + 1], "540")

    def test_key_in_flight_is_refused(self):
        desk.RUNNING.add("ea-brief-2026-12-03#decisions-2")
        try:
            self.assertIn("already running", self.act("ea-brief-2026-12-03#decisions-2")["error"])
        finally:
            desk.RUNNING.discard("ea-brief-2026-12-03#decisions-2")
        self.assertEqual(self.calls, [])
        self.act("ea-brief-2026-12-03#decisions-2")
        self.assertEqual(len(self.calls), 1)  # and released afterwards

    def test_agent_failure_is_reported_not_raised(self):
        def boom(argv):
            raise RuntimeError("gateway down")
        out = desk.desk_act("ea-brief-2026-12-03#decisions-2", None, NOW, self.desks, boom)
        self.assertFalse(out["ok"])
        self.assertIn("gateway down", out["error"])


class Protocol(unittest.TestCase):
    def rpc(self, *msgs):
        out = io.StringIO()
        desk.serve(io.StringIO("".join(json.dumps(m) + "\n" for m in msgs)), out, today=lambda: {"date": "x"})
        return [json.loads(l) for l in out.getvalue().splitlines()]

    def test_initialize_list_and_call(self):
        init, listed, called = self.rpc(
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "desk_today", "arguments": {}}})
        self.assertEqual(init["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual([t["name"] for t in listed["result"]["tools"]], ["desk_today", "desk_act"])
        self.assertEqual([t["annotations"]["readOnlyHint"] for t in listed["result"]["tools"]], [True, False])
        self.assertEqual(called["id"], 3)
        self.assertEqual(called["result"]["structuredContent"], {"date": "x"})
        self.assertEqual(json.loads(called["result"]["content"][0]["text"]), {"date": "x"})

    def test_act_call_passes_arguments(self):
        out = io.StringIO()
        seen = []
        desk.serve(io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "desk_act", "arguments": {"key": "k", "note": "n"}}}) + "\n"), out,
            today=lambda: {}, act=lambda key, note=None: seen.append((key, note)) or {"ok": False, "error": "x"})
        reply = json.loads(out.getvalue())
        self.assertEqual(seen, [("k", "n")])
        self.assertTrue(reply["result"]["isError"])

    def test_bad_lines_get_errors_and_the_server_keeps_going(self):
        out = io.StringIO()
        desk.serve(io.StringIO('not json\n[1,2]\n{"jsonrpc":"2.0","id":3,"method":"ping"}\n'), out, today=lambda: {})
        parse, invalid, ping = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual(parse["error"]["code"], -32700)
        self.assertEqual(invalid["error"]["code"], -32600)
        self.assertEqual(ping["result"], {})

    def test_unknown_method_and_tool_are_errors(self):
        bad_method, bad_tool = self.rpc({"jsonrpc": "2.0", "id": 1, "method": "nope"},
                                        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "rm"}})
        self.assertEqual(bad_method["error"]["code"], -32601)
        self.assertTrue(bad_tool["result"]["isError"])


if __name__ == "__main__":
    unittest.main()
