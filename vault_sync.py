#!/usr/bin/env python3
"""
LifeOS Vault Sync — Goal Cascade Dashboard Generator

Reads:
  config/milestones.json   — full goal cascade hierarchy (vision → yearly → quarterly)
  config/goals.json        — active measurable goals with check-in targets
  data/operator.db         — daily logs + goal check-ins
  gbrain: goals/weekly.md  — current week priorities

Writes:
  gbrain: goals/dashboard.md — live cascade dashboard

Run standalone:  python3 vault_sync.py
Via operator:    python3 operator.py dashboard
Auto-triggered:  after every reflect and goal-checkin

Note: "vault" here means the gbrain goal directory (~/Workspace/brain/goals),
not the old iCloud Obsidian vault. Migrated 2026-07-28 — the iCloud vault is
cold storage now (Obsidian itself points at ~/Workspace/brain), and active.md
already lived in gbrain, so weekly.md/dashboard.md moved to sit next to it
instead of maintaining two goal locations.
"""

import json
import os
import re
import sys
from datetime import datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).parent
CONFIG_DIR = PROJECT_ROOT / "config"
MILESTONES_PATH = CONFIG_DIR / "milestones.json"
GOALS_PATH = CONFIG_DIR / "goals.json"

VAULT_SUBPATH = Path("goals")
DASHBOARD_SUBPATH = VAULT_SUBPATH / "dashboard.md"
WEEKLY_SUBPATH = VAULT_SUBPATH / "weekly.md"


# ── Vault path discovery ──────────────────────────────────────────────────────

def get_vault_path() -> Path | None:
    # 1. Check environment variable
    vault_env = os.environ.get("VAULT_PATH")
    if vault_env:
        p = Path(vault_env)
        if p.exists():
            return p

    # 2. Load from .env file manually (avoid dotenv import requirement)
    env_file = PROJECT_ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            if line.startswith("VAULT_PATH="):
                val = line.split("=", 1)[1].strip().strip('"').strip("'")
                if val:
                    p = Path(val)
                    if p.exists():
                        return p

    # 3. gbrain default (migrated off the iCloud Obsidian vault 2026-07-28)
    default = Path.home() / "Workspace/brain"
    if default.exists():
        return default

    return None


# ── Loaders ───────────────────────────────────────────────────────────────────

def load_milestones() -> dict:
    if not MILESTONES_PATH.exists():
        return {}
    with open(MILESTONES_PATH) as f:
        return json.load(f)


def load_goals() -> list:
    if not GOALS_PATH.exists():
        return []
    with open(GOALS_PATH) as f:
        data = json.load(f)
    return [g for g in data.get("goals", []) if g.get("status") == "active"]


def load_db_data() -> dict:
    sys.path.insert(0, str(PROJECT_ROOT))
    try:
        from memory.store import analyze_patterns, get_recent_logs, get_all_goal_progress
        return {
            "patterns": analyze_patterns(7),
            "logs": get_recent_logs(14),
            "goal_progress": get_all_goal_progress(),
        }
    except Exception:
        return {"patterns": {}, "logs": [], "goal_progress": []}


def load_current_week(vault_path: Path) -> dict:
    weekly = vault_path / WEEKLY_SUBPATH
    if not weekly.exists():
        return {}

    content = weekly.read_text(encoding="utf-8")
    result = {}

    # Frontmatter
    fm = re.match(r"^---\n(.*?)\n---", content, re.DOTALL)
    if fm:
        for line in fm.group(1).splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                result[k.strip()] = v.strip()

    # Sections
    intent = re.search(r"## Intent\n(.*?)(?=\n##|\Z)", content, re.DOTALL)
    if intent:
        result["intent"] = intent.group(1).strip()

    outcomes = re.search(r"## Top 3 Outcomes\n(.*?)(?=\n##|\Z)", content, re.DOTALL)
    if outcomes:
        result["outcomes"] = re.findall(r"^\d+\.\s+(.+)$", outcomes.group(1), re.MULTILINE)

    off_table = re.search(r"## Off the Table\n(.*?)(?=\n##|\Z)", content, re.DOTALL)
    if off_table:
        result["off_the_table"] = re.findall(r"^[-*]\s+(.+)$", off_table.group(1), re.MULTILINE)

    return result



# ── gbrain writer ─────────────────────────────────────────────────────────────
# ~/Workspace/brain is git-crypt encrypted and managed by gbrain. A file written
# there by hand gets committed as ciphertext, gbrain's sync then holds it
# (content_filter_owned) and the indexed page goes stale: goals/dashboard was
# frozen at 2026-11-08 this way until it was repaired on 2026-11-16. So pages in
# that repo are written with `gbrain put`, which writes the file and the index
# together. Never fall back to write_text for that repo.

def _is_gbrain_repo(vault_path: Path) -> bool:
    return vault_path.resolve() == (Path.home() / "Workspace/brain").resolve()


def _strip_volatile(text: str) -> str:
    """Body without frontmatter or the 'Last updated' stamp, for change detection."""
    text = re.sub(r"\A---\n.*?\n---\n", "", text, flags=re.DOTALL)
    text = re.sub(r"Last updated: [0-9: -]+", "", text)
    return text.strip()


def _put_gbrain_page(slug: str, content: str, out: Path) -> str:
    import os
    import subprocess

    # Skip the write when only the timestamp changed: every put costs a receipt.
    if out.exists() and _strip_volatile(out.read_text(encoding="utf-8")) == _strip_volatile(content):
        return f"{out} (unchanged)"
    env = dict(os.environ)
    env["PATH"] = f"{Path.home()}/.bun/bin:/opt/homebrew/bin:/usr/local/bin:" + env.get("PATH", "")
    try:
        r = subprocess.run(
            ["gbrain", "put", slug, "--source-id", "brain", "--force",
             "--content-origin", "inferred", "--reason", "LifeOS dashboard refresh"],
            input=content, text=True, capture_output=True, timeout=180, env=env,
        )
    except Exception as e:  # gbrain missing or timed out
        return f"ERROR: dashboard not saved ({e})"
    if r.returncode != 0 or "Error" in (r.stdout + r.stderr):
        tail = (r.stderr or r.stdout).strip().splitlines()[-1:] or ["unknown"]
        return f"ERROR: dashboard not saved ({tail[0][:200]})"
    return f"gbrain:{slug}"

# ── Helpers ───────────────────────────────────────────────────────────────────

def progress_bar(current: float, total: float, width: int = 24) -> str:
    if total <= 0:
        return "░" * width
    pct = min(current / total, 1.0)
    filled = round(pct * width)
    return "█" * filled + "░" * (width - filled)


def current_quarter(today: datetime) -> str:
    return ["Q1", "Q2", "Q3", "Q4"][(today.month - 1) // 3]


def days_label(days: int | None) -> str:
    if days is None:
        return ""
    if days < 0:
        return f"{abs(days)}d overdue"
    if days == 0:
        return "Due Today"
    return f"{days}d"


def milestone_icon(m: dict, today: datetime) -> str:
    status = m.get("status")
    if status == "complete":
        return "✅"
    if status == "at-risk":
        return "🔴"
    date_str = m.get("date")
    if not date_str:
        return "○"
    due = datetime.strptime(date_str, "%Y-%m-%d")
    days = (due - today).days
    if days < 0:
        return "⚠️"
    if days <= 7:
        return "🔄"
    return "○"


def quarter_progress_row(g: dict, today: datetime) -> str:
    quarters = ["Q1", "Q2", "Q3", "Q4"]
    cq = current_quarter(today)
    parts = []
    for q in quarters:
        complete = g.get("quarters", {}).get(q, {}).get("complete", False)
        if complete:
            parts.append(f"`{q} ✅`")
        elif q == cq:
            parts.append(f"`{q} 🔄`")
        else:
            qi, ci = quarters.index(q), quarters.index(cq)
            parts.append(f"`{q} ⚠️`" if qi < ci else f"`{q} ○`")
    return " → ".join(parts)


# ── Dashboard sections ────────────────────────────────────────────────────────

def build_vision(data: dict) -> str:
    targets = data.get("vision_2031", {}).get("targets", [])
    if not targets:
        return ""
    lines = ["## 🔭 2031 Vision\n", "| Domain | Target |", "|--------|--------|"]
    for t in targets:
        lines.append(f"| **{t['domain']}** | {t['target']} |")
    return "\n".join(lines) + "\n"


def build_yearly(data: dict, today: datetime) -> str:
    yearly = data.get("yearly_2026", {})
    if not yearly:
        return ""

    theme = yearly.get("theme", "")
    lines = [f"## 📅 2026 — Foundation Year\n_{theme}_\n"]

    for g in yearly.get("goals", []):
        p = g.get("priority", "")
        title = g.get("title", "")
        lines.append(f"### {p}. {title}")
        lines.append(quarter_progress_row(g, today))

        cq = current_quarter(today)
        quarters = ["Q1", "Q2", "Q3", "Q4"]
        ci = quarters.index(cq)

        for i, q in enumerate(quarters):
            qd = g.get("quarters", {}).get(q, {})
            if not qd:
                continue
            target = qd.get("target", "")
            complete = qd.get("complete", False)
            if complete:
                icon = "✅"
            elif i == ci:
                icon = "🔄"
            elif i < ci:
                icon = "⚠️"
            else:
                icon = "○"
            note = f" — _{qd.get('note')}_" if qd.get("note") else ""
            lines.append(f"- {q}: {icon} {target}{note}")
        lines.append("")

    return "\n".join(lines)


def build_quarter(data: dict, today: datetime) -> str:
    quarters = data.get("quarters", [])
    q = next(
        (qd for qd in quarters
         if datetime.strptime(qd["start"], "%Y-%m-%d") <= today <= datetime.strptime(qd["end"], "%Y-%m-%d")),
        None
    )
    if not q:
        return ""

    start = datetime.strptime(q["start"], "%Y-%m-%d")
    end = datetime.strptime(q["end"], "%Y-%m-%d")
    total = (end - start).days
    elapsed = (today - start).days
    remaining = (end - today).days
    bar = progress_bar(elapsed, total, 30)
    pct = round(elapsed / total * 100) if total else 0

    lines = [
        f"## 📆 {q['quarter']} {q['year']} — {q.get('theme', '')}",
        f"_{start.strftime('%b %-d')} – {end.strftime('%b %-d, %Y')} · Day {elapsed}/{total} · {remaining} days remaining_\n",
        f"`{bar}` **{pct}%**\n",
    ]

    if q.get("context"):
        lines.append(f"_{q['context']}_\n")

    # Group milestones by yearly goal, preserving goal priority order
    goal_order = [g["id"] for g in data.get("yearly_2026", {}).get("goals", [])]
    goal_titles = {g["id"]: g["title"] for g in data.get("yearly_2026", {}).get("goals", [])}
    milestones = q.get("milestones", [])

    by_goal: dict[str, list] = {}
    for m in milestones:
        by_goal.setdefault(m.get("goal_id", "other"), []).append(m)

    for gid in goal_order:
        if gid not in by_goal:
            continue
        lines.append(f"### {goal_titles.get(gid, gid)}")
        lines.append("| Date | Milestone | | Days |")
        lines.append("|------|-----------|--|------|")

        notes = []
        for m in sorted(by_goal[gid], key=lambda x: x.get("date", "")):
            date_str = m.get("date", "")
            due = datetime.strptime(date_str, "%Y-%m-%d") if date_str else None
            days_left = (due - today).days if due else None
            icon = milestone_icon(m, today)
            date_fmt = due.strftime("%-b %-d") if due else ""
            days_str = days_label(days_left)
            lines.append(f"| {date_fmt} | {m['title']} | {icon} | {days_str} |")
            if m.get("note"):
                notes.append(f"- **{date_fmt} — {m['id']}:** {m['note']}")

        if notes:
            lines.append("")
            lines.extend(notes)

        lines.append("")

    return "\n".join(lines)


def build_active_goals(goal_progress: list) -> str:
    if not goal_progress:
        return ""

    lines = ["## 🎯 Active Goals\n"]

    for g in goal_progress:
        title = g["title"]
        category = g["category"].title()
        target = g["target"]
        days_remaining = g.get("days_remaining")
        current = g.get("current_value")
        target_val = g.get("target_value")
        metric = g.get("metric", "")
        progress_pct = g.get("progress_pct")
        velocity = g.get("velocity")
        latest = g.get("latest_checkin")

        if days_remaining is None:
            dr = ""
        elif days_remaining < 0:
            dr = f"⚠️ {abs(days_remaining)}d overdue"
        elif days_remaining == 0:
            dr = "⚠️ Due Today"
        elif days_remaining <= 7:
            dr = f"🔄 {days_remaining}d"
        else:
            dr = f"{days_remaining}d remaining"

        lines.append(f"### {title}")
        lines.append(f"_Category: {category} · Target: {target} · {g.get('target_date', '')} ({dr})_\n")

        if current is not None and target_val:
            if target_val == 1:
                # Binary milestone goal
                icon = "✅" if current >= 1 else "🔄"
                lines.append(f"{icon} {metric} goal")
            else:
                bar = progress_bar(current, target_val, 20)
                lines.append(f"`{bar}` **{current} / {target_val} {metric}** ({progress_pct}%)")
                if velocity is not None:
                    direction = "+" if velocity >= 0 else ""
                    lines.append(f"Velocity: {direction}{velocity:.2f} {metric}/check-in")
        else:
            lines.append("_No check-ins yet._")
            lines.append(f"Log progress: `python3 operator.py goal-checkin '{{\"goal_id\": \"{g['id']}\", \"value\": X}}'`")

        if latest:
            lines.append(f"Last check-in: {latest['date']} — {latest['value']} {metric}"
                         + (f" ({latest['note']})" if latest.get("note") else ""))

        lines.append("")

    return "\n".join(lines)


def build_week(current_week: dict) -> str:
    if not current_week:
        return ""

    week_id = current_week.get("week", "This Week")
    dates = current_week.get("dates", "")
    intent = current_week.get("intent", "")
    outcomes = current_week.get("outcomes", [])
    off_table = current_week.get("off_the_table", [])

    lines = [f"## 📌 {week_id}"]
    if dates:
        lines.append(f"_{dates}_\n")
    if intent:
        lines.append(f"**Intent:** {intent}\n")
    if outcomes:
        lines.append("**Top 3 Outcomes:**")
        for i, o in enumerate(outcomes, 1):
            lines.append(f"{i}. {o}")
        lines.append("")
    if off_table:
        lines.append("**Off the Table:**")
        for item in off_table:
            lines.append(f"- {item}")
        lines.append("")

    return "\n".join(lines)


def build_metrics(logs: list, patterns: dict) -> str:
    if not logs and not patterns.get("has_data"):
        return ""

    lines = ["## 📊 Live Metrics — Last 7 Days\n"]

    avg_e = patterns.get("avg_energy")
    avg_s = patterns.get("avg_sleep_quality")
    avg_f = patterns.get("avg_food_compliance")
    ot = patterns.get("one_thing_rate")
    trend = patterns.get("energy_trend", "—")

    lines += [
        "| Metric | Value | Trend |",
        "|--------|-------|-------|",
    ]
    if avg_e is not None:
        lines.append(f"| Energy | **{avg_e}/10** | {trend} |")
    if avg_s is not None:
        lines.append(f"| Sleep Quality | **{avg_s}/10** | — |")
    if avg_f is not None:
        lines.append(f"| Food Compliance | **{avg_f}/10** | — |")
    if ot is not None:
        lines.append(f"| One Thing Rate | **{ot*100:.0f}%** | — |")
    lines.append("")

    if logs:
        lines += ["| Date | Energy | Sleep | Food | One Thing |", "|------|--------|-------|------|-----------|"]
        for log in logs[:7]:
            e = log.get("energy", "—")
            s = log.get("sleep_quality", "—")
            f = log.get("food_compliance", "—")
            ot_icon = "✅" if log.get("one_thing_done") else "○"
            lines.append(f"| {log['date']} | {e} | {s} | {f} | {ot_icon} |")
        lines.append("")

    if patterns.get("insights"):
        lines.append("**Insights:**")
        for insight in patterns["insights"]:
            lines.append(f"- {insight}")
        lines.append("")

    return "\n".join(lines)


# ── Main ──────────────────────────────────────────────────────────────────────

def generate_dashboard(write_to_vault: bool = True) -> str:
    """
    Generate the full cascade dashboard.
    Returns the path written to, or the markdown content if vault not found.
    """
    vault_path = get_vault_path()
    today = datetime.now()
    timestamp = today.strftime("%Y-%m-%d %H:%M")

    data = load_milestones()
    db = load_db_data()
    week = load_current_week(vault_path) if vault_path else {}

    divider = "\n---\n\n"

    content = "\n".join(filter(None, [
        f"# 🗺️ Goal Cascade\n_Auto-generated by LifeOS · Last updated: {timestamp}_\n",
        divider,
        build_vision(data),
        divider,
        build_yearly(data, today),
        divider,
        build_quarter(data, today),
        divider,
        build_active_goals(db["goal_progress"]),
        divider,
        build_week(week),
        divider,
        build_metrics(db["logs"], db["patterns"]),
    ]))

    if write_to_vault and vault_path:
        out = vault_path / DASHBOARD_SUBPATH
        if _is_gbrain_repo(vault_path):
            return _put_gbrain_page("goals/dashboard", content, out)
        out.write_text(content, encoding="utf-8")
        return str(out)

    return content


def main():
    result = generate_dashboard()
    if result.startswith("/"):
        print(f"Dashboard written to: {result}")
    else:
        print(result)


if __name__ == "__main__":
    main()
