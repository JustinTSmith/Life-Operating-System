#!/usr/bin/env python3
"""Earned auto-send (spec/SPEC-one-tap-send.md): the rules and the switch. Off until Justin taps "Turn on".

    python3 scripts/auto_send.py          # is it on, and has it been earned?
    python3 scripts/auto_send.py off      # always works; there is no "on" here, only his tap
"""
import json
import re
import sys
from datetime import datetime
from email.utils import getaddresses
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import send_draft  # noqa: E402
from send_draft import QUESTION, is_on, switch  # noqa: E402

WAIT, PER_DAY, HOURS, NEEDED = 600, 5, range(8, 20), 50
AIRBNB = re.compile(r"[@.]airbnb\.")
WHEN = re.compile(r"\b((mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|noon|\d{1,2}:\d\d|\d{1,2}\s*[ap]\.?m\b)", re.I)
CALENDAR = re.compile(r"calendly\.com|calendar\.google\.|//cal\.com/|/calendar/", re.I)
TAG = re.compile(r"\[(scheduling|follow-up)\]")
# Unsure counts as yes: any currency sign or amount, or a word that could be about money or law.
TOUCHY = re.compile(r"[$€£¥]|\d\s*(k|m|usd|cad|eur|gbp|dollars?|percent)\b|%|\b(invoic|refund|reimburs|contract|nda\b|agreement|lawyer|attorney|legal|law\b|"
                    r"claim|court|sue\b|lawsuit|settle|liab|pay|paid|price|pricing|cost|fee\b|fees\b|budget|quote|proposal|salary|compensation|equity|"
                    r"shares\b|loan|debt|owe|deposit|bank|tax|insur|bill\b|billing|rate\b|rates\b|offer|terms\b|sign(ed|ing|ature)\b|custody|divorce|separation)", re.I)


def earned(events):
    """At least 50 sends by tap, and under 2% of the drafts he was shown were edited first."""
    shown = {e["draft"] for e in events if e["event"] == "carded" and e["draft"] != QUESTION}
    draft_of = {e["card"]: e["draft"] for e in events if e["event"] == "carded"}
    taps = sum(e["event"] == "sent" and not e.get("auto") for e in events)
    edited = {draft_of[e["card"]] for e in events if e["event"] == "edited"}
    return taps >= NEEDED and len(edited) < 0.02 * len(shown)


def in_hours(now):
    return datetime.fromtimestamp(now, send_draft.zone()).hour in HOURS


def today(events, now):
    def day(ts):
        return datetime.fromtimestamp(ts, send_draft.zone()).date()
    return len({e["card"] for e in events if e.get("auto") and day(e["ts"]) == day(now)})


def eligible(d, events, logs, conf, gog, now, folder):
    """Every rule, checked by code. Anything unclear or unreadable is a no."""
    try:
        return is_on(folder) and earned(events) and in_hours(now) and today(events, now) < PER_DAY and _safe(d, logs, conf, gog)
    except Exception:
        return False


def _thread(d, gog):
    got = gog("thread", "get", d["thread"])
    return [send_draft.parse(m) for m in (got.get("thread") or got)["messages"] if "DRAFT" not in m.get("labelIds", [])]


def _to(*ms):  # empty headers left out: one makes getaddresses drop every address on newer Pythons
    return {a.lower() for m in ms for _, a in getaddresses([m[h] for h in ("To", "Cc", "Bcc") if m[h]]) if a}


def kind_of(d, conf, gog):
    """guest, first_contact, scheduling or reply: the first that fits. Anything unreadable or unclear is first_contact."""
    try:
        to = _to(d)
        if any(AIRBNB.search(a) for a in to):
            return "guest"
        wrote = set().union(*(_to(m) for m in _thread(d, gog) if "SENT" in m["labels"]))
        if not to or not to <= wrote:
            return "first_contact"
        return "scheduling" if WHEN.search(d["text"]) or any(CALENDAR.search(u) for u in d["urls"]) else "reply"
    except Exception:
        return "first_contact"


def _safe(d, logs, conf, gog):
    to = [a.lower() for _, a in getaddresses([d["To"]])]
    if len(to) != 1 or not to[0] or d["Cc"] or d["Bcc"] or d["Reply-To"] or d["files"] or not (d["whole"] and d["same"]):
        return False
    if to[0] in {a.lower() for a in conf["manual"]} or AIRBNB.search(to[0]):
        return False
    ids = r"(?<![\w-])(%s|%s)(?![\w-])" % (re.escape(d["id"]), re.escape(d["message_id"]))
    if not any(re.search(ids, ln) and TAG.search(ln) for f in logs.values() if f.exists() for ln in f.read_text().split("\n")):
        return False
    thread = _thread(d, gog)
    wrote = any("SENT" in m["labels"] and to[0] in [a.lower() for _, a in getaddresses([m["To"]])] for m in thread)
    last = max(thread, key=lambda m: m["at"])
    return wrote and not TOUCHY.search("\n".join([d["Subject"], d["text"], last["Subject"], last["text"]]))


if __name__ == "__main__":
    if sys.argv[1:] == ["off"]:
        switch(False)
    elif sys.argv[1:]:
        raise SystemExit(__doc__)
    print("auto-send is %s; %s" % ("on" if is_on() else "off", "earned" if earned(send_draft.load()) else "not earned yet"))
