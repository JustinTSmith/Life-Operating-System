#!/usr/bin/env python3
"""Local MCP server for the Claude desktop Desk page (spec/SPEC-claude-surface.md).

Read side (T34): `desk_today` turns today's EA and Chief of Staff archives into sections and
numbered items, each with the key the actions logs use, marked done when the key is logged.
Standard library only; MCP over stdio is newline-delimited JSON-RPC.

    python3 scripts/desk_mcp.py            # serve over stdio (registered in Claude desktop as `desk`)
    python3 scripts/desk_mcp.py --today    # print desk_today as JSON
"""
import json
import re
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path

TZ = timezone(timedelta(hours=-7))  # Etc/GMT+7, in code (see CLAUDE.md tzdata note)
HOME = Path.home()
DESKS = (  # (agent, memory folder, archive stems shown in order, actions log)
    ("ea", HOME / ".openclaw/workspace-ea/memory", ("ea-brief", "ea-wrap"), "ea-actions.md"),
    ("cos", HOME / ".openclaw/workspace-cos/memory", ("cos-brief", "cos-wrap"), "cos-actions.md"),
)
HEADER = re.compile(r"^\*\*(.+?)\*\*\s*(?:\([^)]*\))?$")  # "**📅 Today** (Eastern)" is a heading too
NUMBERED = re.compile(r"^(\d+)\s*[-.)]\s+(.*)$")
BULLET = re.compile(r"^[•*-]\s+(.*)$")


def slug(title):
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def parse_archive(text, stem):
    """Sections of the message above the first `---` line, with keys `<stem>#<slug>-<n>`."""
    sections = []
    for line in text.split("\n---\n")[0].splitlines():
        line = line.strip()
        if m := HEADER.match(line):
            sections.append({"title": m.group(1).strip(), "slug": slug(m.group(1)), "items": []})
        elif sections and (m := NUMBERED.match(line) or BULLET.match(line)):
            items = sections[-1]["items"]
            n, text = (int(m.group(1)), m.group(2)) if m.re is NUMBERED else (len(items) + 1, m.group(1))
            items.append({"n": n, "text": text.strip(), "key": "%s#%s-%d" % (stem, sections[-1]["slug"], n)})
    return sections


def done_keys(actions):
    """Keys from the log lines (`- time | source | key | what | evidence`)."""
    return {p[2].strip() for line in actions.splitlines() if line.startswith("- ")
            for p in [line.split(" | ")] if len(p) >= 4}


def desk_today(now=None, desks=DESKS):
    day = (now or datetime.now(timezone.utc)).astimezone(TZ).strftime("%Y-%m-%d")
    out = {"date": day, "desks": []}
    for agent, folder, stems, log in desks:
        actions = folder / log
        done = done_keys(actions.read_text()) if actions.exists() else set()
        archives = []
        for stem in stems:
            name = "%s-%s" % (stem, day)
            f = folder / (name + ".md")
            if not f.exists():
                archives.append({"name": name, "missing": True})
                continue
            sections = parse_archive(f.read_text(), name)
            for s in sections:
                for i in s["items"]:
                    i["done"] = i["key"] in done
            archives.append({"name": name, "sections": sections})
        out["desks"].append({"agent": agent, "archives": archives})
    return out


OPENCLAW = str(HOME / ".local/bin/openclaw")


def run_agent(argv):
    r = subprocess.run(argv, capture_output=True, text=True, timeout=600)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip()[-300:] or "exit %d" % r.returncode)
    return r.stdout.strip()


NOTE_MAX = 500
RUNNING = set()  # keys with an agent call in flight; a second press must not run the agent twice
RUNNING_LOCK = threading.Lock()


def desk_act(key, note=None, now=None, desks=DESKS, run=run_agent):
    """Hand one of today's open items to the agent that owns it (T36). The agent acts and logs it."""
    today = desk_today(now, desks)
    hits = [(d, i) for d in today["desks"] for a in d["archives"] for s in a.get("sections", ())
            for i in s["items"] if i["key"] == key]
    if not hits:
        return {"ok": False, "key": key, "error": "not an item in today's archives"}
    if len(hits) > 1:  # a repeated section title or restarted numbering: refuse rather than guess
        return {"ok": False, "key": key, "error": "ambiguous key: %d items share it; reply in Telegram instead" % len(hits)}
    d, item = hits[0]
    if item["done"]:
        return {"ok": False, "key": key, "error": "already done (in %s-actions.md)" % d["agent"]}
    note = " ".join(str(note or "").split())[:NOTE_MAX]  # one line, bounded
    with RUNNING_LOCK:
        if key in RUNNING:
            return {"ok": False, "key": key, "error": "already running; wait for its reply"}
        RUNNING.add(key)
    msg = "From the Claude desk: do %s." % key + (" %s" % note if note else "")
    argv = [OPENCLAW, "agent", "--agent", d["agent"], "--session-key",
            "agent:%s:desk-%s" % (d["agent"], today["date"]), "--timeout", "540", "--message", msg]
    try:
        return {"ok": True, "agent": d["agent"], "key": key, "reply": run(argv)}
    except Exception as e:  # noqa: BLE001 — the page shows the failure
        return {"ok": False, "key": key, "error": "agent call failed: %s" % e}
    finally:
        with RUNNING_LOCK:
            RUNNING.discard(key)


TOOLS = [{
    "name": "desk_today",
    "description": "Today's EA and Chief of Staff briefs and wraps as numbered items with their keys, "
                   "each marked done if the item is in the agent's actions log. Read-only.",
    "inputSchema": {"type": "object", "properties": {}},
    "annotations": {"readOnlyHint": True},  # so a page can poll it without a confirm each time
}, {
    "name": "desk_act",
    "description": "Do one of today's open items: hands its key to the agent that owns it (ea or cos), which "
                   "acts under its own guardrails (drafts, never sends) and logs it. Refuses unknown or done keys.",
    "inputSchema": {"type": "object", "required": ["key"], "properties": {
        "key": {"type": "string", "description": "Item key from desk_today, e.g. ea-brief-2026-12-04#decisions-2"},
        "note": {"type": "string", "description": "Optional instruction for the agent"}}},
    "annotations": {"readOnlyHint": False, "destructiveHint": False},
}]


def handle(msg, today, act=desk_act):
    method, params = msg.get("method"), msg.get("params") or {}
    if method == "initialize":
        return {"protocolVersion": params.get("protocolVersion", "2025-06-18"),
                "capabilities": {"tools": {}}, "serverInfo": {"name": "desk", "version": "0.1.0"}}
    if method == "ping":
        return {}
    if method == "tools/list":
        return {"tools": TOOLS}
    if method == "tools/call":
        name, args = params.get("name"), params.get("arguments") or {}
        if name == "desk_today":
            data = today()
        elif name == "desk_act":
            data = act(str(args.get("key", "")), args.get("note"))
        else:
            return {"isError": True, "content": [{"type": "text", "text": "unknown tool: %s" % name}]}
        reply = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}], "structuredContent": data}
        if data.get("ok") is False:
            reply["isError"] = True
        return reply
    raise LookupError(method)


def serve(stdin=sys.stdin, stdout=sys.stdout, today=desk_today, act=desk_act, threaded=True):
    lock, workers = threading.Lock(), []

    def write(reply):
        with lock:
            stdout.write(json.dumps(reply, ensure_ascii=False) + "\n")
            stdout.flush()

    def answer(msg):
        reply = {"jsonrpc": "2.0", "id": msg["id"]}
        try:
            reply["result"] = handle(msg, today, act)
        except LookupError as e:
            reply["error"] = {"code": -32601, "message": "method not found: %s" % e}
        except Exception as e:  # noqa: BLE001 — answer the call instead of dying, so the page shows the failure
            reply["result"] = {"isError": True, "content": [{"type": "text", "text": str(e)}]}
        write(reply)

    for line in stdin:
        if not line.strip():
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            write({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}})
            continue
        if not isinstance(msg, dict):
            write({"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}})
            continue
        if "id" not in msg:  # a notification: nothing to answer
            continue
        slow = msg.get("method") == "tools/call" and (msg.get("params") or {}).get("name") == "desk_act"
        if slow and threaded:  # an agent call takes minutes; keep answering desk_today meanwhile
            t = threading.Thread(target=answer, args=(msg,), daemon=True)
            t.start()
            workers.append(t)
        else:
            answer(msg)
    for t in workers:  # stdin closed: let in-flight calls answer before exiting
        t.join()


if __name__ == "__main__":
    if "--today" in sys.argv:
        print(json.dumps(desk_today(), ensure_ascii=False, indent=2))
    else:
        serve()
