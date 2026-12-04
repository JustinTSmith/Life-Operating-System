# Spec: Coach close — V1

Module `coach-close` in [capability-map.md](capability-map.md). Status: proposed. No
dependencies.

This spec spans two repos. It is written here so the four specs can be reviewed together. At
plan time the accountability-agent half is copied into that repo as a delta spec in its own
convention (next free numbers: decision D29, phase L12, task T68, migration 023).

## Objective

Justin answers two sets of evening questions, half an hour apart.

| When | From | Questions |
|---|---|---|
| 20:30 | Coach (accountability agent) | What got done? What didn't? Tomorrow's one thing? |
| 21:00 Mon–Sat | Operator evening reflection | Six more, including energy, sleep, food and the Operator's own One Thing |

He asked for fewer questions. The reflection cannot simply be switched off, because its sleep
and food scores feed LifeOS: the day mode, three derived goals, the health mood bridge, and the
weekly and monthly review averages.

V1 moves sleep and food into the coach's close as one extra line, and adds a small bridge that
keeps writing the LifeOS daily log from the coach's data. The reflection can then be retired
(see `retire-legacy`).

### What changes

| Today | After V1 |
|---|---|
| 9 evening questions across two chats | 4, in one chat |
| Sleep and food recorded only by the reflection | Recorded by the coach's close |
| The coach's mode ignores sleep | A short run of poor sleep puts the coach in RECOVERY |
| `daily_logs` written by the reflection | Written by a bridge from the coach's events |
| One-word mood asked nightly | Not asked (decided 2026-12-03) |

### New behaviour

**The close.** One line is added after the three existing questions:

```
4. Sleep last night and food today, 1–10 each? (e.g. "7 6", or skip)
```

- Both numbers are optional. A skipped line is stored as nothing and is never chased.
- The scores go into the existing `evening_closed` event as `sleep` and `food`, integers 1–10.
  No new table.
- `evening_record` accepts the two optional fields and rejects values outside 1–10.

**Mode.** `resolveMode` gains one rule, the same shape as its energy rule: RECOVERY when the
average sleep score over the last three local days is below 5, with at least two readings.
Food does not affect mode, as in LifeOS today.

**Flag.** Everything above sits behind one settings flag, `sleep_food_enabled`, default off.

**The bridge.** `scripts/daily_log_bridge.py` in this repo, run twice a day.

| `daily_logs` column | Source in the coach's data |
|---|---|
| `date` | Local day of the events, `Etc/GMT+7` |
| `energy` | That morning's check-in |
| `sleep_quality`, `food_compliance` | `sleep`, `food` on `evening_closed` |
| `one_thing`, `one_thing_done` | The day's one thing and its outcome |
| `completed`, `skipped` | "Got done" and "didn't" answers |
| `notes` | `coach: ` followed by the close's note |
| `mood` | Empty |
| `mode` | Left to LifeOS `determine_mode` |

- It covers the last three days on every run, so a missed run repairs itself.
- It writes a date only if that date has no row, or the row's notes start with `coach:`. A row
  written by the old reflection is never overwritten.
- A day with no close writes nothing. That matches a skipped reflection today.
- It runs as an OpenClaw command job at 21:30 and 07:30 (`Etc/GMT+7`), silent unless it fails.

## Tech stack

- Accountability agent: Node and TypeScript, Postgres `aaa_dev`, launchd
  `com.justinsmith.accountability-agent`. No new packages.
- Bridge: Python 3 standard library, reading Postgres through `psql` as the existing scripts
  do, writing through `memory/store.py` `save_reflection`. No new packages.

## Commands

```bash
# Accountability agent (in ~/Workspace/projects/adaptive-accountability-agent)
npm test
npm run typecheck
npm run db:migrate
launchctl kickstart -k gui/$(id -u)/com.justinsmith.accountability-agent

# Bridge (in this repo)
python3 -m unittest tests/test_daily_log_bridge.py
python3 scripts/daily_log_bridge.py --dry-run     # prints the rows it would write
python3 scripts/daily_log_bridge.py
```

## Project structure

```
~/Workspace/projects/adaptive-accountability-agent
  spec/SPEC-delta-sleep-food.md        the delta spec, copied from this file at plan time
  sql/migrations/023_sleep_food.sql    the flag
  src/settings.ts                      + sleep_food_enabled
  src/checkins/messages.ts             renderEvening: the fourth line, behind the flag
  src/checkins/templates.ts            the new line added to allTemplates() so the wording lint covers it
  src/checkins/evening.ts              eveningRecord: sleep, food into the evening_closed payload
  src/server/tools.ts                  evening_record: two optional fields, validated 1–10
  src/checkins/mode.ts                 resolveMode: the sleep rule
  tests/checkins/                      cases for each of the above

This repo
  scripts/daily_log_bridge.py          the bridge
  tests/test_daily_log_bridge.py       its tests

OpenClaw
  one command job, `daily-log-bridge`, 21:30 and 07:30, failure alert to #daily-brief
```

## Code style

Accountability agent: follow the existing check-in code. Optional fields are optional in the
tool schema and absent from the payload when not given, never `null` or `0`.

```ts
// evening_record input, added fields
sleep: z.number().int().min(1).max(10).optional(),
food: z.number().int().min(1).max(10).optional(),
```

Bridge: one function that turns a day's events into a row, kept pure so it tests without a
database, and a thin `main` that reads, calls it, and writes.

```python
def row_for(day, events):
    """One daily_logs row from a day's coach events, or None when the day has no close."""
```

## Testing strategy

| Level | What | How |
|---|---|---|
| Unit (agent) | `evening_record` accepts "7 6", accepts neither, rejects 0 and 11 | `npm test` |
| Unit (agent) | The sleep rule: two readings under 5 gives RECOVERY, one reading does not, flag off does nothing | `npm test` |
| Lint (agent) | The new line passes the wording lint | Existing `coachingParity` test, through `allTemplates()` |
| Unit (bridge) | `row_for`: full day, close without scores, no close, day boundary at local midnight | `unittest` |
| Unit (bridge) | Never overwrites a row whose notes do not start with `coach:` | `unittest`, temp SQLite file |
| End to end | One real evening | Flag on, answer the close with scores, run the bridge, read the `daily_logs` row and `determine_mode` |
| Downstream | LifeOS still works | After the first bridged day: the health mood bridge runs clean, and the sleep and food goals show a value |

## Boundaries

**Always**
- Keep the new line optional and the flag default off.
- Use `Etc/GMT+7` for the local day, in application code, not in Postgres.
- Run the bridge with `--dry-run` and read its output before the first real write.

**Ask first**
- Turning the flag on.
- Any change to the three existing close questions.
- Adding a fifth question.
- Restarting the accountability agent outside a quiet hour.

**Never**
- Chase a skipped score, or count skips.
- Overwrite a `daily_logs` row the reflection wrote.
- Change LifeOS `determine_mode` or the goals config.
- Disable the evening reflection. That is `retire-legacy`, after this is proven.

## Success criteria

1. With the flag on, the 20:30 close shows four lines, and a reply "7 6" is stored as
   `sleep: 7, food: 6` on that day's `evening_closed` event.
2. A reply with no scores closes the day normally, and no follow-up asks for them.
3. With the flag off, the close is exactly as it is today.
4. After two nights of sleep under 5, the next morning's check-in is in RECOVERY.
5. The morning after a close with scores, `daily_logs` has a row for that date with energy,
   sleep, food and the one thing filled in.
6. Running the bridge twice writes the same rows once.
7. A row written by the reflection during the changeover is unchanged after the bridge runs.
8. `npm test`, `npm run typecheck` and `python3 -m unittest tests/test_daily_log_bridge.py` pass.

**Rollback:** turn the flag off and disable the bridge job. The reflection is still there until
`retire-legacy` disables it.

## Out of scope (deferred)

- **Asking about sleep in the morning check-in.** It is the more natural moment, but it changes
  the morning flow. Second pass.
- **Changing LifeOS to read the coach directly.** The bridge keeps LifeOS untouched.
- **Backfilling mood.** Mood is no longer collected (decided 2026-12-03).
- **Retiring the reflection.** `retire-legacy`.

## Open questions

Both decided by Justin on 2026-12-03, accepting the recommendations:

1. **One-word mood: no longer collected.** Energy stands in. The `mood` column stays empty on
   bridged days, so the health mood bridge gets no mood score from them.
2. **RECOVERY from sleep: kept.** The coach uses the LifeOS rule (average under 5, two or more
   readings in three days), behind the flag.
