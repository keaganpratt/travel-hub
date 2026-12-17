"""Read newsletters from a dedicated inbox over IMAP (e.g. a Gmail you created just for this hub).

Secrets: INBOX_USER, INBOX_PASSWORD (a Gmail *app password*), optional INBOX_HOST (default imap.gmail.com).
Read-only: messages are fetched with BODY.PEEK so nothing is marked read, moved or deleted.
"""
from __future__ import annotations

import datetime as dt
import email
import hashlib
import imaplib
import os
import re
from email.header import decode_header, make_header
from email.utils import parseaddr, parsedate_to_datetime
from urllib.parse import quote

MAX_MESSAGES = 200


def _decode(value: str | None) -> str:
    try:
        return str(make_header(decode_header(value or "")))
    except Exception:
        return value or ""


def _body_text(msg: email.message.Message) -> str:
    plain, html = "", ""
    for part in msg.walk():
        ctype = part.get_content_type()
        if part.get_content_maintype() == "multipart" or part.get("Content-Disposition", "").startswith("attachment"):
            continue
        try:
            payload = part.get_payload(decode=True) or b""
            text = payload.decode(part.get_content_charset() or "utf-8", "replace")
        except Exception:
            continue
        if ctype == "text/plain" and not plain:
            plain = text
        elif ctype == "text/html" and not html:
            html = text
    if not plain and html:
        html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
        plain = re.sub(r"<[^>]+>", " ", html)
    return " ".join(plain.split())


def configured() -> bool:
    return bool(os.getenv("INBOX_USER") and os.getenv("INBOX_PASSWORD"))


def fetch(since: dt.date) -> list[dict]:
    """Newsletters received since `since`: [{id, subject, sender, date, text, link}]."""
    host = os.getenv("INBOX_HOST", "imap.gmail.com")
    user = os.environ["INBOX_USER"]
    box = imaplib.IMAP4_SSL(host)
    try:
        box.login(user, os.environ["INBOX_PASSWORD"])
        box.select("INBOX", readonly=True)
        _, data = box.search(None, "SINCE", since.strftime("%d-%b-%Y"))
        ids = (data[0] or b"").split()[-MAX_MESSAGES:]
        out = []
        for num in ids:
            _, parts = box.fetch(num, "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if not raw:
                continue
            msg = email.message_from_bytes(raw)
            mid = msg.get("Message-ID", "").strip()
            name, addr = parseaddr(_decode(msg.get("From")))
            try:
                date = parsedate_to_datetime(msg.get("Date")).date().isoformat()
            except Exception:
                date = since.isoformat()
            # No account in the link: data/deals.json may be public if the repo is.
            link = ("https://mail.google.com/mail/u/0/#search/"
                    + quote(f"rfc822msgid:{mid.strip('<>')}")) if mid else ""
            out.append({
                "id": hashlib.sha256((mid or f"{addr}{msg.get('Subject')}{date}").encode()).hexdigest()[:20],
                "subject": _decode(msg.get("Subject")),
                "sender": name or addr,
                "sender_addr": addr,
                "date": date,
                "text": _body_text(msg)[:4000],
                "link": link,
            })
        return out
    finally:
        try:
            box.logout()
        except Exception:
            pass
