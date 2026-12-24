#!/usr/bin/env python3
"""Post one Telegram card per new agent draft, with Send / Not this one (spec/SPEC-one-tap-send.md).

    python3 scripts/draft_cards.py            # the 5-minute job; the first run only sets the start time
    python3 scripts/draft_cards.py --dry-run  # print the cards, post and log nothing
"""
import html
import json
import re
import secrets
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import auto_send  # noqa: E402
import send_draft  # noqa: E402
from desk_buttons import DESKS, send_message  # noqa: E402
from desk_mcp import TZ  # noqa: E402

LABEL = "Label_259"  # EA/Drafted
SETTLE = 120  # seconds without a change, so a draft still being written gets no card
LINKEDIN = "https://www.linkedin.com/in/justintsmith"  # the only form allowed (~/.claude/CLAUDE.md)
LIMIT = 3600  # OpenClaw splits a Telegram message at 4000
DRAFTS_URL = "https://mail.google.com/mail/u/0/#drafts"


def desk_of(d, logs, mine=()):
    """cos or ea: its action log names the draft, or its last card went there, or the label (ea). None: Justin's own."""
    for desk in ("cos", "ea"):
        text = logs[desk].read_text() if logs[desk].exists() else ""
        if any(re.search(r"(?<![\w-])%s(?![\w-])" % re.escape(i), text) for i in (d["id"], d["message_id"])):
            return desk
    return mine[-1]["desk"] if mine else "ea" if LABEL in d["labels"] else None


def render(d, card, blocked=False, auto_at=None, bare=None):
    """(text, presentation, sendable). The email sits in a code block, so nothing in it is formatted away."""
    rows = ["%s: %s" % (h, d[h]) for h in send_draft.SHOWN[1:] if d[h]]
    rows += ["Attached: %s (%d KB)" % (name, -(-size // 1024)) for name, size, _ in d["files"]]
    body = "\n".join(rows) + "\n\n" + d["text"]
    fence = "`" * max(3, 1 + max(map(len, re.findall(r"`+", body)), default=0))
    linkedin = [u for u in d["urls"] if "linkedin" in u.lower() and "justintsmith" in u.lower() and u != LINKEDIN]
    why = ("an earlier send of it never confirmed. Check Sent first" if blocked else
           "%s emails are set to show without one" % bare.replace("_", " ") if bare else
           "it has no recipient" if not (d["To"] or d["Cc"] or d["Bcc"]) else
           "it is too long to show in full" if len(html.escape(body).encode("utf-16-le")) // 2 > LIMIT else
           "its plain-text version says something different" if not d["same"] else
           "its LinkedIn link is wrapped or altered" if linkedin else
           "it still has a [JUSTIN: …] gap to fill in" if "[JUSTIN" in body else
           "it has formatting or a picture this card can't show" if not d["whole"] else None)
    if why:
        body = body[:1200] + ("…" if len(body) > 1200 else "")
        return "✍️ Draft ready. No Send button because %s. Open it in Gmail: %s\n%s\n%s\n%s" % (
            why, DRAFTS_URL, fence, body, fence), {"blocks": []}, False
    buttons = [{"label": "Send", "value": "send:go." + card}, {"label": "Not this one", "value": "send:no." + card}]
    if auto_at:
        buttons = [{"label": "Cancel", "value": "send:no." + card}, {"label": "Send now", "value": "send:go." + card}]
    title = "⏳ Sending at %s unless you cancel" % datetime.fromtimestamp(auto_at, send_draft.zone()).strftime("%H:%M") if auto_at else "✍️ Draft ready to send"
    warn = "\n⚠️ It has Google redirect links, which the reader will see." if "google.com/url?" in d["text"] else ""
    return "%s%s\n%s\n%s\n%s" % (title, warn, fence, body, fence), {"blocks": [{"type": "buttons", "buttons": buttons}]}, True


def run(dry=False, only=None, gog=send_draft.gog, conf=None, folder=send_draft.FOLDER, logs=None, now=None, send=send_message):
    now = now or time.time()
    conf = conf or json.loads(send_draft.CONF.read_text())
    logs = logs or {k: v["folder"] / v["log"] for k, v in DESKS.items()}
    since = folder / "since"
    if not since.exists() and not dry:
        folder.mkdir(mode=0o700, exist_ok=True)
        since.write_text(str(int(now)))  # Gmail times are whole seconds
        return "start time set; drafts from now on get a card"
    with send_draft.locked(folder, "cards.lock"):  # one scan at a time, so one card per version
        return scan(dry, only, gog, conf, folder, logs, now, send)


def send_due(gog, conf, folder, logs, now, send):
    """Send the auto cards whose cancel window has passed and that still meet every rule. The rest are held for a tap."""
    events = send_draft.load(folder)
    last = send_draft.states(events)
    for e in events:
        if e["event"] != "carded" or last[e["card"]] != "carded" or not e.get("auto_at") or e["auto_at"] > now:
            continue
        try:
            d = send_draft.read_draft(e["draft"], gog)
        except Exception:
            d = None
        if d and now - e["auto_at"] <= auto_send.WAIT and d["fp"] == e["fp"] and e["chat"] == conf.get(e["desk"]) and auto_send.eligible(d, send_draft.load(folder), logs, conf, gog, now, folder, e.get("kind")):
            send(e["chat"], send_draft.act(e["card"], e, "go", gog, folder, auto=True)["text"], {"blocks": []})
        else:
            with send_draft.locked(folder):
                if send_draft.states(send_draft.load(folder))[e["card"]] == "carded":
                    send_draft.log(folder, "held", e["card"])


def missing(folder, ids):
    """Mark each waiting card whose draft left the list "missing", so it stops counting as waiting on him, and "found"
    when the draft is listed again. Each mark is logged once per change. A tap works as before either way."""
    with send_draft.locked(folder):
        events = send_draft.load(folder)
        last, mark = send_draft.states(events), send_draft.marks(events)
        for e in events:
            if e["event"] == "carded" and e["draft"] != send_draft.QUESTION and last[e["card"]] in ("carded", "held"):  # a held card still waits on him
                now = "found" if e["draft"] in ids else "missing"
                if now != mark.get(e["card"], "found"):
                    send_draft.log(folder, now, e["card"])


AGAIN = 7 * 86400  # after he turns auto-send off, no new question for a week


def ask(events, conf, folder, send, now):
    """Once for each kind that earns it: a card that turns auto-send on for that kind. Only his tap can.
    (The old single question is no longer asked; its answer could undo a kind he declined.)"""
    latest = {e["kind"]: e["card"] for e in events if e["event"] == "carded" and e["draft"] == send_draft.QUESTION and e.get("kind")}
    answer = {e["card"]: e.get("answer") for e in events if e["event"] == "answered"}
    off_at = send_draft._settings(folder / "auto.json").get("off_at") or 0
    for kind in auto_send.KINDS:
        # Asked again only after a yes that was since withdrawn (level below 3); never after a no or while one is open.
        # No question at all in the week after he turned auto-send off.
        again = (kind not in latest or answer.get(latest[kind]) == "go") and now - off_at >= AGAIN
        if kind not in auto_send.CEILING and again and auto_send.level(kind, folder) < 3 and auto_send.earned(events, kind):
            question(conf, folder, send, "You've sent 50 %s drafts by tap and changed almost none. Turn on auto-send for them?" % kind, kind=kind)


def question(conf, folder, send, text, **kind):
    card = secrets.token_hex(8)
    msg = send(conf["ea"], text + " Each one shows a card with Cancel for 10 minutes first. At most 5 a day, 08:00 to 20:00, never about money or legal matters.",
               {"blocks": [{"type": "buttons", "buttons": [{"label": "Turn on", "value": "send:go." + card}, {"label": "Keep it off", "value": "send:no." + card}]}]})
    with send_draft.locked(folder):
        send_draft.log(folder, "carded", card, draft=send_draft.QUESTION, fp="", chat=conf["ea"], desk="ea", msg=msg, sendable=False, to="", subject="", thread="", **kind)


def scan(dry, only, gog, conf, folder, logs, now, send):
    conf["owner"]  # no owner id, no cards: nobody could tap them
    since = folder / "since"
    start = float(since.read_text()) if since.exists() else 0
    if not dry and not only:
        send_due(gog, conf, folder, logs, now, send)
    events = send_draft.load(folder)
    last = send_draft.states(events)
    out, broken, unposted = [], [], []
    items = gog("drafts", "list", "--all").get("drafts") or []
    if not dry and not only:
        missing(folder, {i["id"] for i in items})
    for item in items:
        if only and item["id"] != only:
            continue
        try:
            d = send_draft.read_draft(item["id"], gog)
        except send_draft.Gone:
            continue
        except Exception as e:  # one odd draft must not block the rest; it gets no card
            broken.append("%s (%s)" % (item["id"], str(e)[:80]))
            continue
        mine = [e for e in events if e["event"] == "carded" and e["draft"] == d["id"]]
        desk = desk_of(d, logs, mine)
        shown = mine and mine[-1]["fp"] == d["fp"] and last[mine[-1]["card"]] not in ("edited", "held", "superseded") \
            and (last[mine[-1]["card"]] != "carded" or mine[-1]["chat"] == conf.get(desk)) \
            and not (last[mine[-1]["card"]] == "carded" and mine[-1].get("bare") and auto_send.level(mine[-1]["kind"], folder) >= 2)
        if shown or not desk or d["at"] < start or (now - d["at"] < SETTLE and not only):
            continue
        card = secrets.token_hex(8)
        chat = conf[desk]
        hours = conf.get("hours")  # his decision blocks, as hours of the day in TZ; a guest can't wait for one
        if hours and not only and datetime.fromtimestamp(now, TZ).hour not in hours and not auto_send.guest(d):
            continue  # before kind_of: it reads the whole thread, and this draft is seen again every scan
        kind = auto_send.kind_of(d, conf, gog)
        if auto_send.level(kind, folder) == 0:
            continue
        blocked = send_draft.unconfirmed(events, d["id"])
        held = any(last[e["card"]] == "held" for e in mine)
        auto_at = now + auto_send.WAIT if not blocked and not held and render(d, card)[2] and auto_send.eligible(d, events, logs, conf, gog, now, folder, kind) else None
        bare = auto_send.level(kind, folder) == 1 and not blocked  # no Send button only because of the level
        text, presentation, sendable = render(d, card, blocked, auto_at, kind if bare else None)
        if dry:
            out.append(text)
            continue
        try:
            msg = send(chat, text, presentation, **({"silent": False} if auto_at else {}))  # Cancel is no use if he doesn't hear it
        except (SystemExit, OSError, subprocess.SubprocessError) as e:  # one bad chat must not block the other desk
            unposted.append("%s (%s)" % (d["id"], str(e)[:200]))
            continue
        with send_draft.locked(folder):
            last = send_draft.states(send_draft.load(folder))  # a tap may have landed while the card was posting
            for e in mine:
                if last[e["card"]] == "carded":  # a bare card re-posted for its raised level is no edit
                    send_draft.log(folder, "superseded" if e.get("bare") and e["fp"] == d["fp"] else "edited", e["card"])
            send_draft.log(folder, "carded", card, draft=d["id"], fp=d["fp"], chat=chat, desk=desk, msg=msg, sendable=sendable,
                           to=d["To"], subject=d["Subject"], thread=d["thread"], kind=kind, **({"bare": True} if bare else {}), **({"auto_at": auto_at} if auto_at else {}))
        if not msg:
            unposted.append("card %s posted but Telegram gave no message id, so its button won't work" % card)
            continue
        out.append("card %s" % card)
    if not dry and not only:
        ask(send_draft.load(folder), conf, folder, send, now)
    if broken:
        out.append("could not read %d: %s" % (len(broken), "; ".join(broken)))
    if unposted:
        raise SystemExit("\n".join(out + ["not posted: " + u for u in unposted]))
    return "\n\n".join(out) or "no new drafts"


if __name__ == "__main__":
    print(run(dry="--dry-run" in sys.argv, only=sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None))
