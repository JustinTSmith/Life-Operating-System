#!/usr/bin/env python3
"""One morning message: LifeOS, overnight work, Executive Assistant, Chief of Staff and coach, each under its own heading.

The three runs still write their own output (replies, buttons and the gbrain ingest read it); only
their separate Telegram posts are off. Each desk's "Do this" buttons follow the brief, in that desk's
own chat, because a tap is answered by the agent in the chat it lands in. No model call here.

    python3 scripts/morning_merge.py             # wait for all three (up to WAIT), then send
    python3 scripts/morning_merge.py --dry-run   # print now
"""
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto_send  # noqa: E402
from daily_log_bridge import fetch, local_day, row_for  # noqa: E402
from desk_buttons import DESKS, HOME, chat_for, run as buttons, send_message  # noqa: E402
from desk_mcp import TZ  # noqa: E402

WAIT = 20 * 60
QUIET = 3  # missed mornings before the brief says so and agents hold new builds
LIFE_BLOCKS = ("THE ONE THING", "TRAINING", "SYSTEM")
HEADS = (("life", "⚡ LIFEOS"), ("overnight", "🌙 OVERNIGHT"), ("ea", "📬 EXECUTIVE ASSISTANT"),
         ("cos", "🧭 CHIEF OF STAFF"), ("coach", "🤝 ACCOUNTABILITY COACH"))
HEADING = re.compile(r"\*\*[^\w\s*]|[^\w\s•*]+ \*\*")  # "**🔥 Today**" or "💪 **TRAINING**", not "• **2:00 PM** …"
OVERNIGHT = re.compile(r"^\*\*🌙 Overnight\*\*[^\n]*\n(.*?)(?=^\*\*|^Agents:|^Not checked:|\Z)", re.M | re.S)
GAP = "\u2800"  # a blank-looking line: plain extra newlines get collapsed on the way to Telegram


def paths(now):
    today = now.astimezone(TZ)
    day = today.strftime("%Y-%m-%d")
    last_run = (today - timedelta(days=3 if today.weekday() == 0 else 1)).strftime("%Y-%m-%d")  # weeknights only
    return {"overnight": DESKS["cos"]["folder"] / ("cos-overnight-%s.md" % last_run), "life": HOME / ".gbrain/briefing-run.log",
            "send": auto_send.send_draft.FOLDER / "ledger.jsonl",
            **{a: DESKS[a]["folder"] / ("%s-brief-%s.md" % (a, day)) for a in ("ea", "cos")}}


def life(log, day):
    """The mode line and the short blocks of today's last good run, or None."""
    run = re.split(r"^\[\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\] start$", log, flags=re.M)[-1]
    m = re.match(r"\s*\[%s [\d:]+\] exit=0\n" % day, run)
    i = run.find("⚡ OPERATOR BRIEFING")
    if not m or i < 0:
        return None
    blocks = re.split(r"\n(?=\S+ \*\*[A-Z' ]+\*\*\s*$)", run[i:], flags=re.M)
    keep = [b.strip() for b in blocks[1:] if any(k in b.splitlines()[0] for k in LIFE_BLOCKS)]
    mode = re.search(r"^Mode: .*$", blocks[0], re.M)
    return "\n\n".join(([mode.group(0)] if mode else []) + keep) or None


def desk(text):
    """The message above the run notes, minus its title and any all-clear Sources line."""
    out = []
    for line in text.split("\n---\n")[0].strip().splitlines():
        if line.startswith("**🧭 Chief of Staff") or line.startswith("Full brief:"):
            continue
        if line.startswith("Sources:"):
            src = line[8:]
            bad = [p.strip() for p in src.split("·" if "·" in src else ", ") if "✗" in p or "partial" in p]
            line = "Not checked: " + ", ".join(bad) if bad else ""
        out.append(line)
    return "\n".join(out).strip() or None


def overnight(cos, archive):
    """The Chief of Staff's own block (its item numbers work in replies), else the run's archive."""
    m = OVERNIGHT.search(cos or "")
    if m and m.group(1).strip():
        return m.group(1).strip()
    if archive is None:
        return "⚠️ No report: last night's run didn't finish."
    return desk(archive) or "Nothing was done overnight."


def coach_data(now):
    def run(name):
        return subprocess.run([str(HOME / ".openclaw/bin" / name)], capture_output=True, text=True, timeout=60, check=True).stdout
    return {"events": fetch(now - timedelta(days=60)), "one": run("coach-one-thing").strip(),
            "loops": json.loads(run("ea-open-loops"))["items"]}


def coach(d, now):
    today = now.astimezone(TZ).date()
    out = ["**🎯 One thing**", d["one"] or "Not set yet.", "**📋 Check-ins**"]
    if d["events"]:
        last = datetime.strptime(local_day(d["events"][-1]["at"]), "%Y-%m-%d").date()
        n = (today - last).days
        energy = [e["payload"]["value"] for e in d["events"] if e["type"] == "energy" and local_day(e["at"]) == str(last)]
        ago = {0: "today", 1: "yesterday"}.get(n, "%d days ago" % n)
        out.append("Last answered %s (%s)%s." % (last.strftime("%a %-d %b"), ago, ", energy %s/10" % energy[-1] if energy else ""))
    else:
        out.append("No check-in answered in the last 60 days.")
    close = row_for(str(today - timedelta(days=1)), d["events"])
    scores = close and ["%s %s/10" % (k, close[f]) for k, f in (("sleep", "sleep_quality"), ("food", "food_compliance")) if close[f] is not None]
    out.append("Last night: %s." % (", ".join(scores) or "answered") if close else "No evening check-in last night.")
    out.append("**🔁 Open loops**")
    loops = [i for i in d["loops"] if i["status"] not in ("done", "cancelled")]
    out += ["• %s%s" % (i["description"], " (due %s)" % i["due_date"] if i.get("due_date") else "") for i in loops[:5]] or ["None open."]
    if len(loops) > 5:
        out.append("…and %d more." % (len(loops) - 5))
    return "\n".join(out)


def spaced(text):
    """One blank line before and after every heading."""
    out = []
    for line in text.split("\n"):
        if HEADING.match(line):
            out += ["", line, ""]
        else:
            out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def quiet(d, now):
    """One line once QUIET mornings in a row have gone unanswered. An answer is an energy reading; today's isn't due yet."""
    days = [local_day(e["at"]) for e in d["events"] if e["type"] == "energy"]
    missed = (now.astimezone(TZ).date() - datetime.strptime(max(days), "%Y-%m-%d").date()).days - 1 if days else None
    if days and missed < QUIET:
        return None
    return ("🤝 Coach check-ins unanswered for %s, so agents are on repairs only. One answered check-in lifts it."
            % ("%d days" % missed if days else "over 60 days"))


def drafts_waiting(ledger):
    try:
        return auto_send.waiting([json.loads(ln) for ln in (ledger or "").split("\n") if ln])  # not splitlines: \u2028 sits inside lines
    except (ValueError, KeyError, TypeError):
        return "⚠️ Couldn't read the drafts ledger."


def build(files, now, coach_data=coach_data):
    day, parts, missing = now.astimezone(TZ).strftime("%Y-%m-%d"), [], []
    text = {k: f.read_text() if f.exists() else None for k, f in files.items()}
    cos = desk(text["cos"] or "")
    try:
        records = coach_data(now)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        records = None
    for k, head in HEADS:
        if k == "coach":
            body = coach(records, now) if records else "⚠️ Couldn't read the coach's records."
        elif k == "overnight":
            body = overnight(cos, text[k])
        elif k == "cos":
            body = cos and OVERNIGHT.sub("", cos).strip() + "\nTo act on these, tap or reply in the Chief of Staff chat."
        else:
            body = life(text[k] or "", day) if k == "life" else desk(text[k] or "")
        if not body:
            missing.append(k)
            body = "⚠️ No update: this morning's run didn't finish."
        if k == "ea":
            body = "\n\n".join(filter(None, [drafts_waiting(text.get("send")), body]))
        parts.append("**━━ %s ━━**\n\n%s" % (head, spaced(body)))
    title = "**☀️ Morning brief — %s**" % now.astimezone(TZ).strftime("%a %-d %b")
    title = "\n".join(filter(None, [title, records and quiet(records, now)]))
    return ("\n\n%s\n\n" % GAP).join([title] + parts), missing


def main(dry=False):
    end = time.time() + (0 if dry else WAIT)
    while True:
        now = datetime.now(timezone.utc)
        text, missing = build(paths(now), now)
        if not missing or time.time() >= end:
            break
        time.sleep(30)
    if dry:
        return text
    send_message(chat_for("ea"), text, {}, silent=False)
    failed = []
    for stem in ("ea-brief", "cos-brief"):
        try:
            buttons(stem, split=True)
        except (SystemExit, OSError, ValueError, subprocess.SubprocessError) as e:
            failed.append("%s buttons failed: %s" % (stem, e))
    if failed:
        raise SystemExit("brief sent, but " + "; ".join(failed))
    return "sent; missing: %s" % (", ".join(missing) or "none")


if __name__ == "__main__":
    print(main("--dry-run" in sys.argv))
