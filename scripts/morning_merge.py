#!/usr/bin/env python3
"""One morning message: LifeOS, overnight work, Executive Assistant, Chief of Staff and coach, each under its own heading.

The three runs still write their own output (replies, buttons and the gbrain ingest read it); only
their separate Telegram posts are off. Every numbered item gets a code that is unique across desks
(E1 for the EA, C4 for the Chief of Staff), and both desks' "Do this" buttons follow the brief in the
brief's own chat, so there is one place to reply (Justin, 2026-12-28). The agent in that chat reads
brief-codes-<day>.json to turn a code back into the item's key. No model call here.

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
from desk_mcp import HEADER, NUMBERED, TZ, slug  # noqa: E402

WAIT = 20 * 60
QUIET = 3  # missed mornings before the brief says so
LIFE_BLOCKS = ("THE ONE THING", "TRAINING", "SYSTEM")
HEADS = (("life", "⚡ LIFEOS"), ("overnight", "🌙 OVERNIGHT"), ("ea", "📬 EXECUTIVE ASSISTANT"),
         ("cos", "🧭 CHIEF OF STAFF"), ("coach", "🤝 ACCOUNTABILITY COACH"))
HEADING = re.compile(r"\*\*[^\w\s*]|[^\w\s•*]+ \*\*")  # "**🔥 Today**" or "💪 **TRAINING**", not "• **2:00 PM** …"
OVERNIGHT = re.compile(r"^\*\*🌙 Overnight\*\*[^\n]*\n(.*?)(?=^\*\*|^Agents:|^Not checked:|\Z)", re.M | re.S)
CODES = (("ea", "E"), ("cos", "C"))
GAP = "\u2800"  # a blank-looking line: plain extra newlines get collapsed on the way to Telegram


def paths(now):
    today = now.astimezone(TZ)
    day = today.strftime("%Y-%m-%d")
    last_run = (today - timedelta(days=1)).strftime("%Y-%m-%d")  # the run is Sunday to Thursday nights, the brief Monday to Friday
    return {"overnight": DESKS["cos"]["folder"] / ("cos-overnight-%s.md" % last_run), "life": HOME / ".gbrain/briefing-run.log",
            "send": auto_send.send_draft.FOLDER / "ledger.jsonl",
            **{a: DESKS[a]["folder"] / ("%s-brief-%s.md" % (a, day)) for a in ("ea", "cos")}}


def coded(text, name, letter):
    """The archive with each numbered item's number replaced by its code, and {code: item key}.
    The EA restarts its numbers in every section, so its codes count on; the Chief of Staff's numbers
    already run through the whole brief (its own replies and ledger use them), so they are kept."""
    head, sep, notes = text.partition("\n---\n")
    out, keys, sec = [], {}, None
    for line in head.split("\n"):
        if h := HEADER.match(line.strip()):
            sec = slug(h.group(1))
        elif sec and (m := NUMBERED.match(line.strip())):
            code = "%s%d" % (letter, int(m.group(1)) if letter == "C" else len(keys) + 1)
            keys[code] = "%s#%s-%s" % (name, sec, int(m.group(1)))
            line = re.sub(r'"do \d+"', '"do %s"' % code, line.replace(m.group(1), code, 1))  # the hint names this item
        out.append(line)
    return "\n".join(out) + sep + notes, keys


def labelled(letter, keys, send):
    """A sender that puts the item's code on its button line ("1. Read the memo" -> "C2. Read the memo")."""
    codes = {key: code for code, key in keys.items()}
    def post(chat, text, presentation, **kw):
        values = [b["value"] for block in presentation.get("blocks") or [] for b in block["buttons"]]
        code = len(values) == 1 and codes.get(values[0][3:])
        return send(chat, re.sub(r"^\d+\.", code + ".", text) if code else text, presentation, **kw)
    return post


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
    if not days:
        return "🤝 No morning check-in answered in the last 60 days."
    missed = (now.astimezone(TZ).date() - datetime.strptime(max(days), "%Y-%m-%d").date()).days - 1
    return "🤝 Morning check-ins unanswered for %d days. One reply restarts them." % missed if missed >= QUIET else None


def drafts_waiting(ledger):
    try:
        return auto_send.waiting([json.loads(ln) for ln in (ledger or "").split("\n") if ln])  # not splitlines: \u2028 sits inside lines
    except (ValueError, KeyError, TypeError):
        return "⚠️ Couldn't read the drafts ledger."


def build(files, now, coach_data=coach_data):
    day, parts, missing = now.astimezone(TZ).strftime("%Y-%m-%d"), [], []
    text = {k: f.read_text() if f.exists() else None for k, f in files.items()}
    for k, letter in CODES:
        if text[k]:
            text[k] = coded(text[k], files[k].stem, letter)[0]
    cos = desk(text["cos"] or "")
    try:
        records = coach_data(now)
        coached, line = coach(records, now), quiet(records, now)
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        coached, line = "⚠️ Couldn't read the coach's records.", None
    for k, head in HEADS:
        if k == "coach":
            body = coached
        elif k == "overnight":
            body = overnight(cos, text[k])
        elif k == "cos":
            body = cos and OVERNIGHT.sub("", cos).strip() + "\nTo act on these, tap or reply here."
        else:
            body = life(text[k] or "", day) if k == "life" else desk(text[k] or "")
        if not body:
            missing.append(k)
            body = "⚠️ No update: this morning's run didn't finish."
        if k == "ea":
            body = "\n\n".join(filter(None, [drafts_waiting(text.get("send")), body]))
        parts.append("**━━ %s ━━**\n\n%s" % (head, spaced(body)))
    title = "**☀️ Morning brief — %s**" % now.astimezone(TZ).strftime("%a %-d %b")
    title = "\n".join(filter(None, [title, line]))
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
    chat, files = chat_for("ea"), paths(now)
    keys = {k: coded(files[k].read_text(), files[k].stem, letter)[1] if files[k].exists() else {} for k, letter in CODES}
    saved = files["ea"].parent / ("brief-codes-%s.json" % now.astimezone(TZ).strftime("%Y-%m-%d"))
    saved.with_suffix(".tmp").write_text(json.dumps({**keys["ea"], **keys["cos"]}, indent=1))
    saved.with_suffix(".tmp").replace(saved)  # before the brief: a reply can arrive while the buttons are still posting
    send_message(chat, text, {}, silent=False)
    failed = []
    for k, letter in CODES:
        stem = k + "-brief"
        try:
            buttons(stem, split=True, desk=dict(DESKS[k], chat=chat), send=labelled(letter, keys[k], send_message))
        except (SystemExit, OSError, ValueError, subprocess.SubprocessError) as e:
            failed.append("%s buttons failed: %s" % (stem, e))
    if failed:
        raise SystemExit("brief sent, but " + "; ".join(failed))
    return "sent; missing: %s" % (", ".join(missing) or "none")


if __name__ == "__main__":
    print(main("--dry-run" in sys.argv))
