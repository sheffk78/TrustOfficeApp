"""Async IMAP client wrapper for the Leads email inbox module.

All blocking imaplib calls are offloaded to a thread pool via
``anyio.to_thread.run_sync`` so the FastAPI event loop is never blocked.

Credentials come exclusively from environment variables — never from the
request body or JWT.  This keeps the shared leads mailbox password out of
browser and logs.
"""
from __future__ import annotations

import email as email_module
import imaplib
import os
import re
from email.header import decode_header
from email.utils import getaddresses, parseaddr
from typing import Optional

import anyio.to_thread
import os as _os


# ---------------------------------------------------------------------------
# Config from env
# ---------------------------------------------------------------------------
IMAP_HOST: str = os.environ.get("MAIL_IMAP_HOST", "mail.agentictrust.app")
IMAP_PORT: int = int(os.environ.get("MAIL_IMAP_PORT", "993"))
IMAP_USER: str = os.environ.get("MAIL_IMAP_USER", "")
IMAP_PASS: str = os.environ.get("MAIL_IMAP_PASSWORD", "")


# ---------------------------------------------------------------------------
# Decoding / parsing helpers
# ---------------------------------------------------------------------------
def _decode_header_value(raw) -> str:
    """Decode a possibly RFC 2047-encoded header value to plain text."""
    if not raw:
        return ""
    try:
        parts = decode_header(str(raw))
    except Exception:
        return str(raw)
    out = []
    for payload, charset in parts:
        if isinstance(payload, bytes):
            out.append(payload.decode(charset or "utf-8", errors="replace"))
        else:
            out.append(str(payload))
    return " ".join(out)


def _parse_flags(flag_str: str) -> dict:
    up = [f.upper() for f in flag_str.split()]
    return {
        "seen": "\\SEEN" in up,
        "flagged": "\\FLAGGED" in up,
        "answered": "\\ANSWERED" in up,
        "deleted": "\\DELETED" in up,
        "draft": "\\DRAFT" in up,
        "recent": "\\RECENT" in up,
    }


def _snippet_from_body(body_text: str, max_len: int = 160) -> str:
    cleaned = body_text.replace("\r\n", " ").replace("\n", " ").strip()
    if len(cleaned) <= max_len:
        return cleaned
    return cleaned[:max_len].rsplit(" ", 1)[0] + "…"


def _literal_payloads(data) -> list[bytes]:
    """Collect literal (bytes) payloads from an imaplib fetch response."""
    out = []
    for item in data or []:
        if isinstance(item, tuple) and len(item) == 2:
            head, payload = item
            if isinstance(head, bytes) and isinstance(payload, (bytes, memoryview)):
                out.append(bytes(payload))
    return out


def _head(data) -> str:
    """Return the raw head text of the first fetch response item."""
    for item in data or []:
        if isinstance(item, tuple) and len(item) == 2 and isinstance(item[0], bytes):
            return item[0].decode(errors="replace")
    return ""


def _flags_from_head(data) -> dict:
    head = _head(data)
    m = re.search(r"FLAGS \(([^)]*)\)", head)
    return _parse_flags(m.group(1) if m else "")


# ---------------------------------------------------------------------------
# Connection
# ---------------------------------------------------------------------------
async def _conn():
    """Open + login + select INBOX in a worker thread, return raw conn."""

    def _open():
        conn = imaplib.IMAP4_SSL(IMAP_HOST, IMAP_PORT)
        conn.login(IMAP_USER, IMAP_PASS)
        conn.select("INBOX")
        return conn

    return await anyio.to_thread.run_sync(_open)


def _brief_from_parts(uid: bytes, flags: dict, header_bytes: bytes) -> dict:
    """Build an inbox/search row from a fetched raw header."""
    header_bytes = header_bytes or b""
    msg = None
    try:
        msg = email_module.message_from_bytes(header_bytes)
    except Exception:
        msg = None
    subject = _decode_header_value(msg.get("Subject")) if msg else ""
    from_addr = parseaddr(msg.get("From") or "")[1] if msg else ""
    date = msg.get("Date") if msg else None
    return {
        "uid": int(uid),
        "subject": subject,
        "from_addr": from_addr,
        "date": date,
        "snippet": "",
        "flags": flags,
    }


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
async def inbox_service(page: int = 1, per_page: int = 25, unread: bool = False):
    """Return a paginated list of inbox messages (UID-based)."""
    conn = await _conn()
    try:
        criteria = "UNSEEN" if unread else "ALL"
        typ, data = await anyio.to_thread.run_sync(conn.uid, "search", None, criteria)
        uids = data[0].split() if data and data[0] else []
        total = len(uids)

        start = (page - 1) * per_page
        page_uids = uids[start : start + per_page]

        messages = []
        for uid in page_uids:
            typ, fd = await anyio.to_thread.run_sync(
                conn.uid, "fetch", uid, "(FLAGS BODY.PEEK[HEADER])"
            )
            if typ != "OK":
                continue
            flags = _flags_from_head(fd)
            payloads = _literal_payloads(fd)
            header_bytes = payloads[0] if payloads else b""
            messages.append(_brief_from_parts(uid, flags, header_bytes))

        return {
            "messages": messages,
            "total": total,
            "page": page,
            "per_page": per_page,
            "unread": unread,
        }
    finally:
        try:
            await anyio.to_thread.run_sync(conn.logout)
        except Exception:
            pass


async def message_service(uid: int) -> dict:
    """Fetch a single message by UID, returning full detail. Marks \\Seen."""
    conn = await _conn()
    try:
        # Mark as seen (best-effort)
        try:
            await anyio.to_thread.run_sync(
                conn.uid, "store", str(uid), "+FLAGS", "\\Seen"
            )
        except Exception:
            pass

        typ, data = await anyio.to_thread.run_sync(
            conn.uid, "fetch", str(uid), "(FLAGS BODY.PEEK[])"
        )
        if typ != "OK" or not (data and isinstance(data[0], tuple)):
            raise ValueError(f"Message UID {uid} not found")

        flags = _flags_from_head(data)
        payloads = _literal_payloads(data)
        raw = payloads[0] if payloads else b""

        msg = email_module.message_from_bytes(raw) if raw else None
        if msg is None:
            raise ValueError(f"Message UID {uid} not found")

        subject = _decode_header_value(msg.get("Subject"))
        from_addr = parseaddr(msg.get("From") or "")[1]
        to_addrs = [addr for _, addr in getaddresses(msg.get_all("To", []) or [])]
        date = msg.get("Date")

        body_html = None
        body_text = None
        attachments = []

        if msg.is_multipart():
            for part in msg.walk():
                content_type = part.get_content_type()
                disposition = str(part.get_content_disposition() or "")
                if disposition.lower() == "attachment":
                    filename = _os.path.basename(part.get_filename() or "attachment")
                    payload = part.get_payload(decode=True) or b""
                    attachments.append({
                        "id": f"att-{uid}-{len(attachments)}",
                        "filename": filename,
                        "size": len(payload),
                        "content_type": content_type,
                    })
                elif content_type == "text/html" and body_html is None:
                    payload = part.get_payload(decode=True)
                    if payload:
                        cs = part.get_content_charset() or "utf-8"
                        body_html = payload.decode(cs, errors="replace").rstrip("\r\n")
                elif content_type == "text/plain" and body_text is None:
                    payload = part.get_payload(decode=True)
                    if payload:
                        cs = part.get_content_charset() or "utf-8"
                        body_text = payload.decode(cs, errors="replace").rstrip("\r\n")
        else:
            content_type = msg.get_content_type()
            payload = msg.get_payload(decode=True)
            if payload:
                cs = msg.get_content_charset() or "utf-8"
                text = payload.decode(cs, errors="replace")
                if content_type == "text/html":
                    body_html = text.rstrip("\r\n")
                else:
                    body_text = text.rstrip("\r\n")

        # Prefer text body for snippet generation
        snippet_source = body_text or body_html or ""
        snippet = _snippet_from_body(snippet_source) if snippet_source else ""

        return {
            "uid": uid,
            "subject": subject,
            "from_addr": from_addr,
            "to": to_addrs,
            "date": date,
            "body_html": body_html,
            "body_text": body_text,
            "snippet": snippet,
            "attachments": attachments,
            "flags": flags,
            "in_reply_to": msg.get("In-Reply-To"),
            "references": msg.get("References"),
            "message_id": msg.get("Message-ID"),
        }
    finally:
        try:
            await anyio.to_thread.run_sync(conn.logout)
        except Exception:
            pass


async def search_service(query: str) -> list[dict]:
    """Search inbox by subject or sender."""
    conn = await _conn()
    try:
        query = query.replace('"', '\\"')
        criteria = f'(OR (SUBJECT "{query}") (FROM "{query}"))'
        typ, data = await anyio.to_thread.run_sync(conn.uid, "search", None, criteria)
        uids = data[0].split() if data and data[0] else []

        results = []
        for uid in uids[:100]:
            typ, fd = await anyio.to_thread.run_sync(
                conn.uid, "fetch", uid, "(FLAGS BODY.PEEK[HEADER])"
            )
            if typ != "OK":
                continue
            flags = _flags_from_head(fd)
            payloads = _literal_payloads(fd)
            results.append(_brief_from_parts(uid, flags, payloads[0] if payloads else b""))
        return results
    finally:
        try:
            await anyio.to_thread.run_sync(conn.logout)
        except Exception:
            pass


async def mark_seen_service(uid: int) -> bool:
    """Mark a message as \\Seen. Returns True on success."""
    conn = await _conn()
    try:
        typ, _ = await anyio.to_thread.run_sync(
            conn.uid, "store", str(uid), "+FLAGS", "\\Seen"
        )
        return typ == "OK"
    finally:
        try:
            await anyio.to_thread.run_sync(conn.logout)
        except Exception:
            pass


async def attachment_service(uid: int, index: int) -> dict:
    """Return attachment metadata for a given message UID and index.

    The raw payload must be fetched separately (not stored in memory by
    message_service).  For now this returns metadata only; callers that need
    binary bytes can extend this to fetch the MIME part via IMAP.
    """
    msg_data = await message_service(uid)
    if index >= len(msg_data["attachments"]):
        raise ValueError("Attachment not found")
    return msg_data["attachments"][index]
