#!/usr/bin/env python3
"""
LifeOS Briefing Delivery — routes a generated briefing to Gmail and/or Twilio voice call.

Usage:
    python3 deliver_briefing.py --gmail              # stdin → email
    python3 deliver_briefing.py --twilio             # stdin → Twilio TTS call
    python3 deliver_briefing.py --all                # stdin → email + call
    python3 deliver_briefing.py --file brief.md --all
    python3 deliver_briefing.py --dry-run --all      # preview without sending

Environment (.env):
    GMAIL_FROM           Sending address (required for --gmail)
    GMAIL_TO             Recipient (default: same as FROM)
    GMAIL_APP_PASSWORD   Gmail App Password (not your account password)
    TWILIO_ACCOUNT_SID   Twilio account SID
    TWILIO_AUTH_TOKEN    Twilio auth token
    TWILIO_FROM          E.164 Twilio number, e.g. +12223334444
    TWILIO_TO            E.164 destination number, e.g. +16045551234
"""

import argparse
import os
import re
import smtplib
import sys
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).parent
load_dotenv(PROJECT_ROOT / ".env")


# ── Voice text conversion ──────────────────────────────────────────────────────

# Covers most common emoji ranges + the specific ones used in briefings
_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"   # Misc symbols, pictographs, emoticons
    "\u2600-\u27BF"           # Misc symbols, dingbats
    "\u2300-\u23FF"           # Misc technical
    "⚡↳🧬🎯📌📅🏹🍽️"
    "]+",
    flags=re.UNICODE,
)

# Section header mapping — known briefing sections → spoken labels
_SECTION_MAP = {
    "OPERATOR BRIEFING": None,           # handled separately
    "IDENTITY": "Identity.",
    "THE ONE THING": "The One Thing.",
    "SUPPORT TASKS": "Support tasks.",
    "GOALS IN PLAY": "Goals in play.",
    "TODAY'S COMMITMENTS": "Today's schedule.",
    "OPERATOR NOTE": "Operator note.",
    "MEAL PROTOCOL": "Meal protocol.",
}


def to_voice_text(markdown: str, max_chars: int = 3500) -> str:
    """
    Convert briefing markdown to clean, voice-friendly plain text for TTS.

    Strips: emoji, markdown headers, bold/italic/code, bullets, special chars.
    Converts: section headers → spoken labels, ↳ → dash.
    Truncates at max_chars with a clean sentence boundary.
    """
    lines = markdown.splitlines()
    out: list[str] = []

    for raw in lines:
        line = raw.strip()
        if not line:
            continue

        # Remove emoji
        line = _EMOJI_RE.sub("", line).strip()
        if not line:
            continue

        # Briefing header line (⚡ OPERATOR BRIEFING — Thursday, April 16)
        if "OPERATOR BRIEFING" in line.upper():
            date_part = re.sub(r".*OPERATOR BRIEFING\s*[—-]?\s*", "", line, flags=re.IGNORECASE).strip()
            out.append(f"Good morning. Operator briefing for {date_part}." if date_part else "Good morning. Operator briefing.")
            continue

        # Mode line: "Mode: RECOVERY — reason"
        if line.lower().startswith("mode:"):
            out.append(line.rstrip(".") + ".")
            continue

        # Markdown headers (#, ##, ###)
        header_match = re.match(r"^#{1,3}\s+(.+)$", line)
        if header_match:
            text = header_match.group(1).strip()
            text = _EMOJI_RE.sub("", text).strip()
            label = _SECTION_MAP.get(text.upper())
            if label is None and text.upper() in _SECTION_MAP:
                continue  # skip the main header
            out.append(label or f"{text}.")
            continue

        # All-caps section labels (e.g. "🎯 THE ONE THING")
        caps_match = re.match(r"^[^A-Za-z]*([A-Z][A-Z '\-]+[A-Z])$", line)
        if caps_match:
            label_text = caps_match.group(1).strip()
            label = _SECTION_MAP.get(label_text)
            if label:
                out.append(label)
            else:
                out.append(label_text.title() + ".")
            continue

        # Bullet points: strip leading "- " or "* "
        if re.match(r"^[-*]\s", line):
            line = line[2:].strip()

        # Strip markdown formatting
        line = re.sub(r"\*\*(.+?)\*\*", r"\1", line)     # **bold**
        line = re.sub(r"\*(.+?)\*", r"\1", line)          # *italic*
        line = re.sub(r"`(.+?)`", r"\1", line)            # `code`
        line = re.sub(r"\[(.+?)\]\(.+?\)", r"\1", line)   # [link](url)
        line = re.sub(r"_{2}(.+?)_{2}", r"\1", line)      # __bold__

        # Replace special chars
        line = line.replace("↳", " —")
        line = line.replace("→", " to ")
        line = line.replace("·", ",")

        line = line.strip()
        if line:
            out.append(line)

    # Join into a single voice script
    text = "  ".join(out)
    text = re.sub(r"\s{3,}", "  ", text)

    # Truncate cleanly at a sentence boundary
    if len(text) > max_chars:
        truncated = text[:max_chars]
        last_period = truncated.rfind(".")
        if last_period > max_chars * 0.7:
            truncated = truncated[: last_period + 1]
        text = truncated + "  End of briefing."

    return text.strip()


# ── Gmail delivery ─────────────────────────────────────────────────────────────

def send_gmail(briefing_md: str, dry_run: bool = False) -> None:
    """Send the briefing as an email via Gmail SMTP (App Password auth)."""
    from_addr = os.getenv("GMAIL_FROM", "")
    to_addr = os.getenv("GMAIL_TO", from_addr)
    app_password = os.getenv("GMAIL_APP_PASSWORD", "")
    today = datetime.now().strftime("%A, %B %-d")

    # HTML version — monospace pre-wrapped for clean briefing rendering
    html_body = (
        "<html><body>"
        "<pre style='font-family:\"SF Mono\",\"Menlo\",monospace;"
        "font-size:14px;line-height:1.6;max-width:680px;"
        "white-space:pre-wrap;word-wrap:break-word'>"
        f"{briefing_md}"
        "</pre></body></html>"
    )

    msg = EmailMessage()
    msg["Subject"] = f"⚡ Operator Briefing — {today}"
    msg["From"] = from_addr
    msg["To"] = to_addr
    msg.set_content(briefing_md)         # plain text fallback
    msg.add_alternative(html_body, subtype="html")

    if dry_run:
        print(f"[DRY RUN] Gmail → {to_addr}  |  Subject: {msg['Subject']}")
        print(f"          Preview: {briefing_md[:120].strip()}...")
        return

    if not from_addr:
        raise ValueError("GMAIL_FROM not set in .env")
    if not app_password:
        raise ValueError(
            "GMAIL_APP_PASSWORD not set in .env\n"
            "Get one at: https://myaccount.google.com/apppasswords"
        )

    with smtplib.SMTP_SSL("smtp.gmail.com", 465) as smtp:
        smtp.login(from_addr, app_password)
        smtp.send_message(msg)

    print(f"✅  Gmail sent → {to_addr}")


# ── Twilio voice call ──────────────────────────────────────────────────────────

def make_twilio_call(briefing_md: str, dry_run: bool = False) -> None:
    """
    Initiate a Twilio voice call that reads the briefing via TTS.

    Uses Amazon Polly Matthew voice (natural, clear). Passes TwiML inline
    so no external server is needed.
    """
    account_sid = os.getenv("TWILIO_ACCOUNT_SID", "")
    auth_token = os.getenv("TWILIO_AUTH_TOKEN", "")
    from_number = os.getenv("TWILIO_FROM", "")
    to_number = os.getenv("TWILIO_TO", "")

    voice_text = to_voice_text(briefing_md)

    # Escape XML special characters for TwiML safety
    voice_escaped = (
        voice_text
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
        .replace("'", "&apos;")
    )

    twiml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        "<Response>\n"
        '  <Pause length="1"/>\n'
        f'  <Say voice="Polly.Matthew" language="en-US">{voice_escaped}</Say>\n'
        '  <Pause length="1"/>\n'
        "</Response>"
    )

    if dry_run:
        print(f"[DRY RUN] Twilio call: {from_number} → {to_number}")
        print(f"          Voice text ({len(voice_text)} chars):")
        print(f"          {voice_text[:300]}...")
        return

    if not all([account_sid, auth_token, from_number, to_number]):
        missing = [
            k for k, v in {
                "TWILIO_ACCOUNT_SID": account_sid,
                "TWILIO_AUTH_TOKEN": auth_token,
                "TWILIO_FROM": from_number,
                "TWILIO_TO": to_number,
            }.items() if not v
        ]
        raise ValueError(f"Missing Twilio credentials in .env: {', '.join(missing)}")

    from twilio.rest import Client  # noqa: PLC0415
    client = Client(account_sid, auth_token)
    call = client.calls.create(
        to=to_number,
        from_=from_number,
        twiml=twiml,
    )
    print(f"✅  Twilio call initiated → {to_number}  (SID: {call.sid})")


# ── Briefing file write ────────────────────────────────────────────────────────

def save_briefing(briefing_md: str, path: Path = Path("/tmp/lifeos-briefing.md")) -> None:
    """Write briefing to a temp file so other processes can read it."""
    path.write_text(briefing_md, encoding="utf-8")
    print(f"📄  Briefing saved → {path}")


# ── CLI entry point ────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="Deliver a LifeOS briefing to Gmail and/or Twilio voice call.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    parser.add_argument("--gmail",   action="store_true", help="Send briefing via Gmail")
    parser.add_argument("--twilio",  action="store_true", help="Initiate Twilio TTS voice call")
    parser.add_argument("--all",     action="store_true", help="Send via all channels (Gmail + Twilio)")
    parser.add_argument("--save",    action="store_true", help="Also save briefing to /tmp/lifeos-briefing.md")
    parser.add_argument("--file",    type=Path,           help="Read briefing from file (default: stdin)")
    parser.add_argument("--dry-run", action="store_true", help="Preview output without sending anything")
    args = parser.parse_args()

    if not any([args.gmail, args.twilio, args.all]):
        parser.error("Specify at least one delivery channel: --gmail, --twilio, or --all")

    # Read briefing content
    if args.file:
        if not args.file.exists():
            print(f"Error: file not found: {args.file}", file=sys.stderr)
            sys.exit(1)
        briefing = args.file.read_text(encoding="utf-8")
    elif not sys.stdin.isatty():
        briefing = sys.stdin.read()
    else:
        print("Error: pipe briefing text via stdin or pass --file <path>", file=sys.stderr)
        sys.exit(1)

    if not briefing.strip():
        print("Error: briefing text is empty", file=sys.stderr)
        sys.exit(1)

    # Optional save
    if args.save or args.all:
        save_briefing(briefing)

    send_email = args.gmail or args.all
    send_call  = args.twilio or args.all
    errors     = []

    if send_email:
        try:
            send_gmail(briefing, dry_run=args.dry_run)
        except Exception as exc:
            errors.append(f"Gmail: {exc}")
            print(f"❌  Gmail failed: {exc}", file=sys.stderr)

    if send_call:
        try:
            make_twilio_call(briefing, dry_run=args.dry_run)
        except Exception as exc:
            errors.append(f"Twilio: {exc}")
            print(f"❌  Twilio failed: {exc}", file=sys.stderr)

    if errors:
        sys.exit(1)


if __name__ == "__main__":
    main()
