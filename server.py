#!/usr/bin/env python3
"""
LifeOS Goals Map — live local server
Serves goals-map.html at / and exposes live data via /api/data

Usage:
    python server.py            # http://localhost:7001
    python server.py --port 8080
"""

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

# Ensure project root is on the path so memory/ can be imported
PROJECT_ROOT = Path(__file__).parent
sys.path.insert(0, str(PROJECT_ROOT))

from flask import Flask, jsonify, send_file

from memory.store import (
    analyze_patterns,
    determine_mode,
    get_all_goal_progress,
    init_db,
)

app = Flask(__name__)

VAULT_ROOT = Path.home() / "Library/Mobile Documents/com~apple~CloudDocs/Main Vault/Life OS"
HTML_FILE  = PROJECT_ROOT / "goals-map.html"


# ─── Data builder ─────────────────────────────────────────────────────────────

def build_api_data() -> dict:
    init_db()

    # Goals with live progress from DB
    goals = get_all_goal_progress()

    # Mode from recent patterns
    patterns  = analyze_patterns(days=7)
    mode_info = determine_mode(patterns)

    # Full milestone cascade
    milestones_path = PROJECT_ROOT / "config" / "milestones.json"
    milestones = json.loads(milestones_path.read_text()) if milestones_path.exists() else {}

    # File status — staleness check
    file_defs = [
        ("Vision.md",       "2031 narrative",  VAULT_ROOT / "Goals/Vision.md",          "narrative"),
        ("2026-yearly.md",  "yearly goals",    VAULT_ROOT / "Goals/2026-yearly.md",     "narrative"),
        ("2026-Q2.md",      "Q2 milestones",   VAULT_ROOT / "Goals/2026-Q2.md",         "narrative"),
        ("active.md",       "goal deep-dive",  VAULT_ROOT / "Goals/active.md",          "editorial"),
        ("weekly.md",       "weekly plan",     VAULT_ROOT / "Planning/weekly.md",       "editorial"),
        ("goals.json",      "scoring engine",  PROJECT_ROOT / "config/goals.json",      "live"),
        ("milestones.json", "cascade tracker", PROJECT_ROOT / "config/milestones.json", "live"),
        ("Dashboard.md",    "vault dashboard", VAULT_ROOT / "Goals/Dashboard.md",       "live"),
    ]

    now_ts = datetime.now().timestamp()
    file_status = []
    for name, role, path, hint in file_defs:
        p = Path(path)
        if p.exists():
            days_since = (now_ts - p.stat().st_mtime) / 86400
        else:
            days_since = None

        # Derive badge
        if hint == "narrative":
            badge = "narrative"
        elif not p.exists():
            badge = "stale"
        elif hint == "live" and days_since is not None and days_since < 3:
            badge = "live"
        elif hint == "editorial" and days_since is not None and days_since > 7:
            badge = "stale"
        elif hint == "live" and days_since is not None and days_since < 7:
            badge = "partial"
        else:
            badge = "stale"

        file_status.append({
            "name":               name,
            "role":               role,
            "exists":             p.exists(),
            "days_since_modified": round(days_since, 1) if days_since is not None else None,
            "badge":              badge,
        })

    # System checks
    gcal_ok       = (Path.home() / ".claude/skills/daily-task-scheduler/gcal_token.json").exists()
    reminders_ok  = Path("/opt/homebrew/bin/mcp-server-apple-events").exists()
    launchagent_ok = (Path.home() / "Library/LaunchAgents/com.justinsmith.daily-task-scheduler.plist").exists()

    return {
        "generated_at":  datetime.now().isoformat(),
        "today":         date.today().isoformat(),
        "goals":         goals,
        "milestones":    milestones,
        "mode":          mode_info["mode"],
        "mode_reason":   mode_info.get("reason", ""),
        "mode_directive":mode_info.get("directive", ""),
        "patterns":      patterns,
        "file_status":   file_status,
        "system_status": {
            "launchagent":   launchagent_ok,
            "gcal_token":    gcal_ok,
            "reminders_mcp": reminders_ok,
        },
    }


# ─── Routes ───────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return send_file(HTML_FILE)


@app.route("/api/data")
def api_data():
    try:
        return jsonify(build_api_data())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/goals")
def api_goals():
    try:
        init_db()
        return jsonify(get_all_goal_progress())
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/api/mode")
def api_mode():
    try:
        init_db()
        patterns = analyze_patterns(days=7)
        return jsonify(determine_mode(patterns))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


# ─── Entry point ──────────────────────────────────────────────────────────────

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=7001, help="Port (default 7001)")
    parser.add_argument("--host", default="127.0.0.1", help="Host (default 127.0.0.1)")
    args = parser.parse_args()

    print(f"\n  LifeOS Goals Map  →  http://{args.host}:{args.port}\n")
    app.run(debug=False, port=args.port, host=args.host)
