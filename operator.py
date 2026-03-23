#!/usr/bin/env python3
"""
LifeOS Operator — CLI Interface
Called by Claude (Cowork skill) to read/write memory and run scoring.

Usage:
    python operator.py patterns              # Get recent patterns + mode recommendation
    python operator.py reflect <json>        # Save a reflection entry
    python operator.py briefing <json>       # Save a briefing record
    python operator.py ceo-review            # Run CEO weekly review
    python operator.py score-tasks <json>    # Score a list of tasks
    python operator.py status                # Current system status
"""

import sys
import json
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from memory.store import (
    save_reflection, get_recent_logs, analyze_patterns,
    save_briefing, save_weekly_review, get_recent_reviews,
    determine_mode, get_log_by_date, init_db
)


def load_identity():
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "identity.json")
    with open(config_path) as f:
        return json.load(f)


def score_tasks(tasks: list, identity: dict, patterns: dict) -> list:
    """
    Score tasks based on identity alignment, energy state, and time pressure.
    Returns tasks sorted by score, highest first.
    """
    weights = identity.get("scoring_weights", {})
    keywords = weights.get("keywords", {})
    id_weights = weights.get("identity_alignment", {})
    energy_config = weights.get("energy_penalty", {})
    time_config = weights.get("time_pressure", {})

    avg_energy = patterns.get("avg_energy", 7)
    mode_info = determine_mode(patterns)
    mode = mode_info["mode"]
    mode_config = identity.get("modes", {}).get(mode, {})
    focus_areas = mode_config.get("focus_areas", [])

    scored = []
    for task in tasks:
        task_text = task if isinstance(task, str) else task.get("title", "")
        task_lower = task_text.lower()
        score = 0

        # Identity alignment scoring
        for category, kw_list in keywords.items():
            for kw in kw_list:
                if kw in task_lower:
                    base = id_weights.get(category, 3)
                    # Boost if category is in current mode's focus areas
                    if category in focus_areas:
                        base *= 1.5
                    score += base
                    break  # Only count once per category

        # Time pressure scoring
        if isinstance(task, dict):
            due = task.get("due")
            if due == "overdue":
                score += time_config.get("overdue_boost", 5)
            elif due == "today":
                score += time_config.get("due_today_boost", 3)
            elif due == "this_week":
                score += time_config.get("due_this_week_boost", 1)

            # Priority boost
            priority = task.get("priority", "none")
            if priority == "high":
                score += 4
            elif priority == "medium":
                score += 2

        # Energy penalty: if energy is low, penalize high-effort tasks
        if avg_energy and avg_energy < energy_config.get("low_threshold", 5):
            # Boost recovery-related tasks instead
            if any(kw in task_lower for kw in keywords.get("vitality", [])):
                score += energy_config.get("recovery_boost", 3)
            else:
                penalty = energy_config.get("penalty_per_point_below", 2)
                score -= penalty

        # Base score for tasks that matched nothing (at least rank them)
        if score == 0:
            score = 1

        scored.append({
            "task": task_text,
            "score": round(score, 1),
            "original": task
        })

    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored


def cmd_patterns():
    patterns = analyze_patterns(7)
    mode_info = determine_mode(patterns)
    output = {
        "patterns": patterns,
        "mode": mode_info
    }
    print(json.dumps(output, indent=2))


def cmd_reflect(data_json):
    entry = json.loads(data_json)
    save_reflection(entry)
    print(json.dumps({"status": "saved", "date": entry.get("date")}))


def cmd_briefing(data_json):
    entry = json.loads(data_json)
    save_briefing(entry)
    print(json.dumps({"status": "saved", "date": entry.get("date")}))


def cmd_ceo_review():
    patterns = analyze_patterns(7)
    mode_info = determine_mode(patterns)
    logs = get_recent_logs(7)

    # Count completions and skips
    total_completed = 0
    total_skipped = 0
    for log in logs:
        try:
            completed = json.loads(log.get("completed", "[]"))
            total_completed += len(completed)
        except:
            pass
        try:
            skipped = json.loads(log.get("skipped", "[]"))
            total_skipped += len(skipped)
        except:
            pass

    from datetime import datetime, timedelta
    today = datetime.now()
    week_start = (today - timedelta(days=7)).strftime("%Y-%m-%d")
    week_end = today.strftime("%Y-%m-%d")

    review = {
        "week_start": week_start,
        "week_end": week_end,
        "avg_energy": patterns.get("avg_energy"),
        "avg_food_compliance": patterns.get("avg_food_compliance"),
        "avg_sleep_quality": patterns.get("avg_sleep_quality"),
        "one_thing_completion_rate": patterns.get("one_thing_rate"),
        "total_completed": total_completed,
        "total_skipped": total_skipped,
        "mode_recommendation": mode_info["mode"],
        "insights": patterns.get("insights", []),
        "strategy": mode_info["directive"]
    }

    save_weekly_review(review)

    output = {
        "review": review,
        "mode": mode_info,
        "recent_reviews": get_recent_reviews(4)
    }
    print(json.dumps(output, indent=2, default=str))


def cmd_score_tasks(data_json):
    data = json.loads(data_json)
    tasks = data.get("tasks", [])
    identity = load_identity()
    patterns = analyze_patterns(7)
    scored = score_tasks(tasks, identity, patterns)
    mode_info = determine_mode(patterns)

    max_tasks = identity.get("modes", {}).get(mode_info["mode"], {}).get("max_tasks", 3)

    output = {
        "scored_tasks": scored,
        "mode": mode_info,
        "max_tasks": max_tasks,
        "recommended_one_thing": scored[0]["task"] if scored else None,
        "recommended_support": [t["task"] for t in scored[1:max_tasks]] if len(scored) > 1 else []
    }
    print(json.dumps(output, indent=2))


def cmd_status():
    init_db()
    identity = load_identity()
    patterns = analyze_patterns(7)
    mode_info = determine_mode(patterns)
    from datetime import datetime
    today_log = get_log_by_date(datetime.now().strftime("%Y-%m-%d"))

    output = {
        "identity": identity["primary_identity"],
        "statement": identity["identity_statement"],
        "current_mode": mode_info,
        "patterns": patterns,
        "today_reflected": today_log is not None,
        "today_log": today_log
    }
    print(json.dumps(output, indent=2, default=str))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python operator.py <command> [args]")
        print("Commands: patterns, reflect, briefing, ceo-review, score-tasks, status")
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "patterns":
        cmd_patterns()
    elif cmd == "reflect":
        cmd_reflect(sys.argv[2])
    elif cmd == "briefing":
        cmd_briefing(sys.argv[2])
    elif cmd == "ceo-review":
        cmd_ceo_review()
    elif cmd == "score-tasks":
        cmd_score_tasks(sys.argv[2])
    elif cmd == "status":
        cmd_status()
    else:
        print(f"Unknown command: {cmd}")
        sys.exit(1)
