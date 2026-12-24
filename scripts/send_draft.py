#!/usr/bin/env python3
"""Send one carded Gmail draft after Justin's tap (spec/SPEC-one-tap-send.md).

The only thing here that sends email. The desk-send plugin runs it with who tapped and where:

    python3 scripts/send_draft.py go <card id> --by <telegram user id> --chat <chat id> --msg <message id>   # or: no <card id>
    python3 scripts/send_draft.py --status

It sends only if the draft still matches the card, once, and never retries an unclear result.
"""
import base64
import contextlib
import fcntl
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path
from zoneinfo import ZoneInfo

HOME = Path.home()
FOLDER = HOME / ".openclaw/send"
CONF = Path(__file__).resolve().parent.parent / "config/desk_chats.local.json"  # {"ea","cos": chat ids, "owner": user id}
QUESTION = "auto-send"  # the "draft" of the one card that asks whether to turn auto-send on
SHOWN = ("From", "To", "Cc", "Bcc", "Reply-To", "Subject")
FINAL = {"sent": "Already sent.", "declined": "You said not this one, so it stays in Drafts.",
         "edited": "The draft changed after this card. Use the newer card.", "answered": "Already answered.",
         "held": "This one waits for your tap. Use the newer card.", "superseded": "A newer card replaced this one. Use the newer card.", "gone": "This draft is no longer in Gmail.",
         "sending": "This send never confirmed. Check Sent in Gmail before sending it again.",
         "unknown": "This send never confirmed. Check Sent in Gmail before sending it again."}


class Gone(Exception):
    """Gmail has no such draft."""


def gog(*args):
    r = subprocess.run(["/opt/homebrew/bin/gog", "gmail", *args, "--json", "--no-input"], capture_output=True, text=True, timeout=45)
    if r.returncode:
        err = (r.stderr or r.stdout).strip()[-300:]
        raise (Gone if re.search(r"\b404\b|notFound", err) else RuntimeError)(err)
    return json.loads(r.stdout)


# The only HTML that can get a Send button. Mail apps differ on the rest, so a draft using anything else is opened in Gmail.
INLINE = {"span", "a", "b", "strong", "i", "em", "u", "font", "code"}
KNOWN = INLINE | set("html body p div br ul ol li blockquote h1 h2 h3 h4".split())
ATTRS = {"style", "class", "dir", "lang", "id", "href", "target", "rel", "color"}
PLAIN_STYLE = re.compile(
    r"border[a-z-]*:.*|(font-weight|font-style|text-align|break-inside|font-variant-(ligatures|numeric|east-asian|alternates)):.*"
    r"|font-family:(?!.*(dings|symbol)).*|line-height:(normal|[1-3](\.\d+)?|(1\d|[2-9]\d)(\.\d+)?(px|pt)|1\d\d(\.\d+)?%)"
    r"|font-size:([6-9]|[1-9]\d)(\.\d+)?(px|pt)|font-size:(small|medium|large|inherit)|text-decoration:(none|underline)"
    r"|text-indent:0(px)?|direction:ltr|float:none|vertical-align:(top|middle|baseline)|background(-color)?:(white|#fff|#ffffff|none|transparent)")
SPACING = re.compile(r"(margin|padding)[a-z-]*:(?!.*\d{3})[^-(]*")


def readable(color):
    """Dark enough to be seen on white."""
    c = re.sub(r"\s", "", color).lower()
    if c in ("black", "blue", "inherit", "windowtext"):
        return True
    m = re.fullmatch(r"rgb\((\d+),(\d+),(\d+)\)", c)
    rgb = [int(x) for x in m.groups()] if m else None
    if re.fullmatch(r"#([0-9a-f]{3}|[0-9a-f]{6})", c):
        h = c[1:] if len(c) == 7 else "".join(x * 2 for x in c[1:])
        rgb = [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    return bool(rgb) and 0.3 * rgb[0] + 0.6 * rgb[1] + 0.1 * rgb[2] <= 150


def plain_style(style, inline):
    rules = [re.sub(r"\s", "", r).lower() for r in style.split(";") if r.strip()]
    return all(readable(r[6:]) if r.startswith("color:") else PLAIN_STYLE.fullmatch(r) or (SPACING.fullmatch(r) and not inline) for r in rules)


class _Text(HTMLParser):
    """HTML to text that hides nothing: link targets are printed, hidden elements too. `odd` = can't be shown faithfully."""
    def __init__(self):
        super().__init__()
        self.out, self.skip, self.href, self.start, self.lists, self.pre, self.odd = [], 0, None, 0, [], 0, False
        self.hrefs, self.tag, self.after_link = [], "", False

    def newline(self, soft):
        """Soft: only if the text isn't already on a new line."""
        self.after_link = False
        if not (soft and "".join(self.out[-4:]).rstrip(" ").endswith("\n")):
            self.out.append("\n")

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag not in KNOWN or len(a) != len(attrs) or not ATTRS.issuperset(a) or not plain_style(a.get("style") or "", tag in INLINE) \
                or (a.get("dir") or "ltr") not in ("ltr", "auto") or not readable(a.get("color") or "black"):
            self.odd = True
        self.tag = tag
        self.pre += tag == "pre"
        if tag == "body":
            self.skip = 0  # HTML lets </head> be left out
        if tag in ("style", "script", "head"):
            self.skip += 1
        elif tag in ("td", "th"):
            self.out.append(" | ")
        elif tag in ("br", "p", "div", "li", "tr", "blockquote", "pre", "hr", "h1", "h2", "h3", "h4"):
            mark = ""
            if tag == "li":
                mark = "- "
                if self.lists and self.lists[-1] is not None:
                    self.lists[-1] += 1
                    mark = "%d. " % self.lists[-1]
            self.newline(soft=tag in ("div", "li", "tr"))
            self.out.append(mark)
        elif tag in ("ol", "ul"):
            self.lists.append(None if tag == "ul" else 0)
        elif tag == "a":
            self.end_link()
            self.href, self.start = a.get("href") or "", len(self.out)
            self.hrefs.append(self.href)
        elif tag == "img":
            self.out.append("[image %s]" % (a.get("alt") or a.get("src") or "")[:80])

    def handle_endtag(self, tag):
        self.odd = self.odd or tag not in KNOWN or tag == "br"  # browsers act on some stray closing tags
        self.pre -= tag == "pre" and self.pre > 0
        self.tag = ""
        if tag in ("style", "script", "head"):
            self.skip = max(0, self.skip - 1)
        elif tag in ("p", "ul", "ol", "table", "div", "li", "tr", "blockquote", "pre", "h1", "h2", "h3", "h4"):
            self.newline(soft=tag in ("div", "li", "tr"))
            if tag in ("ul", "ol") and self.lists:
                self.lists.pop()
        elif tag == "a":
            self.end_link()

    def end_link(self):
        if self.href is not None and self.href.removeprefix("mailto:") != "".join(self.out[self.start:]).strip():
            self.out.append(" <%s>" % self.href)
            self.after_link = True
        self.href = None

    def odd_markup(self, *_):
        self.odd = True  # e.g. comments: Outlook shows some of them
    handle_comment = handle_pi = unknown_decl = odd_markup

    def handle_data(self, data):
        if self.skip and data.strip() and self.tag != "title":
            self.odd = True  # text in <head>: mail apps may show it
        if self.after_link and data:
            self.odd = self.odd or not re.match(r"[\s.,;:!?)\]]", data)  # the printed link would split what the reader sees as one word
            self.after_link = False
        if not self.skip:
            self.out.append(data if self.pre else re.sub(r"\s+", " ", data))


def html_text(html):
    """(text, True when the text is everything the reader would see, link targets as written)"""
    p = _Text()
    p.feed(html)
    p.close()
    p.end_link()
    lines = [ln.strip() for ln in "".join(p.out).split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip(), not (p.odd or p.skip), p.hrefs


URL = r"https?://[^\s<>\"']*[^\s<>\"'.,;:!?)\]]"
BIDI = re.compile("[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def matches(text, plain):
    """The plain-text version has the same words and links in the same order, or the same words without the link targets.
    Only the bullet character, *emphasis* and the brackets around a link may differ."""
    def words(s):
        s = re.sub(r"(?m)^[ \t]*[-*•–][ \t]+", "• ", s)
        s = re.sub(r"(?<!\S)(\*{1,2}|__?)(\S(?:[^\n]*?\S)?)\1(?=[\s.,;:!?]|$)", r"\2", s)
        return re.sub(r"[<(\[]?(%s)[>)\]]?" % URL, r" \1 ", s).split()
    return any(words(t) == words(plain) and re.findall(URL, t) == re.findall(URL, plain)
               for t in (text, re.sub(r" ?<%s>" % URL, "", text)))


def read_draft(draft_id, gog=gog):
    """What the recipient would get, plus a fingerprint that changes whenever any of it does."""
    return dict(parse(gog("drafts", "get", draft_id)["draft"]["message"]), id=draft_id)


def plain_layout(p):
    """One text and/or one HTML version, then attachments. Any other nesting can look different from one mail app to the next."""
    kind, parts = p.get("mimeType"), p.get("parts") or []
    if kind == "multipart/mixed" and parts:
        for f in parts[1:]:
            how = [h.get("value", "") for h in f.get("headers", []) if h["name"].lower() == "content-disposition"]
            if not f.get("filename") or f.get("parts") or len(how) != 1 or not how[0].lower().startswith("attachment"):
                return False
        p, kind, parts = parts[0], parts[0].get("mimeType"), parts[0].get("parts") or []
    if kind == "multipart/alternative":
        return [q.get("mimeType") for q in parts] in (["text/plain", "text/html"], ["text/html"], ["text/plain"]) and not any(q.get("filename") for q in parts)
    return kind in ("text/plain", "text/html") and not p.get("filename")


def parse(m):
    headers, raw, bodies, files, missing = {}, [], {}, [], []
    for h in m["payload"].get("headers", []):
        headers.setdefault(h["name"].lower(), []).append(h.get("value", ""))

    def walk(p):
        body = p.get("body", {})
        inline = p.get("mimeType") in ("text/plain", "text/html") and not body.get("attachmentId")
        if not (p.get("filename") or p.get("parts") or inline):
            missing.append(p)  # nothing on the card would show this part (or Gmail left a big body out)
        if p.get("filename") or body.get("attachmentId"):
            files.append((p.get("filename") or p.get("mimeType"), body.get("size") or 0, p.get("mimeType")))
        elif inline and not body.get("data"):
            missing.append(p)  # an empty version: some mail apps would show a blank email
        elif body.get("data"):
            kind = [h["value"] for h in p.get("headers", []) if h["name"].lower() == "content-type"]
            raw.append((p.get("mimeType"), kind, body["data"]))
            data = base64.urlsafe_b64decode(body["data"] + "=" * (-len(body["data"]) % 4))
            charset = re.search(r"charset=[\"']?([\w-]+)", " ".join(kind), re.I)
            text = data.decode("utf-8", "replace")
            if "\ufffd" in text or re.search("flowed|delsp", " ".join(kind), re.I) or (charset and charset.group(1).lower() not in ("utf-8", "us-ascii")):
                missing.append(p)
            bodies.setdefault(p.get("mimeType"), []).append(text)
        for q in p.get("parts", []):
            walk(q)
    walk(m["payload"])
    shown = {h: ", ".join(headers.get(h.lower(), [])) for h in SHOWN}
    seen = [shown, headers.get("in-reply-to"), raw, files, [(p.get("mimeType"), p.get("body", {}).get("size")) for p in missing]]
    html, plain = "\n".join(bodies.get("text/html", [])), "\n".join(bodies.get("text/plain", []))
    text, whole, hrefs = html_text(html) if html else (plain.strip(), True, [])

    def digest(x):
        return hashlib.sha256(json.dumps(x, sort_keys=True).encode()).hexdigest()
    return dict(shown, message_id=m["id"], thread=m.get("threadId"), labels=m.get("labelIds", []),
                at=int(m["internalDate"]) / 1000, text=text, whole=whole and not missing and plain_layout(m["payload"]) and not BIDI.search(json.dumps([shown, files, text, hrefs], ensure_ascii=False) + html + plain),
                files=files,
                urls=hrefs + re.findall(URL, text + "\n" + plain),
                same=not (html and plain) or matches(text, plain), content=digest(seen),
                # A file's bytes aren't read, so with files any re-save counts as a change (it gets a new message id).
                fp=digest([seen, m.get("threadId"), m["id"] if files else None]))


def load(folder=FOLDER):
    f = folder / "ledger.jsonl"
    return [json.loads(ln) for ln in f.read_text().split("\n") if ln] if f.exists() else []  # a damaged line raises: no send


def states(events):
    """card -> its last event; a failed read doesn't use up the card, and a draft missing from the list (or found again) doesn't either."""
    return {e["card"]: e["event"] for e in events if e["event"] not in ("failed", "missing", "found")}


def marks(events):
    """card -> "missing" or "found", whichever came last."""
    return {e["card"]: e["event"] for e in events if e["event"] in ("missing", "found")}


def unconfirmed(events, draft_id):
    """A send of this draft never confirmed, so no card may send it again, whatever it says now."""
    now = states(events)
    return any(now[e["card"]] in ("sending", "unknown") for e in events if e["event"] == "carded" and e["draft"] == draft_id)


def log(folder, event, card, **more):
    folder.mkdir(mode=0o700, exist_ok=True)
    with open(folder / "ledger.jsonl", "a", opener=lambda p, fl: os.open(p, fl, 0o600)) as f:
        f.write(json.dumps(dict(ts=int(time.time()), event=event, card=card, **more), ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


@contextlib.contextmanager
def locked(folder, name="lock"):
    folder.mkdir(mode=0o700, exist_ok=True)
    with open(folder / name, "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def is_on(folder=FOLDER):
    """Auto-send (scripts/auto_send.py)."""
    f = folder / "auto.json"
    return f.exists() and json.loads(f.read_text()).get("on") is True


def switch(on, folder=FOLDER, **levels):
    """Set auto-send on or off (None keeps it), and any levels given; the other levels stay.
    Off also takes every level 3 back to 2: each grant is withdrawn, so turning on again needs a new tap per kind."""
    f = folder / "auto.json"
    # Its own lock, not the ledger's: act() calls this, and a second flock on the same lock in one process would hang.
    with locked(folder, "auto.lock"):
        old = _settings(f)
        new = {"on": old.get("on") is True if on is None else on}
        if "levels" in old or levels:
            new["levels"] = dict(old["levels"] if isinstance(old.get("levels"), dict) else {}, **levels)
            if on is False:
                new["levels"] = {k: 2 if v == 3 else v for k, v in new["levels"].items()}
        was = old["levels"] if isinstance(old.get("levels"), dict) else {}
        lowered = on is False or any(was.get(k) == 3 and v != 3 for k, v in new.get("levels", {}).items())
        off_at = int(time.time()) if lowered else old.get("off_at")
        if off_at:
            new["off_at"] = off_at  # draft_cards.ask waits a week from here before asking again
        tmp = folder / "auto.json.tmp"
        tmp.write_text(json.dumps(new))
        os.replace(tmp, f)  # readers never see half a file


def _settings(f):
    try:
        old = json.loads(f.read_text())
        return old if isinstance(old, dict) else {}
    except (OSError, ValueError):
        return {}  # "off" must always work


def zone():
    try:
        return ZoneInfo((HOME / ".claude/user-timezone").read_text().strip())
    except (OSError, ValueError, KeyError):
        return ZoneInfo("Etc/GMT+7")


def tap(card, action, by, chat, msg, gog=gog, conf=None, folder=FOLDER):
    """status: sent | declined | edited | gone | unknown | refused | retry. Only the last two leave the card as it was."""
    conf = conf or json.loads(CONF.read_text())
    with locked(folder):
        made = next((e for e in load(folder) if e["card"] == card and e["event"] == "carded"), None)
    if not made or action not in ("go", "no") or not by or by != conf["owner"] or chat != made["chat"] \
            or chat not in (conf["ea"], conf["cos"]) or not msg or msg != made.get("msg"):
        return {"status": "refused", "text": "Not sent: this button isn't valid here."}
    return act(card, made, action, gog, folder)


def act(card, made, action, gog, folder, auto=False):
    """Do what a checked tap asked. `auto` = no tap: the cancel window ran out and auto_send.py's rules still hold."""
    tag = {"auto": True} if auto else {}

    def record(event, **more):
        with locked(folder):
            log(folder, event, card, **tag, **more)
    # One tap at a time per draft, so a slow Gmail call never holds up another draft.
    with locked(folder, "draft-%s.lock" % re.sub(r"[^\w-]", "", made["draft"])):
        with locked(folder):
            events = load(folder)
        what = "\nTo: %s\nSubject: %s" % (made["to"], made["subject"])

        def end(status, text=None, **more):
            record(status, **more)
            return {"status": status, "text": (text or FINAL[status]) + what}
        now = states(events)
        last = now[card]
        if last == "carded" and unconfirmed(events, made["draft"]):
            last = "unknown"
        if last in FINAL:
            return {"status": "unknown" if last == "sending" else last, "text": FINAL[last] + what, "again": True}
        if action == "no" and made.get("auto_at"):
            switch(False, folder)
            return end("declined", "Cancelled. It stays in Drafts, and auto-send is now off.")
        if made["draft"] == QUESTION and made.get("kind"):  # his tap is the only way a level goes up
            import auto_send
            # A "no" is stored too, so an older "on" without levels can't auto-send the kind he declined.
            switch(True if action == "go" else None, folder, **{made["kind"]: 3 if action == "go" else min(auto_send.level(made["kind"], folder), 2)})
            record("answered", answer=action)
            return {"status": "answered", "text": "Auto-send for %s drafts is %s." % (made["kind"], "on. Say “auto-send off” any time" if action == "go" else "still off")}
        if made["draft"] == QUESTION:
            switch(action == "go", folder)
            record("answered")
            return {"status": "answered", "text": "Auto-send is %s." % ("on. Say “auto-send off” any time" if action == "go" else "off")}
        if action == "no":
            return end("declined")
        import auto_send  # here, not at the top: auto_send imports this file

        def below(kind):  # not final: raising the level makes this button work again
            return {"status": "refused", "text": "Not sent: %s emails are set below level 2, so they need Gmail for now." % kind.replace("_", " ") + what}
        if made.get("kind") and auto_send.level(made["kind"], folder) < 2:
            return below(made["kind"])
        try:
            d = read_draft(made["draft"], gog)
        except Gone:
            return end("gone")
        except Exception as e:
            record("failed", error=str(e)[:300])
            return {"status": "retry", "text": "Not sent: I couldn't read the draft (%s). Tap Send to try again." % str(e)[:120]}
        if d["fp"] != made["fp"] or not (made.get("sendable") and d["whole"] and d["same"]):
            return end("edited")
        if not made.get("kind"):  # a card from before kinds: classify what would go out now (unreadable is first_contact)
            kind = auto_send.kind_of(d, {}, gog)
            if auto_send.level(kind, folder) < 2:
                return below(kind)
        if auto and not auto_send.granted(made.get("kind"), folder):  # withdrawn during the wait or since the last check
            return end("held")
        record("sending")
        try:
            sent = gog("drafts", "send", made["draft"])["messageId"]
            m = parse(gog("get", sent)["message"])
            if "SENT" not in m["labels"] or "DRAFT" in m["labels"]:
                raise RuntimeError("Gmail does not show it in Sent")
        except Exception as e:
            if auto:
                switch(False, folder)
            return end("unknown", "%s (%s)" % (FINAL["unknown"], str(e)[:120]), error=str(e)[:300])
        # Gmail sends by draft id, so an edit in the second between check and send can't be blocked, only caught here.
        match = m["content"] == d["content"]
        if auto and not match:
            switch(False, folder)
        note = "\n⚠️ What went out differs from the card. Check it in Gmail's Sent folder." if not match else \
            " (the files weren't re-checked)" if d["files"] else ""
        return end("sent", "✅ Sent %s%s" % (datetime.now(zone()).strftime("%H:%M"), note),
                   message_id=sent, match=match)


def status(folder=FOLDER):
    last = states(load(folder))
    return {s: list(last.values()).count(s) for s in sorted(set(last.values()))}


if __name__ == "__main__":
    if sys.argv[1:] == ["--status"]:
        print(json.dumps(status()))
    elif len(sys.argv) == 9 and sys.argv[3::2] == ["--by", "--chat", "--msg"]:
        result = tap(sys.argv[2], sys.argv[1], sys.argv[4], sys.argv[6], sys.argv[8])
        print(json.dumps(result), flush=True)
        if result["status"] == "edited":  # post the fresh card now, without holding up this answer
            made = next(e for e in load() if e["card"] == sys.argv[2])
            subprocess.Popen([sys.executable, str(Path(__file__).with_name("draft_cards.py")), "--only", made["draft"]],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    else:
        raise SystemExit(__doc__)
