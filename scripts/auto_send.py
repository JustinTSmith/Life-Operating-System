#!/usr/bin/env python3
"""Earned auto-send (spec/SPEC-one-tap-send.md): the rules and the switch. Off until Justin taps "Turn on".

    python3 scripts/auto_send.py          # is it on, and has it been earned?
    python3 scripts/auto_send.py off      # always works; there is no "on" here, only his tap
    python3 scripts/auto_send.py level <guest|first_contact|scheduling|reply> <0-2>   # lowers only

Levels (spec/SPEC-autonomy-levels.md): 0 no card, 1 card without Send, 2 card with Send (a missing kind),
3 auto-send while "on". Only his tap on a question card raises one.
# shortcut: an agent with shell access could still edit auto.json; the guard is the tap path and the lack of a raising command.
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
KINDS = ("guest", "first_contact", "scheduling", "reply")
CEILING = {"guest": 2, "first_contact": 2}
TAG = re.compile(r"\[(scheduling|follow-up)\]")
# Unsure counts as yes: any currency sign or amount, or a word that could be about money or law.
TOUCHY = re.compile(r"[$€£¥]|\d\s*(k|m|usd|cad|eur|gbp|dollars?|percent)\b|%|\b(invoic|refund|reimburs|contract|nda\b|agreement|lawyer|attorney|legal|law\b|"
                    r"claim|court|sue\b|lawsuit|settle|liab|pay|paid|price|pricing|cost|fee\b|fees\b|budget|quote|proposal|salary|compensation|equity|"
                    r"shares\b|loan|debt|owe|deposit|bank|tax|insur|bill\b|billing|rate\b|rates\b|offer|terms\b|sign(ed|ing|ature)\b|custody|divorce|separation)", re.I)


def earned(events, kind=None):
    """At least 50 sends by tap, and under 2% of the drafts he was shown were edited first. With a kind, only its cards count."""
    draft_of = {e["card"]: e["draft"] for e in events if e["event"] == "carded" and kind in (None, e.get("kind"))}
    shown = set(draft_of.values()) - {QUESTION}
    taps = sum(e["event"] == "sent" and not e.get("auto") and (kind is None or e["card"] in draft_of) for e in events)
    edited = {draft_of[e["card"]] for e in events if e["event"] == "edited" and (kind is None or e["card"] in draft_of)}
    return taps >= NEEDED and len(edited) < 0.02 * len(shown)


def _levels(folder):
    """auto.json's levels, or None when it has none: then everything is as it was before levels."""
    try:
        lv = json.loads((folder / "auto.json").read_text()).get("levels")
    except (OSError, ValueError, AttributeError):
        return None
    return None if lv is None else lv if isinstance(lv, dict) else {}


def level(kind, folder=send_draft.FOLDER):
    n = (_levels(folder) or {}).get(kind, 2)
    n = n if type(n) is int and 0 <= n <= 3 else 2
    return min(n, CEILING.get(kind, 3))


def in_hours(now):
    return datetime.fromtimestamp(now, send_draft.zone()).hour in HOURS


def today(events, now):
    def day(ts):
        return datetime.fromtimestamp(ts, send_draft.zone()).date()
    return len({e["card"] for e in events if e.get("auto") and day(e["ts"]) == day(now)})


def eligible(d, events, logs, conf, gog, now, folder):
    """Every rule, checked by code. Anything unclear or unreadable is a no."""
    try:
        kind = kind_of(d, conf, gog)
        gate = (kind not in CEILING and earned(events)) if _levels(folder) is None else (level(kind, folder) == 3 and earned(events, kind))
        return is_on(folder) and gate and in_hours(now) and today(events, now) < PER_DAY and _safe(d, logs, conf, gog)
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


def main(args, folder=send_draft.FOLDER):
    if args == ["off"]:
        switch(False, folder)
    elif len(args) == 3 and args[0] == "level" and args[1] in KINDS and args[2] in ("0", "1", "2"):
        if int(args[2]) > level(args[1], folder):
            raise SystemExit("%s is at level %d. Only a tap on a question card raises a level." % (args[1], level(args[1], folder)))
        switch(None, folder, **{args[1]: int(args[2])})
    elif args:
        raise SystemExit(__doc__)
    return "auto-send is %s; %s" % ("on" if is_on(folder) else "off", "earned" if earned(send_draft.load(folder)) else "not earned yet")


if __name__ == "__main__":
    print(main(sys.argv[1:]))
