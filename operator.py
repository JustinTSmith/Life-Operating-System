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

    python operator.py pm-add <json>         # Add a commitment/intention (dedup-guarded)
    python operator.py pm-list [filter]      # open|due_today|due_this_week|overdue|
                                             #   waiting_on_others|done|all
    python operator.py pm-complete <id>      # Mark an item done
    python operator.py pm-update <json>      # {"id": "pm-abc123", "fields": {...}}
    python operator.py pm-search <query>     # Substring + fuzzy search
    python operator.py pm-wake [--dry-run]   # Wake deferred items, mark overdue
    python operator.py pm-loops              # Open-loop summary for the accountability brief
"""

import sys
import json
import os

# Add project root to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from memory.store import (
    save_reflection, get_recent_logs, analyze_patterns,
    save_briefing, save_weekly_review, get_recent_reviews,
    determine_mode, get_log_by_date, init_db,
    load_goals, save_checkin, get_all_goal_progress,
    pm_add, pm_list, pm_complete, pm_update, pm_search, pm_wake
)


def load_identity():
    config_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "config", "identity.json")
    with open(config_path) as f:
        return json.load(f)


def score_tasks(tasks: list, identity: dict, patterns: dict) -> list:
    """
    Score tasks based on identity alignment, energy state, time pressure, and goal linkage.
    Returns tasks sorted by score, highest first.
    Each result includes a linked_goal field (goal id or None).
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

    active_goals = load_goals()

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

        # Goal linkage: explicit goal_id on task gets a strong boost;
        # keyword match against goal linked_keywords surfaces the connection
        linked_goal = None
        explicit_goal_id = task.get("goal_id") if isinstance(task, dict) else None

        if explicit_goal_id and any(g["id"] == explicit_goal_id for g in active_goals):
            linked_goal = explicit_goal_id
            score += 3  # explicit goal linkage boost
        else:
            for goal in active_goals:
                if any(kw in task_lower for kw in goal.get("linked_keywords", [])):
                    linked_goal = goal["id"]
                    break  # link to first matching goal only

        # Base score for tasks that matched nothing (at least rank them)
        if score == 0:
            score = 1

        scored.append({
            "task": task_text,
            "score": round(score, 1),
            "original": task,
            "linked_goal": linked_goal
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


def _sync_dashboard_silently():
    """Regenerate vault dashboard after data-changing commands. Fails silently."""
    try:
        from vault_sync import generate_dashboard
        generate_dashboard()
    except Exception:
        pass


def cmd_reflect(data_json):
    entry = json.loads(data_json)
    save_reflection(entry)
    _sync_dashboard_silently()
    print(json.dumps({"status": "saved", "date": entry.get("date")}))


def cmd_briefing(data_json):
    entry = json.loads(data_json)
    save_briefing(entry)
    print(json.dumps({"status": "saved", "date": entry.get("date")}))


def cmd_ceo_review(save: bool = True):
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

    # --no-save: readers such as the 3x-daily goal reminder must not add a
    # weekly_reviews row per call (that produced 2-3 junk rows a day).
    if save:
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

    # Build a goal title lookup for human-readable output
    goals_by_id = {g["id"]: g["title"] for g in load_goals()}

    def enrich(t):
        out = {"task": t["task"], "score": t["score"]}
        if t.get("linked_goal"):
            out["linked_goal"] = t["linked_goal"]
            out["linked_goal_title"] = goals_by_id.get(t["linked_goal"])
        return out

    output = {
        "scored_tasks": [enrich(t) for t in scored],
        "mode": mode_info,
        "max_tasks": max_tasks,
        "recommended_one_thing": enrich(scored[0]) if scored else None,
        "recommended_support": [enrich(t) for t in scored[1:max_tasks]] if len(scored) > 1 else []
    }
    print(json.dumps(output, indent=2))


def cmd_goals():
    """List all active goals with current progress."""
    progress = get_all_goal_progress()
    if not progress:
        print(json.dumps({"goals": [], "message": "No active goals. Edit config/goals.json to add goals."}))
        return

    output = {"goals": progress}
    print(json.dumps(output, indent=2, default=str))


def cmd_goal_checkin(data_json):
    """Record a progress check-in on a goal."""
    entry = json.loads(data_json)
    required = ["goal_id", "value"]
    for field in required:
        if field not in entry:
            print(json.dumps({"error": f"Missing required field: {field}"}))
            sys.exit(1)

    # Validate goal_id exists
    active_goals = load_goals()
    if not any(g["id"] == entry["goal_id"] for g in active_goals):
        print(json.dumps({"error": f"Unknown goal_id: {entry['goal_id']}. Check config/goals.json."}))
        sys.exit(1)

    save_checkin(entry)
    _sync_dashboard_silently()
    print(json.dumps({"status": "saved", "goal_id": entry["goal_id"], "value": entry["value"]}))


def cmd_dashboard():
    """Regenerate the vault cascade dashboard and report the result."""
    try:
        from vault_sync import generate_dashboard
        result = generate_dashboard()
        if result.startswith("/"):
            print(json.dumps({"status": "written", "path": result}))
        else:
            # Vault not found — print to stdout
            print(result)
    except Exception as e:
        print(json.dumps({"error": str(e)}))


def cmd_status():
    init_db()
    identity = load_identity()
    patterns = analyze_patterns(7)
    mode_info = determine_mode(patterns)
    from datetime import datetime
    today_log = get_log_by_date(datetime.now().strftime("%Y-%m-%d"))

    # Goals summary: id, title, current_value, target_value, days_remaining
    goals_summary = []
    for g in get_all_goal_progress():
        goals_summary.append({
            "id": g["id"],
            "title": g["title"],
            "current_value": g["current_value"],
            "target_value": g["target_value"],
            "metric": g["metric"],
            "progress_pct": g["progress_pct"],
            "days_remaining": g["days_remaining"]
        })

    output = {
        "identity": identity["primary_identity"],
        "statement": identity["identity_statement"],
        "current_mode": mode_info,
        "patterns": patterns,
        "today_reflected": today_log is not None,
        "today_log": today_log,
        "active_goals": goals_summary
    }
    print(json.dumps(output, indent=2, default=str))



# ─── Prospective Memory ───

def cmd_pm_add(data_json):
    """Add a commitment/intention. Refuses likely duplicates unless force=true."""
    entry = json.loads(data_json)
    if not entry.get("description"):
        print(json.dumps({"error": "Missing required field: description"}))
        sys.exit(1)

    # Stamp the operating mode in force, so a commitment made during SPRINT
    # is distinguishable from one made during RECOVERY at review time.
    if "mode_gate" not in entry:
        entry["mode_gate"] = determine_mode(analyze_patterns(7))["mode"]

    if entry.get("goal_id"):
        if not any(g["id"] == entry["goal_id"] for g in load_goals()):
            print(json.dumps({"error": f"Unknown goal_id: {entry['goal_id']}. Check config/goals.json."}))
            sys.exit(1)

    force = bool(entry.pop("force", False))
    try:
        result = pm_add(entry, force=force)
    except ValueError as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(1)

    if result["status"] == "duplicate_suspected":
        result["hint"] = "Update the existing item, or re-send with \"force\": true if genuinely distinct."
    print(json.dumps(result, indent=2, default=str))


def cmd_pm_list(args):
    """List prospective memory items."""
    filter_by = args[0] if args else "open"
    try:
        items = pm_list(filter_by=filter_by)
    except ValueError as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(1)

    overdue = [i for i in items if i["due_marker"] == "OVERDUE"]
    owed_to_you = [i for i in items if i["type"] == "commitment_to_user"]
    print(json.dumps({
        "filter": filter_by,
        "count": len(items),
        "overdue_count": len(overdue),
        "owed_to_you_count": len(owed_to_you),
        "items": items,
    }, indent=2, default=str))


def cmd_pm_complete(item_id):
    result = pm_complete(item_id)
    if result["status"] == "not_found":
        print(json.dumps({"error": f"No such item: {item_id}"}))
        sys.exit(1)
    print(json.dumps(result, indent=2, default=str))


def cmd_pm_update(data_json):
    payload = json.loads(data_json)
    item_id = payload.get("id")
    fields = payload.get("fields", {})
    if not item_id:
        print(json.dumps({"error": "Missing required field: id"}))
        sys.exit(1)
    if not fields:
        print(json.dumps({"error": "Missing required field: fields"}))
        sys.exit(1)
    try:
        result = pm_update(item_id, fields)
    except ValueError as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(1)
    if result["status"] == "not_found":
        print(json.dumps({"error": f"No such item: {item_id}"}))
        sys.exit(1)
    print(json.dumps(result, indent=2, default=str))


def cmd_pm_search(query):
    items = pm_search(query)
    print(json.dumps({"query": query, "count": len(items), "items": items},
                     indent=2, default=str))


def cmd_pm_wake(args):
    dry_run = "--dry-run" in args
    print(json.dumps(pm_wake(dry_run=dry_run), indent=2, default=str))


def cmd_pm_loops():
    """Open-loop summary in the exact shape the accountability briefing needs.

    The 9:00 AM accountability-morning cron reports "Open loops: [N]" and the
    single most-overdue commitment with its original date and days elapsed.
    That used to mean scanning accountability_log.json by hand each run; this
    is the same answer as one query.
    """
    from datetime import datetime

    today = datetime.now().date()

    def _days(item):
        if not item.get("due_date"):
            return None
        return (today - datetime.strptime(item["due_date"], "%Y-%m-%d").date()).days

    def _shape(item):
        return {
            "id": item["id"],
            "description": item["description"],
            "type": item["type"],
            "counterparty": item["counterparty"],
            "due_date": item["due_date"],
            "days_elapsed": _days(item),
            "source": item["source"],
            "source_date": item["source_date"],
            "priority": item["priority"],
        }

    overdue = [_shape(i) for i in pm_list(filter_by="overdue")]
    due_today = [_shape(i) for i in pm_list(filter_by="due_today")]
    owed = [_shape(i) for i in pm_list(filter_by="waiting_on_others")]

    # Oldest unmet commitment wins — that is the one worth naming out loud.
    most_overdue = max(overdue, key=lambda i: i["days_elapsed"] or 0) if overdue else None

    print(json.dumps({
        "date": today.isoformat(),
        "open_loop_count": len(pm_list(filter_by="open")),
        "overdue_count": len(overdue),
        "most_overdue": most_overdue,
        "overdue": overdue,
        "due_today": due_today,
        "waiting_on_others": owed,
    }, indent=2, default=str))


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python operator.py <command> [args]")
        print("Commands: patterns, reflect, briefing, ceo-review, score-tasks, status, goals, goal-checkin, dashboard")
        print("PM:       pm-add, pm-list, pm-complete, pm-update, pm-search, pm-wake, pm-loops")
        sys.exit(1)

    cmd = sys.argv[1]

    if cmd == "patterns":
        cmd_patterns()
    elif cmd == "reflect":
        cmd_reflect(sys.argv[2])
    elif cmd == "briefing":
        cmd_briefing(sys.argv[2])
    elif cmd == "ceo-review":
        cmd_ceo_review(save="--no-save" not in sys.argv)
    elif cmd == "score-tasks":
        cmd_score_tasks(sys.argv[2])
    elif cmd == "status":
        cmd_status()
    elif cmd == "goals":
        cmd_goals()
    elif cmd == "goal-checkin":
        cmd_goal_checkin(sys.argv[2])
    elif cmd == "dashboard":
        cmd_dashboard()
    elif cmd == "pm-add":
        cmd_pm_add(sys.argv[2])
    elif cmd == "pm-list":
        cmd_pm_list(sys.argv[2:])
    elif cmd == "pm-complete":
        cmd_pm_complete(sys.argv[2])
    elif cmd == "pm-update":
        cmd_pm_update(sys.argv[2])
    elif cmd == "pm-search":
        cmd_pm_search(sys.argv[2])
    elif cmd == "pm-wake":
        cmd_pm_wake(sys.argv[2:])
    elif cmd == "pm-loops":
        cmd_pm_loops()
    else:
        print(f"Unknown command: {cmd}")
        sys.exit(1)
