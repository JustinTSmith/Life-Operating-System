"""
LifeOS Operator — Memory Store v2
SQLite-backed memory with pattern detection and trend analysis.
"""

import sqlite3
import json
import os
from datetime import datetime, timedelta

DB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
DB_PATH = os.path.join(DB_DIR, "operator.db")
SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "schema.sql")


def get_db():
    os.makedirs(DB_DIR, exist_ok=True)
    # Use journal_mode=OFF for compatibility with mounted/virtual filesystems
    conn = sqlite3.connect(DB_PATH, isolation_level="DEFERRED")
    conn.execute("PRAGMA journal_mode=OFF")
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    with open(SCHEMA_PATH) as f:
        conn.executescript(f.read())
    conn.close()


# ─── Daily Logs ───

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
        entry.get("one_thing_done", 0),
        entry.get("notes"),
        entry.get("mode", "RECOVERY")
    ))
    conn.commit()
    conn.close()


def get_recent_logs(days=7):
    """Get recent daily logs."""
    init_db()
    conn = get_db()
    rows = conn.execute(
        "SELECT * FROM daily_logs ORDER BY date DESC LIMIT ?", (days,)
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
            "insights": ["No reflection data yet. Start with today's reflection."]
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
            "reason": "No data yet. Default to RECOVERY until patterns emerge.",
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

    # Default: cautious build
    return {
        "mode": "RECOVERY",
        "reason": f"Energy at {avg_energy}/10 — stable but not strong enough for BUILD.",
        "directive": "Maintain current load. Focus on consistency."
    }
