#!/usr/bin/env python3
"""Telegram "Do" buttons under a brief or wrap (spec/SPEC-claude-surface.md, Telegram addition).

Reads today's archive with desk_mcp's parser, and posts one message to the archive's chat with
a button per open item in the actionable sections. A tap reaches the chat's agent as
`callback_data: do <key>`, which its reply rules treat as "do <key>".

    python3 scripts/desk_buttons.py ea-brief            # send
    python3 scripts/desk_buttons.py ea-wrap --dry-run   # print what would be sent
"""
import json
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from desk_mcp import TZ, done_keys, parse_archive  # noqa: E402

HOME = Path.home()
OPENCLAW = str(HOME / ".local/bin/openclaw")
LIMIT = 62  # Telegram's 64-byte callback_data minus OpenClaw's 2
WORDS = 10  # "number. Verb who/what, what it is about"; was 5, too terse to recognise (2026-12-29)
# Chat ids stay out of this public repo: {"ea": "<telegram chat id>", "cos": "..."}, gitignored.
CHATS = Path(__file__).resolve().parent.parent / "config/desk_chats.local.json"
DESKS = {  # sections: the slugs that get buttons
    "ea": {"name": "EA", "folder": HOME / ".openclaw/workspace-ea/memory", "log": "ea-actions.md",
           "sections": ("decisions", "open-loops", "tomorrow-s-to-do")},
    "cos": {"name": "Chief of Staff", "folder": HOME / ".openclaw/workspace-cos/memory", "log": "cos-actions.md",
            "sections": ("needs-you", "slipping", "follow-ups-owed", "blocked")},
}


def chat_for(agent, path=CHATS):
    try:
        return json.loads(path.read_text())[agent]
    except (OSError, ValueError, KeyError) as e:
        raise SystemExit("no chat id for %r in %s (%s)" % (agent, path, e))


def written_labels(text):
    """`button <section>-<n>: Verb item context` lines from the run notes below the first `---`."""
    notes = text.partition("\n---\n")[2]
    return {m.group(1): m.group(2) for m in re.finditer(r"^button ([a-z0-9-]+-\d+):[ \t]*(\S.*)$", notes, re.M)}


ORPHANS = frozenset("a an the on in at to of for from by with and or but as if so is are was be your his her my "
                    "our their its that this these those about into onto over under than then".split())


def trim_orphans(label):
    """Drop trailing connector words a word cap can leave dangling ("Review Tap Send on the" -> "Review Tap Send")."""
    words = label.split()
    while len(words) > 2 and words[-1].lower().strip(".,:;") in ORPHANS:
        words.pop()
    return " ".join(words)


def find_label(labels, slug, n):
    """The writer's label for section `slug`, item `n`. Also takes a shortened section name, so
    `button to-do-3` fills `tomorrow-s-to-do-3` instead of falling back to the item's opening words."""
    if "%s-%d" % (slug, n) in labels:
        return labels["%s-%d" % (slug, n)]
    for key, label in labels.items():
        prefix, _, num = key.rpartition("-")
        if num == str(n) and prefix and slug.endswith("-" + prefix):
            return label
    return None


def describe(item_text, written=None):
    """WORDS words at most, verb first: the writer's label, else "Review" + the item's opening words."""
    if not written:
        t = re.sub(r"\[\(source\)\]\([^)]*\)|\[([^\]]*)\]\([^)]*\)", r"\1", item_text)
        t = re.sub(r"^[^\w$#(]+", "", re.sub(r"[*_`]", "", t))
        written = "Review " + re.split(r"[:.;,→—]\s|\s\(|[:.;]$", t)[0]
    return trim_orphans(" ".join(written.split()[:WORDS])).rstrip(".,:;")


def send_message(chat, text, presentation, silent=True):
    cmd = [OPENCLAW, "message", "send", "--channel", "telegram", "--target", chat, "--message", text, "--json"] + ["--silent"] * silent
    if presentation.get("blocks"):
        cmd += ["--presentation", json.dumps(presentation, ensure_ascii=False)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise SystemExit("send failed (exit %d): %s" % (r.returncode, (r.stderr or r.stdout).strip()[-300:]))
    m = re.search(r'"messageId":\s*"?(\d+)', r.stdout)
    return m and m.group(1)


def run(stem, now=None, desk=None, dry=False, send=send_message, split=False):
    agent = stem.split("-")[0]
    desk = desk or dict(DESKS[agent], chat=chat_for(agent))
    day = (now or datetime.now(timezone.utc)).astimezone(TZ).strftime("%Y-%m-%d")
    name = "%s-%s" % (stem, day)
    f = desk["folder"] / (name + ".md")
    if not f.exists():
        return "no archive %s" % f.name
    log = desk["folder"] / desk["log"]
    done = done_keys(log.read_text()) if log.exists() else set()
    archive = f.read_text()
    labels = written_labels(archive)
    btns = []
    for sec in parse_archive(archive, name):
        for i in sec["items"] if sec["slug"] in desk["sections"] else ():
            value = "do " + i["key"]
            if i["key"] not in done and len(value.encode()) <= LIMIT:
                label = describe(i["text"], find_label(labels, sec["slug"], i["n"]))
                btns.append({"label": "%d. %s" % (len(btns) + 1, label), "value": value})
    if not btns:
        return "nothing open"
    # one block per button: Telegram packs three to a row within a block, which cuts the labels off
    pres = {"blocks": [{"type": "buttons", "buttons": [b]} for b in btns]}
    text = "Tap to act on %s %s %s:" % ("this morning's" if stem.endswith("brief") else "this afternoon's",
                                         desk["name"], "brief" if stem.endswith("brief") else "wrap")
    if dry:
        return json.dumps({"chat": desk["chat"], "text": text, "presentation": pres}, ensure_ascii=False, indent=1)
    if split:
        # Telegram/OpenClaw clears the whole keyboard when any button on a message is tapped (the
        # "reusable" flag did not stop it, 2026-12-14). One message per button keeps each tap independent.
        send(desk["chat"], text, {"blocks": []})
        for b in btns:
            send(desk["chat"], b["label"], {"blocks": [{"type": "buttons", "buttons": [{"label": "Do this", "value": b["value"]}]}]})
        return "sent %d single-button messages for %s" % (len(btns), name)
    send(desk["chat"], text, pres)
    return "sent %d buttons for %s" % (len(btns), name)


if __name__ == "__main__":
    print(run(sys.argv[1], dry="--dry-run" in sys.argv, split="--together" not in sys.argv))
