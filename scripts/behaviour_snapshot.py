#!/usr/bin/env python3
"""Behaviour snapshot: what happened, whether or not it was logged.

Usage: behaviour_snapshot.py [days]      (default 7) -> JSON on stdout

Added 2026-11-16. The reviews and reminders counted only hand-logged tasks in
operator.db, so a week with real outreach and recorded calls was reported as
"0 business activity". This reads the sources that record behaviour
on their own. Read-only. It prints counts, call titles and dates: never email
bodies, recipients or subjects, because the output is posted to a group chat.

Every section carries "ok": false and a "reason" if its pull failed. A failed
pull is "not pulled", never zero.
"""
import json, os, subprocess, sys
from datetime import date, datetime, timedelta
from pathlib import Path

HOME = Path.home()
ENV = dict(os.environ, PATH=f"{HOME}/.bun/bin:/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", ""))
days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
since = date.today() - timedelta(days=days)


def run(cmd, timeout=120):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=ENV)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1][:200] if (r.stderr or r.stdout).strip() else "exit %d" % r.returncode)
    return r.stdout


def section(fn):
    try:
        return {"ok": True, **fn()}
    except Exception as e:
        return {"ok": False, "reason": str(e)[:200]}


def calls():
    # Fathom recordings, synced into the brain as meetings/YYYY-MM-DD-title.md
    d = HOME / "Workspace/brain/meetings"
    rows = sorted(p.stem for p in d.glob("*.md") if p.stem[:10] >= since.isoformat())
    return {"count": len(rows), "recordings": rows}


def gmail(query, cap=200):
    out = json.loads(run(["gog", "gmail", "search", query, "--max", str(cap), "-j", "--no-input"]))
    return out.get("threads") or []


def outreach():
    q_since = since.strftime("%Y/%m/%d")
    # -to:me drops the digests and briefs the user's own automations mail to them.
    sent = gmail(f"in:sent -to:me after:{q_since}")
    by_day = {}
    for t in sent:
        by_day[t["date"][:10]] = by_day.get(t["date"][:10], 0) + 1
    ids = {t["id"] for t in sent}
    multi = [t for t in sent if int(t.get("messageCount") or 1) > 1]
    unread = [t for t in gmail(f"in:inbox is:unread -from:me after:{q_since}") if t["id"] in ids]
    return {
        "threads_sent_to_other_people": len(sent),
        "by_day": dict(sorted(by_day.items())),
        "threads_with_more_than_one_message": len(multi),
        "unread_replies_waiting": len(unread),
        "note": "Counts every thread sent to someone else, not only cold outreach. "
                "A day with many sends is usually an outreach batch.",
    }


def calendar():
    script = HOME / ".openclaw/workspace/skills/buyback-time-audit/scripts/pull_calendar_14d.sh"
    d = json.loads(run([str(script), str(days)], timeout=180))
    hours, deep, people = {}, 0.0, []
    for e in d["events"]:
        if e.get("all_day") or e["hours"] > 12:      # all-day and multi-day listings are not work blocks
            continue
        hours[e["calendar"]] = round(hours.get(e["calendar"], 0) + e["hours"], 1)
        s = e["summary"].lower()
        if "deep work" in s:
            deep += e["hours"]
        if e["calendar"] == "Goals" and any(k in s for k in ("call", "intro", " x ", " / ", "mins with", "outreach", "advisor", "kickoff")):
            people.append({"date": e["start"][:10], "hours": round(e["hours"], 2), "title": e["summary"]})
    return {"hours_by_calendar": hours, "planned_deep_work_hours": round(deep, 1),
            "call_and_outreach_blocks": people,
            "call_and_outreach_hours": round(sum(p["hours"] for p in people), 1)}


def health():
    base = HOME / "Workspace/data/health/data"
    out = {}
    for kind in ("sleep", "activity", "weight"):
        files = sorted(p.stem for p in (base / kind).glob("*.json"))
        newest = files[-1] if files else None
        age = (date.today() - date.fromisoformat(newest)).days if newest else None
        out[kind] = {"newest_file": newest, "age_days": age, "stale": age is None or age > 3,
                     "files_in_window": sum(1 for f in files if f >= since.isoformat())}
    out["note"] = ("If sleep is stale, say the export stopped on that date and quote no average. "
                   "Weight here is the Apple Health export; the fitness-coach repo keeps its own log.")
    return out


def logging():
    import sqlite3
    db = sqlite3.connect(HOME / "Workspace/projects/life-operating-system/data/operator.db")
    last = db.execute("SELECT MAX(date) FROM daily_logs WHERE energy IS NOT NULL OR sleep_quality IS NOT NULL").fetchone()[0]
    n = db.execute("SELECT COUNT(*) FROM daily_logs WHERE date>=? AND (energy IS NOT NULL OR sleep_quality IS NOT NULL)",
                   (since.isoformat(),)).fetchone()[0]
    return {"reflections_with_scores_in_window": n, "last_reflection_with_scores": last}


print(json.dumps({
    "window_days": days, "since": since.isoformat(), "generated": datetime.now().isoformat(timespec="minutes"),
    "recorded_calls": section(calls), "sent_mail": section(outreach), "calendar": section(calendar),
    "device_health": section(health), "manual_logging": section(logging),
}, indent=2))
