#!/usr/bin/env python3
"""gbrain sync health check: alert on Telegram when ingestion silently stops.

Every gbrain feed into JustinOS fails quietly: a dead job, a non-zero launchd exit, an
unstamped log line. On 2026-11-23 the daily briefing had not reached gbrain since
2026-10-20, and Gmail ingest had been failing on a revoked token since 2026-11-16. Nobody
noticed either one. This check looks at the outcome (pages and watermarks), not at whether
a job ran.

Checks:
  sync-dead:<src>     dead/failed sync jobs in the last 3h (e.g. Google invalid_grant)
  brain-behind-head   brain index last_commit != git HEAD, with HEAD older than 45 min
  daily-missing       no daily/<today> page after 11:00 (the Operator Briefing ingest)
  gmail-stale         Gmail ingest watermark more than 2 days old
  autopilot-stalled   autopilot heartbeat older than 20 min
  funnel-guard-down   funnel guard on :3132 not answering, or gbrain behind it 5xx
  funnel-route        Tailscale serve / no longer proxies to the guard

It alerts #daily-brief when the set of problems changes, again every 24h while any
problem persists, and once more on recovery. State and the last result are kept in
~/.gbrain/sync-health.json.

Usage: gbrain_sync_health.py [--dry-run]   (--dry-run prints only: no send, no state write)
Runs every 15 min (StartInterval 900) under launchd as com.justinos.gbrain-sync-health. Exit code 1 means unhealthy.
"""
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

HOME = Path.home()
GB = HOME / ".gbrain"
BRAIN = HOME / "Workspace/brain"
STATE = GB / "sync-health.json"
CHAT_ID = "-5038518235"  # #daily-brief, same chat meeting-prep-watchdog uses
PSQL = "/opt/homebrew/bin/psql"
RENAG_S = 24 * 3600
GUARD = "http://127.0.0.1:3132"
TAILSCALE = "/usr/local/bin/tailscale"


def sql(q):
    db = json.loads((GB / "config.json").read_text())["database_url"]
    r = subprocess.run([PSQL, db, "-At", "-F", "\t", "-c", q],
                       capture_output=True, text=True, timeout=60, check=True)
    return [line.split("\t") for line in r.stdout.strip().splitlines() if line]


def checks(now):
    p = {}
    for src, n, err in sql(
            "SELECT data->>'sourceId', count(*), left(max(error_text), 160) FROM minion_jobs "
            "WHERE name='sync' AND status IN ('dead','failed') "
            "AND created_at > now() - interval '3 hours' GROUP BY 1"):
        p["sync-dead:" + src] = "%s dead sync job(s) in 3h for %s: %s" % (n, src, err)

    head, head_ts = subprocess.run(["git", "-C", str(BRAIN), "log", "-1", "--format=%H %ct"],
                                   capture_output=True, text=True, check=True).stdout.split()
    last = sql("SELECT last_commit FROM sources WHERE id='brain'")
    last = last[0][0] if last else ""
    if last != head and now.timestamp() - int(head_ts) > 2700:
        p["brain-behind-head"] = "brain index at %s, git HEAD %s (45+ min old) - sync stuck" % (
            last[:8] or "none", head[:8])

    today = now.strftime("%Y-%m-%d")
    if now.hour >= 11 and not sql("SELECT 1 FROM pages WHERE source_id='brain' "
                                  "AND slug='daily/%s'" % today):
        p["daily-missing"] = ("no daily/%s page - Operator Briefing not ingested; see "
                              "~/.openclaw/logs/gbrain-daily-ingest.error.log" % today)

    try:
        mark = datetime.strptime((GB / "gmail-last-run").read_text().strip(), "%Y/%m/%d")
        if (now - mark).days > 2:
            p["gmail-stale"] = "Gmail ingest watermark %s - see ~/.gbrain/gmail-ingest.log" % (
                mark.date())
    except (OSError, ValueError) as e:
        p["gmail-stale"] = "Gmail ingest watermark unreadable: %s" % e

    try:
        hb = json.loads((GB / "autopilot.heartbeat.json").read_text())["written_at"]
        age = now.timestamp() - datetime.fromisoformat(hb.replace("Z", "+00:00")).timestamp()
        if age > 1200:
            p["autopilot-stalled"] = "autopilot heartbeat %d min old" % (age // 60)
    except (OSError, ValueError, KeyError) as e:
        p["autopilot-stalled"] = "autopilot heartbeat unreadable: %s" % e

    p.update(funnel_checks())
    return p


def funnel_checks():
    """The public Funnel reaches gbrain only through the guard on :3132 (down on 2026-11-26)."""
    p = {}
    try:  # unauthenticated POST: 401 means guard and gbrain behind it are both up
        urllib.request.urlopen(urllib.request.Request(GUARD + "/mcp", b"", method="POST"), timeout=10)
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            p["funnel-guard-down"] = "funnel guard up but gbrain behind it returned %s" % e.code
    except OSError as e:
        p["funnel-guard-down"] = ("funnel guard on :3132 not answering (%s) - claude.ai connector "
                                  "is cut off; launchctl bootstrap gui/$(id -u) "
                                  "~/Library/LaunchAgents/com.justinsmith.gbrain-funnel-guard.plist"
                                  % getattr(e, "reason", e))
    try:  # `gbrain mcp expose` can silently repoint / at :3131, bypassing the guard
        web = json.loads(subprocess.run([TAILSCALE, "serve", "status", "--json"], capture_output=True,
                                        text=True, timeout=20, check=True).stdout).get("Web", {})
        roots = [h.get("Handlers", {}).get("/", {}).get("Proxy") for h in web.values()]
        if GUARD not in roots:
            p["funnel-route"] = "Tailscale serve / points at %s, not the guard %s" % (roots, GUARD)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        p["funnel-route"] = "could not read tailscale serve status: %s" % e
    return p


def decide(problems, state, now_s):
    """Return the message to send (or None) given current problems and the saved state."""
    prev = set(state.get("problems", {}))
    if not problems:
        return "✅ gbrain sync recovered" if prev else None
    if set(problems) != prev or now_s - state.get("last_sent", 0) >= RENAG_S:
        lines = ["🔴 gbrain sync: %d problem(s)" % len(problems)]
        lines += ["• %s%s" % ("" if k in prev else "NEW ", v) for k, v in sorted(problems.items())]
        return "\n".join(lines)
    return None


def send(text):
    token = json.loads((HOME / ".openclaw/openclaw.json").read_text())["channels"]["telegram"]["botToken"]
    data = urllib.parse.urlencode({"chat_id": CHAT_ID, "text": text[:4000]}).encode()
    urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % token, data, timeout=20)


def main():
    dry = "--dry-run" in sys.argv
    now = datetime.now()
    try:
        problems = checks(now)
    except Exception as e:  # the check itself broke; that is a problem too
        problems = {"health-check-error": "gbrain sync health check failed: %s" % e}
    try:
        state = json.loads(STATE.read_text())
    except (OSError, ValueError):
        state = {}
    msg = decide(problems, state, time.time())
    print(json.dumps({"at": now.isoformat(timespec="seconds"), "problems": problems,
                      "alert": msg}, indent=1))
    if dry:
        return 1 if problems else 0
    # state["problems"] is the last set the user was told about; it only moves on a successful send.
    prev = state.get("problems", {})
    state["problems"], state["checked_at"] = problems, now.isoformat(timespec="seconds")
    if msg:
        try:
            send(msg)
            state["last_sent"] = time.time()
        except Exception as e:
            print("telegram send failed: %s" % e, file=sys.stderr)
            state["problems"] = prev  # next run sees the same change and retries (alert or recovery)
    STATE.write_text(json.dumps(state, indent=1))
    return 1 if problems else 0


def _self_test():
    a = {"x": "boom"}
    assert decide({}, {}, 0) is None
    assert decide(a, {}, 0).startswith("🔴") and "NEW boom" in decide(a, {}, 0)
    assert decide(a, {"problems": a, "last_sent": 100}, 200) is None          # no repeat
    assert decide(a, {"problems": a, "last_sent": 0}, RENAG_S) is not None    # daily re-nag
    assert decide({}, {"problems": a}, 0).startswith("✅")                     # recovery


if __name__ == "__main__":
    _self_test()
    sys.exit(main())
