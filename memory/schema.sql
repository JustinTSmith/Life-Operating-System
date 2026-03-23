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
