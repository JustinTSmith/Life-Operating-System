# AGENTS.md

This file provides guidance to Codex (Codex.ai/code) when working with code in this repository.

## What this repo is

LifeOS is a **Codex-driven behavioral operating system** for Justin. Codex is the "brain"; the Python code in this repo is the persistence + scoring backend that Codex calls via CLI. The runbook for how Codex is expected to operate the system — morning briefing, evening reflection, weekly CEO review — lives in `OPERATOR.md`. Read it before doing any user-facing operator work; it defines the protocols, output formats, and tone.

## Setup & commands

```bash
./setup.sh                          # creates .venv (prefers uv), installs requirements.txt
source .venv/bin/activate           # or rely on .envrc with direnv
python3 operator.py status          # current identity, mode, patterns, today's reflection state
python3 operator.py patterns        # 7-day pattern analysis + mode recommendation
python3 operator.py score-tasks '<json>'   # rank tasks by identity alignment + energy + urgency
python3 operator.py briefing '<json>'      # persist a morning briefing
python3 operator.py reflect '<json>'       # persist an evening reflection
python3 operator.py ceo-review      # generate + persist weekly review
```

Python version is pinned to 3.14.3 (`.python-version`). There are no tests, linters, or build steps — this is a single-user script.

`.env` provides `LIFEOS_PATH`, `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (only used by the legacy code path — see below).

## Architecture

The system is a loop between three things: **identity** (who Justin is becoming), **reality** (calendar + reminders, fetched by Codex via MCP, not Python), and **memory** (SQLite log of reflections and patterns). The Python layer owns only identity + memory + scoring. Codex owns reasoning, data fetching, and presentation.

```
config/identity.json  ──► operator.py (CLI)  ──► memory/store.py  ──► data/operator.db
                                 ▲                        │
                                 │                        ▼
                            OPERATOR.md  ◄──── Codex (reads runbook, drives CLI)
                                 ▲
                 Google Calendar + Apple Reminders (via MCP, Codex-side)
```

**`config/identity.json` is the source of truth for behavior.** It contains the identity statement, the hard/soft rules, scoring weights by category (vitality/discipline/relationships/building/learning), keyword→category maps, energy penalty rules, and the three operating modes (RECOVERY / BUILD / SPRINT) with their `max_tasks` and `focus_areas`. Change scoring behavior by editing this file, not `operator.py`.

**Mode is derived, not set.** `memory/store.determine_mode()` inspects the last 7 days of reflections (avg energy, trend, sleep, food compliance, One Thing completion rate) and returns a mode + reason + directive. Hard gates force RECOVERY when energy < 5, energy trend is falling, or sleep < 5. BUILD requires energy ≥ 7 with stable/rising trend. The `max_tasks` for the returned mode caps how many tasks a briefing may recommend.

**Scoring in `operator.py::score_tasks` is additive:** identity-category keyword matches (weighted, boosted 1.5× if the category is in the current mode's `focus_areas`) + time pressure (overdue/today/this_week) + priority + an energy penalty (below `low_threshold`, non-vitality tasks lose points, vitality tasks gain them). Tasks with zero matches get score 1 as a floor.

**Persistence is SQLite at `data/operator.db`**, schema in `memory/schema.sql` (tables: `daily_logs`, `weekly_reviews`, `briefings`). Every CLI call lazily runs `init_db()`, which executes the schema with `CREATE TABLE IF NOT EXISTS` — the schema is idempotent and safe to re-run. `daily_logs.date` is UNIQUE and reflections use `INSERT OR REPLACE`, so re-reflecting on the same day overwrites. `journal_mode=OFF` is set intentionally for compatibility with mounted filesystems.

## Legacy code — do not use without rewriting

`briefing.py`, `reflection.py`, `operator_loop.py`, and the `agents/`, `ceo/`, `utils/`, `integrations/` packages are the **pre-v2 implementation**. They import `memory.store.save_entry` and `memory.store.get_recent_entries`, which **no longer exist** in the current `memory/store.py` (v2 renamed them to `save_reflection` / `get_recent_logs` and changed the schema). These files will crash on import. Treat them as historical — the live system is `operator.py` + `memory/store.py` + `OPERATOR.md`, driven by Codex. If the user asks to revive the autonomous loop (`operator_loop.py`) or the Telegram briefing (`integrations/telegram.py`), it needs to be rewritten against the v2 store API.

There is also a stale `data/memory.db` from the legacy code sitting alongside the live `data/operator.db` — don't confuse them.

## When operating the system for the user

Follow `OPERATOR.md` literally — it specifies the step order, the JSON shapes passed to `operator.py`, the briefing/reflection output formats, and the tone ("direct, warm, focused — calm clarity with high standards"). The hard identity rules in `config/identity.json` (vitality > productivity, one thing per day, protect 10pm–5:50am sleep, energy gating) are enforcement-level constraints, not suggestions — respect them when scoring or recommending.
