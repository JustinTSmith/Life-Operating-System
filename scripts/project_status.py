#!/usr/bin/env python3
"""One line per "In progress" project for the Sunday review: on track, stuck or quiet, what moved, next step, what it needs.
One number per roadmap track follows (track_numbers.py).

Reads the two Notion results the Sunday calendar audit saved. No model call, never writes to Notion.

    python3 scripts/project_status.py             # print the section; save the full copy to memory/, gbrain and email
    python3 scripts/project_status.py --dry-run   # print the full copy, save and send nothing

Email is off until config/week_queue.local.json holds "project_status_email".
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import track_numbers  # noqa: E402
from desk_buttons import DESKS  # noqa: E402
from week_queue import CONFIG, NOTION_LIMIT, OUT, NotPulled, _rows, audit_day  # noqa: E402

PAGE = "goals/project-status"
ORDER = ("🔴", "✅", "💤")


def _results(text):
    """A saved query result: the tool's answer, a bare list, or {"not_pulled": reason}."""
    if text is None:
        raise NotPulled("no file from the Sunday audit")
    d = json.loads(text)
    if isinstance(d, dict) and d.get("not_pulled"):
        raise NotPulled(str(d["not_pulled"])[:200])
    rows = _rows(d["results"] if isinstance(d, dict) else d)
    if len(rows) >= NOTION_LIMIT or isinstance(d, dict) and d.get("has_more"):
        raise NotPulled("more rows than the audit saved")
    return rows


def _id(url):
    """The page id that ends a Notion link, with or without a title in front of it or dashes in it."""
    found = re.search(r"[0-9a-f]{32}$", url.split("?")[0].rstrip("/").replace("-", ""))
    if not found:
        raise NotPulled("a Notion link without a page id")
    return found.group()


def status(projects, tasks):
    """The saved projects joined to the task totals; the totals come as one row per set of projects a task belongs to."""
    totals = {}
    for r in _results(tasks):
        links = r["Project"] or []
        for link in _rows(json.loads(links) if isinstance(links, str) else links):
            totals.setdefault(_id(link), []).append(r)
    out = []
    for p in _results(projects):
        rows = totals.get(_id(p["url"]), [])
        s = {k: sum(r[k] or 0 for r in rows) for k in ("open", "blocked", "overdue", "done", "needs")}  # SQL sums no values to null
        for k, pick, prefix in (("next", min, 2), ("need", min, 1), ("last_done", max, 1)):  # sort keys come before the name
            found = [r[k] for r in rows if r[k]]
            s[k] = pick(found).split("|", prefix)[prefix] if found else None
        stuck = s["overdue"] or s["open"] and s["blocked"] == s["open"]
        out.append(dict(s, name=p["Project name"], mark="🔴" if stuck else "✅" if s["done"] else "💤"))
    return sorted(out, key=lambda s: ORDER.index(s["mark"]))


def render(items, full=False):
    if not items:
        return "📁 **Projects:** none in progress"
    cut = lambda text, n: "(untitled)" if not text else text if full or len(text) <= n else text[:n - 1].rstrip() + "…"
    out = ["📁 **Projects** · %d in progress" % len(items)]
    for s in items:
        if s["mark"] == "🔴":
            parts = ["stuck, " + ("%d overdue" % s["overdue"] if s["overdue"] else "%d of %d open tasks blocked" % (s["blocked"], s["open"]))]
        else:
            parts = ["on track" if s["done"] else "quiet, " + ("nothing finished" if s["open"] else "no open tasks in Notion")]
        if s["done"]:
            parts.append("Moved: " + ("%d finished, latest " % s["done"] if s["done"] > 1 else "") + cut(s["last_done"], 60))
        elif s["mark"] == "🔴":
            parts.append("Moved: nothing finished")
        if s["open"]:
            parts.append("Next: " + (cut(s["next"], 60) if s["next"] else "none set"))
        if s["needs"]:
            parts.append("Needs you: %d, first %s" % (s["needs"], cut(s["need"], 60)))
        out.append("%s **%s:** %s" % (s["mark"], cut(s["name"], 45), " ".join(p if p.endswith("…") else p + "." for p in parts)))
    return "\n\n".join(out)


def _file(text, day):
    (OUT / ("project-status-%s.md" % day)).write_text(text + "\n")


def _gbrain(text, day):
    page = "---\ntype: note\ntitle: Project status\ngenerated: %s\n---\n\n# Project status, week to %s\n\n%s\n" % (day, day, text)
    subprocess.run(["gbrain", "put", PAGE, "--source-id", "brain", "--force", "--content-origin", "inferred", "--reason", "Sunday project status"],
                   input=page, text=True, capture_output=True, timeout=120, check=True)


def _email(text, day):
    to = json.loads(CONFIG.read_text()).get("project_status_email") if CONFIG.exists() else None
    mark = OUT / ("project-status-%s.emailed" % day)
    if to:
        try:
            mark.touch(exist_ok=False)  # claimed before sending: one email per audit, however often the review retries
        except FileExistsError:
            return
        try:
            subprocess.run(["gog", "gmail", "send", "--to", to, "--subject", "Project status, week to " + day, "--body", text.replace("**", ""), "--no-input"],
                           capture_output=True, text=True, timeout=90, check=True)
        except subprocess.TimeoutExpired:  # it may have gone out, so keep the claim
            raise
        except Exception:
            mark.unlink()
            raise


def main(dry=False):
    os.environ["PATH"] = str(Path.home() / ".bun/bin") + ":/opt/homebrew/bin:/usr/local/bin:" + os.environ.get("PATH", "")  # gbrain and gog, under cron
    day = audit_day(datetime.now(timezone.utc))  # the audit's Sunday, even when the review runs later in the week
    read = lambda name: (lambda f: f.read_text() if f.exists() else None)(DESKS["ea"]["folder"] / ("%s-notion-%s.json" % (name, day)))
    try:
        items = status(read("week-projects"), read("week-project-tasks"))
    except Exception as e:  # unreadable data is "not pulled", never "quiet"
        return "📁 **Projects:** not pulled: %s\n\n%s" % (e if isinstance(e, NotPulled) else type(e).__name__, track_numbers.section())
    numbers = "\n\n" + track_numbers.section()
    card, full = render(items) + numbers, render(items, full=True) + numbers  # both before any copy goes out
    if dry:
        return full
    failed = []
    for name, copy in (("file", _file), ("Claude", _gbrain), ("email", _email)):
        try:
            copy(full, day)
        except Exception:  # a copy never costs him the section itself
            failed.append(name)
    return card + ("\n\nCopy not saved: %s." % ", ".join(failed) if failed else "")


if __name__ == "__main__":
    print(main("--dry-run" in sys.argv))
