#!/usr/bin/env python3
"""
Backfill open loops from the accountability log into prospective memory.

The accountability system has always had a concept of "open loops" — a
commitment that was assigned, not met, and carried into the following day —
but it lived only as prose derived by re-reading accountability_log.json on
every briefing run. This walks that log once and materializes the loops that
are still live as pm_items, so `operator.py pm-loops` can answer the same
question with a query.

Rules, matching how the streak is actually adjudicated in streak.json:
  not_done / partial / no_response  → opens or extends a loop
  done                              → closes a matching live loop
  skipped                           → a declared day off; changes nothing
  cancelled                         → closes a matching live loop
  pending                           → unresolved at write time; treated as open

Matching between days is fuzzy (memory.pm_dedup), because the same commitment
gets reworded every morning — "Send 1 outreach message", "Send outreach
message -- just press send", "Outreach block, pick 1 person".

Usage:
    python3 scripts/pm_backfill_accountability.py            # report only
    python3 scripts/pm_backfill_accountability.py --apply    # write the items
"""

import argparse
import json
import os
import sys
from datetime import datetime, timedelta

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from memory.pm_dedup import similarity  # noqa: E402
from memory.store import pm_add, pm_list  # noqa: E402

LOG_PATH = os.path.expanduser("~/.openclaw/workspace/memory/accountability_log.json")

OPENS = {"not_done", "partial", "no_response", "pending"}
CLOSES = {"done", "cancelled"}
IGNORES = {"skipped"}

# Rows that record the accountability ritual itself rather than a commitment.
ARTIFACT_PREFIXES = (
    "no commitment", "unknown", "evening capture", "morning briefing reply",
    "midday check",
)


def core_action(task: str) -> str:
    """Strip scheduling and context noise down to the committed action.

    Task text drifts every morning while the commitment stays the same:
        "Send 1 outreach message -- EF-demanding, pick 1 known person, 15-min timer"
        "Send outreach message -- just press send (8:00-9:05 AM window, ...)"
    Everything after the first em/en dash or double hyphen is elaboration, and
    parentheticals are almost always timing. Comparing the heads matches these;
    comparing the full strings does not.
    """
    import re
    head = re.split(r"\s+(?:--|—|–)\s+", task, maxsplit=1)[0]
    head = re.sub(r"\([^)]*\)", " ", head)
    head = re.sub(r"\b\d{1,2}:\d{2}\s*(?:[AP]M)?\b", " ", head, flags=re.I)
    head = re.sub(r"\s+", " ", head).strip(" ,;")
    # If stripping ate everything meaningful, fall back to the original.
    return head if len(head) >= 8 else task


def _match(task, loops):
    """Find a live loop this task is a restatement of."""
    head = core_action(task)
    for key, loop in loops.items():
        if similarity(head, loop["core"])["is_match"]:
            return key
    return None


def derive_loops(log, since):
    """Walk the log chronologically and return the loops still open at the end."""
    loops = {}
    for entry in sorted(log, key=lambda e: e.get("date", "")):
        date = entry.get("date", "")
        task = (entry.get("task") or "").strip()
        status = (entry.get("status") or "").strip()
        if not date or not task or date < since:
            continue
        # Placeholder rows carry no real commitment to track.
        if task.lower().startswith(ARTIFACT_PREFIXES):
            continue
        if status in IGNORES:
            continue

        key = _match(task, loops)
        if status in CLOSES:
            if key:
                del loops[key]
        elif status in OPENS:
            if key:
                loops[key]["occurrences"] += 1
                loops[key]["last_seen"] = date
                loops[key]["statuses"].append(f"{date}:{status}")
                # Keep the most recent phrasing — it is how Justin says it now.
                loops[key]["task"] = task
                loops[key]["core"] = core_action(task)
            else:
                loops[date + "|" + task[:40]] = {
                    "task": task,
                    "core": core_action(task),
                    "first_seen": date,
                    "last_seen": date,
                    "occurrences": 1,
                    "statuses": [f"{date}:{status}"],
                }
    return list(loops.values())


def main():
    ap = argparse.ArgumentParser()
    # 14 days by default, deliberately. Loop identity is inferred from fuzzy
    # matching on task text that gets reworded every morning, and over longer
    # windows that inference degrades badly: a 60-day run resurrected the
    # career-showcase and GitHub commitments as 34-day-old open loops when
    # streak.json records both as completed (2026-08-05 and 2026-08-18). Two
    # weeks is the range where a carried loop is still recognisable as itself.
    # Widen with --since only when you are going to read the output.
    default_since = (datetime.now() - timedelta(days=14)).strftime("%Y-%m-%d")
    ap.add_argument("--since", default=default_since,
                    help=f"ignore log entries before this date (default {default_since}: 14 days)")
    ap.add_argument("--apply", action="store_true",
                    help="actually write items; without it this only reports")
    ap.add_argument("--log-path", default=LOG_PATH)
    args = ap.parse_args()
    args.dry_run = not args.apply

    if not os.path.exists(args.log_path):
        print(json.dumps({"error": f"log not found: {args.log_path}"}))
        sys.exit(1)

    with open(args.log_path) as fh:
        data = json.load(fh)

    loops = derive_loops(data.get("log", []), args.since)
    loops.sort(key=lambda l: l["first_seen"])

    existing = pm_list(filter_by="open", limit=500)
    results = []

    for loop in loops:
        carried = (datetime.now().date()
                   - datetime.strptime(loop["first_seen"], "%Y-%m-%d").date()).days
        record = {
            "task": loop["task"],
            "first_seen": loop["first_seen"],
            "last_seen": loop["last_seen"],
            "occurrences": loop["occurrences"],
            "days_carried": carried,
        }

        if any(similarity(loop["task"], e["description"])["is_match"] for e in existing):
            record["action"] = "skipped_already_tracked"
            results.append(record)
            continue

        if args.dry_run:
            record["action"] = "would_add"
            results.append(record)
            continue

        # due_date is the day the commitment was first made, so days_elapsed in
        # pm-loops reads as "how long this has been carried" — which is the
        # number the morning briefing actually wants.
        outcome = pm_add({
            "description": loop["task"],
            "type": "intention",
            "due_date": loop["first_seen"],
            "source": "accountability_log",
            "source_date": loop["first_seen"],
            "context": (f"Carried {loop['occurrences']}x since {loop['first_seen']}. "
                        f"History: {', '.join(loop['statuses'])}"),
            "tags": ["accountability", "backfill"],
        })
        record["action"] = outcome["status"]
        record["id"] = outcome.get("item", {}).get("id")
        results.append(record)

    print(json.dumps({
        "since": args.since,
        "dry_run": args.dry_run,
        "loops_found": len(loops),
        "loops": results,
    }, indent=2, default=str))


if __name__ == "__main__":
    main()
