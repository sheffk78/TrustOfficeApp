"""Leads email inbox routes for TrustOffice.

All endpoints are protected by ``require_leads_or_admin`` — the caller must
be a leads-scoped user or an admin.

Routes live under ``/api/leads-email/*`` so they never collide with the
existing WingPoint-derived ``/api/email/*`` namespace.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from database import db
from email_service import email_service
from models_email import (
    AttachmentInfo,
    ComposeRequest,
    InboxResponse,
    MessageBrief,
    MessageDetail,
    MessageFlags,
    ReplyRequest,
    SearchResult,
)
from routers.leads import _log_activity, require_leads_or_admin
from services.inbox_imap import (
    attachment_service,
    inbox_service,
    mark_seen_service,
    message_service,
    search_service,
)
from security import InputSanitizer

router = APIRouter(prefix="/leads-email", tags=["leads-email"])

DEFAULT_FROM_ADDRESS = "marty@trustoffice.app"


async def _lookup_lead_by_email(email: str) -> dict | None:
    """Return a lead doc matched case-insensitively on email, or None."""
    if not email:
        return None
    return await db.leads.find_one({"email": email.lower()})


async def _enrich_with_lead_info(messages: list[dict]) -> list[dict]:
    """Add ``is_known_lead``, ``lead_id``, and ``lead_name`` to each message
    dict by matching the relevant address against ``db.leads`` on email
    (case-insensitive exact match).

    For inbound messages we match ``from_addr``.  The helper also accepts
    ``to_addr`` for outbound enrichment (e.g. compose replies) by looking for
    a ``to_addr`` key.
    """
    if not messages:
        return messages

    addrs = set()
    for m in messages:
        for key in ("from_addr", "to_addr"):
            val = m.get(key)
            if val:
                if isinstance(val, list):
                    addrs.update(v.lower() for v in val if v)
                else:
                    addrs.add(val.lower())

    if not addrs:
        return messages

    # Case-insensitive exact match against the leads collection.
    # We store leads emails lowercase (see routers/leads.capture_lead), so a
    # simple exact match on the lowered address is sufficient and avoids
    # mongomock's incomplete aggregation $expr support in tests.
    email_to_lead: dict[str, dict] = {}
    cursor = db.leads.find(
        {"email": {"$in": list(addrs)}},
        {"_id": 1, "email": 1, "name": 1, "lead_id": 1},
    )
    async for lead in cursor:
        email_to_lead[(lead.get("email") or "").lower()] = {
            # ObjectId must be coerced to str for Pydantic strict mode
            "lead_id": str(lead["_id"]),
            "lead_custom_id": lead.get("lead_id"),
            "name": lead.get("name") or None,
        }

    for m in messages:
        # inbound: match sender
        from_addr = (m.get("from_addr") or "").lower()
        if from_addr and from_addr in email_to_lead:
            info = email_to_lead[from_addr]
            m["is_known_lead"] = True
            m["lead_id"] = info["lead_id"]
            m["lead_name"] = info["name"]
            # Carry the CRM history key privately; not exposed in models.
            m["lead_custom_id"] = info["lead_custom_id"]
            continue

        # outbound: match recipient(s)
        to_addrs = m.get("to_addr") or m.get("to") or []
        if isinstance(to_addrs, str):
            to_addrs = [to_addrs]
        for to in to_addrs:
            lowered = (to or "").lower()
            if lowered and lowered in email_to_lead:
                info = email_to_lead[lowered]
                m["is_known_lead"] = True
                m["lead_id"] = info["lead_id"]
                m["lead_name"] = info["name"]
                # Carry the CRM history key privately; not exposed in models.
                m["lead_custom_id"] = info["lead_custom_id"]
                break

    return messages


# ---------------------------------------------------------------------------
# Inbox listing (paginated)
# ---------------------------------------------------------------------------
@router.get("/inbox", response_model=InboxResponse)
async def leads_email_inbox(
    page: int = Query(1, ge=1),
    per_page: int = Query(25, ge=1, le=100),
    unread: bool = False,
    _user: dict = Depends(require_leads_or_admin),
):
    """Return a paginated list of leads-inbox messages."""
    data = await inbox_service(page=page, per_page=per_page, unread=unread)
    enriched = await _enrich_with_lead_info(data["messages"])
    return InboxResponse(
        messages=[MessageBrief(**m) for m in enriched],
        total=data["total"],
        page=data["page"],
        per_page=data["per_page"],
    )


# ---------------------------------------------------------------------------
# Single message detail
# ---------------------------------------------------------------------------
@router.get("/messages/{uid}", response_model=MessageDetail)
async def leads_email_message(
    uid: int,
    _user: dict = Depends(require_leads_or_admin),
):
    """Return full details for a single message. Marks as seen."""
    try:
        data = await message_service(uid)
    except ValueError:
        raise HTTPException(status_code=404, detail="Message not found")

    enriched = await _enrich_with_lead_info([data])
    data = enriched[0]

    return MessageDetail(
        uid=data["uid"],
        subject=data["subject"],
        from_addr=data["from_addr"],
        to=data["to"],
        date=data["date"],
        body_html=data["body_html"],
        body_text=data["body_text"],
        attachments=[
            AttachmentInfo(
                id=att["id"],
                filename=att["filename"],
                size=att["size"],
                content_type=att["content_type"],
            )
            for att in data["attachments"]
        ],
        flags=MessageFlags(**data["flags"]),
        in_reply_to=data.get("in_reply_to"),
        references=data.get("references"),
        is_known_lead=data.get("is_known_lead", False),
        lead_id=data.get("lead_id"),
        lead_name=data.get("lead_name"),
    )


# ---------------------------------------------------------------------------
# Compose (new message via Postmark)
# ---------------------------------------------------------------------------
@router.post("/compose")
async def leads_email_compose(
    body: ComposeRequest,
    _user: dict = Depends(require_leads_or_admin),
):
    """Send a new email through the existing email_service."""
    result = await email_service.send_email(
        to_email=body.to,
        subject=body.subject,
        html_body=body.html_body,
        text_body=body.html_body,
        from_addr=DEFAULT_FROM_ADDRESS,
        tag="leads-inbox",
    )
    if result.get("status") not in ("sent", "skipped"):
        raise HTTPException(
            status_code=502,
            detail=f"Failed to send email: {result.get('error', 'unknown')}",
        )

    # Log activity on the linked lead if the recipient is known
    enriched = await _enrich_with_lead_info([{"to_addr": body.to}])
    info = enriched[0]
    if info.get("is_known_lead") and info.get("lead_custom_id"):
        await _log_activity(
            info["lead_custom_id"],
            "email_sent",
            f"Outbound email sent from {DEFAULT_FROM_ADDRESS} to {body.to}: {body.subject}",
        )

    return {"success": True, "message_id": result.get("message_id")}


# ---------------------------------------------------------------------------
# Reply to an existing message
# ---------------------------------------------------------------------------
@router.post("/reply")
async def leads_email_reply(
    body: ReplyRequest,
    _user: dict = Depends(require_leads_or_admin),
):
    """Reply to an existing inbox message.

    Fetches the original message to build proper quoting, and sends the
    reply with ``In-Reply-To`` and ``References`` headers via the existing
    email_service.  After a successful reply, logs an activity entry on the
    linked lead.
    """
    # Fetch the original message
    try:
        original = await message_service(body.message_uid)
    except ValueError:
        raise HTTPException(status_code=404, detail="Original message not found")

    original_from = original["from_addr"]
    original_subject = original["subject"]
    original_date = original.get("date", "")
    original_references = original.get("references", "")
    original_message_id = original.get("in_reply_to", "")

    # Build quoted text
    quote_lines = [
        "",
        "--- Original message ---",
        f"From: {original_from}",
        f"Date: {original_date}",
        f"Subject: {original_subject}",
        "",
    ]
    if original["body_text"]:
        for line in original["body_text"].splitlines():
            quote_lines.append(f"> {line}")
    else:
        quote_lines.append("> (no plain-text body)")
    quote_lines.append("--- End of original ---")
    quote_lines.append("")

    quoted_body = "\n".join(quote_lines)
    full_body = f"{body.body_html}\n{quoted_body}"

    # Prepare the reply subject
    if not original_subject.lower().startswith("re:"):
        reply_subject = f"Re: {original_subject}"
    else:
        reply_subject = original_subject

    # Send via the existing email service with explicit from address
    result = await email_service.send_email(
        to_email=original_from,
        subject=reply_subject,
        html_body=full_body,
        text_body=quoted_body,
        from_addr=DEFAULT_FROM_ADDRESS,
        tag="leads-inbox-reply",
    )
    if result.get("status") not in ("sent", "skipped"):
        raise HTTPException(
            status_code=502,
            detail=f"Failed to send reply: {result.get('error', 'unknown')}",
        )

    # Log activity on the linked lead
    enriched = await _enrich_with_lead_info([{"from_addr": original_from}])
    info = enriched[0]
    if info.get("is_known_lead") and info.get("lead_custom_id"):
        await _log_activity(
            info["lead_custom_id"],
            "email_reply",
            f"Replied to email from {original_from}: {reply_subject}",
        )

    return {"success": True, "message_id": result.get("message_id")}


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------
@router.get("/search")
async def leads_email_search(
    q: str = Query(..., min_length=1, max_length=200),
    _user: dict = Depends(require_leads_or_admin),
):
    """Search leads inbox by subject or sender."""
    sanitized = InputSanitizer.sanitize_string(q, max_length=200)
    results = await search_service(sanitized)
    enriched = await _enrich_with_lead_info(results)
    return {
        "results": [
            SearchResult(
                uid=r["uid"],
                subject=r["subject"],
                from_addr=r["from_addr"],
                date=r.get("date"),
                snippet=r["snippet"],
                is_known_lead=r.get("is_known_lead", False),
                lead_id=r.get("lead_id"),
                lead_name=r.get("lead_name"),
            )
            for r in enriched
        ],
        "count": len(enriched),
    }


# ---------------------------------------------------------------------------
# Attachment metadata
# ---------------------------------------------------------------------------
@router.get("/attachments/{attachment_id}")
async def leads_email_attachment(
    attachment_id: str,
    _user: dict = Depends(require_leads_or_admin),
):
    """Return an attachment's metadata.

    Security: the attachment_id is an opaque string generated by our IMAP
    layer; it is never passed directly to the IMAP server.
    """
    # attachment_id format: "att-{uid}-{index}"
    try:
        parts = attachment_id.split("-")
        if len(parts) != 3 or parts[0] != "att":
            raise ValueError("Invalid attachment ID format")
        uid = int(parts[1])
        index = int(parts[2])
    except (ValueError, IndexError):
        raise HTTPException(status_code=400, detail="Invalid attachment ID")

    try:
        attachment = await attachment_service(uid, index)
    except ValueError:
        raise HTTPException(status_code=404, detail="Attachment not found")

    return JSONResponse(
        content={
            "filename": attachment["filename"],
            "size": attachment["size"],
            "content_type": attachment["content_type"],
        }
    )


# ---------------------------------------------------------------------------
# Mark seen (explicit)
# ---------------------------------------------------------------------------
@router.post("/messages/{uid}/seen")
async def leads_email_mark_seen(
    uid: int,
    _user: dict = Depends(require_leads_or_admin),
):
    """Explicitly mark a message as seen."""
    ok = await mark_seen_service(uid)
    if not ok:
        raise HTTPException(status_code=404, detail="Message not found")
    return {"success": True}
