#!/usr/bin/env python3
"""Earned auto-send (spec/SPEC-one-tap-send.md): the rules and the switch. Off until Justin taps "Turn on".

    python3 scripts/auto_send.py          # is it on, and has it been earned?
    python3 scripts/auto_send.py off      # always works; there is no "on" here, only his tap
    python3 scripts/auto_send.py level <guest|first_contact|scheduling|reply> <0-2>   # sets 0 to 2; only his tap sets 3
    python3 scripts/auto_send.py report [--json]   # per kind: level, cards, sends by tap, edit rate, time to decision

Levels (spec/SPEC-autonomy-levels.md): 0 no card, 1 card without Send, 2 card with Send (a missing kind),
3 auto-send while "on". Level 2 is the baseline (every send needs his tap); only his tap on a question card sets 3.
# shortcut: an agent with shell access could still edit auto.json; the guard is the tap path and no command that sets 3.
"""
import json
import re
import statistics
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


def granted(kind, folder=send_draft.FOLDER):
    """The switch and the level that let this kind go without a tap. send_draft.act asks again just before it sends."""
    return is_on(folder) and (kind not in CEILING if _levels(folder) is None else level(kind, folder) == 3)


def eligible(d, events, logs, conf, gog, now, folder, kind=None):
    """Every rule, checked by code. Anything unclear or unreadable is a no. `kind` is the one on the card, so the
    card and the rules never disagree; without it the draft is classified here."""
    try:
        kind = kind or kind_of(d, conf, gog)
        return granted(kind, folder) and earned(events, None if _levels(folder) is None else kind) \
            and in_hours(now) and today(events, now) < PER_DAY and _safe(d, logs, conf, gog)
    except Exception:
        return False


def _thread(d, gog):
    got = gog("thread", "get", d["thread"])
    return [send_draft.parse(m) for m in (got.get("thread") or got)["messages"] if "DRAFT" not in m.get("labelIds", [])]


def _to(*ms):  # empty headers left out: one makes getaddresses drop every address on newer Pythons
    return {a.lower() for m in ms for _, a in getaddresses([m[h] for h in ("To", "Cc", "Bcc") if m[h]]) if a}


def guest(d):
    """Addressed to an Airbnb guest, read from the draft alone (no thread lookup). Unreadable is no."""
    try:
        return any(AIRBNB.search(a) for a in _to(d))
    except Exception:
        return False


def kind_of(d, conf, gog):
    """guest, first_contact, scheduling or reply: the first that fits. Anything unreadable or unclear is first_contact."""
    try:
        to = _to(d)
        if guest(d):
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


def _decisions(events):
    """Draft cards (question cards left out), when each was first sent, declined, edited or gone, and and each
    waiting draft's latest card, oldest first. A card whose draft went missing from Gmail's list neither waits nor counts time until it is found again."""
    cards = {e["card"]: e for e in events if e["event"] == "carded" and e["draft"] != QUESTION}
    gone = {c for c, m in send_draft.marks(events).items() if m == "missing"}
    first = {}
    for e in events:
        if e["event"] in ("sent", "declined", "edited", "gone") and e["card"] in cards and e["card"] not in gone:
            first.setdefault(e["card"], e["ts"])
    latest = {e["draft"]: c for c, e in cards.items()}  # waiting is per draft: an older card (e.g. held) was replaced
    last = send_draft.states(events)
    stuck = [c for c in latest.values() if last[c] in ("sending", "unknown")]  # a send that never confirmed: check Sent, no tap can settle it
    waiting = sorted((cards[c] for c in latest.values() if c not in first and c not in gone and c not in stuck), key=lambda e: e["ts"])
    return cards, first, waiting, len(stuck)


def report(events, folder=send_draft.FOLDER):
    """Time to decision: a card's first decision minus when it was shown."""
    cards, first, waiting, stuck = _decisions(events)
    kinds = {}
    for k in KINDS:
        mine = [c for c, e in cards.items() if e.get("kind") == k]  # cards from before kinds existed have none
        shown = {cards[c]["draft"] for c in mine}
        edited = {cards[e["card"]]["draft"] for e in events if e["event"] == "edited" and e["card"] in mine}
        waits = [first[c] - cards[c]["ts"] for c in mine if c in first]
        kinds[k] = {"level": level(k, folder), "shown": len(mine),
                    "tapped": sum(e["event"] == "sent" and not e.get("auto") and e["card"] in mine for e in events),
                    "edit_rate": round(len(edited) / len(shown), 3) if shown else None,
                    "median_minutes": round(statistics.median(waits) / 60, 1) if waits else None}
    return {"kinds": kinds, "undecided": len(waiting), "oldest": str(_day(waiting[0]["ts"]).date()) if waiting else None, "unconfirmed": stuck}


def _day(ts):
    return datetime.fromtimestamp(ts, send_draft.zone())


def _shown(iso):
    d = datetime.strptime(iso, "%Y-%m-%d")
    return "%s %d %s" % (d.strftime("%a"), d.day, d.strftime("%b"))


def waiting(events):
    """The morning brief's line, or None when no card waits on him."""
    left = _decisions(events)[2]
    return left and "✍️ %d %s waiting on you; the oldest was shown %s." % (
        len(left), "draft is" if len(left) == 1 else "drafts are", _shown(str(_day(left[0]["ts"]).date()))) or None


def _text(r):
    out = ["%s: level %d, %d shown, %d sent by tap, %s edited, %s" % (
        k, v["level"], v["shown"], v["tapped"], "-" if v["edit_rate"] is None else "%g%%" % (100 * v["edit_rate"]),
        "no decisions yet" if v["median_minutes"] is None else "median %g min to decide" % v["median_minutes"]) for k, v in r["kinds"].items()]
    out.append("%d cards undecided; the oldest was shown %s." % (r["undecided"], _shown(r["oldest"])) if r["undecided"] else "No cards undecided.")
    if r["unconfirmed"]:
        out.append("%d send%s never confirmed; check Sent in Gmail." % (r["unconfirmed"], "" if r["unconfirmed"] == 1 else "s"))
    return "\n".join(out)


def main(args, folder=send_draft.FOLDER):
    if args == ["off"]:
        switch(False, folder)
    elif len(args) == 3 and args[0] == "level" and args[1] in KINDS and args[2] in ("0", "1", "2"):  # 3 is never set here
        switch(None, folder, **{args[1]: int(args[2])})
    elif args[:1] == ["report"] and args[1:] in ([], ["--json"]):
        r = report(send_draft.load(folder), folder)
        return json.dumps(r, indent=1) if args[1:] else _text(r)
    elif args:
        raise SystemExit(__doc__)
    return "auto-send is %s; %s" % ("on" if is_on(folder) else "off", "earned" if earned(send_draft.load(folder)) else "not earned yet")


if __name__ == "__main__":
    print(main(sys.argv[1:]))
