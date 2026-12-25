#!/usr/bin/env python3
"""One list of everything that needs the owner in the week being planned. Read-only, no model call.

Sources: the Notion rows the Sunday calendar audit saved, send cards not yet decided, the coach's open
loops, and the week's meetings. A source that fails is listed under "not_pulled", never counted as zero.

    python3 scripts/week_queue.py             # write memory/week-queue-<today>.json, print the counts line
    python3 scripts/week_queue.py --dry-run   # print the list, write nothing
"""
import json
import os
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto_send  # noqa: E402
from desk_buttons import DESKS, HOME  # noqa: E402
from desk_mcp import TZ  # noqa: E402

OUT = HOME / ".openclaw/workspace/memory"
CONFIG = Path(__file__).resolve().parent.parent / "config/week_queue.local.json"  # {"meeting_calendars": ["..."]}, kept out of git
NOUNS = (("task", "task", "tasks"), ("approval", "approval", "approvals"), ("prep", "meeting to prep", "meetings to prep"),
         ("loop", "open loop", "open loops"))


class NotPulled(Exception):
    """A source that could not be read; its message is the reason."""


def target_week(now):
    """On a Sunday the coming Monday to Sunday; any other day, the current week (the Sunday review's own rule)."""
    day = now.astimezone(TZ).date()
    monday = day + timedelta(days=1) if day.weekday() == 6 else day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def audit_day(now):
    """The Sunday whose audit saved the Notion rows for the planned week: today on a Sunday, else the one before this week."""
    return str(target_week(now)[0] - timedelta(days=1))


def _when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _age(then, now):
    return then and (now.astimezone(TZ).date() - then.astimezone(TZ).date()).days


def _item(id, source, kind, title, project=None, due=None, url=None, age_days=None):
    if due is not None:
        date.fromisoformat(due[:10])  # a malformed date fails its source in build(), not the final sort
    return {"id": id, "source": source, "kind": kind, "title": title, "project": project, "due": due, "url": url, "age_days": age_days}


NOTION_LIMIT = 100  # the LIMIT in the audit's query; a full page may have been cut off


def _rows(answer):
    if not isinstance(answer, list):  # {} would iterate as nothing and read as zero
        raise NotPulled("the answer is not a list")
    return answer


def notion(text, now):
    """The rows the audit saved: the query's result, a bare list, or {"not_pulled": reason}."""
    if text is None:
        raise NotPulled("no file from the Sunday audit")
    d = json.loads(text)
    if isinstance(d, dict) and d.get("not_pulled"):
        raise NotPulled(str(d["not_pulled"])[:200])
    rows = _rows(d["results"] if isinstance(d, dict) else d)
    if len(rows) >= NOTION_LIMIT or isinstance(d, dict) and d.get("has_more"):
        raise NotPulled("more rows than the audit saved")
    out = []
    for r in rows:
        project = r.get("Project")
        project = json.loads(project) if isinstance(project, str) else project
        created = r.get("createdTime") and _when(r["createdTime"])
        out.append(_item("notion:" + r["url"].rstrip("/").rsplit("/", 1)[-1], "notion",
                         "approval" if r.get("Acceptance Decision") == "Awaiting human acceptance" else "task",
                         r["Task name"], project[0] if project else None, r.get("date:Due:start"), r["url"], _age(created, now)))
    return out


def ledger(folder=auto_send.send_draft.FOLDER):
    """The send ledger's events. A missing ledger is unknown, not zero waiting; an empty one is zero."""
    if not (folder / "ledger.jsonl").exists():
        raise NotPulled("no send ledger")
    return auto_send.send_draft.load(folder)


def cards(events, now):
    return [_item("card:" + e["card"], "send", "approval", e.get("subject") or "Draft to decide",
                  age_days=_age(datetime.fromtimestamp(e["ts"], timezone.utc), now)) for e in auto_send._decisions(events)[2]]


LIVE = ("open", "in_progress", "waiting", "blocked", "scheduled", "overdue")  # the coach's own list of loops still open


def snapshot(answer, now):
    """The coach's answer stops at 200 rows, closed ones included; past that an open loop could be missing."""
    if answer["count"] > len(_rows(answer["items"])):
        raise NotPulled("the coach returned %d of %d loops" % (len(answer["items"]), answer["count"]))
    return loops(answer["items"], now)


def loops(items, now):
    """Open loops as the coach lists them (a deferred one sleeps until its date), except one due more than 14 days out."""
    today = str(now.astimezone(TZ).date())
    horizon = str(now.astimezone(TZ).date() + timedelta(days=14))
    live = [(i.get("type"), _item("loop:" + i["id"], "coach", "loop", i["description"], due=i.get("due_date") or None,  # _item checks the date first
                                  age_days=_age(i.get("source_date") and datetime.strptime(i["source_date"], "%Y-%m-%d").replace(tzinfo=TZ), now)))
            for i in _rows(items) if i["status"] in LIVE]
    return [i for kind, i in live if not (kind == "deferred" and (i["due"] or "9")[:10] > today) and (not i["due"] or i["due"][:10] <= horizon)]


def meetings(events, now):
    """One prep item per timed meeting not yet over; all-day, cancelled, declined and non-meeting events (focus time) are left out."""
    out, (monday, sunday) = [], target_week(now)
    for e in _rows(events):
        if e.get("status") == "cancelled":  # may carry no start at all
            continue
        start = e["start"].get("dateTime")
        if not start:
            e["start"]["date"]  # all-day; a row with neither start form raises and fails the source
        elif (e.get("eventType", "default") == "default"
              and not any(a.get("self") and a.get("responseStatus") == "declined" for a in e.get("attendees") or [])
              and _when((e.get("end") or {}).get("dateTime") or start) > now
              and monday <= _when(start).astimezone(TZ).date() <= sunday):  # the calendar also returns one that only ends in the week
            out.append(_item("meeting:" + e["id"], "calendar", "prep", "Prep: " + e.get("summary", "(no title)"),
                             due=str(_when(start).astimezone(TZ).date()), url=e.get("htmlLink")))
    return out


def build(now, sources):
    monday, sunday = target_week(now)
    items, not_pulled = {}, []
    for name, pull in sources.items():
        try:
            for i in pull():
                items.setdefault(i["id"], i)
        except Exception as e:  # whatever goes wrong in a source fails that source, not the queue
            reason = str(e) if isinstance(e, NotPulled) else "%s: %s" % (type(e).__name__, str(e)[:200])
            not_pulled.append({"source": name, "reason": reason})
    ordered = sorted(items.values(), key=lambda i: (i["due"] is None, (i["due"] or "")[:10], -(i["age_days"] or 0)))
    return {"week": {"monday": str(monday), "sunday": str(sunday)}, "generated_at": now.astimezone(TZ).isoformat(timespec="seconds"),
            "items": ordered, "not_pulled": not_pulled, "counts": {k: sum(i["kind"] == k for i in ordered) for k, _, _ in NOUNS}}


def line(queue):
    """Counts only: this line reaches a group chat."""
    parts = ["%d %s" % (n, one if n == 1 else many) for k, one, many in NOUNS for n in [queue["counts"][k]] if n]
    missing = " Not pulled: %s." % ", ".join(p["source"] for p in queue["not_pulled"]) if queue["not_pulled"] else ""
    return "Needs you this week: %s.%s" % (", ".join(parts) or "nothing listed", missing)


def calendars(config):
    """--cal arguments from the config text. None named is an error: gog would fall back to the primary calendar."""
    names = json.loads(config or "{}").get("meeting_calendars")
    if not (isinstance(names, list) and names and all(isinstance(n, str) and n.strip() for n in names)):
        raise NotPulled("no meeting calendars configured")
    return [x for c in names for x in ("--cal", c)]


def _calendar(now):
    cals = calendars(CONFIG.read_text() if CONFIG.exists() else None)
    monday, sunday = target_week(now)
    edge = lambda d: datetime(d.year, d.month, d.day, tzinfo=TZ).isoformat()
    out = subprocess.run(["gog", "calendar", "events", *cals, "--from", edge(monday), "--to", edge(sunday + timedelta(days=1)),
                          "--json", "--results-only", "--all-pages"], capture_output=True, text=True, timeout=90, check=True).stdout
    return meetings(json.loads(out), now)


def _loops(now):
    out = subprocess.run([str(HOME / ".openclaw/bin/ea-open-loops")], capture_output=True, text=True, timeout=60, check=True).stdout
    return snapshot(json.loads(out), now)


def main(dry=False):
    os.environ["PATH"] = "/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")  # gog, under cron
    now = datetime.now(timezone.utc)
    day = now.astimezone(TZ).strftime("%Y-%m-%d")
    rows = DESKS["ea"]["folder"] / ("week-queue-notion-%s.json" % audit_day(now))
    queue = build(now, {"notion": lambda: notion(rows.read_text() if rows.exists() else None, now),
                        "send": lambda: cards(ledger(), now),
                        "coach": lambda: _loops(now), "calendar": lambda: _calendar(now)})
    if dry:
        return json.dumps(queue, indent=1, ensure_ascii=False)
    (OUT / ("week-queue-%s.json" % day)).write_text(json.dumps(queue, indent=1, ensure_ascii=False))
    return line(queue)


if __name__ == "__main__":
    print(main("--dry-run" in sys.argv))
