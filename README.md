# Life Operating System

A personal operating system that plans each day around measured energy instead of ambition.

An LLM runs the conversation over Telegram: it pulls the calendar, asks the reflection questions and writes the briefings. Deterministic Python owns the three things a persuasive user should not be able to argue with: **task scoring, operating-mode gates and memory**. The model can explain why today is a recovery day. It cannot change the answer.

It runs every day on a schedule, and I'm user number one.

## The problem it solves

Task managers answer "what is due". They don't answer "what should a tired person actually attempt today", and they go silent at the exact moment someone stops showing up.

This system was designed from failure modes, not preferences. Three of them shaped every part:

- **Work that stays ambient never happens.** So each day collapses into one prioritized objective, and every commitment lands in a register with a date.
- **People override their own recovery, persuasively.** So the scoring marks down ambitious work when logged energy is low, and the daily mode comes from data, not from how ready someone says they feel.
- **Silence is the signal.** So missing data is reported as "not pulled", never as zero, and the system watches its own feeds for gaps.

## A day with it running

Scheduled by [OpenClaw](https://github.com/openclaw/openclaw) cron jobs and macOS launchd. Everything user-facing arrives in Telegram.

| When | What arrives | What the code does |
|---|---|---|
| 05:55 daily | Nothing visible. Deferred commitments whose date has arrived wake up; past-due ones are marked overdue | `operator.py pm-wake` |
| 07:00 daily | **Morning briefing**: today's mode, the One Thing, a capped set of support tasks, and the goal each one serves | `status`, `score-tasks`, `briefing` |
| 08:00, 13:00, 19:00 | **Goal card** with live progress and what actually happened this week | `ceo-review --no-save`, `scripts/behaviour_snapshot.py` |
| 09:00 daily | **Accountability check-in** built from open commitments, most overdue first | `operator.py pm-loops` |
| 21:00 Mon to Sat | **Evening reflection**: energy, sleep, food, whether the One Thing got done. The answers are the record | `reflect`, `goal-checkin`, `patterns` |
| Mon and Fri | **Relationship reach-out**: who is waiting on a reply, and what others owe me | `scripts/open_loops_snapshot.py waiting` |
| Sunday 09:00 | **CEO weekly review**: One Thing completion rate, energy, sleep and food averages, goal velocity, and behaviour that was never logged | `ceo-review`, `scripts/behaviour_snapshot.py` |
| 1st of the month | **Monthly review** against the goal cascade, with an open-loop count | `scripts/open_loops_snapshot.py counts` |
| Quarter and year end | Framework-driven quarterly and annual reviews, written back to the knowledge base | `OPERATOR.md` protocols |
| Every 15 minutes | **Feed health check**. Alerts only when the set of problems changes, and once more on recovery | `scripts/gbrain_sync_health.py` |

## What it's good for

**Plan a day you can finish.** `score-tasks` ranks any task list against a weighted value hierarchy (vitality 10, discipline 8, relationships 6, building 5, learning 4), plus urgency, priority and goal linkage. It returns one task and a few supporting ones, never an open-ended list.

**Stop overriding recovery.** When average energy is low, every non-vitality task loses 2 points and every vitality task gains 3. Three gates force RECOVERY mode (2 tasks a day): average energy below 5, a falling energy trend, or sleep quality below 5. With no data at all, it defaults to RECOVERY.

**Keep every commitment, in both directions.** The open-loops register (`pm_items`) holds intentions, tasks, things I owe people, things people owe me, recurring and deferred items. Each one records the mode it was made in, so a promise made in a strong week and still open in a weak one is visibly a different kind of promise. Rewordings of the same commitment are fuzzy-matched instead of duplicated.

**See what happened, not just what got logged.** `behaviour_snapshot.py` reads sources that record behaviour on their own: recorded calls, sent mail volume, calendar and device health. It exists because a week with real outreach once showed up in the review as "0 business activity". It prints counts, call titles and dates, never email contents or recipients, because its output gets posted to a group chat.

**Know who is waiting on you.** `open_loops_snapshot.py` surfaces loops detected in mail and calendar as candidates for review. They are never written as commitments automatically.

**Review on every horizon.** Daily reflection, weekly CEO review, monthly, quarterly and annual reviews, each with a protocol in `OPERATOR.md`. Goals, vision and past reviews live in a [gbrain](https://github.com/garrytan/gbrain) knowledge base, which is the source of truth for goals. A local goals map (`server.py`) and an Obsidian dashboard (`vault_sync.py`) show the cascade from long-range vision down to this week.

**Notice when the system itself goes quiet.** The health check covers stalled syncs, stale ingests, missing daily pages, stale backups and a broken network guard. Every feed in a personal system eventually fails silently, and a coach that goes quiet when the user does has failed at its one job.

## Design decisions

- **The model talks, the code decides.** An early version was pure LLM. It drifted, got agreeable and could be talked out of a recovery day. Now the model handles reasoning and conversation, and every decision that must survive a persuasive user lives in code.
- **Mode is measured, not chosen.** `determine_mode()` reads seven days of reflections and only ever returns RECOVERY or BUILD. SPRINT (5 tasks) exists in config, but no code path selects it. Getting there means looking at a week of data and arguing with it by hand.
- **Missing is not zero.** Every snapshot section carries `"ok": false` and a reason when its pull fails. A failed pull reads as "not pulled", so a broken feed never looks like a lazy week.
- **Config over code.** Weights, keyword maps, energy rules, mode definitions and hard rules live in `config/identity.json`. Changing how tasks rank never means editing Python.
- **The LLM never touches the database.** Every write goes through a CLI command with a defined JSON shape. That keeps the memory layer testable and the model replaceable: the same CLI has been driven by Claude, Codex and OpenClaw agents.
- **Idempotent by default.** The schema runs `CREATE TABLE IF NOT EXISTS` on every call, one reflection per date (`INSERT OR REPLACE`), and new commitments are dedup-guarded.

## Architecture

```mermaid
flowchart TD
    SCHED[OpenClaw cron + launchd] --> LLM
    TG[Telegram] <--> LLM[LLM operator<br/>follows OPERATOR.md]
    CAL[Calendar + reminders via MCP] --> LLM
    KB[(gbrain knowledge base<br/>vision, goals, reviews)] <--> LLM
    LLM -->|JSON over CLI| CLI[operator.py]
    ID["config/identity.json<br/>weights, rules, modes"] --> CLI
    GO["config/goals.json<br/>which goals get boosted"] --> CLI
    CLI --> ST["memory/store.py<br/>mode gates, patterns, goal velocity, open loops"]
    ST --> DB[("operator.db<br/>daily_logs, briefings, weekly_reviews,<br/>goal_checkins, pm_items")]
    CLI --> VS[vault_sync.py] --> OBS[Obsidian goal dashboard]
    SNAP["scripts/<br/>behaviour + open-loop snapshots"] --> LLM
    HC[scripts/gbrain_sync_health.py] -->|alerts| TG
```

| Path | Role |
|---|---|
| `OPERATOR.md` | The runbook the LLM follows: briefing, reflection, weekly, quarterly and annual protocols, output formats and tone |
| `operator.py` | CLI: scoring, briefings, reflections, reviews, goals and the open-loops register |
| `memory/store.py`, `memory/schema.sql` | SQLite persistence, 7-day pattern analysis, mode gates, goal progress and velocity |
| `memory/pm_dedup.py` | Fuzzy matching so a reworded commitment updates its loop instead of opening a new one |
| `config/identity.json` | Identity statement, hard rules, scoring weights, keyword maps, modes |
| `scripts/` | Behaviour snapshot, open-loop snapshot, feed health check, open-loop backfill |
| `server.py`, `vault_sync.py` | Local goals map and Obsidian dashboard |
| `deliver_briefing.py` | Optional delivery of a briefing by email or a text-to-speech phone call |

## Quick start

```bash
./setup.sh                 # creates .venv (prefers uv), installs requirements.txt
source .venv/bin/activate  # Python 3.14

python3 operator.py score-tasks '{"tasks": [{"title": "30 minute walk", "due": "today", "priority": "medium"}, "Draft launch checklist"]}'
```

On a fresh clone with no history, that returns RECOVERY mode, a 2-task cap, and the walk as the One Thing (score 20 against 5).

```bash
python3 operator.py status         # identity, derived mode, 7-day patterns, active goals
python3 operator.py reflect '{"energy": 6, "sleep_quality": 7, "food_compliance": 8, "one_thing": "Ship the demo", "one_thing_done": 1, "mood": "steady"}'
python3 operator.py patterns       # 7-day analysis and mode recommendation
python3 operator.py pm-add '{"description": "Send the proposal", "type": "commitment_by_user", "counterparty": "Sam", "due_date": "2026-12-04"}'
python3 operator.py pm-loops       # open loops, overdue first
python3 operator.py ceo-review     # generate and save the weekly review
```

Goals come from `config/goals.json`, which is gitignored because it is personal. Without it the goal commands return an empty list and everything else works. Personal data (`data/`, `personal-os/`, goal backups) stays local by design.

## Beyond one person

Two ideas here travel well past a personal tool:

- **Decide which calls must survive a persuasive user, and take them away from the model before launch.** That applies to any agent placed in front of someone's habits, health or money.
- **Check the data before asking for commitment.** Sprint planning usually asks people how much they can take on, then holds them to it. Deriving capacity from measured recent load prevents heroic weeks that end in a crash.

The accountability coaching layer is being rebuilt as a standalone agent for other users, built on the same split: the model phrases, the code decides, and silence makes the next step easier instead of louder.

## Status

In daily use. The live system is `operator.py`, `memory/store.py`, `OPERATOR.md` and `scripts/`, driven by scheduled agents. It is single-user and has no automated test suite; correctness is checked by daily operation and by the health check. The pre-v2 implementation (`briefing.py`, `reflection.py`, `operator_loop.py` and the `agents/`, `ceo/`, `integrations/`, `utils/` packages) imports store functions that no longer exist and crashes on import. It stays in the tree as history.
