"""
LifeOS Operator — Memory Store v2
SQLite-backed memory with pattern detection and trend analysis.
"""

import sqlite3
import json
import os
from datetime import datetime, timedelta

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_DIR = os.path.join(PROJECT_ROOT, "data")
DB_PATH = os.path.join(DB_DIR, "operator.db")
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")
GOALS_PATH = os.path.join(PROJECT_ROOT, "config", "goals.json")


def get_db():
    os.makedirs(DB_DIR, exist_ok=True)
    # Use journal_mode=OFF for compatibility with mounted/virtual filesystems
    # timeout/busy_timeout: PM items are written by cron jobs (pm-wake, the
    # cron reporter) as well as interactive sessions, so wait for a lock
    # instead of raising "database is locked" on contention.
    conn = sqlite3.connect(DB_PATH, isolation_level="DEFERRED", timeout=5.0)
    conn.execute("PRAGMA journal_mode=OFF")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    with open(SCHEMA_PATH) as f:
        conn.executescript(f.read())
    conn.close()


# ─── Daily Logs ───

def _coerce_one_thing_done(value) -> int:
    """Normalize free-text/boolean reflection replies to 0/1 for storage."""
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        return 1 if value else 0
    if isinstance(value, str):
        return 1 if value.strip().lower() in ("y", "yes", "true", "1", "done") else 0
    return 0


def save_reflection(entry: dict):
    """Save a daily reflection entry."""
    init_db()
    conn = get_db()
    conn.execute("""
        INSERT OR REPLACE INTO daily_logs
        (date, energy, mood, completed, skipped, food_compliance, sleep_quality,
         one_thing, one_thing_done, notes, mode)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        entry.get("date", datetime.now().strftime("%Y-%m-%d")),
        entry.get("energy"),
        entry.get("mood"),
        json.dumps(entry.get("completed", [])),
        json.dumps(entry.get("skipped", [])),
        entry.get("food_compliance"),
        entry.get("sleep_quality"),
        entry.get("one_thing"),
        _coerce_one_thing_done(entry.get("one_thing_done", 0)),
        entry.get("notes"),
        entry.get("mode", "RECOVERY")
    ))
    conn.commit()
    conn.close()


def get_recent_logs(days=7):
    """Daily logs from the last `days` calendar days, today included, newest first."""
    today = datetime.now()
    since = (today - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    init_db()
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM daily_logs WHERE date BETWEEN ? AND ? ORDER BY date DESC", (since, today.strftime("%Y-%m-%d"))
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def get_log_by_date(date_str: str):
    """Get a specific day's log."""
    init_db()
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM daily_logs WHERE date = ?", (date_str,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


# ─── Pattern Analysis ───

def analyze_patterns(days=7):
    """Analyze recent patterns for energy, compliance, and completion."""
    logs = get_recent_logs(days)

    if not logs:
        return {
            "has_data": False,
            "avg_energy": None,
            "avg_food_compliance": None,
            "avg_sleep_quality": None,
            "one_thing_rate": None,
            "energy_trend": "unknown",
            "insights": [f"No check-ins in the last {days} days. Start with today's."]
        }

    energies = [l["energy"] for l in logs if l["energy"]]
    food_scores = [l["food_compliance"] for l in logs if l["food_compliance"]]
    sleep_scores = [l["sleep_quality"] for l in logs if l["sleep_quality"]]
    one_thing_done = [l["one_thing_done"] for l in logs if l["one_thing_done"] is not None]

    avg_energy = sum(energies) / len(energies) if energies else None
    avg_food = sum(food_scores) / len(food_scores) if food_scores else None
    avg_sleep = sum(sleep_scores) / len(sleep_scores) if sleep_scores else None
    ot_rate = sum(one_thing_done) / len(one_thing_done) if one_thing_done else None

    # Energy trend: compare last 3 days vs previous 4
    energy_trend = "stable"
    if len(energies) >= 5:
        recent = sum(energies[:3]) / 3
        earlier = sum(energies[3:]) / len(energies[3:])
        if recent > earlier + 1:
            energy_trend = "rising"
        elif recent < earlier - 1:
            energy_trend = "falling"

    # Generate insights
    insights = []

    if avg_energy and avg_energy < 5:
        insights.append(f"Energy is LOW ({avg_energy:.1f}/10 avg). System recommends RECOVERY mode.")
    elif avg_energy and avg_energy >= 7:
        insights.append(f"Energy is STRONG ({avg_energy:.1f}/10 avg). Conditions support BUILD mode.")

    if energy_trend == "falling":
        insights.append("Energy is DECLINING over the past week. Prioritize sleep and nutrition.")
    elif energy_trend == "rising":
        insights.append("Energy is RISING. Current approach is working — maintain it.")

    if avg_food and avg_food < 6:
        insights.append(f"Food compliance is weak ({avg_food:.1f}/10). Meal protocol needs attention.")

    if avg_sleep and avg_sleep < 6:
        insights.append(f"Sleep quality is low ({avg_sleep:.1f}/10). Review sleep hygiene routine.")

    if ot_rate is not None and ot_rate < 0.5:
        insights.append(f"One Thing completion is only {ot_rate*100:.0f}%. Consider setting easier targets.")
    elif ot_rate is not None and ot_rate >= 0.8:
        insights.append(f"One Thing completion is strong at {ot_rate*100:.0f}%. Well done.")

    return {
        "has_data": True,
        "days_of_data": len(logs),
        "avg_energy": round(avg_energy, 1) if avg_energy else None,
        "avg_food_compliance": round(avg_food, 1) if avg_food else None,
        "avg_sleep_quality": round(avg_sleep, 1) if avg_sleep else None,
        "one_thing_rate": round(ot_rate, 2) if ot_rate is not None else None,
        "energy_trend": energy_trend,
        "insights": insights if insights else ["Patterns look stable. Stay the course."]
    }


# ─── Briefing History ───

def save_briefing(entry: dict):
    """Save a generated briefing for tracking."""
    init_db()
    conn = get_db()
    conn.execute("""
        INSERT INTO briefings (date, one_thing, supporting_tasks, mode, energy_at_briefing, calendar_load)
        VALUES (?, ?, ?, ?, ?, ?)
    """, (
        entry.get("date", datetime.now().strftime("%Y-%m-%d")),
        entry.get("one_thing"),
        json.dumps(entry.get("supporting_tasks", [])),
        entry.get("mode"),
        entry.get("energy_at_briefing"),
        entry.get("calendar_load", 0)
    ))
    conn.commit()
    conn.close()


# ─── CEO Weekly Review ───

def save_weekly_review(review: dict):
    """Save a CEO weekly review."""
    init_db()
    conn = get_db()
    conn.execute("""
        INSERT INTO weekly_reviews
        (week_start, week_end, avg_energy, avg_food_compliance, avg_sleep_quality,
         one_thing_completion_rate, total_completed, total_skipped,
         mode_recommendation, insights, strategy)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        review["week_start"], review["week_end"],
        review.get("avg_energy"), review.get("avg_food_compliance"),
        review.get("avg_sleep_quality"), review.get("one_thing_completion_rate"),
        review.get("total_completed", 0), review.get("total_skipped", 0),
        review.get("mode_recommendation"),
        json.dumps(review.get("insights", [])),
        review.get("strategy")
    ))
    conn.commit()
    conn.close()


def get_recent_reviews(count=4):
    """Get recent weekly reviews."""
    init_db()
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM weekly_reviews ORDER BY week_end DESC LIMIT ?", (count,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ─── Goals ───

def load_goals(status_filter="active") -> list:
    """Load goal definitions from config/goals.json."""
    if not os.path.exists(GOALS_PATH):
        return []
    with open(GOALS_PATH) as f:
        data = json.load(f)
    goals = data.get("goals", [])
    if status_filter:
        goals = [g for g in goals if g.get("status") == status_filter]
    return goals


def save_checkin(entry: dict):
    """Record progress on a goal."""
    init_db()
    conn = get_db()
    conn.execute("""
        INSERT INTO goal_checkins (goal_id, date, value, note)
        VALUES (?, ?, ?, ?)
    """, (
        entry["goal_id"],
        entry.get("date", datetime.now().strftime("%Y-%m-%d")),
        entry.get("value"),
        entry.get("note")
    ))
    conn.commit()
    conn.close()


def get_latest_checkin(goal_id: str) -> dict | None:
    """Get the most recent check-in for a goal."""
    init_db()
    conn = get_db()
    row = conn.execute(
        "SELECT * FROM goal_checkins WHERE goal_id = ? ORDER BY date DESC LIMIT 1",
        (goal_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def get_goal_checkins(goal_id: str, limit: int = 30) -> list:
    """Get recent check-ins for a goal."""
    init_db()
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM goal_checkins WHERE goal_id = ? ORDER BY date DESC LIMIT ?",
        (goal_id, limit)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def derive_goal_value(goal: dict) -> dict:
    """Compute a goal's current value from daily_logs instead of goal_checkins.

    Goals whose metric the database already knows should measure themselves.
    A goal that only moves when someone remembers to run `goal-checkin` will
    read None forever — which is exactly how Q4 2026 opened (three goals, zero
    check-ins, day 2) and how `outreach-messages` died before it.

    Opt in per goal via a "derive" block in config/goals.json:

        "derive": {"agg": "avg", "field": "sleep_quality", "window_days": 14}
        "derive": {"agg": "logging_rate", "start_date": "2026-10-01"}

    agg:
      avg           — mean of `field` over the trailing `window_days`, NULLs
                      excluded (a skipped reflection is absent, not a zero).
      logging_rate  — percent of elapsed days since `start_date` carrying a
                      real reflection. "Real" means energy IS NOT NULL: the
                      briefing writes a daily_logs row before any reflection
                      happens, so counting rows would score an empty shell as
                      a logged day.

    Returns {"value", "samples", "window", "basis"}; value is None when there
    is nothing to compute from. `samples` is the honest part — a 14-day average
    over one data point is arithmetically fine and means nothing, so callers
    get the count and can say so.
    """
    spec = goal.get("derive")
    if not spec:
        return {"value": None, "samples": 0, "window": None, "basis": None}

    agg = spec.get("agg")
    conn = get_db()
    try:
        if agg == "avg":
            field = spec.get("field")
            if field not in ("energy", "sleep_quality", "food_compliance"):
                return {"value": None, "samples": 0, "window": None,
                        "basis": f"unsupported field: {field!r}"}
            days = int(spec.get("window_days", 14))
            row = conn.execute(
                f"""SELECT AVG({field}) AS v, COUNT({field}) AS n
                    FROM daily_logs
                    WHERE date >= date('now', ?) AND {field} IS NOT NULL""",
                (f"-{days} days",),
            ).fetchone()
            value = round(row["v"], 2) if row and row["v"] is not None else None
            return {"value": value, "samples": row["n"] if row else 0,
                    "window": f"{days}d", "basis": f"avg({field})"}

        if agg == "logging_rate":
            start = spec.get("start_date")
            if not start:
                return {"value": None, "samples": 0, "window": None,
                        "basis": "logging_rate requires start_date"}
            row = conn.execute(
                """SELECT COUNT(*) AS n FROM daily_logs
                   WHERE date >= ? AND energy IS NOT NULL""",
                (start,),
            ).fetchone()
            logged = row["n"] if row else 0
            # Count today as elapsed; a day is loggable until it ends.
            elapsed = (datetime.now().date() - datetime.strptime(start, "%Y-%m-%d").date()).days + 1
            if elapsed < 1:
                return {"value": None, "samples": logged, "window": None,
                        "basis": "period has not started"}
            return {"value": round(100.0 * logged / elapsed, 1), "samples": logged,
                    "window": f"{elapsed}d since {start}", "basis": "logged/elapsed"}

        return {"value": None, "samples": 0, "window": None, "basis": f"unknown agg: {agg!r}"}
    finally:
        conn.close()


def get_all_goal_progress() -> list:
    """Get all active goals enriched with their latest progress data."""
    goals = load_goals()
    result = []
    for goal in goals:
        latest = get_latest_checkin(goal["id"])
        checkins = get_goal_checkins(goal["id"], 10)

        # A declared `derive` block wins over manual check-ins: the DB already
        # knows these, and a goal nobody feeds reads None forever.
        derived = derive_goal_value(goal)
        if derived["value"] is not None:
            current_value = derived["value"]
            value_source = "derived"
        else:
            current_value = latest["value"] if latest else None
            value_source = "checkin" if latest else ("derived_empty" if goal.get("derive") else None)
        target_value = goal.get("target_value")

        # Progress percentage — only meaningful for numeric goals
        progress_pct = None
        if current_value is not None and target_value and target_value != 0:
            progress_pct = round((current_value / target_value) * 100, 1)

        # Days until deadline
        days_remaining = None
        if goal.get("target_date"):
            deadline = datetime.strptime(goal["target_date"], "%Y-%m-%d")
            days_remaining = (deadline - datetime.now()).days

        # Velocity: average change per check-in over last 5 check-ins.
        # Skipped for derived goals — their check-in history is empty by
        # design, and a velocity computed from it would read 0, not "unknown".
        velocity = None
        if value_source != "derived" and len(checkins) >= 2:
            recent_vals = [c["value"] for c in checkins[:5] if c["value"] is not None]
            if len(recent_vals) >= 2:
                velocity = round((recent_vals[0] - recent_vals[-1]) / (len(recent_vals) - 1), 2)

        result.append({
            "id": goal["id"],
            "title": goal["title"],
            "category": goal["category"],
            "target": goal["target"],
            "metric": goal.get("metric"),
            "target_value": target_value,
            "current_value": current_value,
            "value_source": value_source,
            "samples": derived["samples"] if goal.get("derive") else len(checkins),
            "derive_window": derived["window"],
            "progress_pct": progress_pct,
            "target_date": goal.get("target_date"),
            "days_remaining": days_remaining,
            "velocity": velocity,
            "latest_checkin": latest,
            "recent_checkins": checkins,
            "linked_keywords": goal.get("linked_keywords", [])
        })
    return result


def determine_mode(patterns: dict) -> dict:
    """CEO-level mode determination based on patterns."""
    avg_energy = patterns.get("avg_energy")
    energy_trend = patterns.get("energy_trend", "stable")
    avg_food = patterns.get("avg_food_compliance")
    avg_sleep = patterns.get("avg_sleep_quality")
    ot_rate = patterns.get("one_thing_rate")

    if not patterns.get("has_data"):
        return {
            "mode": "RECOVERY",
            "reason": "No check-ins in the last 7 days, so this is the default, not a reading of your energy.",
            "directive": "Focus on establishing reflection habit and following meal protocol."
        }

    # Hard gates
    if avg_energy and avg_energy < 5:
        return {
            "mode": "RECOVERY",
            "reason": f"Energy critically low at {avg_energy}/10.",
            "directive": "Reduce all non-essential commitments. Protect sleep and nutrition."
        }

    if energy_trend == "falling":
        return {
            "mode": "RECOVERY",
            "reason": "Energy is declining despite effort.",
            "directive": "Something is draining you. Audit sleep, stress, and nutrition."
        }

    if avg_sleep and avg_sleep < 5:
        return {
            "mode": "RECOVERY",
            "reason": f"Sleep quality dangerously low at {avg_sleep}/10.",
            "directive": "Fix sleep before anything else. No late work."
        }

    # Build conditions
    if avg_energy and avg_energy >= 7 and energy_trend in ("rising", "stable"):
        if ot_rate and ot_rate >= 0.7:
            return {
                "mode": "BUILD",
                "reason": f"Energy strong ({avg_energy}/10), One Thing rate at {ot_rate*100:.0f}%.",
                "directive": "Conditions support expanded output. Add one new project or commitment."
            }
        else:
            return {
                "mode": "BUILD",
                "reason": f"Energy is good ({avg_energy}/10) but execution needs work.",
                "directive": "Energy supports more, but focus on completing what you start first."
            }

    if avg_energy is None:
        return {
            "mode": "RECOVERY",
            "reason": "No energy score in the last 7 days, so this is the default.",
            "directive": "Maintain current load. Focus on consistency."
        }

    # Default: cautious build
    return {
        "mode": "RECOVERY",
        "reason": f"Energy at {avg_energy}/10 — stable but not strong enough for BUILD.",
        "directive": "Maintain current load. Focus on consistency."
    }


# ─── Prospective Memory ───

VALID_PM_TYPES = [
    "intention", "task", "commitment_by_user",
    "commitment_to_user", "recurring", "deferred",
]
VALID_PM_STATUSES = [
    "open", "in_progress", "waiting", "blocked",
    "scheduled", "done", "cancelled", "overdue",
]
VALID_PM_PRIORITIES = ["critical", "high", "medium", "low"]

# Statuses that mean "still on the hook"
PM_LIVE_STATUSES = ("open", "in_progress", "waiting", "blocked", "scheduled", "overdue")


def _pm_id(description: str) -> str:
    import hashlib
    h = hashlib.sha256(
        (description + datetime.now().isoformat()).encode()
    ).hexdigest()[:6]
    return f"pm-{h}"


def _resolve_due(due_date: str | None) -> str | None:
    """Accept ISO dates plus 'today' / 'tomorrow'. Raises ValueError otherwise."""
    if not due_date:
        return None
    if due_date == "today":
        return datetime.now().strftime("%Y-%m-%d")
    if due_date == "tomorrow":
        return (datetime.now() + timedelta(days=1)).strftime("%Y-%m-%d")
    datetime.strptime(due_date, "%Y-%m-%d")  # validate
    return due_date


def _pm_row(conn, item_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM pm_items WHERE id = ?", (item_id,)).fetchone()
    if not row:
        return None
    item = dict(row)
    item["tags"] = [
        r["tag"] for r in conn.execute(
            "SELECT tag FROM pm_tags WHERE item_id = ? ORDER BY tag", (item_id,)
        ).fetchall()
    ]
    return item


def pm_add(entry: dict, force: bool = False) -> dict:
    """Add a prospective memory item.

    Runs a near-duplicate guard against live items first. When a likely
    restatement exists the item is NOT written; the candidates come back
    instead so the caller can skip or update. Flag-only — never merges or
    deletes. Pass force=True to write regardless.
    """
    from memory.pm_dedup import find_matches

    description = (entry.get("description") or "").strip()
    if not description:
        raise ValueError("description is required")

    item_type = entry.get("type", "task")
    if item_type not in VALID_PM_TYPES:
        raise ValueError(f"type must be one of {VALID_PM_TYPES}")

    priority = entry.get("priority") or None
    if priority and priority not in VALID_PM_PRIORITIES:
        raise ValueError(f"priority must be one of {VALID_PM_PRIORITIES}")

    status = entry.get("status", "open")
    if status not in VALID_PM_STATUSES:
        raise ValueError(f"status must be one of {VALID_PM_STATUSES}")

    due = _resolve_due(entry.get("due_date"))
    counterparty = entry.get("counterparty") or None

    init_db()
    conn = get_db()

    if not force:
        live = conn.execute(
            f"SELECT id, description, status, type, counterparty, due_date "
            f"FROM pm_items WHERE status IN ({','.join('?' * len(PM_LIVE_STATUSES))})",
            PM_LIVE_STATUSES,
        ).fetchall()
        matches = find_matches(description, [dict(r) for r in live], counterparty or "")
        if matches:
            conn.close()
            return {"status": "duplicate_suspected", "candidates": matches}

    item_id = _pm_id(description)
    conn.execute("""
        INSERT INTO pm_items
        (id, type, owner, counterparty, description, context, source, source_date,
         due_date, wake_condition, status, priority, goal_id, mode_gate,
         external_ref, template_id)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        item_id, item_type,
        entry.get("owner", "justin"), counterparty, description,
        entry.get("context"),
        entry.get("source", "session conversation"),
        entry.get("source_date") or datetime.now().strftime("%Y-%m-%d"),
        due, entry.get("wake_condition"), status, priority,
        entry.get("goal_id"), entry.get("mode_gate"),
        entry.get("external_ref"), entry.get("template_id"),
    ))

    for tag in entry.get("tags", []):
        conn.execute(
            "INSERT OR IGNORE INTO pm_tags (item_id, tag) VALUES (?, ?)",
            (item_id, tag.strip()),
        )

    conn.commit()
    item = _pm_row(conn, item_id)
    conn.close()
    return {"status": "added", "item": item}


def pm_list(filter_by: str = "open", item_type: str | None = None,
            counterparty: str | None = None, goal_id: str | None = None,
            limit: int = 50) -> list:
    """List items. filter_by: open|due_today|due_this_week|overdue|waiting_on_others|done|all"""
    init_db()
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    week = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")

    where, params = [], []
    if filter_by == "open":
        where.append(f"status IN ({','.join('?' * len(PM_LIVE_STATUSES))})")
        params.extend(PM_LIVE_STATUSES)
    elif filter_by == "due_today":
        where.append(f"status IN ({','.join('?' * len(PM_LIVE_STATUSES))}) AND due_date = ?")
        params.extend([*PM_LIVE_STATUSES, today])
    elif filter_by == "due_this_week":
        where.append(f"status IN ({','.join('?' * len(PM_LIVE_STATUSES))}) AND due_date BETWEEN ? AND ?")
        params.extend([*PM_LIVE_STATUSES, today, week])
    elif filter_by == "overdue":
        where.append(f"status IN ({','.join('?' * len(PM_LIVE_STATUSES))}) AND due_date IS NOT NULL AND due_date < ?")
        params.extend([*PM_LIVE_STATUSES, today])
    elif filter_by == "waiting_on_others":
        where.append(f"status IN ({','.join('?' * len(PM_LIVE_STATUSES))}) AND type = 'commitment_to_user'")
        params.extend(PM_LIVE_STATUSES)
    elif filter_by == "done":
        where.append("status = 'done'")
    elif filter_by != "all":
        raise ValueError(f"unknown filter: {filter_by}")

    if item_type:
        where.append("type = ?")
        params.append(item_type)
    if counterparty:
        where.append("LOWER(counterparty) = LOWER(?)")
        params.append(counterparty)
    if goal_id:
        where.append("goal_id = ?")
        params.append(goal_id)

    sql = "SELECT * FROM pm_items"
    if where:
        sql += " WHERE " + " AND ".join(where)
    # NULL due dates sort last, then by date, then priority
    sql += """ ORDER BY (due_date IS NULL), due_date,
               CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1
                             WHEN 'medium' THEN 2 WHEN 'low' THEN 3 ELSE 4 END,
               created_at LIMIT ?"""
    params.append(limit)

    rows = conn.execute(sql, params).fetchall()
    items = [_pm_row(conn, r["id"]) for r in rows]
    conn.close()

    # Annotate overdue/due-today for the caller's benefit
    for item in items:
        item["due_marker"] = None
        if item["due_date"] and item["status"] in PM_LIVE_STATUSES:
            if item["due_date"] < today:
                item["due_marker"] = "OVERDUE"
            elif item["due_date"] == today:
                item["due_marker"] = "DUE_TODAY"
    return items


def pm_complete(item_id: str) -> dict:
    init_db()
    conn = get_db()
    existing = _pm_row(conn, item_id)
    if not existing:
        conn.close()
        return {"status": "not_found", "id": item_id}
    if existing["status"] == "done":
        conn.close()
        return {"status": "already_done", "item": existing}

    now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    conn.execute(
        "UPDATE pm_items SET status='done', completed_at=?, updated_at=? WHERE id=?",
        (now, now, item_id),
    )
    conn.commit()
    item = _pm_row(conn, item_id)
    conn.close()
    return {"status": "completed", "item": item}


PM_UPDATABLE = (
    "type", "owner", "counterparty", "description", "context", "source",
    "source_date", "due_date", "wake_condition", "status", "priority",
    "goal_id", "mode_gate", "external_ref",
)


def pm_update(item_id: str, fields: dict) -> dict:
    init_db()
    conn = get_db()
    if not _pm_row(conn, item_id):
        conn.close()
        return {"status": "not_found", "id": item_id}

    sets, params = [], []
    for key, value in fields.items():
        if key == "tags":
            continue
        if key not in PM_UPDATABLE:
            conn.close()
            raise ValueError(f"field '{key}' is not updatable; allowed: {list(PM_UPDATABLE)}")
        if key == "type" and value not in VALID_PM_TYPES:
            conn.close()
            raise ValueError(f"type must be one of {VALID_PM_TYPES}")
        if key == "status" and value not in VALID_PM_STATUSES:
            conn.close()
            raise ValueError(f"status must be one of {VALID_PM_STATUSES}")
        if key == "priority" and value and value not in VALID_PM_PRIORITIES:
            conn.close()
            raise ValueError(f"priority must be one of {VALID_PM_PRIORITIES}")
        if key == "due_date":
            value = _resolve_due(value)
        sets.append(f"{key} = ?")
        params.append(value)

    if sets:
        sets.append("updated_at = ?")
        params.append(datetime.now().strftime("%Y-%m-%dT%H:%M:%S"))
        params.append(item_id)
        conn.execute(f"UPDATE pm_items SET {', '.join(sets)} WHERE id = ?", params)

    if "tags" in fields:
        conn.execute("DELETE FROM pm_tags WHERE item_id = ?", (item_id,))
        for tag in fields["tags"]:
            conn.execute(
                "INSERT OR IGNORE INTO pm_tags (item_id, tag) VALUES (?, ?)",
                (item_id, tag.strip()),
            )

    conn.commit()
    item = _pm_row(conn, item_id)
    conn.close()
    return {"status": "updated", "item": item}


def pm_search(query: str, include_done: bool = False, limit: int = 20) -> list:
    """Substring search plus fuzzy matching, so reworded items still surface."""
    from memory.pm_dedup import similarity

    init_db()
    conn = get_db()
    sql = "SELECT * FROM pm_items"
    params: list = []
    if not include_done:
        sql += f" WHERE status IN ({','.join('?' * len(PM_LIVE_STATUSES))})"
        params.extend(PM_LIVE_STATUSES)
    rows = conn.execute(sql, params).fetchall()

    q = query.lower()
    scored = []
    for row in rows:
        item = _pm_row(conn, row["id"])
        haystack = " ".join(filter(None, [
            item["description"], item.get("context"), item.get("counterparty")
        ]))
        if q in haystack.lower():
            scored.append((1.0, item))
            continue
        sim = similarity(query, item["description"])
        best = max(sim["sequence"], sim["token"])
        if sim["is_match"] or best >= 0.5:
            scored.append((best, item))

    conn.close()
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [item for _, item in scored[:limit]]


def pm_wake(dry_run: bool = False) -> dict:
    """Reactivate deferred items whose wake condition has arrived.

    Date-based only, matching Edwin's behaviour: a deferred item with a
    due_date at or before today becomes an open intention. Also marks
    past-due live items 'overdue' so filters and briefings agree.
    """
    init_db()
    conn = get_db()
    today = datetime.now().strftime("%Y-%m-%d")
    now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S")

    deferred = conn.execute("""
        SELECT * FROM pm_items
        WHERE type = 'deferred' AND status IN ('open','scheduled')
          AND due_date IS NOT NULL AND due_date <= ?
        ORDER BY due_date
    """, (today,)).fetchall()

    stale = conn.execute("""
        SELECT * FROM pm_items
        WHERE status IN ('open','in_progress','waiting','blocked','scheduled')
          AND type != 'deferred'
          AND due_date IS NOT NULL AND due_date < ?
    """, (today,)).fetchall()

    woken = [dict(r) for r in deferred]
    marked = [dict(r) for r in stale]

    if not dry_run:
        for row in deferred:
            conn.execute(
                "UPDATE pm_items SET type='intention', status='open', updated_at=? WHERE id=?",
                (now, row["id"]),
            )
        for row in stale:
            conn.execute(
                "UPDATE pm_items SET status='overdue', updated_at=? WHERE id=?",
                (now, row["id"]),
            )
        conn.commit()

    conn.close()
    return {
        "dry_run": dry_run,
        "woken": [{"id": w["id"], "description": w["description"], "due_date": w["due_date"]} for w in woken],
        "marked_overdue": [{"id": m["id"], "description": m["description"], "due_date": m["due_date"]} for m in marked],
    }
