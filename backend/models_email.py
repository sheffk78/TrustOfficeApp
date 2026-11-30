"""Pydantic schemas for the Leads email inbox module."""
from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, EmailStr, Field


# ---- Request schemas ----

class ComposeRequest(BaseModel):
    to: EmailStr
    subject: str = Field(..., min_length=1, max_length=255)
    html_body: str
    reply_to_message_uid: Optional[int] = None


class ReplyRequest(BaseModel):
    message_uid: int
    body_html: str


# ---- Response schemas ----

class MessageFlags(BaseModel):
    seen: bool = False
    flagged: bool = False
    answered: bool = False
    deleted: bool = False
    draft: bool = False
    recent: bool = False


class AttachmentInfo(BaseModel):
    id: str
    filename: str
    size: int
    content_type: str


class MessageBrief(BaseModel):
    uid: int
    subject: str
    from_addr: str
    date: Optional[str] = None
    snippet: str = ""
    flags: MessageFlags
    # Lead-matching fields
    is_known_lead: bool = False
    lead_id: Optional[str] = None
    lead_name: Optional[str] = None


class MessageDetail(BaseModel):
    uid: int
    subject: str
    from_addr: str
    to: list[str]
    date: Optional[str] = None
    body_html: Optional[str] = None
    body_text: Optional[str] = None
    attachments: list[AttachmentInfo] = []
    flags: MessageFlags
    in_reply_to: Optional[str] = None
    references: Optional[str] = None
    # Lead-matching fields
    is_known_lead: bool = False
    lead_id: Optional[str] = None
    lead_name: Optional[str] = None


class InboxResponse(BaseModel):
    messages: list[MessageBrief]
    total: int
    page: int
    per_page: int


class SearchResult(BaseModel):
    uid: int
    subject: str
    from_addr: str
    date: Optional[str] = None
    snippet: str = ""
    is_known_lead: bool = False
    lead_id: Optional[str] = None
    lead_name: Optional[str] = None
