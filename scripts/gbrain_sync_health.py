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
  gmail-*             nightly Gmail ingest missed, broken or unloaded; repaired where safe
                      (gmail_ingest_watchdog.py)
  autopilot-stalled   autopilot heartbeat older than 20 min
  funnel-guard-down   funnel guard on :3132 not answering, or gbrain behind it 5xx
  funnel-route        Tailscale serve / no longer proxies to the guard
  db-backup-stale     newest nightly DB dump (local or encrypted iCloud copy) over 26h old
  db-backup-not-uploaded  newest iCloud copy still not uploaded 2h after it was written
  ea-brief-missing    weekday EA brief archive absent or under 200 bytes after 06:45
  ea-wrap-missing     weekday EA inbox wrap archive absent or under 200 bytes after 16:45
  cos-brief-missing   weekday Chief of Staff brief archive missing after 07:00 (live from 2026-12-07)
  cos-wrap-missing    weekday Chief of Staff wrap archive missing after 17:45 (live from 2026-12-04)
  trips-stale         booking emails not read into trips/ for over 50h
  trips-missing       a flight or stay on the calendar has no trip in the brain

It alerts #daily-brief when the set of problems changes, again every 24h while any
problem persists, and once more on recovery. State and the last result are kept in
~/.gbrain/sync-health.json.

Usage: gbrain_sync_health.py [--dry-run]   (--dry-run prints only: no send, no state write)
Runs every 15 min (StartInterval 900) under launchd as com.justinos.gbrain-sync-health. Exit code 1 means unhealthy.
"""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))  # the tests load this file by path
import gmail_ingest_watchdog  # noqa: E402

HOME = Path.home()
GB = HOME / ".gbrain"
BRAIN = HOME / "Workspace/brain"
STATE = GB / "sync-health.json"
CHAT_ID = "-5038518235"  # #daily-brief, same chat meeting-prep-watchdog uses
PSQL = "/opt/homebrew/bin/psql"
SQL_RETRY_PAUSE = 5  # seconds between database attempts
RENAG_S = 24 * 3600
GUARD = "http://127.0.0.1:3132"
GUARD_LABEL = "com.justinsmith.gbrain-funnel-guard"
GUARD_PLIST = HOME / "Library/LaunchAgents" / (GUARD_LABEL + ".plist")
TAILSCALE = "/usr/local/bin/tailscale"
BACKUP_LOCAL = GB / "backups/nightly"
BACKUP_OFF = HOME / "Library/Mobile Documents/com~apple~CloudDocs/gbrain-backups"
EA_MEMORY = HOME / ".openclaw/workspace-ea/memory"
COS_MEMORY = HOME / ".openclaw/workspace-cos/memory"
ARCHIVES = (  # (file stem, folder, due hh:mm, live from YYYY-MM-DD or None = not live). Weekdays only.
    ("ea-brief", EA_MEMORY, (6, 45), "2026-12-03"),
    ("ea-wrap", EA_MEMORY, (16, 45), "2026-12-03"),
    ("cos-brief", COS_MEMORY, (7, 0), "2026-12-07"),  # Chief of Staff cutover 2026-12-04 (T25)
    ("cos-wrap", COS_MEMORY, (17, 45), "2026-12-04"),
)


def sql(q):
    db = json.loads((GB / "config.json").read_text())["database_url"]
    # Retry twice before giving up: a brief database blip made the check itself fail and
    # raised a false alert 42 times (2026-12-27). A real outage still fails after about 10 s.
    for attempt in (1, 2, 3):
        try:
            r = subprocess.run([PSQL, db, "-At", "-F", "\t", "-c", q],
                               capture_output=True, text=True, timeout=60, check=True)
            break
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
            if attempt == 3:
                raise
            time.sleep(SQL_RETRY_PAUSE)
    return [line.split("\t") for line in r.stdout.strip().splitlines() if line]


def checks(now, fix=True):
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

    p.update(gmail_ingest_watchdog.check(now, fix))

    try:
        hb = json.loads((GB / "autopilot.heartbeat.json").read_text())["written_at"]
        age = now.timestamp() - datetime.fromisoformat(hb.replace("Z", "+00:00")).timestamp()
        if age > 1200:
            p["autopilot-stalled"] = "autopilot heartbeat %d min old" % (age // 60)
    except (OSError, ValueError, KeyError) as e:
        p["autopilot-stalled"] = "autopilot heartbeat unreadable: %s" % e

    p.update(funnel_checks(fix))
    p.update(backup_checks(now.timestamp(), BACKUP_LOCAL, BACKUP_OFF, icloud_uploaded))
    p.update(archive_checks(now))
    p.update(signals_checks(now.timestamp()))
    p.update(trips_checks())
    return p


def trips_checks(script=HOME / "Workspace/scripts/trips_to_gbrain.py"):
    """Booking emails -> trips/ pages; the script compares them with the calendar's own flights and stays."""
    r = subprocess.run([sys.executable, str(script), "check"], capture_output=True, text=True, timeout=120)
    try:
        return json.loads(r.stdout)
    except ValueError:
        return {"trips-check-error": "trips check failed: %s" % (r.stderr.strip()[-160:] or "no output")}


def archive_checks(now, archives=ARCHIVES):
    """A brief job can succeed and still write nothing; the archive file is the evidence."""
    p = {}
    if now.weekday() < 5:
        day = now.strftime("%Y-%m-%d")
        for stem, folder, due, live in archives:
            if not live or day < live:
                continue
            f = folder / ("%s-%s.md" % (stem, day))
            if (now.hour, now.minute) >= due and not (f.exists() and f.stat().st_size > 200):
                p[stem + "-missing"] = "no %s for %s - run did not finish" % (f.name, day)
    return p


def signals_checks(now_s, runs=Path.home() / ".relationship-signals" / "runs.jsonl"):
    """The daily relationship-signals refresh: run by hand (Justin, 2026-12-05), so its newest line must be ok and under 8 days old."""
    try:
        last = [json.loads(l) for l in runs.read_text().splitlines() if '"refresh"' in l][-1]
        at = datetime.strptime(last["at"][:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc).timestamp()
    except (OSError, ValueError, IndexError, KeyError):
        return {"signals-stale": "relationship-signals: no refresh run on record"}
    if last.get("status") != "ok":
        return {"signals-failed": "relationship-signals refresh failed at %s" % last.get("step")}
    if now_s - at > 8 * 86400:
        return {"signals-stale": "relationship-signals last refreshed %dh ago" % ((now_s - at) // 3600)}
    return {}


def backup_checks(now_s, local_dir, off_dir, uploaded):
    """Nightly 03:30 dump (com.justinsmith.gbrain-db-backup); see ~/.gbrain/db-backup.log."""
    p = {}
    newest = {}
    for name, d, pat in (("local", local_dir, "gbrain-*.dump"), ("iCloud", off_dir, "gbrain-*.dump.gpg")):
        try:  # glob() hides permission errors and would report a privacy block as "no backup"
            files = sorted((f for f in Path(d).iterdir() if f.match(pat)), key=lambda f: f.stat().st_mtime)
        except PermissionError:
            p.setdefault("db-backup-stale", []).append(
                "%s: folder unreadable (macOS privacy block - launchd must start this via /bin/bash)" % name)
            newest[name] = None
            continue
        except FileNotFoundError:
            files = []
        newest[name] = files[-1] if files else None
        age_h = (now_s - files[-1].stat().st_mtime) / 3600 if files else None
        if age_h is None or age_h > 26:
            p.setdefault("db-backup-stale", []).append(
                "%s: %s" % (name, "none" if age_h is None else "%dh old" % age_h))
    if "db-backup-stale" in p:
        p["db-backup-stale"] = "DB backup missing/stale (%s) - see ~/.gbrain/db-backup.log" % (
            ", ".join(p["db-backup-stale"]))
    f = newest["iCloud"]
    if f and now_s - f.stat().st_mtime > 7200 and uploaded(f) is False:
        p["db-backup-not-uploaded"] = "%s written but not uploaded to iCloud after 2h (iCloud full?)" % f.name
    return p


def icloud_uploaded(f):
    """True/False from iCloud's own upload flag; None when it can't be read (not alerted on)."""
    js = ('ObjC.import("Foundation");var u=$.NSURL.fileURLWithPath(%s),v=Ref();'
          'u.getResourceValueForKeyError(v,$.NSURLUbiquitousItemIsUploadedKey,null);'
          'String(ObjC.unwrap(v[0]))' % json.dumps(str(f)))
    try:
        out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                             capture_output=True, text=True, timeout=20).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return {"true": True, "false": False}.get(out)


def probe_guard():
    """None if the guard and gbrain behind it answer; otherwise a short reason."""
    try:  # unauthenticated POST: 401 means guard and gbrain behind it are both up
        urllib.request.urlopen(urllib.request.Request(GUARD + "/mcp", b"", method="POST"), timeout=10)
    except urllib.error.HTTPError as e:
        if e.code >= 500:
            return "gbrain behind it returned %s" % e.code
    except OSError as e:
        return "not answering (%s)" % getattr(e, "reason", e)
    return None


def launchctl(*args):
    return subprocess.run(["/bin/launchctl", *args], capture_output=True, timeout=30).returncode


def guard_problem(fix):
    """Probe the guard; when fix is set and launchd has it unloaded, bootstrap it and probe again.
    A guard that is loaded but failing is left alone: KeepAlive already restarts it, so it needs a human."""
    why = probe_guard()
    if why is None:
        return {}
    target = "gui/%d" % os.getuid()
    if fix and launchctl("print", "%s/%s" % (target, GUARD_LABEL)) != 0:
        launchctl("bootstrap", target, str(GUARD_PLIST))
        time.sleep(5)
        if probe_guard() is None:
            return {"funnel-guard-reloaded": "funnel guard was unloaded from launchd (%s); "
                    "reloaded it automatically and it answers again" % why}
        why += "; reload attempted and failed, see ~/.gbrain/serve/funnel-guard.err"
    return {"funnel-guard-down": "funnel guard on :3132 %s - claude.ai connector is cut off; "
            "launchctl bootstrap %s %s" % (why, target, GUARD_PLIST)}


def funnel_checks(fix=True):
    """The public Funnel reaches gbrain only through the guard on :3132 (down on 2026-11-26 and 2026-11-30)."""
    p = guard_problem(fix)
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
        problems = checks(now, fix=not dry)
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
    import os, tempfile
    with tempfile.TemporaryDirectory() as d:
        r, t0 = Path(d, "runs.jsonl"), 1796500000  # 2026-12-05T19:46:40Z
        assert "signals-stale" in signals_checks(t0, r)                               # no file
        r.write_text('{"at":"2026-12-05T19:46:40Z","command":"refresh","status":"ok","step":"all"}\n')
        assert signals_checks(t0 + 3600, r) == {}
        assert signals_checks(t0 + 7 * 86400, r) == {}
        assert "193h" in signals_checks(t0 + 8 * 86400 + 3600, r)["signals-stale"]   # back-dated
        r.write_text(r.read_text() + '{"at":"2026-12-06T19:46:40Z","command":"refresh","status":"failed","step":"score.mjs"}\n')
        assert "score.mjs" in signals_checks(t0, r)["signals-failed"]
    with tempfile.TemporaryDirectory() as loc, tempfile.TemporaryDirectory() as off:
        t = time.time()
        assert "db-backup-stale" in backup_checks(t, loc, off, lambda f: True)   # nothing there
        for d, n in ((loc, "gbrain-x.dump"), (off, "gbrain-x.dump.gpg")):
            Path(d, n).touch()
            os.utime(Path(d, n), (t - 3 * 3600, t - 3 * 3600))
        assert backup_checks(t, loc, off, lambda f: True) == {}                  # fresh, uploaded
        assert list(backup_checks(t, loc, off, lambda f: False)) == ["db-backup-not-uploaded"]
        assert backup_checks(t, loc, off, lambda f: None) == {}                  # unknown: no alert
        assert "local: 27h" in backup_checks(t + 24 * 3600, loc, off, lambda f: True)["db-backup-stale"]
        os.chmod(off, 0)
        try:
            assert "unreadable" in backup_checks(t, loc, off, lambda f: True)["db-backup-stale"]
        finally:
            os.chmod(off, 0o700)


if __name__ == "__main__":
    _self_test()
    sys.exit(main())
