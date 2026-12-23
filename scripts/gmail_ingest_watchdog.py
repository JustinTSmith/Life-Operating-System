#!/usr/bin/env python3
"""Watch the nightly Gmail -> gbrain ingest and repair what can be repaired safely.

gbrain_sync_health.py calls check() every 15 min and does the Telegram alerting.
By hand: gmail_ingest_watchdog.py          (report only)
         gmail_ingest_watchdog.py --heal   (report and repair)

Repairs: restore the last script version that ran cleanly when the script no longer parses
(the broken one is kept beside it); reload an unloaded launchd agent; rerun a missed run,
at most 3 a day, an hour apart. Anything else (expired login, revoked Gmail token) needs Justin.
"""
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

HOME = Path.home()
LABEL = "com.justinsmith.gmail-to-gbrain"
PLIST = HOME / "Library/LaunchAgents" / (LABEL + ".plist")
SCRIPT = HOME / "Workspace/scripts/gmail-to-gbrain.sh"
MARK = HOME / ".gbrain/gmail-last-run"
STATE = HOME / ".gbrain/gmail-watchdog.json"
GOOD = HOME / ".gbrain/gmail-to-gbrain.last-good.sh"
LOG = "~/.gbrain/gmail-ingest.log and gmail-ingest-launchd.err"
MAX_RETRIES = 3


def _launchctl(*args):
    r = subprocess.run(["/bin/launchctl", *args], capture_output=True, text=True, timeout=30)
    return r.returncode, r.stdout


def parses(f):
    return subprocess.run(["/bin/bash", "-n", str(f)], capture_output=True, timeout=30).returncode == 0


def check(now, fix=True, script=SCRIPT, mark=MARK, state=STATE, good=GOOD, launchctl=_launchctl):
    """Return {problem key: message}; with fix, repair on the way."""
    p = {}
    domain = "gui/%d" % os.getuid()
    target = "%s/%s" % (domain, LABEL)

    ok = parses(script)
    if not ok:
        if fix and good.exists() and parses(good):
            kept = script.with_name("%s.broken-%s" % (script.name, now.strftime("%Y%m%d-%H%M%S")))
            shutil.copy2(script, kept)
            shutil.copy2(good, script)
            ok = True
            p["gmail-script"] = ("Gmail ingest script had a syntax error; restored the last working "
                                 "version. Your edit is in %s" % kept.name)
        else:
            p["gmail-script"] = "Gmail ingest script has a syntax error (needs you): bash -n %s" % script

    rc, out = launchctl("print", target)
    if rc != 0:
        done = fix and launchctl("bootstrap", domain, str(PLIST))[0] == 0
        p["gmail-agent"] = "Gmail ingest launchd agent was not loaded; %s" % (
            "reloaded it" if done else "reload it: launchctl bootstrap %s %s" % (domain, PLIST))
    running = "state = running" in out

    # The job runs at 20:00 and stamps that day; give it 45 minutes.
    due = (now - timedelta(hours=20, minutes=45)).date()
    try:
        last = datetime.strptime(mark.read_text().strip(), "%Y/%m/%d").date()
    except (OSError, ValueError):
        last = None
    if last and last >= due:
        # Keep this version only if it has run since it was last edited.
        if fix and ok and mark.stat().st_mtime >= script.stat().st_mtime:
            shutil.copy2(script, good)
        return p

    try:
        s = json.loads(state.read_text())
    except (OSError, ValueError):
        s = {}
    today = now.strftime("%Y-%m-%d")
    if s.get("day") != today:
        s = {"day": today, "retries": 0, "at": 0}
    note, key = "rerun in progress", "gmail-stale"  # a new key makes the health check alert at once
    if not running:
        if not ok:
            note = "cannot rerun until the script parses"
        elif s["retries"] >= MAX_RETRIES:
            key = "gmail-stuck"
            note = "%d reruns failed today (needs you): see %s" % (MAX_RETRIES, LOG)
        elif fix and now.timestamp() - s["at"] >= 3600:
            launchctl("kickstart", target)
            s.update(retries=s["retries"] + 1, at=now.timestamp())
            state.write_text(json.dumps(s))
            note = "rerun %d of %d started" % (s["retries"], MAX_RETRIES)
        else:
            note = "waiting to rerun; see %s" % LOG
    p[key] = "Gmail ingest last succeeded %s, expected %s - %s" % (last or "never", due, note)
    return p


if __name__ == "__main__":
    found = check(datetime.now(), fix="--heal" in sys.argv)
    print("\n".join(found.values()) or "Gmail ingest healthy")
    sys.exit(1 if found else 0)
