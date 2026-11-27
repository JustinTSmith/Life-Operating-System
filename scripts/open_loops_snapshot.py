#!/usr/bin/env python3
"""Read-only snapshot of gbrain's Gmail-detected open loops (added 2026-11-17).

gbrain detects loops from mail and calendar. They are CANDIDATES, not commitments:
the pm_items register in operator.db stays the only record of what Justin owes.
Nothing here writes to gbrain or to operator.db.

  open_loops_snapshot.py counts    counts and ages only, no names (safe for group chats)
  open_loops_snapshot.py waiting   people waiting on Justin + what others owe him, named

Every failure prints "not pulled: <reason>" so a caller never reads it as zero.
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

os.environ["PATH"] = ":".join([
    os.path.expanduser("~/.bun/bin"), "/opt/homebrew/bin", "/usr/local/bin",
    os.environ.get("PATH", ""),
])

AUTOMATED = ("noreply", "no-reply", "donotreply", "automated@", "notifications@",
             "notification@", "mailer-daemon", "newsletter", "updates@", "support@")


def run(args):
    p = subprocess.run(["gbrain", *args], capture_output=True, text=True, timeout=90)
    if p.returncode != 0:
        raise RuntimeError((p.stderr or p.stdout).strip()[:200] or f"exit {p.returncode}")
    return json.loads(p.stdout)


def age_days(iso):
    try:
        t = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        return (datetime.now(timezone.utc) - t).days
    except Exception:
        return None


def is_automated(loop):
    who = (loop.get("counterparty_email") or loop.get("counterparty_slug") or "").lower()
    return any(k in who for k in AUTOMATED)


def freshness(d):
    notes = []
    if d.get("stale"):
        notes.append("google sources stale: loops may be out of date")
    if d.get("completeness") not in (None, "complete"):
        notes.append(f"completeness={d.get('completeness')}: partial")
    if d.get("truncated"):
        notes.append("truncated at fetch cap: counts are a floor")
    return notes


def counts():
    d = run(["loops", "list", "--status", "open", "--json"])
    loops = [l for l in d.get("loops", []) if not is_automated(l)]
    by_type, aged = {}, {"over_7d": 0, "over_14d": 0, "over_30d": 0}
    for l in loops:
        by_type[l["loop_type"]] = by_type.get(l["loop_type"], 0) + 1
        a = age_days(l.get("opened_at"))
        if a is not None:
            for k, n in (("over_7d", 7), ("over_14d", 14), ("over_30d", 30)):
                if a > n:
                    aged[k] += 1
    owed_to = [l for l in loops if l["loop_type"] == "commitment_owed_to_me"]
    oldest = max((age_days(l.get("opened_at")) or 0 for l in owed_to), default=None)
    print(json.dumps({
        "pulled": True, "excludes_automated_senders": True,
        "by_type": by_type, "aged": aged,
        "oldest_owed_to_justin_days": oldest, "warnings": freshness(d),
        "note": "detected candidates, not verified commitments; do not add to the Open loops count",
    }, indent=1))


def waiting():
    w = run(["waiting", "--json", "--top", "8"])
    people = []
    for g in w.get("groups", []):
        loops = [l for l in g.get("loops", []) if not is_automated(l)]
        who = g.get("counterparty") or ""
        if loops and not any(k in who.lower() for k in AUTOMATED):
            people.append({
                "counterparty": who,
                "loops": len(g.get("loops", [])),
                "oldest_days": max((age_days(l.get("opened_at")) or 0 for l in loops), default=None),
                "gist": (loops[0].get("summary") or loops[0].get("text") or "")[:120],
            })
    d = run(["loops", "list", "--status", "open", "--type", "commitment_owed_to_me", "--json"])
    owed = sorted((l for l in d.get("loops", []) if not is_automated(l)),
                  key=lambda l: l.get("opened_at") or "")[:5]
    print(json.dumps({
        "pulled": True,
        "waiting_on_justin": people[:5],
        "owed_to_justin_oldest": [{
            "counterparty": l.get("counterparty_slug") or l.get("counterparty_email"),
            "age_days": age_days(l.get("opened_at")),
            "gist": (l.get("summary") or "")[:120],
        } for l in owed],
        "warnings": freshness(w) + freshness(d),
        "note": "detected candidates; confirm with Justin before treating any as a commitment",
    }, indent=1))


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        {"counts": counts, "waiting": waiting}[mode]()
    except KeyError:
        print("usage: open_loops_snapshot.py counts|waiting", file=sys.stderr)
        sys.exit(2)
    except Exception as e:
        print(json.dumps({"pulled": False, "error": f"not pulled: {e}"}))
