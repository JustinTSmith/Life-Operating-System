-- LifeOS Operator Memory Schema v2

-- Daily reflection logs
CREATE TABLE IF NOT EXISTS daily_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT UNIQUE NOT NULL,
    energy INTEGER CHECK(energy BETWEEN 1 AND 10),
    mood TEXT,
    completed TEXT,          -- JSON array of completed tasks
    skipped TEXT,            -- JSON array of skipped/deferred tasks
    food_compliance INTEGER CHECK(food_compliance BETWEEN 1 AND 10),  -- How well meal protocol was followed
    sleep_quality INTEGER CHECK(sleep_quality BETWEEN 1 AND 10),
    one_thing TEXT,          -- What was the One Thing today
    one_thing_done INTEGER DEFAULT 0,  -- Did they complete it? 0/1
    notes TEXT,              -- Free-form reflection notes
    mode TEXT DEFAULT 'RECOVERY',  -- Operating mode that day
    created_at TEXT DEFAULT (datetime('now'))
);

-- Weekly CEO reviews
CREATE TABLE IF NOT EXISTS weekly_reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    week_start TEXT NOT NULL,
    week_end TEXT NOT NULL,
    avg_energy REAL,
    avg_food_compliance REAL,
    avg_sleep_quality REAL,
    one_thing_completion_rate REAL,
    total_completed INTEGER,
    total_skipped INTEGER,
    mode_recommendation TEXT,
    insights TEXT,            -- JSON array of pattern insights
    strategy TEXT,            -- Free-form strategy notes
    created_at TEXT DEFAULT (datetime('now'))
);

-- Briefing history (what was recommended vs what happened)
CREATE TABLE IF NOT EXISTS briefings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    date TEXT NOT NULL,
    one_thing TEXT,
    supporting_tasks TEXT,    -- JSON array
    mode TEXT,
    energy_at_briefing REAL,  -- avg energy when briefing was generated
    calendar_load INTEGER,    -- number of events that day
    created_at TEXT DEFAULT (datetime('now'))
);

-- Goal progress check-ins
-- goal_id must match an id in config/goals.json
-- value is numeric (e.g. 87.5 for kg, 12 for days streak, 1 for milestone hit)
CREATE TABLE IF NOT EXISTS goal_checkins (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    goal_id TEXT NOT NULL,
    date TEXT NOT NULL,
    value REAL,
    note TEXT,
    created_at TEXT DEFAULT (datetime('now'))
);

-- ─── Prospective memory: commitments, intentions, deferred items ───
-- Schema adapted from Edwin's PM server (github.com/bwelker/Edwin,
-- mcp-servers/pm/server.py) with two LifeOS-specific additions:
-- goal_id links an item to config/goals.json, and mode_gate records the
-- operating mode in force when the item was created.
--
-- The type taxonomy is the point. commitment_by_user is what Justin owes
-- someone; commitment_to_user is what someone owes Justin — the half that
-- silently rots because nothing else in the system tracks it.
CREATE TABLE IF NOT EXISTS pm_items (
    id TEXT PRIMARY KEY,               -- pm-<6 hex>
    type TEXT NOT NULL CHECK(type IN (
        'intention',            -- something Justin means to do, no hard date
        'task',                 -- concrete unit of work
        'commitment_by_user',   -- Justin owes someone
        'commitment_to_user',   -- someone owes Justin
        'recurring',            -- template-driven, regenerated
        'deferred'              -- parked until wake_condition fires
    )),
    owner TEXT NOT NULL DEFAULT 'justin',
    counterparty TEXT,                 -- who the commitment is with
    description TEXT NOT NULL,
    context TEXT,
    source TEXT,                       -- where it came from: fathom:<id>, ea-brief, session, gmail:<thread>
    source_date TEXT,                  -- when the commitment was actually made
    due_date TEXT,                     -- ISO YYYY-MM-DD
    wake_condition TEXT,               -- for deferred items; date-based today
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN (
        'open', 'in_progress', 'waiting', 'blocked',
        'scheduled', 'done', 'cancelled', 'overdue'
    )),
    priority TEXT CHECK(priority IS NULL OR priority IN ('critical','high','medium','low')),
    goal_id TEXT,                      -- optional link to config/goals.json
    mode_gate TEXT,                    -- operating mode when created (RECOVERY/BUILD/SPRINT)
    external_ref TEXT,                 -- asana:<gid>, linear:<key>, gbrain:<slug>
    template_id TEXT,                  -- source template for recurring items
    -- localtime, not UTC: due_date and the Python-side timestamps are local,
    -- and a UTC default silently rolls "created today" over at 5pm Pacific.
    created_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now','localtime')),
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS pm_tags (
    item_id TEXT NOT NULL,
    tag TEXT NOT NULL,
    PRIMARY KEY (item_id, tag)
);

CREATE INDEX IF NOT EXISTS idx_pm_open_due ON pm_items(status, due_date);
CREATE INDEX IF NOT EXISTS idx_pm_counterparty ON pm_items(counterparty);
CREATE INDEX IF NOT EXISTS idx_pm_type ON pm_items(type);
