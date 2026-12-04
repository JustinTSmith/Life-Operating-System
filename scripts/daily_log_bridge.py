#!/usr/bin/env python3
"""Copy the coach's evening close into LifeOS daily_logs (spec/SPEC-coach-close.md).

Covers the last three local days on every run, so a missed run repairs itself. Writes a day only
when it has no row, an empty row, or a row this bridge wrote (notes start with "coach:"); a row the
old evening reflection wrote is never touched. A day with no close writes nothing.

    python3 scripts/daily_log_bridge.py [--dry-run]
"""
import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from memory import store  # noqa: E402

TZ = timezone(timedelta(hours=-7))  # Etc/GMT+7, in code rather than Postgres (see CLAUDE.md tzdata note)
PSQL = "/opt/homebrew/bin/psql"
COACH_DB = "aaa_dev"
TYPES = ("energy", "action_set", "evening_closed", "progress_noted")
FIELDS = ("energy", "sleep_quality", "food_compliance", "one_thing", "one_thing_done", "completed", "skipped", "notes")


def local_day(at):
    return datetime.fromisoformat(at).astimezone(TZ).strftime("%Y-%m-%d")


def row_for(day, events):
    """One daily_logs row from a day's coach events, or None when the day has no close."""
    mine = [e for e in events if local_day(e["at"]) == day]
    closes = [e for e in mine if e["type"] == "evening_closed"]
    if not closes:
        return None
    close, p = closes[-1], closes[-1]["payload"]
    energy = [e["payload"]["value"] for e in mine if e["type"] == "energy"]
    actions = [e["action_text"] for e in mine if e["type"] == "action_set" and e["action_text"]]
    note = (p.get("note") or "").strip()
    return {
        "date": day,
        # LifeOS allows 1-10; the coach asks 0-10, so 0 is kept as the lowest LifeOS value.
        "energy": max(1, energy[-1]) if energy else None,
        "sleep_quality": p.get("sleep"),
        "food_compliance": p.get("food"),
        "one_thing": close["action_text"] or (actions[-1] if actions else None),
        "one_thing_done": 1 if p.get("outcome") == "done" else 0,
        "completed": [e["payload"]["text"] for e in mine if e["type"] == "progress_noted"],
        "skipped": [note] if note else [],
        "notes": "coach: " + note,
    }


def fetch(since):
    """The coach's events since `since` (aware datetime), with each event's action text."""
    q = ("select coalesce(json_agg(json_build_object('type', e.type, 'at', e.created_at, 'payload', e.payload, "
         "'action_text', a.text) order by e.created_at, e.id), '[]') from events e "
         "left join actions a on a.id::text = e.payload->>'action_id' "
         "where e.user_id = (select id from users) and e.type in (%s) and e.created_at >= '%s'"
         % (", ".join("'%s'" % t for t in TYPES), since.isoformat()))
    r = subprocess.run([PSQL, "-d", COACH_DB, "-At", "-v", "ON_ERROR_STOP=1", "-c", q],
                       capture_output=True, text=True, timeout=60, check=True)
    return json.loads(r.stdout)


def writable(existing):
    if existing is None:
        return True
    notes = existing.get("notes") or ""
    empty = all(existing.get(k) is None for k in ("energy", "sleep_quality", "food_compliance")) and not notes
    return empty or notes.startswith("coach:")


def same(existing, row):
    stored = {k: existing.get(k) for k in FIELDS}
    stored["completed"] = json.loads(stored["completed"] or "[]")
    stored["skipped"] = json.loads(stored["skipped"] or "[]")
    return stored == {k: row[k] for k in FIELDS}


def refresh_dashboard():
    """What the old reflection did after each write (operator.py _sync_dashboard_silently)."""
    try:
        from vault_sync import generate_dashboard
        generate_dashboard()
    except Exception:  # noqa: BLE001 — the dashboard is a view; a failed refresh must not fail the bridge
        pass


def main(argv, now=None, fetch=fetch, refresh=refresh_dashboard):
    dry = "--dry-run" in argv
    today = (now or datetime.now(timezone.utc)).astimezone(TZ).date()
    days = [(today - timedelta(days=n)).isoformat() for n in (2, 1, 0)]
    try:
        events = fetch(datetime.fromisoformat(days[0]).replace(tzinfo=TZ))
    except Exception as e:  # noqa: BLE001 — any read failure must fail the job, so cron alerts
        print("daily-log-bridge: could not read the coach's events: %s" % e, file=sys.stderr)
        return 1
    wrote = False
    for day in days:
        row = row_for(day, events)
        if row is None:
            continue
        existing = store.get_log_by_date(day)
        if not writable(existing):
            action = "kept (written by the reflection)"
        elif existing and same(existing, row):
            action = "unchanged"
        else:
            action = "would write" if dry else "written"
            if not dry:
                store.save_reflection(row)
                wrote = True
        print(json.dumps({"date": day, "action": action, "row": row}, ensure_ascii=False))
    if wrote:
        refresh()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
