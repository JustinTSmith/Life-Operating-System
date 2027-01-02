#!/usr/bin/env python3
"""One number per roadmap track, printed under the project lines of the Sunday review. Read-only, no model call.

A number nobody recorded reads "not logged", never zero. A source that broke reads "not pulled".
The week is the seven full days that end the day before the Sunday audit, so no day is missed or counted twice.

    python3 scripts/track_numbers.py   # print the section

config/week_queue.local.json names the two goals whose check-ins are counted:
    {"track_goals": {"buyers": "<goal id>", "lights_out": "<goal id>"}}
"""
import json
import sqlite3
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto_send  # noqa: E402
from desk_mcp import HOME, TZ  # noqa: E402
from week_queue import CONFIG, OUT, NotPulled, audit_day, ledger, target_week  # noqa: E402

DB = Path(__file__).resolve().parent.parent / "data/operator.db"
TIME_LOG = HOME / ".openclaw/bin/ea-time-log"  # <from> <to>: the coach's time_list answer for those days, as JSON
DAY = 24 * 3600
LINES = (("buyers", "Buyer conversations"), ("engagements", "Hours per engagement"), ("decisions", "Decisions on time"),
         ("admin", "Admin hours"), ("lights_out", "Lights out by 10pm"), ("waiting", "Waiting on you"))


class NotLogged(Exception):
    """Nobody recorded this number."""


def week(now):
    sunday = date.fromisoformat(audit_day(now))
    return str(sunday - timedelta(days=7)), str(sunday - timedelta(days=1))


def _plural(n, word):
    return word if n == 1 else word + "s"


def _checkins(now, goals, key, db):
    """(date, value) for the week, oldest first; a check-in without a value is left out."""
    if not goals.get(key) or not db.exists():
        raise NotLogged()
    con = sqlite3.connect(db.resolve().as_uri() + "?mode=ro", uri=True)
    try:
        rows = con.execute("SELECT date, value FROM goal_checkins WHERE goal_id = ? AND date BETWEEN ? AND ? AND value IS NOT NULL ORDER BY date, rowid",
                           (goals[key], *week(now))).fetchall()
    finally:
        con.close()
    if not rows:
        raise NotLogged()
    return rows


def buyers(now, goals, db=DB):
    """One check-in per conversation; a check-in of 0 says there was none."""
    return "%d logged" % sum(v > 0 for _, v in _checkins(now, goals, "buyers", db))


def lights_out(now, goals, db=DB):
    nights = dict(_checkins(now, goals, "lights_out", db))  # the last check-in for a night wins
    return "%d of %d %s logged" % (sum(v > 0 for v in nights.values()), len(nights), _plural(len(nights), "night"))


def time_log(now):
    if not TIME_LOG.exists():
        raise NotLogged()
    start, end = week(now)
    log = json.loads(subprocess.run([str(TIME_LOG), start, end], capture_output=True, text=True, timeout=60, check=True).stdout)
    if (log["from"], log["to"]) != (start, end):
        raise ValueError("the time log answered for other days")
    return log


def _hours(entries):
    if not entries:
        raise NotLogged()
    return "%gh" % round(sum(e["minutes"] for e in entries) / 60, 2)


def engagements(log):
    """Billable time by project, most first."""
    by = {}
    for e in log["entries"]:
        if e["billable"]:
            by.setdefault(e["project"] or "unassigned", []).append(e)
    if not by:
        raise NotLogged()
    return ", ".join("%s %s" % (name, _hours(es)) for name, es in sorted(by.items(), key=lambda i: -sum(e["minutes"] for e in i[1])))


def admin(log):
    return _hours([e for e in log["entries"] if e["project"] == "Admin"])


def decisions(events, now):
    """Email drafts whose 24 hours ran out this week, and how many he had decided by then. Timed from a draft's first card.
    A changed draft gets a new card that still waits, so "edited" is not a decision here. One that left Gmail's list is left out."""
    cards, decided, _, _ = auto_send._decisions([e for e in events if e["event"] != "edited"])
    missing = {c for c, m in auto_send.send_draft.marks(events).items() if m == "missing"}
    latest = {e["draft"]: c for c, e in cards.items()}
    shown, done = {}, {}
    for c, e in cards.items():
        if latest[e["draft"]] not in missing:
            shown[e["draft"]] = min(e["ts"], shown.get(e["draft"], e["ts"]))
            if c in decided:
                done[e["draft"]] = min(decided[c], done.get(e["draft"], decided[c]))
    start, end = week(now)
    due = [d for d, ts in shown.items() if start <= str(datetime.fromtimestamp(ts + DAY, TZ).date()) <= end]
    if not due:
        raise NotLogged()
    return "%d of %d email %s within 24 hours" % (sum(d in done and done[d] <= shown[d] + DAY for d in due), len(due), _plural(len(due), "draft"))


def waiting(now, folder=OUT):
    """The total of the newest week queue, if it is for the week being planned."""
    files = sorted(folder.glob("week-queue-*.json"))
    queue = json.loads(files[-1].read_text()) if files else None
    if not queue or queue["week"]["monday"] != str(target_week(now)[0]):
        raise NotLogged()
    total = sum(queue["counts"].values())
    if queue["not_pulled"] and not total:
        raise NotPulled("nothing was read")  # "at least 0" would look like a clear week
    return ("at least %d" if queue["not_pulled"] else "%d") % total


def render(pulls):
    out = ["🔢 **Numbers, last 7 days**"]
    for key, label in LINES:
        try:
            value = pulls[key]()
        except NotLogged:
            value = "not logged"
        except Exception as e:  # one broken source costs one line; the type only, because this is posted to a chat
            value = "not pulled: " + type(e).__name__
        out.append("**%s:** %s" % (label, value))
    return "\n".join(out)


def section(now=None):
    now = now or datetime.now(timezone.utc)
    goals = lambda: (json.loads(CONFIG.read_text()).get("track_goals") or {}) if CONFIG.exists() else {}
    return render({"buyers": lambda: buyers(now, goals()), "engagements": lambda: engagements(time_log(now)),
                   "decisions": lambda: decisions(ledger(), now), "admin": lambda: admin(time_log(now)),
                   "lights_out": lambda: lights_out(now, goals()), "waiting": lambda: waiting(now)})


if __name__ == "__main__":
    print(section())
