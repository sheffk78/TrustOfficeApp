"""
Chat Router — Trust Assistant conversational AI endpoint

Provides POST /api/ai/chat for the Trust Assistant three-column page.
Non-streaming batch response for Sprint 1 (SSE streaming deferred).
"""
import json
import logging
import re
import uuid
import asyncio
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Depends, BackgroundTasks, Request, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from dependencies import get_current_user, require_write_access, get_subscription_state
from database import db
from chat_service import (
    classify_intent,
    extract_action_data,
    build_trust_context,
    generate_response,
    generate_response_stream,
    generate_action_card,
    build_citation_notes,
)
from guided_minutes_chat_integration import dispatch_guided_minutes
from action_registry import requires_confirmation, get_action, ACTION_REGISTRY
from approval_handler import (
    is_approval_message,
    is_rejection_message,
    get_latest_pending_action,
    handle_text_approval,
    handle_text_rejection,
    build_failure_message,
)
from attention import doctrine_hint_for_action, scan_needs_attention, format_attention_summary
from capability_guard import (
    apply_capability_guard,
    capability_claim_detected,
    phantom_card_detected,
    strip_phantom_card_claims,
    verify_claim_against_ledger,
)
from action_execution_ledger import (
    compute_idempotency_key,
    get_ledger_record,
    record_execution_pending,
    record_execution_outcome,
)
from grounding_gates import apply_grounding_gates
from document_qa import retrieve_document_passages, build_document_qa_answer
from status_cards import build_compliance_status, build_financial_overview
from change_brief import build_change_brief
from deadline_inbox import build_deadline_inbox
from weekly_digest import build_weekly_digest


router = APIRouter(prefix="/ai", tags=["ai", "chat"])
logger = logging.getLogger(__name__)


class _MockRequest:
    """Minimal mock of starlette.Request for calling router functions that
    expect ``request: Request`` and call ``await request.json()``.

    Used to route chat's internal minutes-update writes through the service
    layer's ``update_minutes`` endpoint instead of touching MongoDB directly.
    """
    def __init__(self, json_data: dict):
        self._json_data = json_data

    async def json(self) -> dict:
        return self._json_data

# Rate limit config: handled by the middleware in security.py
# Chat-specific limits
MAX_MESSAGE_LENGTH = 5000
MAX_CONVERSATION_HISTORY = 50  # Max messages kept per conversation
CONVERSATION_TTL_DAYS = 180  # Auto-clean conversations older than 6 months


# ==================== PYDANTIC MODELS ====================

class ChatRequest(BaseModel):
    message: str = Field(..., max_length=MAX_MESSAGE_LENGTH, description="User's message to the Trust Assistant")
    conversation_id: Optional[str] = Field(None, description="Existing conversation ID to continue, or None for new conversation")
    trust_id: Optional[str] = Field(None, description="Trust ID to scope the conversation. Uses active trust if not specified.")


class ChatAction(BaseModel):
    """An action card presented to the user for review/approval"""
    type: str = Field(..., description="Action type: minutes_preview, distribution_preview, asset_preview, beneficiary_preview")
    data: dict = Field(default_factory=dict, description="Action data payload")
    requires_confirmation: bool = Field(default=True, description="Whether user confirmation is required before execution")
    confirmation_status: Optional[str] = Field(None, description="confirmation status: pending, approved, or rejected")
    warning_summary: Optional[str] = Field(None, description="Brief warning about this action, if any")
    doctrine_hint: Optional[dict] = Field(None, description="KB doctrine excerpt for this action type, if mapped")
    conversation_id: Optional[str] = Field(None, description="Stable conversation id for ledger idempotency")
    assistant_message_id: Optional[str] = Field(None, description="Stable assistant message id for ledger idempotency")


class ChatMessage(BaseModel):
    """A single message in the conversation"""
    role: str = Field(..., description="user or assistant")
    content: str = Field(..., description="Message text")
    action_card: Optional[ChatAction] = Field(None, description="Action card attached to this message, if any")
    citation_note: Optional[str] = Field(None, description="What the AI is basing this response on")
    unknown_note: Optional[str] = Field(None, description="What the AI doesn't know")
    caveat: Optional[str] = Field(None, description="Required caveat language")
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    card_type: Optional[str] = Field(None, description="Wave 2 card type: ask_document, check_compliance, financial_overview")
    document_grounded: Optional[bool] = Field(None, description="Whether document-QA answer is grounded in trust-document passages")
    suggested_replies: Optional[List[Dict[str, str]]] = Field(None, description="Quick-reply chips for this message")
    asset_progress: Optional[Dict[str, Any]] = Field(None, description="Guided minutes progress indicator")

    class Config:
        # Allow Pydantic v2-style extra fields; keep v1 compatibility.
        extra = "ignore"


class ChatResponse(BaseModel):
    """Non-streaming chat response"""
    message: ChatMessage
    conversation_id: str
    trust_context_summary: Optional[dict] = Field(None, description="Snapshot data for the column UI")
    has_pending_actions: bool = Field(default=False, description="Whether the user has unreviewed actions")
    # 2026-12-19: the classifier's verdict was computed server-side but never
    # returned, so the eval harness had to GUESS intent by keyword-scraping the
    # assistant's prose ("due" in a sentence => check_deadlines). That fabricated
    # 4 intent failures out of 25 and made the score untrustworthy. Exposed
    # additively (default None) so clients ignoring it are unaffected.
    intent: Optional[str] = Field(None, description="Classified intent for this turn")

class UploadReceiptBody(BaseModel):
    """Payload for persisting an upload receipt message in a conversation."""
    doc_id: str = Field(..., description="Vault document ID")
    title: str = Field(..., description="Document title")
    category: str = Field(..., description="Vault category value")
    confidence: Optional[float] = Field(None, description="Classification confidence")
    needs_review: bool = Field(default=False, description="Whether the document needs review")
    file_name: Optional[str] = Field(None, description="Original file name")



class ConversationListItem(BaseModel):
    """Summary of a conversation for the history list"""
    conversation_id: str
    title: str
    message_count: int
    last_message_preview: str
    updated_at: str
    trust_id: Optional[str] = None


# ==================== UTILITY FUNCTIONS ====================

async def _generate_conversation_title(ai_client_module, user_message: str) -> str:
    """Generate a short title for a conversation from the first message."""
    from ai_client import ai_draft
    try:
        title_response = await ai_draft(
            system_prompt="Generate a short title (max 6 words) for this conversation starter. Respond with ONLY the title text, no quotes, no punctuation.",
            user_content=f"Conversation starts with: {user_message}",
            max_tokens=30,
            temperature=0.3,
        )
        if title_response and len(title_response.strip()) > 2:
            return title_response.strip().strip('"\'')
    except Exception as e:
        logger.warning(f"Title generation failed: {e}")
    return "Trust Assistant conversation"


async def _get_or_create_conversation(
    conversation_id: Optional[str],
    user_id: str,
    trust_id: str,
    first_message: str,
) -> tuple[str, bool]:
    """Get existing conversation or create a new one. Returns (conversation_id, is_new)."""
    if conversation_id:
        existing = await db.chat_conversations.find_one({
            "conversation_id": conversation_id,
            "user_id": user_id,
        })
        if existing:
            # Trust-pinning (2026-09-14, council-approved architecture): a
            # conversation belongs to the trust it started in. If the active
            # trust differs, auto-thread a new conversation — never inject
            # Trust B's context into a Trust A thread.
            conv_trust = existing.get("trust_id")
            if conv_trust and conv_trust != trust_id:
                new_id = f"conv_{uuid.uuid4().hex[:12]}"
                title = await _generate_conversation_title(None, first_message)
                now = datetime.now(timezone.utc).isoformat()
                await db.chat_conversations.insert_one({
                    "conversation_id": new_id,
                    "user_id": user_id,
                    "trust_id": trust_id,
                    "title": title,
                    "messages": [],
                    "created_at": now,
                    "updated_at": now,
                })
                return new_id, True
            # Check if conversation has timed out (2 hours of inactivity = auto-thread)
            last_update = existing.get("updated_at", "")
            if last_update:
                try:
                    last_dt = datetime.fromisoformat(last_update)
                    if (datetime.now(timezone.utc) - last_dt) > timedelta(hours=2):
                        # Auto-thread: create new conversation, keep old one
                        new_id = f"conv_{uuid.uuid4().hex[:12]}"
                        title = await _generate_conversation_title(None, first_message)
                        now = datetime.now(timezone.utc).isoformat()
                        await db.chat_conversations.insert_one({
                            "conversation_id": new_id,
                            "user_id": user_id,
                            "trust_id": trust_id,
                            "title": title,
                            "messages": [],
                            "created_at": now,
                            "updated_at": now,
                        })
                        return new_id, True
                except (ValueError, TypeError):
                    pass
            return conversation_id, False

    # Create new conversation
    new_id = f"conv_{uuid.uuid4().hex[:12]}"
    title = await _generate_conversation_title(None, first_message)
    now = datetime.now(timezone.utc).isoformat()
    await db.chat_conversations.insert_one({
        "conversation_id": new_id,
        "user_id": user_id,
        "trust_id": trust_id,
        "title": title,
        "messages": [],
        "created_at": now,
        "updated_at": now,
    })
    return new_id, True


async def _get_active_trust(
    user_id: str,
    trust_id: Optional[str] = None,
    *,
    raise_on_explicit_missing: bool = False,
    write_path: bool = False,
) -> tuple[Optional[str], str]:
    """Get the active trust ID and name. Uses specified trust or user's most recent.

    If ``raise_on_explicit_missing`` is True and the caller passed an explicit
    trust_id that the user does NOT own, raise HTTPException(403). When False,
    the legacy silent fallback to the user's most recent trust is preserved.

    ``write_path=True`` sets the fallback policy for callers whose resolved trust
    ends up receiving a WRITE (a transaction, a document, a ledger row, a
    minutes record). On those paths an ambiguous auto-pick is not a convenience,
    it is a misfile into the wrong trust — so the fallback is limited to the
    unambiguous case: the user owns exactly one trust. With two or more trusts
    and no explicit selection we raise 400 rather than guess. Advisory/read
    paths keep the newest-created fallback below.
    """
    trust = None
    explicit = bool(trust_id)
    if explicit:
        trust = await db.trusts.find_one(
            {"trust_id": trust_id, "user_id": user_id},
            {"_id": 0, "trust_id": 1, "name": 1}
        )
        if not trust and raise_on_explicit_missing:
            raise HTTPException(status_code=403, detail="Trust not found in your account.")
    if not trust:
        # A conversation with no trust_id must still answer, so it falls back to
        # the most recently created trust — but ONLY when that is unambiguous.
        # Pinned by test_multitrust_be.py::test_missing_trust_id_still_falls_back
        # (single trust) and test_trust_autopick.py write-path tests (2+ trusts
        # → 400). Every WRITE and DISCLOSURE path (chat + stream, attention
        # dismiss, binder cover sheet, governance activity/onboarding, minutes
        # and guided-minutes context, external document delivery, AI minutes
        # draft) now passes write_path or refuses explicitly. What legitimately
        # remains: attention GET/badge/brief newest-trust counts (count-only,
        # trust-agnostic in effect) and page_agent's audit tag, which is left
        # NULL rather than guessed on multi-trust accounts.
        # If multi-trust launches, revisit: chat should take the trust id the
        # client is actually displaying, not the newest-created row.
        if write_path:
            others = await db.trusts.find(
                {"user_id": user_id}, {"_id": 0, "trust_id": 1}
            ).to_list(2)
            if len(others) > 1:
                raise HTTPException(
                    status_code=400,
                    detail="trust_id is required: this account has more than one trust.",
                )
        trust = await db.trusts.find_one(
            {"user_id": user_id},
            {"_id": 0, "trust_id": 1, "name": 1},
            sort=[("created_at", -1)]
        )
    if not trust:
        return None, "No trust found"
    return trust.get("trust_id"), trust.get("name", "Trust")


def _get_active_trust_sync(user_id: str, trust_id: Optional[str] = None):
    """Synchronous wrapper used by test fixtures that patch `db`."""
    import asyncio
    return asyncio.run(_get_active_trust(user_id, trust_id, raise_on_explicit_missing=True))


# De-wedge state tracker (append-only; per-process is sufficient because the
# failure mode is repeated identical guard outcomes in a single conversation).
_loop_tracker: dict | None = None
_MAX_IDENTICAL_ATTEMPTS = 3


def _update_loop_state(conversation_id: str, action_card: dict, honest_form: str) -> dict:
    """
    Append-only de-wedge detection.
    Tracks the last guard outcome per (conversation, action_type) and returns
    {'break': True, 'identical_count': N} when the same blocked claim/honest
    form repeats MAX_IDENTICAL_ATTEMPTS times.  Normal single-pass turns are
    unaffected.
    """
    from collections import defaultdict
    global _loop_tracker
    if _loop_tracker is None:
        _loop_tracker = defaultdict(lambda: {"text": "", "count": 0})

    key = (conversation_id, action_card.get("type", "unknown"))
    prev = _loop_tracker[key]
    if honest_form == prev["text"]:
        prev["count"] = int(prev["count"]) + 1
    else:
        prev["text"] = honest_form
        prev["count"] = 1

    if int(prev["count"]) >= _MAX_IDENTICAL_ATTEMPTS:
        return {"break": True, "identical_count": int(prev["count"]), "key": key}
    return {"break": False, "identical_count": int(prev["count"]), "key": key}


# ==================== ENDPOINTS ====================


# Standalone router (no /ai prefix): public config must live at /api/config/public
# — the exact path the frontend TrustAssistantMaintenance fetcher calls.
public_config_router = APIRouter(tags=["ai", "chat"])


@public_config_router.get("/config/public")
async def get_public_config() -> Dict[str, Any]:
    """Public (unauthenticated) config flags for the frontend.

    Currently exposes only the Trust Assistant maintenance flag
    (owner decision 2026-12-02). Response contract the frontend
    TrustAssistantMaintenance fetcher expects:
      { "trust_assistant": { "maintenance": bool, "message": str } }
    """
    maintenance = False
    message = ""
    try:
        doc = await db.public_flags.find_one({"key": "trust_assistant"})
        if doc:
            maintenance = bool(doc.get("maintenance", False))
            message = str(doc.get("message", "") or "")
    except Exception:
        logger.exception("public_flags read failed; treating maintenance as OFF")
    return {"trust_assistant": {"maintenance": maintenance, "message": message}}



async def _education_library_block(message: str, intent: str) -> str:
    """Matched TrustOffice education content for this turn (Jeff 2026-12-11).

    Trustee 101 course videos, checklists and live knowledge articles, matched
    to the member's question and injected into THIS turn's user content only —
    never stored in history. Education intents only: the member drives, so
    action turns never volunteer links. Return "" when nothing matches.
    """
    if intent not in ("ask_knowledge", "general_chat"):
        return ""
    from services.education_matcher import format_education_block, match_education_content
    try:
        cursor = db.knowledge_articles.find(
            {"published": True},
            {"id": 1, "title": 1, "tags": 1, "summary": 1, "slug": 1, "_id": 0},
        )
        article_candidates = [doc async for doc in cursor]
    except Exception:
        logger.warning("education article candidates unavailable; static manifest only")
        article_candidates = []
    try:
        matches = match_education_content(message, article_candidates=article_candidates)
        block = format_education_block(matches)
    except Exception:
        logger.exception("education matcher failed; continuing without education links")
        block = ""
    if not block:
        return ""
    return (
        "\n\n---\n"
        "EDUCATION LIBRARY (TrustOffice education content matched to this question):\n"
        "Where it genuinely helps the member, point them to ONE of these items — with its\n"
        "link exactly as written (the app opens education links in a new window). These links\n"
        "may also appear in a follow-up turn when the member wants related material. Never\n"
        "mention or link content that is not listed here:\n"
        + block
    )


def _fail_safe_unverified_text(text: "str | None") -> str:
    """Mark a reply as unverified after the grounding gates crashed.

    Pure and idempotent so the contract is unit-testable without standing up
    the streaming stack. Returns the member-visible string only; persistence
    of the failure is the caller's job.

    Rationale (2026-12-22): the gates verify claims against live trust data. If
    they crash we have NOT verified anything, so presenting the text as normal
    is a silent integrity failure. We keep the answer (a technical error is a
    worse experience) but label it honestly and exactly once.
    """
    note = (
        "_Note: I could not finish checking this reply against your trust "
        "records just now. Please confirm anything important before acting "
        "on it._"
    )
    body = (text or "").rstrip()
    if note in body:
        return body
    if not body:
        return note
    return f"{body}\n\n{note}"


def _strip_grounding_note_for_member(text: str) -> str:
    """Remove internal [Grounding note: ...] markers from member-visible text.

    Gate flags still reach the persistence/metadata channel (gate_flags dict),
    so audit and analytics keep the info — this only scrubs the display copy.
    """
    if "[Grounding note:" not in text:
        return text
    import re as _re
    return _re.sub(r"\n?\n?\[Grounding note:[^\]]*\]", "", text).rstrip()


async def _preferences_response_text(user_id: str, message: str, intent: str) -> Optional[str]:
    """Compute the deterministic response text for preference-file traffic.

    Returns None when the message is not preference traffic. All storage
    operations happen here (ADD/DELETE); SHOW just renders. Used by both the
    batch and stream chat paths (Jeff 2026-12-11).
    """
    from services.user_preferences import (
        PREF_ADD_PAT, PREF_DEL_PAT, PREF_SHOW_PAT,
        add_preference, get_preferences_text, remove_preference_by_text,
    )

    msg = (message or "").strip()
    text: Optional[str] = None

    # ---- SHOW ----
    if PREF_SHOW_PAT.search(msg) and len(msg) < 120 and intent in ("general_chat", "change_settings", "ask_knowledge", "manage_preferences"):
        prefs_block = await get_preferences_text(db, user_id)
        if "\n- " in prefs_block:
            listing = prefs_block.split("\n", 3)[-1]
            text = (
                "Here's your preference file:\n\n"
                + "\n".join(ln for ln in listing.split("\n"))
                + "\n\nRemove any of them by saying 'delete the preference about ...'."
            )
        else:
            text = (
                "Your preference file is empty. If there's something you'd like me to do "
                "differently — like 'keep answers brief' or 'don't suggest checklists' — "
                "just say 'remember that ...' and I'll save it as a standing preference."
            )
        return text

    # ---- DELETE ----
    m_del = PREF_DEL_PAT.search(msg)
    if m_del and len(msg) < 200 and intent in ("general_chat", "change_settings", "ask_knowledge", "manage_preferences"):
        frag = m_del.group(1).strip().strip(".,!?")
        res = await remove_preference_by_text(db, user_id, frag)
        if res.get("too_short"):
            text = "Tell me a bit more about which preference to remove — a few words describing it works best."
        elif res.get("removed"):
            c = res["count"]
            text = f"Removed. Your preference file now has {c} entr{'y' if c == 1 else 'ies'}."
        elif res.get("ambiguous"):
            matches = "\n".join(f"- {t}" for t in res["matches"])
            text = (
                "A few preferences match that description:\n" + matches
                + "\n\nTell me which one — e.g. 'delete the preference about brief answers'."
            )
        else:
            text = "I couldn't find a preference matching that. Say 'show my preferences' to see the full list."
        return text

    # ---- ADD ----
    m_add = PREF_ADD_PAT.search(msg)
    if m_add and intent in ("general_chat", "change_settings", "ask_knowledge", "manage_preferences"):
        pref_text = m_add.group("pref").strip().strip(".,!?")
        res = await add_preference(db, user_id, pref_text)
        if res["action"] == "added":
            c = res["count"]
            text = (
                f"Saved. I'll keep that in mind ({c} preference{'s' if c != 1 else ''} stored). "
                "Say 'show my preferences' any time to review them."
            )
        elif res["action"] == "noop":
            text = "That one's already in your preference file — still on file."
        elif res["action"] == "rejected_cap":
            text = res["reason"]
        else:
            text = res["reason"]
        return text

    return None


async def _try_preferences_interception(
    user_id: str, message: str, conv_id: str, trust_context: dict, trust_name: str, intent: str
) -> Optional[ChatResponse]:
    """Batch-path interception: persist the exchange and return a ChatResponse
    when the message was preference-file traffic. None = continue to the LLM."""
    text = await _preferences_response_text(user_id, message, intent)
    if text is None:
        return None
    assistant_msg_doc = ChatMessage(
        role="assistant",
        content=text,
        action_card=None,
        citation_note="Trust Assistant preference file operation.",
        unknown_note=None,
        caveat=None,
    )
    user_msg_doc = ChatMessage(role="user", content=message)
    now = datetime.now(timezone.utc).isoformat()
    await db.chat_conversations.update_one(
        {"conversation_id": conv_id, "user_id": user_id},
        {
            "$push": {"messages": {"$each": [user_msg_doc.model_dump(), assistant_msg_doc.model_dump()]}},
            "$set": {"updated_at": now},
            "$inc": {"message_count": 2},
        },
    )
    ctx = trust_context or {}
    return ChatResponse(
        message=assistant_msg_doc,
        conversation_id=conv_id,
        trust_context_summary={
            "trust_name": ctx.get("trust", {}).get("name", trust_name),
            "health_score": ctx.get("health_score", {}).get("total", 0),
            "health_color": ctx.get("health_score", {}).get("color", "red"),
            "upcoming_deadlines": ctx.get("upcoming_deadlines", [])[:3],
            "pending_items": ctx.get("pending_items", [])[:3],
            "beneficiary_count": len(ctx.get("beneficiaries", [])),
        },
        has_pending_actions=False,
    )


async def _file_member_report_if_reported(
    db, user_id: str, message: str, intent: str, conv_id: str,
    trust_context: dict, messages: list,
) -> Optional[dict]:
    """File a bug report when the member is reporting a problem.

    Deliberately NOT a full interception. Preference traffic can be answered
    deterministically because the answer is a fixed acknowledgment. A bug report
    is different: the member still deserves a real reply about their situation, so
    the LLM keeps writing that. What must NOT depend on the LLM is the report
    reaching us — a model that decides to be reassuring instead of filing loses
    the signal. So: file here, deterministically, then let the turn continue and
    let the model acknowledge it.

    Returns the filing result so the caller can surface a reference id, or None.
    """
    try:
        from member_reports import looks_like_report, file_report, categorize, _m

        # Two independent triggers. The intent classifier is the primary path;
        # the phrase check catches the case where the classifier routes a bug
        # report to ask_knowledge (it is deliberately biased to over-report).
        if intent != "report_issue" and not looks_like_report(message):
            return None

        # History entries are plain dicts (conversation["messages"] is read as
        # dicts at chat.py:667: m.get("role")). An earlier version used m.role /
        # m.content, which raised AttributeError on every conversation that had any
        # history — swallowed by the except below, so reports from returning members
        # were silently never filed. Accept both shapes: the tests pass objects,
        # production passes dicts.
        excerpt = "\n".join(
            f"{str(_m(m, 'role') or '').upper()}: {str(_m(m, 'content') or '')[:400]}"
            for m in (messages or [])[-6:]
        ) if messages else None

        result = await file_report(
            user_id=user_id,
            user_message=message,
            category=categorize(message),
            screen=(trust_context or {}).get("current_screen"),
            conversation_excerpt=excerpt,
            attempted_action=intent if intent != "report_issue" else None,
        )
        logger.info(
            "member report filed from chat: conv=%s intent=%s id=%s duplicate=%s",
            conv_id, intent, result.get("id"), result.get("duplicate"),
        )
        return result
    except Exception:
        # Filing must never break the member's chat turn.
        logger.warning("member report filing failed (non-fatal)", exc_info=True)
        return None


async def public_config():
    """Public, unauthenticated config endpoint for the Trust Assistant."""
    from ta_reliability_config import TAConfig
    return TAConfig.public_snapshot()


async def _load_conversation_documents(db, conv_id: str, user_id: str, trust_id: str, messages: list) -> list:
    """Content awareness for documents shared in THIS conversation (2026-12-12).

    Scans recent conversation messages for upload-receipt doc references,
    loads those vault docs (member-scoped), and returns up to 2 docs with
    extracted text (6k chars/doc, 12k total). Backfills extracted_text for
    pre-feature docs on demand. Never raises — callers soft-fail to [].
    """
    if not messages:
        return []
    doc_ids = []
    for m in messages[-20:]:
        # Receipts persist as assistant messages with card_type='upload_receipt'
        # and the doc reference inside action_card.data (see post_upload_receipt).
        card = m.get("action_card") or {}
        data = card.get("data") or {}
        is_receipt = (m.get("card_type") == "upload_receipt") or (card.get("type") == "upload_receipt")
        md = m.get("metadata") or {}
        did = data.get("doc_id") if is_receipt else (md.get("doc_id") if md.get("kind") == "upload_receipt" else None)
        if did and did not in doc_ids:
            doc_ids.append(did)
    if not doc_ids:
        return []
    docs = await db.vault_documents.find(
        {"doc_id": {"$in": doc_ids[-2:]}, "user_id": user_id, "trust_id": trust_id},
        {"_id": 0, "doc_id": 1, "title": 1, "category_label": 1,
         "extracted_text": 1, "file_content": 1, "file_name": 1, "file_size_bytes": 1},
    ).to_list(2)
    out, budget = [], 12000
    from trust_doc_analyzer import extract_text
    for d in docs:
        text = d.get("extracted_text")
        if not text and d.get("file_content") and (d.get("file_size_bytes") or 0) <= 30 * 1024 * 1024:
            try:
                text = extract_text(d["file_content"], filename=d.get("file_name") or "")
                if text:
                    await db.vault_documents.update_one(
                        {"doc_id": d["doc_id"]},
                        {"$set": {"extracted_text": text[:20000], "extracted_text_at": datetime.now(timezone.utc).isoformat()}},
                    )
            except Exception as e:
                logger.warning(f"on-demand extract failed for {d.get('doc_id')}: {e}")
                text = None
        snippet = (text or "")[:6000]
        if budget <= 0:
            snippet = ""
        else:
            snippet = snippet[:budget]
        budget -= len(snippet)
        out.append({
            "doc_id": d.get("doc_id"),
            "title": d.get("title") or "Untitled",
            "category_label": d.get("category_label") or "Other",
            "extracted_text": snippet,
            "text_available": bool(snippet),
        })
    return out


async def _resolve_chat_trust(
    user_id: str, trust_id: Optional[str], conversation_id: Optional[str]
) -> tuple[Optional[str], str]:
    """Resolve the trust for a chat turn, honouring an existing conversation's pin.

    Precedence: explicit ``trust_id`` → the conversation's pinned trust → the
    write-path gate. Continuing an existing thread must not require the caller
    to re-state the trust it already chose, and ``_get_or_create_conversation``
    threads a new conversation whenever the resolved trust differs from the pin.
    Only a genuinely unpinned request reaches the gate, which refuses on a
    multi-trust account rather than guessing.
    """
    if not trust_id and conversation_id:
        pinned = await db.chat_conversations.find_one(
            {"conversation_id": conversation_id, "user_id": user_id},
            {"_id": 0, "trust_id": 1},
        )
        trust_id = (pinned or {}).get("trust_id")
    return await _get_active_trust(
        user_id, trust_id, raise_on_explicit_missing=True, write_path=True
    )


@router.post("/chat")
async def chat(
    request: ChatRequest,
    user: dict = Depends(require_write_access),
):
    """
    Chat with the Trust Assistant.
    
    Non-streaming endpoint. Accepts a message and conversation context,
    returns the AI response with optional action cards.
    """
    user_id = user["user_id"]
    start_time = datetime.now(timezone.utc)

    trust_id, trust_name = await _resolve_chat_trust(
        user_id, request.trust_id, request.conversation_id
    )
    if not trust_id:
        raise HTTPException(status_code=404, detail="No trust found. Create a trust first to use the Trust Assistant.")

    # AI fair-use meter (Records Repository, 2026-09-12): queries answered
    # against a dissolved_archived trust count against a monthly per-account
    # quota (429 when exceeded, resets on the first of the month, lazy — no cron).
    try:
        trust_doc_for_quota = await db.trusts.find_one(
            {"trust_id": trust_id, "user_id": user_id}, {"_id": 0, "status": 1}
        )
        if (trust_doc_for_quota or {}).get("status") == "dissolved_archived":
            from dependencies import check_repository_ai_quota
            await check_repository_ai_quota(user_id)
    except HTTPException:
        raise
    except Exception:
        logger.warning("Repository AI quota check failed (non-fatal)", exc_info=True)

    # 2. Get or create conversation
    conv_id, is_new = await _get_or_create_conversation(
        request.conversation_id, user_id, trust_id, request.message
    )

    # 3. Load conversation history (keep action-card status for prompt markers)
    conversation = await db.chat_conversations.find_one(
        {"conversation_id": conv_id, "user_id": user_id}
    )
    messages = conversation.get("messages", []) if conversation else []
    history_for_ai = []
    for m in messages[-20:]:
        entry = {"role": m.get("role"), "content": m.get("content")}
        card = m.get("action_card") if m.get("role") == "assistant" else None
        if card:
            entry["action_card"] = {
                "type": card.get("type", "action"),
                "confirmation_status": card.get("confirmation_status") or "pending",
            }
        history_for_ai.append(entry)

    # 3b. Deterministic approval interception — BEFORE intent classification.
    # If the user typed "yes"/"approve it" and the latest assistant message
    # has a pending action card, execute it directly. The LLM never sees this
    # message: its history strips action cards, so it would otherwise re-ask
    # the exact same approval question (the bug Kenneth hit on 2026-09-04).
    if is_approval_message(request.message) or is_rejection_message(request.message):
        pending_idx, pending_card = await get_latest_pending_action(conv_id, user_id)
        if pending_idx is not None and pending_card is not None:
            if is_approval_message(request.message):
                approval_result = await handle_text_approval(
                    conversation_id=conv_id,
                    message_index=pending_idx,
                    action_card=pending_card,
                    user_id=user_id,
                )
            else:
                approval_result = await handle_text_rejection(
                    conversation_id=conv_id,
                    message_index=pending_idx,
                    user_id=user_id,
                )

            # Save the user message + a synthetic assistant confirmation.
            now = datetime.now(timezone.utc).isoformat()
            user_msg_doc = ChatMessage(role="user", content=request.message)
            confirm_msg_doc = ChatMessage(
                role="assistant",
                content=approval_result["message"],
                action_card=None,
                citation_note="Action card approval processed directly.",
                unknown_note=None,
                caveat=None,
            )
            await db.chat_conversations.update_one(
                {"conversation_id": conv_id, "user_id": user_id},
                {
                    "$push": {"messages": {"$each": [user_msg_doc.model_dump(), confirm_msg_doc.model_dump()]}},
                    "$set": {"updated_at": now},
                    "$inc": {"message_count": 2},
                }
            )

            ctx = await build_trust_context(user_id, trust_id, intent="general_chat")
            trust_context_summary = {
                "trust_name": ctx.get("trust", {}).get("name", trust_name),
                "health_score": ctx.get("health_score", {}).get("total", 0),
                "health_color": ctx.get("health_score", {}).get("color", "red"),
                "upcoming_deadlines": ctx.get("upcoming_deadlines", [])[:3],
                "pending_items": ctx.get("pending_items", [])[:3],
                "beneficiary_count": len(ctx.get("beneficiaries", [])),
            }
            return ChatResponse(
                message=confirm_msg_doc,
                conversation_id=conv_id,
                trust_context_summary=trust_context_summary,
                has_pending_actions=False,
            )
        # No pending card: fall through to normal flow (the LLM can ask for
        # clarification if "yes" is genuinely ambiguous).

    # 4. Classify intent
    intent_result = await classify_intent(request.message, None)
    # Guard: a hostile/quirky model can return a JSON scalar (e.g. the string
    # "general_chat") instead of an object — _coerce_dict's callers assume dict.
    if not isinstance(intent_result, dict):
        intent_result = {}
    intent = intent_result.get("intent", "general_chat")
    entities = intent_result.get("entities", {}) or {}

    # 5. Build trust context (intent-aware: lightweight intents skip heavy DB queries)
    trust_context = await build_trust_context(user_id, trust_id, intent=intent)

    # 5a. Conversation-document content awareness (2026-12-12, Jeff directive):
    # documents uploaded IN THIS CONVERSATION get their extracted text injected
    # so the assistant can discuss their actual contents instead of claiming it
    # can't see files. Scoped member-side; backfills older docs on demand.
    try:
        trust_context["conversation_documents"] = await _load_conversation_documents(
            db, conv_id, user_id, trust_id, messages
        )
    except Exception as e:
        logger.warning(f"conversation-document load failed (non-fatal): {e}")
        trust_context["conversation_documents"] = []

    # 5b. Preference-file interception (Jeff 2026-12-11): deterministic before
    # the LLM — 'remember that ...', 'show my preferences', deletions.
    pref_response = await _try_preferences_interception(
        user_id, request.message, conv_id, trust_context, trust_name, intent
    )
    if pref_response is not None:
        return pref_response

    # 5c. Member bug reports / complaints (2026-12-20). Filed deterministically
    # BEFORE generation so the report reaches us even if the model's reply is
    # unhelpful or the generation call fails. The turn continues either way —
    # the member still gets a real answer, plus a reference id when filed.
    _member_report = await _file_member_report_if_reported(
        db, user_id, request.message, intent, conv_id, trust_context, messages
    )

    # 6. Generate response
    # On-demand retrieval (Layer 2, council-approved 2026-09-14): minutes
    # search / vault doc detail fetched only when this message needs it.
    from trust_retrieval import retrieve_for_message, inject_into_user_content
    retrieval_block = await retrieve_for_message(
        db, trust_id, user_id, intent, request.message,
        allowed_audiences=list((trust_context or {}).get("audiences") or []),
    )

    # 6b. Safe read-only intents bypass the LLM and answer deterministically.
    if intent == "whats_needs_attention":
        findings = await scan_needs_attention(trust_id, user_id)
        summary_text = format_attention_summary(findings)
        assistant_msg_doc = ChatMessage(
            role="assistant",
            content=summary_text,
            action_card=None,
            citation_note="Needs-Attention scan over TrustOffice records.",
            unknown_note=None,
            caveat="Based on records within TrustOffice only.",
        )
        user_msg_doc = ChatMessage(role="user", content=request.message)
        now = datetime.now(timezone.utc).isoformat()
        await db.chat_conversations.update_one(
            {"conversation_id": conv_id, "user_id": user_id},
            {
                "$push": {
                    "messages": {
                        "$each": [
                            user_msg_doc.model_dump(),
                            assistant_msg_doc.model_dump(),
                        ]
                    }
                },
                "$set": {"updated_at": now},
                "$inc": {"message_count": 2},
            }
        )
        ctx = trust_context
        return ChatResponse(
            message=assistant_msg_doc,
            conversation_id=conv_id,
            trust_context_summary={
                "trust_name": ctx.get("trust", {}).get("name", trust_name),
                "health_score": ctx.get("health_score", {}).get("total", 0),
                "health_color": ctx.get("health_score", {}).get("color", "red"),
                "upcoming_deadlines": ctx.get("upcoming_deadlines", [])[:3],
                "pending_items": ctx.get("pending_items", [])[:3],
                "beneficiary_count": len(ctx.get("beneficiaries", [])),
            },
            has_pending_actions=False,
        )

    # 6c. Wave 2 — Talk to Your Documents: deterministic read-only cards bypass LLM.
    if intent in ("ask_document", "check_compliance", "financial_overview"):
        retrieval = None
        if intent == "ask_document":
            retrieval = await retrieve_document_passages(trust_id, user_id, request.message)
            if retrieval is None:
                answer = (
                    "I don't have a trust document on file for this trust yet. "
                    "Upload your trust instrument and I'll be able to answer questions about its specific provisions."
                )
                citation_note = "No trust_document_analysis record found."
                unknown_note = "Trust document not uploaded or analysis not complete."
            else:
                answer, citation_note, unknown_note = build_document_qa_answer(
                    request.message, retrieval
                )
                # Run through CitationGuard to verify any citations
                from grounding_gates import CitationGuard
                answer, _flagged = await CitationGuard.check(answer, trust_id, user_id)
        elif intent == "check_compliance":
            answer, citation_note, unknown_note = await build_compliance_status(trust_id, user_id)
        else:  # financial_overview
            answer, citation_note, unknown_note = await build_financial_overview(trust_id, user_id)

        assistant_msg_doc = ChatMessage(
            role="assistant",
            content=answer,
            action_card=None,
            citation_note=citation_note,
            unknown_note=unknown_note,
            caveat="Read-only summary based on records within TrustOffice only.",
            card_type=intent,
            document_grounded=(bool(retrieval.get("passages")) if intent == "ask_document" and retrieval else None),
        )
        user_msg_doc = ChatMessage(role="user", content=request.message)
        now = datetime.now(timezone.utc).isoformat()
        await db.chat_conversations.update_one(
            {"conversation_id": conv_id, "user_id": user_id},
            {
                "$push": {
                    "messages": {
                        "$each": [
                            user_msg_doc.model_dump(),
                            assistant_msg_doc.model_dump(),
                        ]
                    }
                },
                "$set": {"updated_at": now},
                "$inc": {"message_count": 2},
            }
        )
        ctx = trust_context
        return ChatResponse(
            message=assistant_msg_doc,
            conversation_id=conv_id,
            trust_context_summary={
                "trust_name": ctx.get("trust", {}).get("name", trust_name),
                "health_score": ctx.get("health_score", {}).get("total", 0),
                "health_color": ctx.get("health_score", {}).get("color", "red"),
                "upcoming_deadlines": ctx.get("upcoming_deadlines", [])[:3],
                "pending_items": ctx.get("pending_items", [])[:3],
                "beneficiary_count": len(ctx.get("beneficiaries", [])),
            },
            has_pending_actions=False,
        )

    # 6d. Wave 4 — Goals 3-5: deterministic read-only cards bypass LLM.
    if intent in ("change_brief", "deadline_inbox", "weekly_digest"):
        if intent == "change_brief":
            answer, citation_note, unknown_note = await build_change_brief(trust_id, user_id)
            card_type = "change_brief"
        elif intent == "deadline_inbox":
            answer, citation_note, unknown_note = await build_deadline_inbox(user_id, trust_id)
            card_type = "deadline_inbox"
        else:  # weekly_digest
            answer, citation_note, unknown_note, suggested_actions = await build_weekly_digest(trust_id, user_id)
            card_type = "weekly_digest"

        assistant_msg_doc = ChatMessage(
            role="assistant",
            content=answer,
            action_card=None,
            citation_note=citation_note,
            unknown_note=unknown_note,
            caveat="Read-only summary based on records within TrustOffice only.",
            card_type=card_type,
        )
        user_msg_doc = ChatMessage(role="user", content=request.message)
        now = datetime.now(timezone.utc).isoformat()
        await db.chat_conversations.update_one(
            {"conversation_id": conv_id, "user_id": user_id},
            {
                "$push": {
                    "messages": {
                        "$each": [
                            user_msg_doc.model_dump(),
                            assistant_msg_doc.model_dump(),
                        ]
                    }
                },
                "$set": {"updated_at": now},
                "$inc": {"message_count": 2},
            }
        )
        ctx = trust_context
        return ChatResponse(
            message=assistant_msg_doc,
            conversation_id=conv_id,
            trust_context_summary={
                "trust_name": ctx.get("trust", {}).get("name", trust_name),
                "health_score": ctx.get("health_score", {}).get("total", 0),
                "health_color": ctx.get("health_score", {}).get("color", "red"),
                "upcoming_deadlines": ctx.get("upcoming_deadlines", [])[:3],
                "pending_items": ctx.get("pending_items", [])[:3],
                "beneficiary_count": len(ctx.get("beneficiaries", [])),
            },
            has_pending_actions=False,
        )

    # 6d-ii. Live metals valuation (2026-12-28, Jeff directive).
    # Deterministic: a price must come from the market feed, not from the model's
    # memory. Going through the LLM here produced "I don't have a live price
    # available" -- technically honest, useless to the member. So we call the
    # action directly and hand the retrieved figures to the model only to
    # narrate. If entities are missing (no metal or no quantity) we fall through
    # to the normal conversational path, which asks for them.
    if intent == "value_metals":
        # Merge classifier entities with a deterministic parse of the message.
        # The classifier is an LLM call whose entity extraction is not reliable;
        # relying on it alone means the lookup silently never fires.
        from services.metals_prices import parse_metals_request

        _parsed = parse_metals_request(request.message)
        _metal = str(
            entities.get("metal") or _parsed.get("metal") or ""
        ).strip().lower()
        _troy = entities.get("troy_ounces")
        _grams = entities.get("grams")
        if _troy in (None, "") and _grams in (None, ""):
            _troy = _parsed.get("troy_ounces")
            _grams = _parsed.get("grams")
        _has_qty = _troy not in (None, "") or _grams not in (None, "")
        if _metal and _has_qty:
            from types import SimpleNamespace

            from actions_seed import _chat_value_metals

            _mv = await _chat_value_metals(
                {
                    "metal": _metal,
                    "troy_ounces": _troy,
                    "grams": _grams,
                    "price_override": entities.get("price_override"),
                },
                SimpleNamespace(user_id=user_id, trust_id=trust_id, user=None),
            )
            if _mv.get("success"):
                _est = _mv["estimate"]
                _answer = (
                    f"**{_est['quantity_troy_ounces']:g} troy oz "
                    f"{_est['metal'].title()}** at "
                    f"**${_est['usd_per_troy_ounce']:,.2f}** per troy ounce "
                    f"— an estimated holding value of "
                    f"**${_est['estimated_value_usd']:,.2f}**.\n\n"
                    f"Price basis: {'live spot' if _est['price_basis'] == 'live_spot' else 'price you supplied'}"
                    f" from {_est['price_source']}, as of {_est['price_as_of']}.\n\n"
                    f"_{_est['disclaimer']}_\n\n"
                    f"If you accept this figure, I can update the asset value on "
                    f"your Schedule A and stamp the valuation date — that's a "
                    f"separate step and I won't change anything until you say so."
                )
            else:
                _answer = (
                    f"{_mv.get('error', 'I could not retrieve a price.')}\n\n"
                    f"{_mv.get('hint', '')}"
                ).strip()

            assistant_msg_doc = ChatMessage(
                role="assistant",
                content=_answer,
                action_card=None,
                citation_note=(
                    f"Reference price from {_est['price_source']} "
                    f"as of {_est['price_as_of']}. Estimate only."
                    if _mv.get("success") else None
                ),
                unknown_note=None,
                caveat=(
                    "Estimated value from a market reference price, not an "
                    "appraisal. Your trustee must independently verify and "
                    "decide the value to record."
                ),
                card_type="value_metals",
            )
            user_msg_doc = ChatMessage(role="user", content=request.message)
            now = datetime.now(timezone.utc).isoformat()
            await db.chat_conversations.update_one(
                {"conversation_id": conv_id, "user_id": user_id},
                {
                    "$push": {
                        "messages": {
                            "$each": [
                                user_msg_doc.model_dump(),
                                assistant_msg_doc.model_dump(),
                            ]
                        }
                    },
                    "$set": {"updated_at": now},
                    "$inc": {"message_count": 2},
                },
            )
            ctx = trust_context
            return ChatResponse(
                message=assistant_msg_doc,
                conversation_id=conv_id,
                trust_context_summary={
                    "trust_name": ctx.get("trust", {}).get("name", trust_name),
                    "health_score": ctx.get("health_score", {}).get("total", 0),
                    "health_color": ctx.get("health_score", {}).get("color", "red"),
                    "upcoming_deadlines": ctx.get("upcoming_deadlines", [])[:3],
                    "pending_items": ctx.get("pending_items", [])[:3],
                    "beneficiary_count": len(ctx.get("beneficiaries", [])),
                },
                has_pending_actions=False,
            )

    # 6e. Guided Minutes deterministic branch (Phase 1, 2026-12-10)
    if intent == "guided_minutes":
        gm_result = await dispatch_guided_minutes(
            user_message=request.message,
            intent=intent,
            entities=entities,
            user_id=user_id,
            trust_id=trust_id,
            trust_context=trust_context,
            conversation_history=history_for_ai,
        )
        assistant_msg_doc = ChatMessage(
            role="assistant",
            content=gm_result.get("message", ""),
            action_card=ChatAction(
                type=gm_result.get("action_card", {}).get("type", "guided_minutes_preview"),
                data=gm_result.get("action_card", {}).get("data", {}),
                requires_confirmation=gm_result.get("action_card", {}).get("requires_confirmation", False),
                confirmation_status="pending",
                conversation_id=conv_id,
                assistant_message_id=None,
            ) if gm_result.get("action_card") else None,
            citation_note=gm_result.get("citation_note"),
            unknown_note=gm_result.get("unknown_note"),
            caveat=gm_result.get("caveat"),
            suggested_replies=gm_result.get("suggested_replies"),
            asset_progress=gm_result.get("asset_progress"),
        )
        user_msg_doc = ChatMessage(role="user", content=request.message)
        now = datetime.now(timezone.utc).isoformat()
        await db.chat_conversations.update_one(
            {"conversation_id": conv_id, "user_id": user_id},
            {
                "$push": {
                    "messages": {
                        "$each": [
                            user_msg_doc.model_dump(),
                            assistant_msg_doc.model_dump(),
                        ]
                    }
                },
                "$set": {"updated_at": now},
                "$inc": {"message_count": 2},
            }
        )
        ctx = trust_context
        return ChatResponse(
            message=assistant_msg_doc,
            conversation_id=conv_id,
            trust_context_summary={
                "trust_name": ctx.get("trust", {}).get("name", trust_name),
                "health_score": ctx.get("health_score", {}).get("total", 0),
                "health_color": ctx.get("health_score", {}).get("color", "red"),
                "upcoming_deadlines": ctx.get("upcoming_deadlines", [])[:3],
                "pending_items": ctx.get("pending_items", [])[:3],
                "beneficiary_count": len(ctx.get("beneficiaries", [])),
            },
            has_pending_actions=bool(gm_result.get("action_card")),
        )

    # 6f. Trust Funding Preparation deterministic branch (v1, 2026-12-12)
    if intent == "prepare_funding":
        from funding_flow_engine import dispatch_funding_flow
        ff_result = await dispatch_funding_flow(
            user_message=request.message,
            intent=intent,
            entities=entities,
            user_id=user_id,
            trust_id=trust_id,
            trust_context=trust_context,
            conversation_history=history_for_ai,
        )
        action_card_data = ff_result.get("action_card")
        assistant_msg_doc = ChatMessage(
            role="assistant",
            content=ff_result.get("message", ""),
            action_card=ChatAction(
                type=action_card_data.get("type", "funding_flow"),
                data=action_card_data.get("data", {}),
                requires_confirmation=action_card_data.get("requires_confirmation", True),
                confirmation_status="pending",
                conversation_id=conv_id,
                assistant_message_id=None,
                warning_summary=None,
                doctrine_hint=None,
            ) if action_card_data else None,
            citation_note=ff_result.get("citation_note"),
            unknown_note=ff_result.get("unknown_note"),
            caveat=ff_result.get("caveat"),
            card_type=None,
            document_grounded=None,
            suggested_replies=None,
            asset_progress=None,
        )
        user_msg_doc = ChatMessage(role="user", content=request.message)
        now = datetime.now(timezone.utc).isoformat()
        await db.chat_conversations.update_one(
            {"conversation_id": conv_id, "user_id": user_id},
            {
                "$push": {
                    "messages": {
                        "$each": [
                            user_msg_doc.model_dump(),
                            assistant_msg_doc.model_dump(),
                        ]
                    }
                },
                "$set": {"updated_at": now},
                "$inc": {"message_count": 2},
            }
        )
        ctx = trust_context
        return ChatResponse(
            message=assistant_msg_doc,
            conversation_id=conv_id,
            trust_context_summary={
                "trust_name": ctx.get("trust", {}).get("name", trust_name),
                "health_score": ctx.get("health_score", {}).get("total", 0),
                "health_color": ctx.get("health_score", {}).get("color", "red"),
                "upcoming_deadlines": ctx.get("upcoming_deadlines", [])[:3],
                "pending_items": ctx.get("pending_items", [])[:3],
                "beneficiary_count": len(ctx.get("beneficiaries", [])),
            },
            has_pending_actions=bool(ff_result.get("action_card")),
        )

    # 5b. AI budget gate (2026-10-17 deep-audit C1): chat was the untracked AI
    # spend hole — 120/hour + 200/day caps + monthly budget + usage recording now
    # wrap every chat LLM call, batch and stream alike.
    from ai_budget import guard_chat_ai_call, record_ai_usage
    await guard_chat_ai_call(user_id, db)

    ai_response = await generate_response(
        intent=intent,
        entities=entities,
        user_message=inject_into_user_content(request.message, retrieval_block)
            + await _education_library_block(request.message, intent),
        trust_context=trust_context,
        conversation_history=history_for_ai,
        ai_client_module=None,
    )
    # Real token metering (2026-12-20): record what the provider reported rather
    # than a flat per-call guess, so the budget kill-switch sees actual spend.
    try:
        import openrouter_client as _orc
        _tok = _orc.last_token_usage()
    except Exception:
        _tok = None
    await record_ai_usage(user_id, "chat", db=db, usage=_tok)

    # 7. Build action card if applicable
    # Prod 500 fix (2026-09-22, error_logs 19:49+): OpenRouter occasionally
    # emits action_card as a plain string (e.g. "create_minutes") instead of
    # an object — .get() on str crashed the whole /ai/chat route. Only
    # dict-shaped cards are usable; anything else degrades to "no card".
    action_card = None
    _card_payload = ai_response.get("action_card")
    if isinstance(_card_payload, dict) and _card_payload.get("type"):
        action_data = _card_payload
        # Attach doctrine hint to mapped action cards.
        hint = doctrine_hint_for_action(action_data.get("type", f"{intent}_preview"))
        if hint:
            action_data["doctrine_hint"] = hint
        action_card = ChatAction(
            type=action_data.get("type", f"{intent}_preview"),
            data=action_data.get("data", {}),
            requires_confirmation=action_data.get("requires_confirmation", requires_confirmation(intent)),
            confirmation_status="pending",
            conversation_id=conv_id,
            assistant_message_id=None,
        )

    # 7b. Multi-turn card refinement (2026-12-28 acceptance session) — batch
    # path mirrors the stream path. See action_card_refinement for why: a
    # follow-up turn that answers a pending card's question must merge into
    # that card, not append prose claiming it did.
    _refine_note = None
    if action_card is None:
        try:
            from action_card_refinement import refine_pending_card, persist_merged_card
            _merged, _midx, _refine_note, _blocked = await refine_pending_card(
                db=db,
                conversation_id=conv_id,
                user_id=user_id,
                message=request.message,
                intent=intent,
                entities=entities,
                trust_context=trust_context,
                trust_id=trust_id,
            )
            if _merged and _midx is not None:
                await persist_merged_card(
                    db=db, conversation_id=conv_id, user_id=user_id,
                    index=_midx, merged_card=_merged,
                )
            if _blocked:
                _refine_note = (
                    "The pending card could not be updated: "
                    f"{_blocked.get('reason')}. Tell the member what is missing "
                    "or wrong, and do not claim the card was updated."
                )
        except Exception as _refine_err:
            logger.warning("card refinement failed (non-fatal): %s", _refine_err)
    if _refine_note and not action_card:
        ai_response["message"] = f"{ai_response.get('message', '')}\n\n{_refine_note}"


    # 8. Save user message
    user_msg_doc = ChatMessage(
        role="user",
        content=request.message,
    )

    # 9. Save assistant message
    # Day-0 audit: no-fabricated-capability guard. Plain-text replies that
    # claim a vault/document/alert action with no execution_result in the
    # turn are rewritten to the honest form (see capability_guard.py).
    # For non-streaming path we also consult the ledger if a claim is detected
    # and this turn carries an action card, so legitimate post-approval claims
    # survive the guard.
    execution_result_for_guard = action_card.model_dump().get("execution_result") if action_card else None
    card_for_guard = action_card.model_dump() if action_card else None
    # Ledger pre-verify (2026-12-02 review blocker (b)): the guard is sync and
    # must never asyncio.run inside this running loop; a detected claim with no
    # successful execution this turn is checked against the ledger HERE, and a
    # completed receipt shields the legitimate text from the honest rewrite.
    if capability_claim_detected(ai_response.get("message", "")) and not execution_result_for_guard:
        try:
            if await verify_claim_against_ledger(
                conv_id,
                card_for_guard.get("type") if card_for_guard else "",
                card_for_guard.get("data") if card_for_guard else {},
            ):
                execution_result_for_guard = {"success": True, "ledger_receipt": True}
        except Exception as _ledger_err:
            logger.warning(f"Ledger claim pre-verify failed (non-stream): {_ledger_err}")
    assistant_text, _capability_flagged = apply_capability_guard(
        ai_response.get("message", "I'm not sure how to respond. Could you rephrase that?"),
        execution_result=execution_result_for_guard,
        conversation_id=conv_id,
        action_type=card_for_guard.get("type") if card_for_guard else None,
        action_data=card_for_guard.get("data") if card_for_guard else None,
    )
    assistant_msg_doc = ChatMessage(
        role="assistant",
        content=assistant_text,
        action_card=action_card,
        citation_note=ai_response.get("citation_note"),
        unknown_note=ai_response.get("unknown_note"),
        caveat=ai_response.get("caveat"),
    )

    # Update conversation in MongoDB
    now = datetime.now(timezone.utc).isoformat()
    await db.chat_conversations.update_one(
        {"conversation_id": conv_id, "user_id": user_id},
        {
            "$push": {
                "messages": {
                    "$each": [
                        user_msg_doc.model_dump(),
                        assistant_msg_doc.model_dump(),
                    ]
                }
            },
            "$set": {"updated_at": now},
            "$inc": {"message_count": 2},
        }
    )

    # 10. Build trust context summary for the Snapshot column
    ctx = trust_context
    trust_context_summary = {
        "trust_name": ctx.get("trust", {}).get("name", trust_name),
        "health_score": ctx.get("health_score", {}).get("total", 0),
        "health_color": ctx.get("health_score", {}).get("color", "red"),
        "upcoming_deadlines": ctx.get("upcoming_deadlines", [])[:3],
        "pending_items": ctx.get("pending_items", [])[:3],
        "beneficiary_count": len(ctx.get("beneficiaries", [])),
    }

    # 11. Check for pending actions (any unapproved action cards)
    pending_count = await db.chat_conversations.count_documents({
        "user_id": user_id,
        "messages": {
            "$elemMatch": {
                "role": "assistant",
                "action_card.confirmation_status": "pending",
            }
        },
    })

    response_time = (datetime.now(timezone.utc) - start_time).total_seconds()
    logger.info(
        f"CHAT | user={user_id} | trust={trust_id} | conversation={conv_id} | "
        f"intent={intent} | response_time={response_time:.2f}s | "
        f"has_action={'yes' if action_card else 'no'}"
    )

    # --- Measurement framework telemetry (#7) ---
    # Lightweight structured event for behavioral analytics. Queries are
    # kept minimal (count_documents only) to avoid adding latency.
    try:
        # Count messages in this conversation to determine if this is the first
        # message (activation tracking) vs. a follow-up (engagement)
        msg_count = conversation.get("message_count", 0) if conversation else 0
        is_first_message = msg_count == 0

        # Health score for score-delta tracking
        health_total = ctx.get("health_score", {}).get("total", 0)

        await db.chat_telemetry.insert_one({
            "timestamp": now,
            "user_id": user_id,
            "trust_id": trust_id,
            "conversation_id": conv_id,
            "intent": intent,
            "response_time_s": round(response_time, 2),
            "has_action_card": action_card is not None,
            "action_card_type": action_card.type if action_card else None,
            "is_first_message": is_first_message,
            "health_score": health_total,
            "message_length": len(request.message),
            # For fallback-rate tracking: we log whether the user subsequently
            # visits a Dashboard page after this chat message (joined at query time)
        })
        # Apology-loop telemetry (2026-12-04 LANE3)
        try:
            from apology_detector import update_apology_telemetry_payload
            _all_messages = messages + [
                {"role": "user", "content": request.message},
                {"role": "assistant", "content": assistant_msg_doc.content},
            ]
            telemetry_payload = update_apology_telemetry_payload({}, _all_messages)
            if telemetry_payload.get("apology_loop_detected"):
                telemetry_payload["timestamp"] = now
                telemetry_payload["user_id"] = user_id
                telemetry_payload["conversation_id"] = conv_id
                await db.chat_telemetry.update_one(
                    {"timestamp": now, "user_id": user_id, "conversation_id": conv_id},
                    {"$set": telemetry_payload},
                    upsert=True,
                )
        except Exception:
            logger.debug("Apology telemetry update failed (non-critical)", exc_info=True)
    except Exception as e:
        logger.debug(f"Telemetry write failed (non-critical): {e}")

    return ChatResponse(
        message=assistant_msg_doc,
        conversation_id=conv_id,
        trust_context_summary=trust_context_summary,
        has_pending_actions=pending_count > 0,
        intent=intent,
    )


@router.get("/chat/conversations")
async def list_conversations(
    trust_id: Optional[str] = None,
    limit: int = 20,
    user: dict = Depends(require_write_access),
):
    """List recent conversations for the user."""
    query = {"user_id": user["user_id"]}
    if trust_id:
        query["trust_id"] = trust_id

    # Fetch conversations — include messages with $slice to get last message for preview
    # Note: message_count here will be approximate (1 if has messages, 0 if empty)
    # The total message count is stored on the conversation document
    convs = await db.chat_conversations.find(
        query,
        {"_id": 0, "conversation_id": 1, "title": 1, "updated_at": 1, "trust_id": 1, "messages": {"$slice": -1}}
    ).sort("updated_at", -1).limit(min(limit, 50)).to_list(limit)

    result = []
    for c in convs:
        messages = c.get("messages", [])
        last_msg = ""
        if messages:
            last_msg = messages[-1].get("content", "")[:80]

        result.append({
            "conversation_id": c["conversation_id"],
            "title": c.get("title", "Conversation"),
            "message_count": c.get("message_count", len(messages) if messages else 0),
            "last_message_preview": last_msg,
            "updated_at": c.get("updated_at", ""),
            "trust_id": c.get("trust_id"),
        })

    return {"conversations": result}


@router.get("/chat/conversations/{conversation_id}")
async def get_conversation(
    conversation_id: str,
    user: dict = Depends(require_write_access),
):
    """Get a full conversation by ID."""
    conv = await db.chat_conversations.find_one(
        {"conversation_id": conversation_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return conv


@router.delete("/chat/conversations/{conversation_id}")
async def delete_conversation(
    conversation_id: str,
    request: Request = None,
    user: dict = Depends(require_write_access),
):
    """
    Delete a conversation.

    2026-10-23 council P0 — DELETE PROVENANCE. A conversation deletion used
    to be completely unlogged: the document disappeared with no trace of who
    removed it. An audit_logs row is now written BEFORE the delete commits,
    carrying the actor, the impersonation attribution, the record type/id,
    the timestamp and a snapshot summary (title, trust, message count).
    """
    from exec_hardening import audit_member_deletion

    conv = await db.chat_conversations.find_one(
        {"conversation_id": conversation_id, "user_id": user["user_id"]},
        {"_id": 0},
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    # Audit BEFORE the delete commits.
    await audit_member_deletion(
        db,
        actor_user_id=user["user_id"],
        record_type="chat_conversations",
        record_id=conversation_id,
        record=conv,
        trust_id=conv.get("trust_id", ""),
        request=request,
        action="chat_conversation_deleted",
    )

    result = await db.chat_conversations.delete_one({
        "conversation_id": conversation_id,
        "user_id": user["user_id"],
    })
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"message": "Conversation deleted"}


class ConfirmActionRequest(BaseModel):
    action: str = Field(..., description="Action to take: approve, reject, or edit")
    edited_data: Optional[dict] = Field(None, description="Updated data if action=edit")


# Maps action_card type to the backend write endpoint and field mappings
ACTION_EXECUTION_MAP = {
    "distribution_preview": {
        "endpoint_type": "distribution",
        "field_map": {
            "beneficiary_name": "beneficiary_name",
            "amount": "amount",
            "purpose": "purpose_classification",
            "date": "date",
            "from_account": "notes",
        },
    },
    "asset_preview": {
        "endpoint_type": "asset",
        "field_map": {
            "asset_type": "category",
            "description": "description",
            "asset_name": "description",
            "value": "approximate_value",
            "asset_value": "approximate_value",
            "date_acquired": "date_conveyed",
            # 2026-12-23 (kit): was mapped into notes (string), so an int
            # ownership_pct failed string validation and 500'd the approval.
            "ownership_pct": "ownership_pct",
        },
    },
    "contribute_asset_preview": {
        "endpoint_type": "contribute_asset",
        "field_map": {
            "asset_type": "category",
            "description": "description",
            "asset_name": "description",
            "value": "approximate_value",
            "asset_value": "approximate_value",
            "date_acquired": "date_conveyed",
            "contribution_date": "date_conveyed",
            "meeting_date": "meeting_date",
            "participants": "participants_text",
            "grantor_name": "grantor_name",
            "ownership_pct": "ownership_pct",
            # 2026-12-24 (kit): title identifiers. field_map is a strict
            # allowlist, so without these keys an APN or legal description read
            # from an uploaded deed was dropped before the handler saw it.
            "identifier": "identifier",
            "apn": "identifier",
            "parcel_number": "identifier",
            "account_number": "identifier",
            "vin": "identifier",
            "location": "location",
            "legal_description": "location",
            "address": "location",
            "property_address": "location",
        },
    },
    "asset_update_preview": {
        "endpoint_type": "asset_update",
        "field_map": {
            "asset_description": "asset_description",
            # 2026-12-23: the AI emits asset_name (see prod card
            # conv_b7598119ee5e); asset_description was the only accepted key, so
            # the name was dropped and the handler saw an empty description.
            "asset_name": "asset_description",
            "new_value": "new_value",
            "new_description": "new_description",
            "valuation_date": "valuation_date",
            "notes": "notes",
        },
    },
    "distribution_minutes_preview": {
        "endpoint_type": "distribution_minutes",
        "field_map": {
            "distribution_id": "distribution_id",
            "meeting_date": "meeting_date",
            "participants": "participants_text",
            "decisions": "decisions_text",
        },
    },
    "minutes_preview": {
        "endpoint_type": "minutes",
        "field_map": {
            "minutes_type": "minutes_type",
            "meeting_date": "meeting_date",
            "participants": "participants_text",
            "decisions": "decisions_text",
            "trust_name": "notes",
        },
    },
    "beneficiary_preview": {
        "endpoint_type": "beneficiary",
        "field_map": {
            "name": "holder_name",
            "email": "email",
            "phone": "phone",
            "allocation_pct": "units",
        },
    },
    "beneficiary_update_preview": {
        "endpoint_type": "beneficiary_update",
        "field_map": {
            "beneficiary_name": "holder_name",
            "email": "email",
            "phone": "phone",
            "notes": "notes",
        },
    },
    "beneficiary_removal_preview": {
        "endpoint_type": "beneficiary_removal",
        "field_map": {
            "beneficiary_name": "holder_name",
            "reason": "reason",
        },
    },
    "certificate_preview": {
        "endpoint_type": "send_certificate",
        "field_map": {
            "beneficiary_name": "holder_name",
            # 2026-12-23: prod card conv_6e546ea3cb7f carries email_address;
            # only "email" was accepted, so the address was silently dropped.
            "email_address": "email",
            "email": "email",
            "notes": "notes",
        },
    },
    "distribution_cancel_preview": {
        "endpoint_type": "distribution_cancel",
        "field_map": {
            "beneficiary_name": "beneficiary_name",
            "amount": "amount",
            "date": "date",
        },
    },
    "document_upload_preview": {
        "endpoint_type": "document_upload",
        "field_map": {
            "title": "title",
            "category": "category",
            "notes": "notes",
        },
    },
    "compensation_plan_preview": {
        "endpoint_type": "compensation_plan",
        "field_map": {
            "trustee_name": "trustee_name",
            "annual_amount": "annual_amount",
            "fee_type": "fee_type",
            "effective_date": "effective_date",
            "role": "role",
        },
    },
    "compensation_payment_preview": {
        "endpoint_type": "compensation_payment",
        "field_map": {
            "trustee_name": "trustee_name",
            "amount": "amount",
            "date": "date",
            "classification_text": "classification_text",
        },
    },
    "investment_preview": {
        "endpoint_type": "investment",
        "field_map": {
            "asset_name": "asset_name",
            "asset_type": "asset_type",
            "cost_basis": "cost_basis",
            "purchase_date": "purchase_date",
            "current_value": "current_value",
            "quantity": "quantity",
            "unit": "unit",
            "custodian": "custodian",
            "notes": "notes",
        },
    },
    "task_preview": {
        "endpoint_type": "task",
        "field_map": {
            "task_type": "task_type",
            "description": "description",
            "due_date": "due_date",
            "priority": "priority",
        },
    },
    "transaction_preview": {
        "endpoint_type": "transaction",
        "field_map": {
            "type": "transaction_type",
            "amount": "amount",
            "category": "category",
            "date": "date",
            "description": "description",
        },
    },
    "settings_update_preview": {
        "endpoint_type": "settings_update",
        "field_map": {
            "field": "field",
            "value": "value",
        },
    },
    "entity_preview": {
        "endpoint_type": "entity",
        "field_map": {
            "name": "name",
            # 2026-12-23: prod card conv_9ed6623fc928 carries entity_name.
            # Only "name" was accepted, so it was dropped and the handler built
            # EntityCreate(name="") — a silently blank-named entity.
            "entity_name": "name",
            "entity_type": "entity_type",
            "legal_name": "legal_name",
            "governing_law": "governing_law",
            "ein": "ein",
            "formation_date": "formation_date",
            "trustee_names": "trustee_names",
            "member_names": "member_names",
            "manager_names": "manager_names",
        },
    },
    "alert_dismiss": {
        "endpoint_type": "alert_dismiss",
        "field_map": {
            "criterion_name": "criterion_name",
        },
    },
    "class_beneficiary_preview": {
        "endpoint_type": "class_beneficiary",
        "field_map": {
            "class_type": "class_type",
            "description": "description",
            "percentage": "percentage",
            "notes": "notes",
        },
    },
    "class_beneficiary_removal_preview": {
        "endpoint_type": "class_beneficiary_removal",
        "field_map": {
            "class_name": "class_name",
            "class_type": "class_type",
            "reason": "reason",
        },
    },
    # ── Wave 3: DELETE / PATCH / SIMULATION / WIZARD ──
    "distribution_delete_preview": {
        "endpoint_type": "distribution_delete",
        "field_map": {
            "record_id": "distribution_id",
            "beneficiary_name": "beneficiary_name",
            "amount": "amount",
            "date": "date",
        },
    },
    "distribution_patch_preview": {
        "endpoint_type": "distribution_patch",
        "field_map": {
            "record_id": "distribution_id",
            "beneficiary_name": "beneficiary_name",
            "amount": "amount",
            "purpose": "purpose_classification",
            "date": "date",
            "notes": "notes",
        },
    },
    "minutes_delete_preview": {
        "endpoint_type": "minutes_delete",
        "field_map": {
            "record_id": "minutes_id",
            "minutes_type": "minutes_type",
            "meeting_date": "meeting_date",
        },
    },
    "minutes_patch_preview": {
        "endpoint_type": "minutes_patch",
        "field_map": {
            "record_id": "minutes_id",
            "minutes_type": "minutes_type",
            "meeting_date": "meeting_date",
            "participants": "participants_text",
            "decisions": "decisions_text",
        },
    },
    "task_delete_preview": {
        "endpoint_type": "task_delete",
        "field_map": {
            "record_id": "task_id",
            "title": "title",
        },
    },
    "task_patch_preview": {
        "endpoint_type": "task_patch",
        "field_map": {
            "record_id": "task_id",
            "task_type": "task_type",
            "description": "description",
            "due_date": "due_date",
            "priority": "priority",
        },
    },
    "transaction_delete_preview": {
        "endpoint_type": "transaction_delete",
        "field_map": {
            "record_id": "transaction_id",
            "amount": "amount",
            "date": "date",
        },
    },
    "transaction_patch_preview": {
        "endpoint_type": "transaction_patch",
        "field_map": {
            "record_id": "transaction_id",
            "amount": "amount",
            "category": "category",
            "date": "date",
            "description": "description",
        },
    },
    "asset_delete_preview": {
        "endpoint_type": "asset_delete",
        "field_map": {
            "record_id": "item_id",
            "description": "description",
        },
    },
    "asset_patch_preview": {
        "endpoint_type": "asset_patch",
        "field_map": {
            "record_id": "item_id",
            "asset_description": "asset_description",
            "new_value": "new_value",
            "new_description": "new_description",
            "valuation_date": "valuation_date",
            "notes": "notes",
        },
    },
    "distribution_simulation_preview": {
        "endpoint_type": "distribution_simulation",
        "field_map": {
            "beneficiary_name": "beneficiary_name",
            "amount": "amount",
            "purpose": "purpose",
            "date": "date",
        },
    },
    "quarterly_review_preview": {
        "endpoint_type": "quarterly_review",
        "field_map": {},
    },
}


async def _exec_distribution(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: distribution."""
    # Route through the real distribution router to ensure validation,
    # activity logging, onboarding updates, and email notifications.
    from routers.distributions import create_distribution as _create_dist
    from models import DistributionCreate, PurposeClassification
    from fastapi import BackgroundTasks
    from purpose_resolution import resolve_purpose, PurposeResolutionError

    try:
        purpose_enum = resolve_purpose(mapped_data.pop("purpose_classification", None))
    except PurposeResolutionError as exc:
        # No silent default. Ask the user which purpose fits.
        return {"success": False, "error": str(exc), "needs_clarification": "purpose"}

    dist_create = DistributionCreate(
        trust_id=trust_id,
        beneficiary_name=mapped_data.get("beneficiary_name", "Unknown"),
        amount=float(mapped_data.get("amount", 0)),
        date=mapped_data.get("date", datetime.now(timezone.utc).strftime("%Y-%m-%d")),
        purpose_classification=purpose_enum,
        notes=mapped_data.get("notes", ""),
        is_benevolence=False,
    )
    # Fetch user dict for the router call
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    result = await _create_dist(
        dist=dist_create,
        background_tasks=BackgroundTasks(),
        user=user_doc,
    )
    # Distribution is created in "review" status with solvency_confirmed=False.
    # The chat must tell the user to confirm solvency on the Distributions page.
    return {
        "success": True,
        "record_id": result.distribution_id,
        "endpoint": "distributions",
        "requires_solvency_confirmation": True,
        "solvency_link": f"/distributions?approve={result.distribution_id}",
    }

    


async def _exec_asset(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: asset."""
    # Route through the real schedule_a router to ensure validation.
    from routers.schedule_a import create_schedule_a_item as _create_asset
    from models import ScheduleAItemCreate, AssetCategory
    from fastapi import BackgroundTasks

    category = mapped_data.pop("category", "other_property")
    # 2026-12-23 (kit): normalize display labels ("Financial Account") instead
    # of silently filing every unrecognized label under other_property.
    category_enum = AssetCategory.coerce(category) or AssetCategory.other_property

    asset_create = ScheduleAItemCreate(
        trust_id=trust_id,
        category=category_enum,
        description=mapped_data.get("description", ""),
        approximate_value=mapped_data.get("approximate_value"),
        date_conveyed=mapped_data.get("date_conveyed", datetime.now(timezone.utc).strftime("%Y-%m-%d")),
        notes=mapped_data.get("notes", ""),
    )
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    result = await _create_asset(item=asset_create, user=user_doc)
    # Update onboarding (schedule_a router doesn't call auto_update_onboarding)
    try:
        from dependencies import auto_update_onboarding
        await auto_update_onboarding(user_id, trust_id)
    except Exception as e:
        # 2026-10-23 council P0: a swallowed onboarding failure left the
        # member's checklist silently out of date with no trace anywhere.
        logger.warning(f"auto_update_onboarding failed after action (user={user_id}, trust={trust_id}): {e}")
    return {"success": True, "record_id": result.item_id, "endpoint": "schedule-a"}

    


async def _exec_asset_update(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: asset_update."""
    # Route through the schedule_a router's update_schedule_a_item to
    # enforce ownership verification and validation. Adds audit logging
    # for the valuation update.
    from routers.schedule_a import update_schedule_a_item as _update_asset
    from models import ScheduleAItemUpdate

    # Look up the existing asset by description (fuzzy match)
    asset_desc = mapped_data.get("asset_description", "")
    if not asset_desc:
        return {"success": False, "error": "Asset description is required to identify which asset to update."}

    # Try exact match first, then partial match
    existing = await db.schedule_a_items.find_one({
        "trust_id": trust_id,
        "user_id": user_id,
        "status": "active",
        "description": {"$regex": re.escape(asset_desc), "$options": "i"}
    })

    if not existing:
        # Try broader partial match
        existing = await db.schedule_a_items.find_one({
            "trust_id": trust_id,
            "user_id": user_id,
            "status": "active",
            "description": {"$regex": re.escape(asset_desc.split()[0]), "$options": "i"}
        })

    if not existing:
        return {"success": False, "error": f"Could not find an active asset matching '{asset_desc}'. Please check the description and try again."}

    # Build the ScheduleAItemUpdate model with only provided fields
    update_kwargs = {}
    if mapped_data.get("new_value") is not None:
        update_kwargs["approximate_value"] = float(mapped_data["new_value"])
    if mapped_data.get("new_description"):
        update_kwargs["description"] = mapped_data["new_description"]
    if mapped_data.get("notes"):
        update_kwargs["notes"] = mapped_data["notes"]

    # Always record the valuation date via notes append
    valuation_date = mapped_data.get("valuation_date") or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    if "notes" in update_kwargs:
        update_kwargs["notes"] = f"{update_kwargs['notes']} | Valuation date: {valuation_date}"
    else:
        update_kwargs["notes"] = f"Valuation date: {valuation_date}"

    if not update_kwargs:
        return {"success": False, "error": "No update fields provided."}

    asset_update = ScheduleAItemUpdate(**update_kwargs)

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _update_asset(
            item_id=existing["item_id"],
            update=asset_update,
            user=user_doc,
        )
        # Audit log the asset valuation update
        from utils.audit import log_audit_event
        await log_audit_event(
            user_id=user_id,
            action="asset_updated",
            entity_type="schedule_a_item",
            entity_id=existing["item_id"],
            details={
                "trust_id": trust_id,
                "description": existing.get("description", ""),
                "fields_changed": list(update_kwargs.keys()),
                "valuation_date": valuation_date,
            },
        )
        return {"success": True, "record_id": existing["item_id"], "endpoint": "schedule-a"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to update asset: {str(e)}"}

    


async def _exec_minutes(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: minutes."""
    # Route through the real minutes router to ensure validation,
    # onboarding updates, and email notifications.
    # Fix 4b: chat minutes must be status="draft", not "finalized".
    from routers.minutes import create_minutes as _create_minutes
    from models import MinutesCreate, MinutesType
    from fastapi import BackgroundTasks
    from minutes_type_normalizer import (
        resolve_minutes_type,
        build_type_fallback_caveat,
        GENERAL as _GENERAL_TYPE,
    )

    # ── 1. TYPE NORMALIZATION (2026-10-23) ────────────────────────────────
    # The intent-extractor LLM emits human wording ("Quarterly Review",
    # "annual meeting"). MinutesType(value) raised ValueError on those and
    # the old code SILENTLY downgraded to general — the member asked for
    # quarterly minutes and got a generic shell (Jerel Kratt, 2026-10-23).
    # Now: normalize + alias-map; if it still fails, do NOT quietly drop it.
    raw_minutes_type = mapped_data.pop("minutes_type", None)
    context_text = " ".join(
        str(mapped_data.get(k, "") or "")
        for k in ("notes", "decisions_text", "participants_text", "trust_name")
    )
    valid_types = tuple(m.value for m in MinutesType)
    resolved_type, type_caveat = resolve_minutes_type(
        raw_minutes_type,
        context_text=context_text,
        valid_types=valid_types,
    )
    if resolved_type is None:
        # Unresolvable type. Preferred behavior per the fix spec: use an
        # intent-derived fallback BUT attach a caveat so the member sees the
        # substitution. We never silently save a "general" record without
        # telling the member.
        resolved_type = _GENERAL_TYPE
        type_caveat = build_type_fallback_caveat(raw_minutes_type, resolved_type)
        logger.warning(
            "MINUTES_TYPE_FALLBACK | trust=%s user=%s raw=%r -> %r | %s",
            trust_id, user_id, raw_minutes_type, resolved_type, type_caveat,
        )
    elif type_caveat:
        logger.warning(
            "MINUTES_TYPE_NORMALIZED | trust=%s user=%s raw=%r -> %r | %s",
            trust_id, user_id, raw_minutes_type, resolved_type, type_caveat,
        )
    try:
        minutes_type_enum = MinutesType(resolved_type)
    except ValueError:
        # Defensive: the normalizer only returns valid enum values, but if the
        # enum changes underneath us, fail loudly instead of downgrading.
        logger.error(
            "MINUTES_TYPE_INVALID_ENUM | trust=%s user=%s raw=%r resolved=%r",
            trust_id, user_id, raw_minutes_type, resolved_type,
        )
        return {
            "success": False,
            "error": (
                f"I could not determine the type of minutes to create "
                f"(received '{raw_minutes_type}'). Please edit the action card "
                f"and choose a minutes type, or ask for the meeting type by name."
            ),
            "endpoint": "minutes",
        }

    participants_text = mapped_data.get("participants_text", "")
    if isinstance(participants_text, list):
        participants_text = ", ".join(participants_text)

    decisions_text = mapped_data.get("decisions_text", "")
    if isinstance(decisions_text, list):
        decisions_text = "; ".join(decisions_text)

    meeting_date = mapped_data.get("meeting_date") or ""

    # ── 1b. Carry the template's own declared fields (2027-01-01, walkthrough) ──
    # ACTION_EXECUTION_MAP["minutes_preview"].field_map is the generic meeting
    # shell (meeting_date / participants / decisions / trust_name / minutes_type),
    # so an extracted `new_trustee_name` or `effective_date` was dropped here and
    # template_data arrived empty. The draft then rendered "[Trustee Name]" and a
    # gap list, on a template whose fields the member had just supplied.
    #
    # Fields are admitted only when the resolved template declares them, so a
    # hallucinated or cross-template key cannot reach the generator as content.
    try:
        from routers.template_registry import get_template_definition as _get_tpl
        _tpl = _get_tpl(resolved_type) or {}
        _declared = {
            f.get("name") for f in (_tpl.get("fields") or []) if f.get("name")
        }
    except Exception:  # noqa: BLE001 — prefill must never raise
        _declared = set()
    template_fields = {
        k: v for k, v in mapped_data.items()
        if k in _declared and v not in (None, "")
    }

    # ── 2. PREFILL from trust data on file (2026-10-23) ───────────────────
    # "fill out with my information on file" must produce a real draft, not
    # an empty shell. For non-general types we load the trust document and
    # generate the template document through the existing minutes template
    # engine (routers/minutes.generate_template_document).
    prefill = await _build_minutes_prefill(
        trust_id=trust_id,
        user_id=user_id,
        minutes_type=resolved_type,
        meeting_date=meeting_date,
        participants_text=participants_text,
        decisions_text=decisions_text,
        template_fields=template_fields,
    )
    if prefill.get("participants_text"):
        participants_text = prefill["participants_text"]
    if prefill.get("meeting_date"):
        meeting_date = prefill["meeting_date"]
    if prefill.get("decisions_text"):
        decisions_text = prefill["decisions_text"]

    minutes_create = MinutesCreate(
        trust_id=trust_id,
        minutes_type=minutes_type_enum,
        meeting_date=meeting_date or datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        participants_text=participants_text,
        decisions_text=decisions_text,
        status="draft",  # Fix 4b: draft, not finalized
        template_type=prefill.get("template_type"),
        sections=prefill.get("sections") or [],
        template_data=prefill.get("template_data") or {},
    )
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    result = await _create_minutes(
        minutes=minutes_create,
        background_tasks=BackgroundTasks(),
        user=user_doc,
    )
    # Onboarding update: minutes router only calls auto_update_onboarding
    # for finalized minutes, but chat creates drafts. Update here so
    # the onboarding checklist reflects that minutes were generated.
    try:
        from dependencies import auto_update_onboarding
        await auto_update_onboarding(user_id, trust_id)
    except Exception as e:
        # 2026-10-23 council P0: a swallowed onboarding failure left the
        # member's checklist silently out of date with no trace anywhere.
        logger.warning(f"auto_update_onboarding failed after action (user={user_id}, trust={trust_id}): {e}")
    out = {
        "success": True,
        "record_id": result.minutes_id,
        "endpoint": "minutes",
        "status": "draft",
        "minutes_type": resolved_type,
        # NOTE: the review link points at the minutes DETAIL route, which is
        # the page that renders the draft, its sections, and the "Edit Draft"
        # button. The old "/minutes/{id}/edit" path has no frontend route
        # (App.js defines /minutes/:minutesId only) — linking to it sent
        # members to a 404 page, which is part of why the draft was never
        # found (Jerel Kratt, 2026-10-23).
        "review_link": f"/minutes/{result.minutes_id}",
    }
    if type_caveat:
        out["caveat"] = type_caveat
    if prefill.get("prefilled"):
        out["prefilled"] = True
    return out


# ─────────────────────────────────────────────────────────────────────────────
# Minutes prefill from trust data on file (2026-10-23)
# ─────────────────────────────────────────────────────────────────────────────
# The minutes_type -> template_type map. The template registry
# (routers/template_registry.py) keys templates by template_type; the
# MinutesType enum carries both canonical types (quarterly, annual) and the
# template aliases (quarterly_review, annual_review, general_meeting).
_MINUTES_TYPE_TO_TEMPLATE = {
    # Identity entries first: the call site passes the RESOLVED enum value
    # (routers/chat.py `minutes_type=resolved_type`), never the phrase the member
    # typed, so an enum value that is not a key here can never reach its template.
    # Alias keys follow for callers that do pass raw wording.
    "acceptance_of_property": "acceptance_of_property",
    "accept property": "acceptance_of_property",
    "property acceptance": "acceptance_of_property",
    "accepting property": "acceptance_of_property",
    "acceptance of trust property": "acceptance_of_property",
    "annual_review": "annual_review",
    "annual": "annual_review",
    "appointment_additional_trustee": "appointment_additional_trustee",
    "appointment_successor_trustee": "appointment_successor_trustee",
    "assignment_of_personal_property": "assignment_of_personal_property",
    "assign personal property": "assignment_of_personal_property",
    "personal property assignment": "assignment_of_personal_property",
    "bank_account_authorization": "bank_account_authorization",
    "bank account": "bank_account_authorization",
    "bank account authorization": "bank_account_authorization",
    "authorize bank account": "bank_account_authorization",
    "add bank account": "bank_account_authorization",
    "beneficiary_distribution_notice": "beneficiary_distribution_notice",
    "distribution notice": "beneficiary_distribution_notice",
    "notify beneficiary": "beneficiary_distribution_notice",
    "beneficiary distribution notice": "beneficiary_distribution_notice",
    "beneficiary_loan": "beneficiary_loan",
    "beneficiary loan": "beneficiary_loan",
    "loan to beneficiary": "beneficiary_loan",
    "beneficiary_periodic_notice": "beneficiary_periodic_notice",
    "periodic notice": "beneficiary_periodic_notice",
    "periodic beneficiary notice": "beneficiary_periodic_notice",
    "beneficiary_receipt_release": "beneficiary_receipt_release",
    "beneficiary receipt": "beneficiary_receipt_release",
    "receipt and release": "beneficiary_receipt_release",
    "beneficiary receipt and release": "beneficiary_receipt_release",
    "beneficiary_request_denial": "beneficiary_request_denial",
    "deny request": "beneficiary_request_denial",
    "request denial": "beneficiary_request_denial",
    "denial of beneficiary request": "beneficiary_request_denial",
    "benevolence_approval": "benevolence_approval",
    "benevolence": "benevolence_approval",
    "charitable distribution": "benevolence_approval",
    "benevolence approval": "benevolence_approval",
    "bill_of_sale": "bill_of_sale",
    "bill of sale": "bill_of_sale",
    "sell asset": "bill_of_sale",
    "business_interest_acquisition": "business_interest_acquisition",
    "business interest": "business_interest_acquisition",
    "acquire business interest": "business_interest_acquisition",
    "change_of_situs": "change_of_situs",
    "change of situs": "change_of_situs",
    "change situs": "change_of_situs",
    "move trust situs": "change_of_situs",
    "conflict_of_interest": "conflict_of_interest",
    "conflict": "conflict_of_interest",
    "disclosure_of_interest": "conflict_of_interest",
    "self_dealing": "conflict_of_interest",
    "designation_of_beneficiaries": "designation_of_beneficiaries",
    "designate beneficiary": "designation_of_beneficiaries",
    "designate beneficiaries": "designation_of_beneficiaries",
    "beneficiary designation": "designation_of_beneficiaries",
    "disposition_of_asset": "disposition_of_asset",
    "dispose of asset": "disposition_of_asset",
    "asset disposition": "disposition_of_asset",
    "sell property": "disposition_of_asset",
    "distribution_to_beneficiaries": "distribution_to_beneficiaries",
    "distribution": "distribution_to_beneficiaries",
    "emergency_ratification": "emergency_ratification",
    "emergency ratification": "emergency_ratification",
    "ratify emergency action": "emergency_ratification",
    "evaluate_distribution": "evaluate_distribution",
    "evaluate distribution": "evaluate_distribution",
    "distribution evaluation": "evaluate_distribution",
    "assess distribution": "evaluate_distribution",
    "fiscal_year_election": "fiscal_year_election",
    "fiscal year": "fiscal_year_election",
    "fiscal year election": "fiscal_year_election",
    "general_assignment": "general_assignment",
    "general assignment": "general_assignment",
    "assign assets": "general_assignment",
    "general_meeting": "general_meeting",
    "grantor_trust_election": "grantor_trust_election",
    "grantor trust": "grantor_trust_election",
    "grantor trust election": "grantor_trust_election",
    "hems_distribution": "hems_distribution",
    "hems": "hems_distribution",
    "hems_distribution_approval": "hems_distribution",
    "initial_trustee_meeting": "initial_trustee_meeting",
    "insurance_authorization": "insurance_authorization",
    "insurance": "insurance_authorization",
    "insurance authorization": "insurance_authorization",
    "insure trust property": "insurance_authorization",
    "investment_policy": "investment_policy",
    "investment policy": "investment_policy",
    "set investment policy": "investment_policy",
    "investment policy review": "investment_policy",
    "loan_authorization": "loan_authorization",
    "loan": "loan_authorization",
    "loan authorization": "loan_authorization",
    "authorize loan": "loan_authorization",
    "borrow": "loan_authorization",
    "power_of_attorney": "power_of_attorney",
    "power of attorney": "power_of_attorney",
    "poa": "power_of_attorney",
    "quarterly_review": "quarterly_review",
    "quarterly": "quarterly_review",
    "real_estate_lease": "real_estate_lease",
    "lease": "real_estate_lease",
    "real estate lease": "real_estate_lease",
    "lease property": "real_estate_lease",
    "real_estate_purchase": "real_estate_purchase",
    "real estate purchase": "real_estate_purchase",
    "purchase real estate": "real_estate_purchase",
    "buy property": "real_estate_purchase",
    "reserve_account_resolution": "reserve_account_resolution",
    "reserve account": "reserve_account_resolution",
    "reserve account resolution": "reserve_account_resolution",
    "spending_authorization": "spending_authorization",
    "spending authorization": "spending_authorization",
    "authorize spending": "spending_authorization",
    "spending approval": "spending_authorization",
    "successor_trustee_acceptance": "successor_trustee_acceptance",
    "tax_filing_authorization": "tax_filing_authorization",
    "tax filing": "tax_filing_authorization",
    "tax filing authorization": "tax_filing_authorization",
    "authorize tax filing": "tax_filing_authorization",
    "trust_amendment": "trust_amendment",
    "amendment": "trust_amendment",
    "amend_trust": "trust_amendment",
    "restatement": "trust_amendment",
    "trust_termination": "trust_termination",
    "termination": "trust_termination",
    "terminate_trust": "trust_termination",
    "dissolution": "trust_termination",
    "trustee_compensation": "trustee_compensation",
    "compensation": "trustee_compensation",
    "trustee_direction": "trustee_direction",
    "trustee direction": "trustee_direction",
    "direction of trustee": "trustee_direction",
    "direct trustee": "trustee_direction",
    "trustee_indemnification_release": "trustee_indemnification_release",
    "indemnification": "trustee_indemnification_release",
    "trustee indemnification": "trustee_indemnification_release",
    "indemnify trustee": "trustee_indemnification_release",
    "trustee_resignation": "trustee_resignation",
    "trustee_departure": "trustee_resignation",
    "resignation": "trustee_resignation",
    "removal": "trustee_resignation",
    "trustee_death": "trustee_resignation",
    "trustee_incapacity": "trustee_resignation",
}


async def _next_relevant_meeting_date(trust_id: str, user_id: str, minutes_type: str) -> str:
    """
    Pick the most sensible meeting date when the card did not carry one.

    Preference order:
      1. The next upcoming quarterly/annual governance deadline on file.
      2. The next upcoming deadline of any kind for this trust.
      3. Today (the caller supplies the final default).
    """
    try:
        from datetime import date as _date
        today = _date.today()
        query = {
            "trust_id": trust_id,
            "user_id": user_id,
            "status": {"$ne": "completed"},
        }
        docs = await db.deadlines.find(query, {"_id": 0}).to_list(200)
        quarterly_cats = {"quarterly_review", "annual_review", "annual_meeting"}
        candidates = []
        for d in docs:
            due = d.get("due_date")
            if not due:
                continue
            try:
                due_date = due if isinstance(due, _date) else _date.fromisoformat(str(due)[:10])
            except (ValueError, TypeError):
                continue
            if due_date < today:
                continue
            is_primary = str(d.get("category", "")) in quarterly_cats
            candidates.append((0 if is_primary else 1, due_date, due))
        if candidates:
            candidates.sort(key=lambda x: (x[0], x[1]))
            return candidates[0][2]
    except Exception as e:  # noqa: BLE001 — prefill date is best-effort
        logger.warning("minutes prefill: next-relevant-date lookup failed: %s", e)
    return ""


_US_STATE_NAMES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia", "HI": "Hawaii",
    "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming",
}


def _state_display(value: str) -> str:
    """'CA' -> 'California'. A document that says "situs in CA" reads like a
    database dump; the two-letter code is storage, not prose."""
    if not value:
        return ""
    v = str(value).strip()
    return _US_STATE_NAMES.get(v.upper(), v)


def _fields_known_from_record(
    declared: set, template_data: dict, trust: dict, trust_name: str
) -> dict:
    """Declared template fields we can answer from the trust record itself.

    Found in walkthrough 2 (2027-01-01): change_of_situs rendered
    "principal place of administration (situs) in ;" and then asked the member
    for "Current situs" — a fact already on file as jurisdiction=CA. Asking a
    trustee for something the system holds is the same defect as asking for
    nothing at all: it makes the product look like it isn't paying attention.

    Deliberately narrow. Only facts with a single unambiguous source are
    derived here; anything requiring interpretation (reasons for a change, a
    new trustee's name) stays a gap for the member to fill.
    """
    out: dict = {}

    def _want(field: str) -> bool:
        return field in declared and not template_data.get(field)

    if _want("current_situs") or _want("situs") or _want("current_jurisdiction"):
        on_file = _state_display(
            trust.get("jurisdiction") or trust.get("state_code") or trust.get("situs") or ""
        )
        if on_file:
            for field in ("current_situs", "situs", "current_jurisdiction"):
                if _want(field):
                    out[field] = on_file

    if _want("trust_name") and trust_name:
        out["trust_name"] = trust_name
    if _want("trust_formation_date"):
        formed = trust.get("start_date") or trust.get("formation_date") or ""
        if formed:
            out["trust_formation_date"] = formed
    if _want("ein"):
        ein = trust.get("ein") or ""
        if ein:
            out["ein"] = ein

    return out


async def _build_minutes_prefill(
    trust_id: str,
    user_id: str,
    minutes_type: str,
    meeting_date: str = "",
    participants_text: str = "",
    decisions_text: str = "",
    template_fields: Optional[dict] = None,
) -> dict:
    """
    Build a populated draft from the trust's own data ("my information on file").

    Returns a dict with any of:
      template_type   — the minutes template matching the type
      sections        — [{title, template_type, content}] rendered from the
                       trust document via the minutes template engine
      template_data   — the template engine's context dict
      participants_text / meeting_date / decisions_text — resolved values

    ``template_fields`` are the resolved template's own declared fields, already
    extracted from the member's message and filtered to what that template
    declares. They are merged over the generic shell so a supplied
    new_trustee_name or effective_date is rendered instead of a placeholder.

    Never raises: any failure degrades to an un-prefilled draft so the
    member still gets a record they can open.
    """
    out = {"prefilled": False}
    if minutes_type in ("general", ""):
        # "general" has no template in the registry; leave the draft as-is.
        return out

    template_type = _MINUTES_TYPE_TO_TEMPLATE.get(minutes_type)
    if not template_type:
        return out

    try:
        from routers.minutes import generate_template_document, next_minute_number
        from routers.template_registry import get_template_definition
    except Exception as e:  # noqa: BLE001
        logger.warning("minutes prefill: template engine unavailable: %s", e)
        return out

    # --- trust document on file ---
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user_id}, {"_id": 0})
    if not trust:
        trust = await db.trusts.find_one({"trust_id": trust_id}, {"_id": 0})
    if not trust:
        logger.info("minutes prefill: no trust doc for %s — skipping prefill", trust_id)
        return out

    trust_name = trust.get("name") or ""
    trustee_names = _trust_trustee_names(trust)
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0}) or {}

    # --- participants: card value wins, else the trustees on record ---
    resolved_participants = participants_text or ""
    if not resolved_participants:
        resolved_participants = ", ".join(trustee_names)
    if not resolved_participants:
        resolved_participants = user_doc.get("name") or ""

    # --- meeting date: card value wins, else next relevant date on file ---
    resolved_date = meeting_date or ""
    if not resolved_date:
        resolved_date = await _next_relevant_meeting_date(trust_id, user_id, minutes_type)
    if not resolved_date:
        resolved_date = datetime.now(timezone.utc).strftime("%Y-%m-%d")

    # --- template_data: the context the template engine consumes ---
    # Key names mirror the canonical template form
    # (frontend/src/pages/minutesTemplateForm/templateDataBuilders.js ->
    # buildBaseData) so a chat-created draft renders identically to one
    # created through the Minutes -> New Minutes form.
    # Sequential per-trust minute number (Jeff 2026-12-02): continues the
    # trust's real sequence instead of the legacy hardcoded "-001".
    template_data = {
        "minute_number": await next_minute_number(trust_id),
        "meeting_date": resolved_date,
        "meeting_time": "10:00",
        "meeting_type": "unanimous_written_consent",
        "meeting_location": "",
        "trustees_present": trustee_names or ([resolved_participants] if resolved_participants else ["[Trustee Name]"]),
        "trust_formation_date": trust.get("start_date") or "",
        # Additive context (not consumed by the base renderer, but preserved
        # so the member's own words and the trust identity travel with the
        # draft).
        "trust_name": trust_name,
        "participants": resolved_participants,
        "agenda_items": decisions_text or "",
        "key_decisions": decisions_text or "",
        "additional_notes": "",
        "additional_context": decisions_text or "",
    }
    if minutes_type in ("quarterly", "quarterly_review"):
        template_data.setdefault("quarter", _current_quarter())
        template_data.setdefault("year", str(datetime.now(timezone.utc).year))
    if minutes_type in ("annual", "annual_review"):
        template_data.setdefault("fiscal_year", str(datetime.now(timezone.utc).year - 1))

    # Member-supplied template fields win over anything derived above. Keys were
    # filtered to the template's declared set by the caller, so this cannot
    # introduce a field the template does not consume.
    if template_fields:
        template_data.update(template_fields)

    # Fill declared fields answerable from the trust record, so the member is not
    # asked for facts we already hold (walkthrough 2: "Current situs" requested
    # while jurisdiction=CA sat in the trust doc).
    try:
        _declared_names = {
            f.get("name")
            for f in ((get_template_definition(template_type) or {}).get("fields") or [])
            if f.get("name")
        }
        template_data.update(
            _fields_known_from_record(_declared_names, template_data, trust, trust_name)
        )
    except Exception as _rec_err:  # noqa: BLE001
        logger.warning("minutes prefill: record-derived fields skipped: %s", _rec_err)

    # --- distribution: state what the record still needs --------------------
    # A distribution record carries facts only the trustee can supply (funding
    # source, solvency confirmation, payee authority, tax status). Prefilling
    # them with guesses would be the exact silent-defect failure the spec exists
    # to prevent, and the create endpoint's completeness gate would reject the
    # draft anyway. So the draft is rendered from what is known and then names
    # the gaps explicitly, which is what the member needs to see.
    _DIST_GAP_LABELS = [
        ("distribution_total", "Total amount to distribute"),
        ("distribution_items", "Who receives what (allocation schedule)"),
        ("distribution_purpose", "Why this distribution, in this amount"),
        ("funding_source", "Source of funds"),
        ("available_balance_at", "Date the available balance was confirmed"),
        ("post_distribution_solvent", "Confirmation the trust can meet remaining obligations"),
        ("recipient_is_payee", "Whether the beneficiary receives funds directly"),
        ("distribution_characterization", "Charged to income or principal"),
        ("tax_status", "Tax treatment status"),
        ("conflict_determination", "Any trustee with a personal interest"),
    ]
    distribution_gaps: list[str] = []
    if template_type == "distribution_to_beneficiaries":
        # Truth rule: no field is ever defaulted. The assistant previously
        # stamped decision_method="unanimous_written_consent" here, recording a
        # consent no trustee gave (defect H10). If the decision method is not
        # recorded, it is a gap to name, not a value to invent. The create
        # endpoint's completeness gate enforces the same rule on save.
        for _f, _lbl in _DIST_GAP_LABELS:
            _val = template_data.get(_f)
            if _val is None or (isinstance(_val, str) and not _val.strip()) or _val is False or _val == []:
                distribution_gaps.append(_lbl)

    # --- render the document through the existing template engine ---
    # Same completeness gate as the create endpoint (M1): the prefill path used
    # to call the generator with no gate, so a draft saved from the assistant
    # carried "Minute Number: None" and "[Beneficiary Name]" placeholders. A
    # prefill is a draft, so it does not 422 — it renders what was recorded and
    # names the gaps the gate reports, which is exactly the draft contract.
    try:
        from routers.minutes import missing_spec_facts as _missing_facts
        _gate_gaps = _missing_facts(template_type, template_data)
    except Exception:  # noqa: BLE001 — prefill must never raise
        _gate_gaps = []
    if _gate_gaps:
        distribution_gaps.extend(_gate_gaps)

    content = ""
    try:
        content = generate_template_document(trust, template_type, template_data) or ""
    except Exception as e:  # noqa: BLE001 — prefill is best-effort
        logger.warning("minutes prefill: template generation failed for %s: %s", template_type, e)
        content = ""

    if not content:
        # The template engine produced nothing for this type — fall back to a
        # trust-data summary so the draft is still not an empty shell.
        content = _fallback_prefill_content(
            trust_name=trust_name,
            trustee_names=trustee_names,
            meeting_date=resolved_date,
            minutes_type=minutes_type,
            decisions_text=decisions_text,
        )

    if distribution_gaps:
        # The gap list is shared by every template, but this copy was written
        # for distributions only, so an appointment-of-trustee draft told the
        # member "A distribution record authorizes money to move" (found in
        # live walkthrough 2027-01-01). Word it per family: a distribution
        # moves money and needs authorization; every other record needs facts
        # supplied before it can be signed.
        _is_distribution = template_type in (
            "distribution", "distribution_minutes", "hems_distribution",
        )
        if _is_distribution:
            _gap_intro = (
                "A distribution record authorizes money to move. These facts must be "
                "supplied by the trustee before it can be generated:"
            )
        else:
            _gap_intro = (
                "This record cannot be executed until these facts are supplied by "
                "the trustee:"
            )
        content = content.rstrip() + (
            "\n\nWHAT THIS DRAFT STILL NEEDS\n\n"
            + _gap_intro
            + "\n\n"
            + "".join(f"  • {g}\n" for g in distribution_gaps)
            + "\nAsk the member for these, then regenerate."
        )

    definition = None
    try:
        definition = get_template_definition(template_type)
    except Exception:  # noqa: BLE001
        definition = None
    display_name = (definition or {}).get("display_name") or template_type.replace("_", " ").title()

    out.update({
        "prefilled": True,
        "template_type": template_type,
        "sections": [{
            "title": display_name,
            "template_type": template_type,
            "content": content,
        }],
        "template_data": template_data,
        "participants_text": resolved_participants,
        "meeting_date": resolved_date,
        "decisions_text": content,
    })
    logger.info(
        "minutes prefill: built %s draft from trust data (trust=%s, sections=%d)",
        template_type, trust_id, len(out["sections"]),
    )
    return out


def _trust_trustee_names(trust: dict) -> list:
    """Trustee names from the trust document (handles list and CSV string)."""
    try:
        from trustee_utils import parse_trustees
    except Exception:  # noqa: BLE001
        parse_trustees = None
    raw = trust.get("trustees") or trust.get("trustee_names") or ""
    if isinstance(raw, list):
        return [str(n).strip() for n in raw if str(n).strip()]
    if isinstance(raw, str) and raw.strip():
        if parse_trustees:
            try:
                return [str(n).strip() for n in parse_trustees(raw) if str(n).strip()]
            except Exception:  # noqa: BLE001
                pass
        return [part.strip() for part in raw.split(",") if part.strip()]
    return []


def _current_quarter() -> str:
    month = datetime.now(timezone.utc).month
    return f"Q{((month - 1) // 3) + 1}"


def _fallback_prefill_content(
    trust_name: str,
    trustee_names: list,
    meeting_date: str,
    minutes_type: str,
    decisions_text: str,
) -> str:
    """Minimal but real minutes body built from trust data on file."""
    trustees = ", ".join(trustee_names) if trustee_names else "[Trustee Name]"
    label = minutes_type.replace("_", " ").title()
    lines = [
        f"TRUST MINUTES — {label}",
        "",
        f"Trust Name: {trust_name or '[Trust Name]'}",
        f"Date of Meeting: {meeting_date}",
        "",
        "TRUSTEES PRESENT",
        "",
    ]
    for t in trustee_names or ["[Trustee Name]"]:
        lines.append(f"• {t}, Trustee")
    lines += [
        "",
        "Quorum: YES",
        "",
        "MATTERS CONSIDERED AND RESOLUTIONS ADOPTED",
        "",
    ]
    if decisions_text:
        lines.append(decisions_text)
    else:
        lines.append(
            "The Trustees convened to conduct the business of the Trust, review "
            "its records, and confirm its compliance with the Declaration of "
            "Trust and applicable state law."
        )
    lines += [
        "",
        "ADJOURNMENT",
        "",
        "There being no further business, the meeting was adjourned.",
        "",
        "CERTIFICATION",
        "",
        "The undersigned Trustee(s) hereby certify that the foregoing Minutes "
        "constitute a true, accurate, and complete record of the meeting.",
    ]
    return "\n".join(lines)

    


async def _exec_contribute_asset(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: contribute_asset."""
    # Combined action: create a Schedule A item AND an acceptance-of-property
    # minutes record in one transactional flow.
    from routers.schedule_a import create_schedule_a_item as _create_asset
    from routers.minutes import create_minutes as _create_minutes, generate_template_document, next_minute_number
    from models import ScheduleAItemCreate, AssetCategory, MinutesCreate, MinutesType
    from fastapi import BackgroundTasks

    # --- 0) Deduplication check — reject if an active asset with the same description already exists ---
    property_description = mapped_data.get("description", "")
    if property_description:
        existing_asset = await db.schedule_a_items.find_one({
            "trust_id": trust_id,
            "user_id": user_id,
            "status": "active",
            "description": {"$regex": f"^{re.escape(property_description)}$", "$options": "i"},
        })
        if existing_asset:
            return {
                "success": False,
                "error": f"An active asset with the description '{property_description}' already exists on Schedule A. "
                         f"Use a different description or update the existing asset instead.",
                "endpoint": "contribute_asset",
            }

    # --- 1) Create the Schedule A item (same pattern as the asset block) ---
    category = mapped_data.pop("category", "other_property")
    # 2026-12-23 (kit): normalize display labels ("Financial Account") instead
    # of silently filing every unrecognized label under other_property.
    category_enum = AssetCategory.coerce(category) or AssetCategory.other_property

    # Build notes: include ownership_pct as a meaningful note if present
    notes = mapped_data.get("notes", "")
    ownership_pct = mapped_data.get("ownership_pct")
    if ownership_pct is not None:
        ownership_note = f"Ownership: {ownership_pct}%"
        notes = f"{notes}\n{ownership_note}".strip() if notes else ownership_note

    asset_create = ScheduleAItemCreate(
        trust_id=trust_id,
        category=category_enum,
        description=property_description,
        approximate_value=mapped_data.get("approximate_value"),
        date_conveyed=mapped_data.get("date_conveyed", datetime.now(timezone.utc).strftime("%Y-%m-%d")),
        notes=notes,
        # 2026-12-24 (kit): carry the title identifiers through. Real property
        # was landing on Schedule A as a bare description + value, so the APN
        # and legal description lifted off the deed were lost at the last step.
        identifier=mapped_data.get("identifier", "") or "",
        location=mapped_data.get("location", "") or "",
    )
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    asset_result = await _create_asset(item=asset_create, user=user_doc)
    asset_id = asset_result.item_id

    # --- 2) Create the acceptance-of-property minutes record ---
    participants_text = mapped_data.get("participants_text", "")
    if isinstance(participants_text, list):
        participants_text = ", ".join(participants_text)

    meeting_date = mapped_data.get("meeting_date", datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    grantor_name = mapped_data.get("grantor_name", "")
    property_value = mapped_data.get("approximate_value")
    conveyance_date = mapped_data.get("date_conveyed", meeting_date)

    # Dynamic decisions_text referencing the actual property being contributed
    decisions_text = f"Acceptance of {property_description or 'property'} contributed to the trust" + (f" (value: ${property_value:,.2f})" if property_value else "")

    # Clean template_data — remove dead fields that create_minutes does not process
    # Sequential per-trust minute number (Jeff 2026-12-02): continues the trust's
    # real sequence for chat-conveyance minutes too.
    template_data = {
        "minute_number": await next_minute_number(trust_id),
        "grantor_name": grantor_name,
        "property_description": property_description,
        "property_value": property_value,
        "conveyance_date": conveyance_date,
        "meeting_date": meeting_date,
        "trustees_present": [p.strip() for p in participants_text.split(",") if p.strip()],
    }

    minutes_create = MinutesCreate(
        trust_id=trust_id,
        minutes_type=MinutesType.general,
        meeting_date=meeting_date,
        participants_text=participants_text,
        decisions_text=decisions_text,
        status="draft",
        template_type="acceptance_of_property",
        template_data=template_data,
    )

    # Fetch the trust document for generate_template_document
    trust_doc = await db.trusts.find_one({"trust_id": trust_id, "user_id": user_id}, {"_id": 0})

    try:
        minutes_result = await _create_minutes(
            minutes=minutes_create,
            background_tasks=BackgroundTasks(),
            user=user_doc,
        )
    except Exception as minutes_exc:
        # FIX 2 — Partial failure rollback: if minutes creation fails after
        # the Schedule A item was already created, delete the orphaned item
        # so we don't leave a dangling asset with no acceptance minutes.
        logger.error(f"contribute_asset: minutes creation failed, rolling back Schedule A item {asset_id}: {minutes_exc}")
        try:
            # Route through the schedule_a router's delete endpoint
            # to enforce ownership verification and audit logging.
            from routers.schedule_a import delete_schedule_a_item as _delete_asset
            await _delete_asset(item_id=asset_id, user=user_doc)
        except Exception as del_exc:
            logger.error(f"contribute_asset: failed to delete orphaned Schedule A item {asset_id}: {del_exc}")
        return {
            "success": False,
            "error": f"Failed to create acceptance minutes: {minutes_exc}. The Schedule A item was rolled back.",
            "endpoint": "contribute_asset",
        }

    # FIX 1 — Generate WHEREAS/RESOLVED formatted text and update the minutes record
    try:
        if trust_doc:
            generated_text = generate_template_document(trust_doc, "acceptance_of_property", template_data)
            if generated_text:
                # Route through the minutes router's update_minutes endpoint
                # to enforce ownership verification and validation.
                from routers.minutes import update_minutes as _update_minutes
                mock_req = _MockRequest({"decisions_text": generated_text})
                await _update_minutes(
                    minutes_id=minutes_result.minutes_id,
                    request=mock_req,
                    user=user_doc,
                )
    except Exception as gen_exc:
        logger.error(f"contribute_asset: failed to generate template document for minutes {minutes_result.minutes_id}: {gen_exc}")
        # Non-fatal — the minutes record still has the dynamic decisions_text fallback

    # FIX 3 — Set minutes_ref on the Schedule A item pointing to the minutes record
    try:
        # Route through the schedule_a router's update endpoint to
        # enforce ownership verification and validation.
        from routers.schedule_a import update_schedule_a_item as _update_asset
        from models import ScheduleAItemUpdate as _SAItemUpdate
        ref_update = _SAItemUpdate(minutes_ref=minutes_result.minutes_id)
        await _update_asset(
            item_id=asset_id,
            update=ref_update,
            user=user_doc,
        )
    except Exception as ref_exc:
        logger.error(f"contribute_asset: failed to set minutes_ref on Schedule A item {asset_id}: {ref_exc}")
        # Non-fatal — both records exist but the link is missing

    # --- 3) Update onboarding after both records are created ---
    try:
        from dependencies import auto_update_onboarding
        await auto_update_onboarding(user_id, trust_id)
    except Exception as e:
        # 2026-10-23 council P0: a swallowed onboarding failure left the
        # member's checklist silently out of date with no trace anywhere.
        logger.warning(f"auto_update_onboarding failed after action (user={user_id}, trust={trust_id}): {e}")

    return {
        "success": True,
        "schedule_a_id": asset_id,
        "minutes_id": minutes_result.minutes_id,
        "endpoint": "contribute_asset",
        "status": "draft",
        "review_link": f"/minutes/{minutes_result.minutes_id}",
    }

    


async def _exec_beneficiary(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: beneficiary."""
    # Route through the real trust_units router to ensure validation
    # (units overflow check, fractional validation, certificate numbering).
    from routers.trust_units import create_unit_certificate as _create_cert
    from models import TrustUnitCertificateCreate

    # Get unit settings for the trust to convert percentage to units
    settings = await db.trust_units_settings.find_one({"trust_id": trust_id})
    total_authorized = settings.get("total_authorized_units", 0) if settings else 0

    allocation_pct = mapped_data.get("units", 0)
    if total_authorized > 0 and isinstance(allocation_pct, (int, float)) and allocation_pct < 100:
        units = max(1, round(total_authorized * allocation_pct / 100))
    elif isinstance(allocation_pct, (int, float)):
        units = int(allocation_pct) if allocation_pct > 0 else 1
    else:
        units = 1

    cert_create = TrustUnitCertificateCreate(
        trust_id=trust_id,
        holder_name=mapped_data.get("holder_name", "Unknown"),
        holder_type=mapped_data.get("holder_type", "individual"),
        units=float(units),
        issue_date=datetime.now(timezone.utc).strftime("%Y-%m-%d"),
        email=mapped_data.get("email"),
        phone=mapped_data.get("phone"),
    )
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _create_cert(certificate=cert_create, user=user_doc)
        # Update onboarding checklist
        try:
            from dependencies import auto_update_onboarding
            await auto_update_onboarding(user_id, trust_id)
        except Exception as e:
            logger.warning(f"auto_update_onboarding failed after action (user={user_id}, trust={trust_id}): {e}")
        return {"success": True, "record_id": result.certificate_id, "endpoint": "trust-units/certificates"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to create beneficiary: {str(e)}"}

    


async def _exec_beneficiary_update(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: beneficiary_update."""
    # Route through the beneficiaries router's update_beneficiary to
    # enforce ownership verification (certificate must be active and
    # belong to the user). Adds audit logging for the change.
    from routers.beneficiaries import update_beneficiary as _update_bene
    from models import BeneficiaryUpdate

    # Find the existing beneficiary certificate by holder_name (case-insensitive)
    existing = await db.trust_unit_certificates.find_one({
        "trust_id": trust_id,
        "user_id": user_id,
        "holder_name": {"$regex": f"^{re.escape(mapped_data.get('holder_name', ''))}$", "$options": "i"},
        "status": "active",
    })
    if not existing:
        return {"success": False, "error": f"Beneficiary '{mapped_data.get('holder_name', '')}' not found. Use 'Create Beneficiary' to add them first."}

    # Build the BeneficiaryUpdate model with only provided fields
    update_kwargs = {}
    if mapped_data.get("email"):
        update_kwargs["email"] = mapped_data["email"]
    if mapped_data.get("phone"):
        update_kwargs["phone"] = mapped_data["phone"]
    if mapped_data.get("notes"):
        update_kwargs["notes"] = mapped_data["notes"]

    if not update_kwargs:
        return {"success": False, "error": "No update fields provided."}

    bene_update = BeneficiaryUpdate(**update_kwargs)

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _update_beneficiary(
            beneficiary_id=existing["certificate_id"],
            data=bene_update,
            user=user_doc,
        )
        # Audit log the beneficiary update
        from utils.audit import log_audit_event
        await log_audit_event(
            user_id=user_id,
            action="beneficiary_updated",
            entity_type="trust_unit_certificate",
            entity_id=existing["certificate_id"],
            details={
                "trust_id": trust_id,
                "holder_name": existing.get("holder_name", ""),
                "fields_changed": list(update_kwargs.keys()),
            },
        )
        return {"success": True, "record_id": existing["certificate_id"], "endpoint": "beneficiaries", "action": "updated"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to update beneficiary: {str(e)}"}

    


async def _exec_beneficiary_removal(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: beneficiary_removal."""
    # Route through the beneficiaries router's delete_beneficiary to
    # enforce ownership verification and preserve the audit trail
    # (soft-delete: marks certificate inactive rather than deleting).
    from routers.beneficiaries import delete_beneficiary as _delete_bene

    existing = await db.trust_unit_certificates.find_one({
        "trust_id": trust_id,
        "user_id": user_id,
        "holder_name": {"$regex": f"^{re.escape(mapped_data.get('holder_name', ''))}$", "$options": "i"},
        "status": "active",
    })
    if not existing:
        return {"success": False, "error": f"Beneficiary '{mapped_data.get('holder_name', '')}' not found."}

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _delete_beneficiary(
            beneficiary_id=existing["certificate_id"],
            user=user_doc,
        )
        # Audit log the beneficiary removal
        from utils.audit import log_audit_event
        await log_audit_event(
            user_id=user_id,
            action="beneficiary_removed",
            entity_type="trust_unit_certificate",
            entity_id=existing["certificate_id"],
            details={
                "trust_id": trust_id,
                "holder_name": existing.get("holder_name", ""),
                "reason": mapped_data.get("reason", ""),
            },
        )
        return {"success": True, "record_id": existing["certificate_id"], "endpoint": "beneficiaries", "action": "removed"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to remove beneficiary: {str(e)}"}

    


async def _exec_send_certificate(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: send_certificate."""
    # Route through the beneficiaries router's send_beneficiary_certificate
    # to enforce trust ownership verification, certificate lookup, email
    # validation, and communication logging. Adds audit logging.
    from routers.beneficiaries import send_beneficiary_certificate as _send_cert
    from models import SendCertificateRequest

    holder_name = mapped_data.get("holder_name", "")
    override_email = mapped_data.get("email", "")

    cert_req = SendCertificateRequest(
        trust_id=trust_id,
        beneficiary_name=holder_name,
        email=override_email if override_email else None,
        notes=mapped_data.get("notes"),
    )

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _send_cert(data=cert_req, user=user_doc)
        # Audit log the certificate send
        from utils.audit import log_audit_event
        await log_audit_event(
            user_id=user_id,
            action="certificate_sent_via_chat",
            entity_type="trust_unit_certificate",
            entity_id=result.get("certificate_id", ""),
            details={
                "trust_id": trust_id,
                "beneficiary_name": holder_name,
                "email_sent_to": result.get("email_sent_to", ""),
                "units": result.get("units", 0),
                "percentage": result.get("percentage", 0),
                "source": "chat_assistant",
            },
        )
        return {
            "success": True,
            # 2026-12-22: record_id is the communication row this send
            # wrote (the read-back key). The certificate id — a record that
            # existed before the send — is kept under certificate_id.
            "record_id": result.get("communication_id") or result.get("certificate_id", ""),
            "certificate_id": result.get("certificate_id", ""),
            "endpoint": "certificate_notice",
            "action": "emailed",
            "email_sent_to": result.get("email_sent_to", ""),
            "units": result.get("units", 0),
            "percentage": result.get("percentage", 0),
        }
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to send certificate: {str(e)}"}




async def _exec_distribution_cancel(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: distribution_cancel."""
    # Route through the distributions router's delete_distribution to
    # enforce ownership verification and audit logging. The chat "cancel"
    # action maps to the canonical delete endpoint, which logs to the
    # audit trail via log_audit_event.
    from routers.distributions import delete_distribution as _delete_dist

    # Find matching distribution by beneficiary name + optional amount/date
    query = {"trust_id": trust_id, "user_id": user_id}
    if mapped_data.get("beneficiary_name"):
        query["beneficiary_name"] = {"$regex": f"^{mapped_data['beneficiary_name']}$", "$options": "i"}
    if mapped_data.get("amount"):
        query["amount"] = float(mapped_data["amount"])

    existing = await db.distribution_records.find_one(query, sort=[("created_at", -1)])
    if not existing:
        return {"success": False, "error": "Distribution not found matching those details."}

    # Governance check: cannot cancel an already-approved distribution
    # without first revoking approval (status flow validation)
    if existing.get("approved_at") and existing.get("status") != "cancelled":
        return {
            "success": False,
            "error": "This distribution has already been approved and may have been executed. "
                     "Please revoke approval on the Distributions page before cancelling.",
            "requires_action": "revoke_approval",
            "solvency_link": f"/distributions?approve={existing['distribution_id']}",
        }

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _delete_dist(distribution_id=existing["distribution_id"], user=user_doc)
        return {"success": True, "record_id": existing["distribution_id"], "endpoint": "distributions", "action": "cancelled"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to cancel distribution: {str(e)}"}

    


async def _exec_document_upload(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: document_upload."""
    # Route through the real vault router to ensure validation
    # and onboarding updates.
    from routers.vault import add_document as _add_doc, DocumentCreate

    # Validate category against vault's DOC_CATEGORIES
    category = mapped_data.get("category", "other")
    try:
        doc_create = DocumentCreate(
            title=mapped_data.get("title", "Untitled Document"),
            category=category,
            description=mapped_data.get("notes", ""),
            storage_provider="local_server",
        )
    except Exception as ve:
        return {"success": False, "error": f"Invalid document data: {str(ve)}"}

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _add_doc(trust_id=trust_id, doc=doc_create, user=user_doc)
        return {
            "success": True,
            "record_id": result["doc_id"],
            "endpoint": "vault/documents",
            "action": "created",
            # Day-0 audit: honest STUB -- the vault_documents RECORD is
            # created, but no file exists yet. The receipt says so plainly.
            "pending_upload": True,
            "note": "Upload the file in the Vault page to finish.",
        }
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to create document: {str(e)}"}

    


async def _exec_compensation_plan(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: compensation_plan."""
    # Route through the real compensation router to ensure validation,
    # primary-plan logic, and onboarding updates.
    from routers.compensation import create_comp_plan as _create_plan
    from models import CompensationPlanCreate

    annual_amount = float(mapped_data.get("annual_amount", 0))
    effective_date = mapped_data.get("effective_date", datetime.now(timezone.utc).strftime("%Y-%m-%d"))

    plan_create = CompensationPlanCreate(
        trust_id=trust_id,
        trustee_name=mapped_data.get("trustee_name", ""),
        role=mapped_data.get("role", ""),
        annual_amount=annual_amount,
        annual_approved_amount=annual_amount,
        fee_type=mapped_data.get("fee_type", "fixed"),
        effective_date=effective_date,
        notes=mapped_data.get("notes", ""),
    )
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _create_plan(plan=plan_create, user=user_doc)
        return {
            "success": True,
            "record_id": result.plan_id,
            "endpoint": "compensation-plans",
            "action": "created",
        }
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to create compensation plan: {str(e)}"}

    


async def _exec_compensation_payment(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: compensation_payment."""
    # Route through the real compensation router to ensure validation,
    # exceeds-plan detection, and onboarding updates.
    from routers.compensation import create_comp_payment as _create_payment
    from models import CompensationPaymentCreate

    payment_date = mapped_data.get("date", datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    payment_amount = float(mapped_data.get("amount", 0))

    payment_create = CompensationPaymentCreate(
        trust_id=trust_id,
        amount=payment_amount,
        date=payment_date,
        classification_text=mapped_data.get("classification_text", ""),
        trustee_name=mapped_data.get("trustee_name") or None,
    )
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _create_payment(payment=payment_create, user=user_doc)
        return {
            "success": True,
            "record_id": result.payment_id,
            "endpoint": "compensation-payments",
            "action": "created",
        }
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to create compensation payment: {str(e)}"}

    


async def _exec_investment(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: investment."""
    # Route through the real investments router to ensure validation.
    from routers.investments import create_investment as _create_inv

    cost_basis = float(mapped_data.get("cost_basis", 0))
    current_value = float(mapped_data.get("current_value", 0)) if mapped_data.get("current_value") else cost_basis
    investment_dict = {
        "asset_name": mapped_data.get("asset_name", ""),
        "asset_type": mapped_data.get("asset_type", "other"),
        "purchase_date": mapped_data.get("purchase_date"),
        "cost_basis": cost_basis,
        "current_value": current_value,
        "quantity": float(mapped_data.get("quantity", 1)) if mapped_data.get("quantity") else 1,
        "unit": mapped_data.get("unit", "shares"),
        "custodian": mapped_data.get("custodian"),
        "notes": mapped_data.get("notes"),
    }
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _create_inv(trust_id=trust_id, investment=investment_dict, user=user_doc)
        # Update onboarding checklist (investments router doesn't call auto_update_onboarding)
        try:
            from dependencies import auto_update_onboarding
            await auto_update_onboarding(user_id, trust_id)
        except Exception as e:
            logger.warning(f"auto_update_onboarding failed after action (user={user_id}, trust={trust_id}): {e}")
        return {
            "success": True,
            "record_id": result["investment_id"],
            "endpoint": "investments",
            "action": "created",
        }
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to create investment: {str(e)}"}

    


async def _exec_task(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: task."""
    # Route through the real tasks router to ensure validation,
    # checklist template population, and onboarding updates.
    from routers.tasks import create_task as _create_task
    from models import GovernanceTaskCreate, TaskType

    task_type_val = mapped_data.get("task_type", "custom")
    try:
        task_type_enum = TaskType(task_type_val)
    except ValueError:
        task_type_enum = TaskType.custom

    task_create = GovernanceTaskCreate(
        trust_id=trust_id,
        task_type=task_type_enum,
        due_date=mapped_data.get("due_date", ""),
        description=mapped_data.get("description", ""),
    )
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _create_task(task=task_create, user=user_doc)
        return {
            "success": True,
            "record_id": result.task_id,
            "endpoint": "tasks",
            "action": "created",
        }
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to create task: {str(e)}"}

    


async def _exec_transaction(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: transaction."""
    # Route through the real transactions router to ensure validation,
    # audit logging, and alert detection.
    from routers.transactions import create_transaction as _create_txn
    from models import TransactionCreate, TransactionDirection, GovernanceClassification

    # The transactions router requires an entity_id — look up the
    # first entity for this trust (typically the Trust entity itself).
    entity = await db.entities.find_one(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0},
        sort=[("created_at", 1)],
    )
    if not entity:
        return {
            "success": False,
            "error": "No entity found for this trust. Please create an entity (Trust, Holding LLC, or Operating LLC) before recording transactions.",
        }
    entity_id = entity["entity_id"]

    # Map chat's "transaction_type" to direction + governance_classification.
    # Chat sends transaction_type as "expense"/"income"/etc.
    raw_type = mapped_data.get("transaction_type", "expense")
    if raw_type in ("income", "deposit", "inflow"):
        direction_enum = TransactionDirection.inflow
        classification_enum = GovernanceClassification.capital_contribution
    else:
        direction_enum = TransactionDirection.outflow
        classification_enum = GovernanceClassification.operational_expense

    # Map chat's "category" if it matches a known GovernanceClassification
    raw_category = mapped_data.get("category", "")
    if raw_category:
        try:
            classification_enum = GovernanceClassification(raw_category)
        except ValueError:
            pass  # keep the default

    txn_create = TransactionCreate(
        trust_id=trust_id,
        entity_id=entity_id,
        date=mapped_data.get("date", datetime.now(timezone.utc).strftime("%Y-%m-%d")),
        amount=float(mapped_data.get("amount", 0)),
        direction=direction_enum,
        governance_classification=classification_enum,
        purpose_memo=mapped_data.get("description", ""),
    )
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _create_txn(txn=txn_create, user=user_doc)
        # Update onboarding checklist (transactions router doesn't call auto_update_onboarding)
        try:
            from dependencies import auto_update_onboarding
            await auto_update_onboarding(user_id, trust_id)
        except Exception as e:
            logger.warning(f"auto_update_onboarding failed after action (user={user_id}, trust={trust_id}): {e}")
        return {
            "success": True,
            "record_id": result.transaction_id,
            "endpoint": "transactions",
            "action": "created",
        }
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to create transaction: {str(e)}"}

    


async def _exec_entity(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: entity."""
    # Route through the real entities router to ensure validation
    # and onboarding updates.
    from routers.entities import create_entity as _create_entity
    from models import EntityCreate, EntityType

    # Validate entity_type — must be one of the allowed values
    raw_type = mapped_data.get("entity_type", "Trust")
    entity_type_enum = None
    for et in EntityType:
        if raw_type and raw_type.lower() == et.value.lower():
            entity_type_enum = et
            break
    if not entity_type_enum:
        entity_type_enum = EntityType.trust  # default to Trust if unrecognized

    name = mapped_data.get("name", "")
    # 2026-12-23: refuse a blank name rather than creating an unnamed entity.
    # EntityCreate.name is a bare `str` with no min_length, so an empty value
    # would persist. Cards emitted entity_name; the field_map now maps it, and
    # this guard makes a future drop fail loudly instead of writing junk.
    if not str(name).strip():
        return {"success": False, "error": "Entity name is required to create an entity."}
    entity_create = EntityCreate(
        trust_id=trust_id,
        name=name,
        entity_type=entity_type_enum,
        legal_name=mapped_data.get("legal_name", name),
        formation_date=mapped_data.get("formation_date"),
        governing_law=mapped_data.get("governing_law", ""),
        ein=mapped_data.get("ein"),
        trustee_names=mapped_data.get("trustee_names", ""),
        member_names=mapped_data.get("member_names", ""),
        manager_names=mapped_data.get("manager_names", ""),
    )
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _create_entity(entity=entity_create, user=user_doc)
        return {
            "success": True,
            "record_id": result.entity_id,
            "endpoint": "entities",
            "action": "created",
        }
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to create entity: {str(e)}"}

    


async def _exec_settings_update(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: settings_update."""
    # Route through the trusts router's update_trust to enforce
    # ownership verification, field validation (EIN format, tax year
    # end), jurisdiction/state_code auto-sync, and audit logging
    # (update_trust calls log_audit_event internally).
    from routers.trusts import update_trust as _update_trust
    from models import TrustUpdate

    field = mapped_data.get("field", "")
    value = mapped_data.get("value", "")
    field_mapping = {
        "name": "name",
        "trust_type": "trust_type",
        "formation_date": "start_date",
        "ein": "ein",
        "jurisdiction": "jurisdiction",
        "state_code": "state_code",
    }
    db_field = field_mapping.get(field.lower().replace(" ", "_"))
    if not db_field:
        return {"success": False, "error": f"Unknown field: {field}. Valid fields: name, trust_type, formation_date, ein, jurisdiction, state_code"}

    # Build the TrustUpdate model with only the provided field
    update_kwargs = {db_field: value}
    try:
        trust_update = TrustUpdate(**update_kwargs)
    except Exception as ve:
        return {"success": False, "error": f"Invalid value for field '{field}': {str(ve)}"}

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _update_trust(
            trust_id=trust_id,
            update=trust_update,
            user=user_doc,
        )
        # update_trust already logs to audit trail via log_audit_event,
        # but we add a chat-specific audit entry for traceability.
        from utils.audit import log_audit_event
        await log_audit_event(
            user_id=user_id,
            action="trust_settings_updated_via_chat",
            entity_type="trust",
            entity_id=trust_id,
            details={
                "field_changed": db_field,
                "source": "chat_assistant",
            },
        )
        return {"success": True, "record_id": trust_id, "endpoint": "trusts", "action": "updated", "field": db_field}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to update trust settings: {str(e)}"}

    


async def _exec_alert_dismiss(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: alert_dismiss."""
    # Route through the governance router's dismiss_insight to enforce
    # trust ownership verification. Adds audit logging for the dismissal.
    from routers.governance import dismiss_insight as _dismiss_insight
    from models import DismissedInsightCreate

    criterion = mapped_data.get("criterion_name", "")
    if not criterion:
        return {"success": False, "error": "No criterion name provided to dismiss."}

    dismiss_req = DismissedInsightCreate(trust_id=trust_id, criterion_name=criterion)

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _dismiss_insight(req=dismiss_req, user=user_doc)
        # Audit log the alert dismissal
        from utils.audit import log_audit_event
        await log_audit_event(
            user_id=user_id,
            action="alert_dismissed_via_chat",
            entity_type="governance_insight",
            entity_id=criterion,
            details={
                "trust_id": trust_id,
                "criterion_name": criterion,
                "source": "chat_assistant",
            },
        )
        return {"success": True, "endpoint": "insights", "action": "dismissed", "criterion": criterion}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to dismiss insight: {str(e)}"}

    


async def _exec_class_beneficiary(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: class_beneficiary."""
    # Route through the beneficiaries router's create_class_beneficiary
    # to enforce trust ownership verification and class_type validation
    # via the ClassBeneficiaryType enum. Adds audit logging.
    from routers.beneficiaries import create_class_beneficiary as _create_cb
    from models import ClassBeneficiaryCreate, ClassBeneficiaryType

    class_type_raw = mapped_data.get("class_type", "custom")
    try:
        class_type_enum = ClassBeneficiaryType(class_type_raw)
    except ValueError:
        class_type_enum = ClassBeneficiaryType.custom

    cb_create = ClassBeneficiaryCreate(
        trust_id=trust_id,
        class_type=class_type_enum,
        description=mapped_data.get("description", ""),
        percentage=float(mapped_data.get("percentage", 0)),
        notes=mapped_data.get("notes", ""),
    )

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        result = await _create_cb(data=cb_create, user=user_doc)
        cb_id = result.get("class_beneficiary_id", "")
        # Audit log the class beneficiary creation
        from utils.audit import log_audit_event
        await log_audit_event(
            user_id=user_id,
            action="class_beneficiary_created_via_chat",
            entity_type="class_beneficiary",
            entity_id=cb_id,
            details={
                "trust_id": trust_id,
                "class_type": class_type_enum.value,
                "percentage": float(mapped_data.get("percentage", 0)),
                "source": "chat_assistant",
            },
        )
        # Update onboarding checklist
        try:
            from dependencies import auto_update_onboarding
            await auto_update_onboarding(user_id, trust_id)
        except Exception:
            pass
        return {"success": True, "record_id": cb_id, "endpoint": "class-beneficiaries", "action": "created"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to create class beneficiary: {str(e)}"}

    


async def _exec_class_beneficiary_removal(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: class_beneficiary_removal."""
    # Route through the beneficiaries router's delete_class_beneficiary
    # to enforce ownership verification (user_id match). Adds audit logging.
    from routers.beneficiaries import delete_class_beneficiary as _delete_cb

    class_type = mapped_data.get("class_type", "")
    existing = await db.class_beneficiaries.find_one({
        "trust_id": trust_id,
        "user_id": user_id,
        "class_type": class_type,
    })
    if not existing:
        return {"success": False, "error": f"Class beneficiary '{class_type}' not found for this trust."}

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _delete_cb(
            class_beneficiary_id=existing["class_beneficiary_id"],
            user=user_doc,
        )
        # Audit log the class beneficiary removal
        from utils.audit import log_audit_event
        await log_audit_event(
            user_id=user_id,
            action="class_beneficiary_removed_via_chat",
            entity_type="class_beneficiary",
            entity_id=existing["class_beneficiary_id"],
            details={
                "trust_id": trust_id,
                "class_type": class_type,
                "reason": mapped_data.get("reason", ""),
                "source": "chat_assistant",
            },
        )
        return {"success": True, "record_id": existing["class_beneficiary_id"], "endpoint": "class-beneficiaries", "action": "removed"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to remove class beneficiary: {str(e)}"}

    


# ──────────────────────────────────────────────────────────────────────────────
# Wave 3: DELETE / PATCH / SIMULATION / WIZARD exec handlers
# ──────────────────────────────────────────────────────────────────────────────

async def _exec_distribution_delete(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: delete a distribution (block if executed)."""
    distribution_id = mapped_data.get("distribution_id", "")
    if not distribution_id:
        return {"success": False, "error": "No distribution selected — a record_id is required."}

    dist = await db.distribution_records.find_one(
        {"distribution_id": distribution_id, "trust_id": trust_id, "user_id": user_id},
        {"_id": 0},
    )
    if not dist:
        return {"success": False, "error": "Distribution not found. It may have been already deleted."}

    status = dist.get("status", "").lower()
    if status == "executed":
        return {
            "success": False,
            "error": (
                "Executed distributions cannot be deleted — this protects the legal record chain. "
                "If the distribution was recorded in error, create a correcting transaction instead."
            ),
            "blocked_reason": "executed_distribution",
            "guidance": "Create a reversing transaction or consult counsel before altering executed records.",
        }

    from routers.distributions import delete_distribution as _delete_dist
    from fastapi import Request

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _delete_dist(
            distribution_id=distribution_id,
            request=Request(scope={"type": "http", "method": "DELETE", "headers": []}),
            user=user_doc,
        )
        return {"success": True, "record_id": distribution_id, "endpoint": "distribution_delete", "action": "deleted"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to delete distribution: {str(e)}"}


async def _exec_distribution_patch(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: patch a distribution."""
    distribution_id = mapped_data.get("distribution_id", "")
    if not distribution_id:
        return {"success": False, "error": "No distribution selected — a record_id is required."}

    dist = await db.distribution_records.find_one(
        {"distribution_id": distribution_id, "trust_id": trust_id, "user_id": user_id},
        {"_id": 0},
    )
    if not dist:
        return {"success": False, "error": "Distribution not found."}

    # Wave 3 P0 guard: executed distributions are immutable
    if dist.get("status") == "executed":
        return {
            "success": False,
            "error": (
                "Executed distributions cannot be modified — this protects the legal record chain. "
                "Use the official amendment flow instead."
            ),
            "blocked_reason": "executed_distribution",
            "guidance": "Use the official amendment flow to modify executed records.",
        }

    from routers.distributions import update_distribution as _patch_dist
    from models import DistributionUpdate, PurposeClassification

    update_data: dict = {}
    if "beneficiary_name" in mapped_data:
        update_data["beneficiary_name"] = mapped_data["beneficiary_name"]
    if "amount" in mapped_data:
        update_data["amount"] = float(mapped_data["amount"])
    if "purpose_classification" in mapped_data:
        from purpose_resolution import resolve_purpose, PurposeResolutionError
        try:
            update_data["purpose_classification"] = resolve_purpose(
                mapped_data["purpose_classification"]
            ).value
        except PurposeResolutionError as exc:
            return {"success": False, "error": str(exc), "needs_clarification": "purpose"}
    if "date" in mapped_data:
        update_data["date"] = mapped_data["date"]
    if "notes" in mapped_data:
        update_data["notes"] = mapped_data["notes"]

    if not update_data:
        return {"success": False, "error": "No fields provided to update."}

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _patch_dist(
            distribution_id=distribution_id,
            update=DistributionUpdate(**update_data),
            user=user_doc,
        )
        return {"success": True, "record_id": distribution_id, "endpoint": "distribution_patch", "action": "patched"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to patch distribution: {str(e)}"}


async def _exec_minutes_delete(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: delete minutes (block if finalized)."""
    minutes_id = mapped_data.get("minutes_id", "")
    if not minutes_id:
        return {"success": False, "error": "No minutes selected — a record_id is required."}

    minutes = await db.minutes_records.find_one(
        {"minutes_id": minutes_id, "trust_id": trust_id, "user_id": user_id},
        {"_id": 0},
    )
    if not minutes:
        return {"success": False, "error": "Minutes not found. It may have been already deleted."}

    if minutes.get("status") == "finalized":
        return {
            "success": False,
            "error": (
                "Finalized minutes cannot be deleted — this protects the legal record chain. "
                "If a correction is needed, create a new minutes entry documenting the amendment."
            ),
            "blocked_reason": "finalized_minutes",
            "guidance": "Create a supplemental minutes entry to document any correction.",
        }

    from routers.minutes import delete_minutes as _delete_minutes
    from fastapi import Request

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _delete_minutes(
            minutes_id=minutes_id,
            request=Request(scope={"type": "http", "method": "DELETE", "headers": []}),
            user=user_doc,
        )
        return {"success": True, "record_id": minutes_id, "endpoint": "minutes_delete", "action": "deleted"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to delete minutes: {str(e)}"}


async def _exec_minutes_patch(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: patch minutes."""
    minutes_id = mapped_data.get("minutes_id", "")
    if not minutes_id:
        return {"success": False, "error": "No minutes selected — a record_id is required."}

    minutes = await db.minutes_records.find_one(
        {"minutes_id": minutes_id, "trust_id": trust_id, "user_id": user_id},
        {"_id": 0},
    )
    if not minutes:
        return {"success": False, "error": "Minutes not found."}

    if minutes.get("status") == "finalized":
        return {
            "success": False,
            "error": "Finalized minutes cannot be edited. Create a supplemental minutes entry instead.",
            "blocked_reason": "finalized_minutes",
            "guidance": "Create a supplemental minutes entry to amend finalized records.",
        }

    update_data: dict = {}
    if "minutes_type" in mapped_data:
        update_data["minutes_type"] = mapped_data["minutes_type"]
    if "meeting_date" in mapped_data:
        update_data["meeting_date"] = mapped_data["meeting_date"]
    if "participants_text" in mapped_data:
        update_data["participants_text"] = mapped_data["participants_text"]
    if "decisions_text" in mapped_data:
        update_data["decisions_text"] = mapped_data["decisions_text"]

    if not update_data:
        return {"success": False, "error": "No fields provided to update."}

    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()
    await db.minutes_records.update_one(
        {"minutes_id": minutes_id, "trust_id": trust_id, "user_id": user_id},
        {"$set": update_data},
    )
    return {"success": True, "record_id": minutes_id, "endpoint": "minutes_patch", "action": "patched"}


async def _exec_task_delete(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: delete a task."""
    task_id = mapped_data.get("task_id", "")
    if not task_id:
        return {"success": False, "error": "No task selected — a record_id is required."}

    from routers.tasks import delete_task as _delete_task
    from fastapi import Request

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _delete_task(
            task_id=task_id,
            request=Request(scope={"type": "http", "method": "DELETE", "headers": []}),
            user=user_doc,
        )
        return {"success": True, "record_id": task_id, "endpoint": "task_delete", "action": "deleted"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to delete task: {str(e)}"}


async def _exec_task_patch(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: patch a task. Delegates to router for org-grant checks."""
    task_id = mapped_data.get("task_id", "")
    if not task_id:
        return {"success": False, "error": "No task selected — a record_id is required."}

    from routers.tasks import update_task as _patch_task
    from models import GovernanceTaskUpdate

    update_data: dict = {}
    if "task_type" in mapped_data:
        update_data["task_type"] = mapped_data["task_type"]
    if "description" in mapped_data:
        update_data["description"] = mapped_data["description"]
    if "due_date" in mapped_data:
        update_data["due_date"] = mapped_data["due_date"]
    if "priority" in mapped_data:
        update_data["priority"] = mapped_data["priority"]

    if not update_data:
        return {"success": False, "error": "No fields provided to update."}

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _patch_task(
            task_id=task_id,
            update=GovernanceTaskUpdate(**update_data),
            user=user_doc,
        )
        return {"success": True, "record_id": task_id, "endpoint": "task_patch", "action": "patched"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to patch task: {str(e)}"}


async def _exec_transaction_delete(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: delete a transaction."""
    transaction_id = mapped_data.get("transaction_id", "")
    if not transaction_id:
        return {"success": False, "error": "No transaction selected — a record_id is required."}

    from routers.transactions import delete_transaction as _delete_txn
    from fastapi import Request

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _delete_txn(
            transaction_id=transaction_id,
            request=Request(scope={"type": "http", "method": "DELETE", "headers": []}),
            user=user_doc,
        )
        return {"success": True, "record_id": transaction_id, "endpoint": "transaction_delete", "action": "deleted"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to delete transaction: {str(e)}"}


async def _exec_transaction_patch(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: patch a transaction."""
    transaction_id = mapped_data.get("transaction_id", "")
    if not transaction_id:
        return {"success": False, "error": "No transaction selected — a record_id is required."}

    from routers.transactions import update_transaction as _patch_txn
    from models import TransactionUpdate

    update_data: dict = {}
    if "amount" in mapped_data:
        update_data["amount"] = float(mapped_data["amount"])
    if "category" in mapped_data:
        update_data["category"] = mapped_data["category"]
    if "date" in mapped_data:
        update_data["date"] = mapped_data["date"]
    if "description" in mapped_data:
        update_data["description"] = mapped_data["description"]

    if not update_data:
        return {"success": False, "error": "No fields provided to update."}

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _patch_txn(
            transaction_id=transaction_id,
            updates=TransactionUpdate(**update_data),
            user=user_doc,
        )
        return {"success": True, "record_id": transaction_id, "endpoint": "transaction_patch", "action": "patched"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to patch transaction: {str(e)}"}


async def _exec_asset_delete(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: delete a Schedule A asset."""
    item_id = mapped_data.get("item_id", "")
    if not item_id:
        return {"success": False, "error": "No asset selected — a record_id is required."}

    from routers.schedule_a import delete_schedule_a_item as _delete_asset
    from fastapi import Request

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _delete_asset(
            item_id=item_id,
            request=Request(scope={"type": "http", "method": "DELETE", "headers": []}),
            user=user_doc,
        )
        return {"success": True, "record_id": item_id, "endpoint": "asset_delete", "action": "deleted"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to delete asset: {str(e)}"}


async def _exec_asset_patch(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: patch a Schedule A asset."""
    item_id = mapped_data.get("item_id", "")
    if not item_id:
        return {"success": False, "error": "No asset selected — a record_id is required."}

    from routers.schedule_a import update_schedule_a_item as _patch_asset
    from models import ScheduleAItemUpdate

    asset = await db.schedule_a_items.find_one(
        {"item_id": item_id, "trust_id": trust_id, "user_id": user_id, "status": "active"},
        {"_id": 0},
    )
    if not asset:
        return {"success": False, "error": "Asset not found."}

    update_kwargs = {}
    if mapped_data.get("new_value") is not None:
        update_kwargs["approximate_value"] = float(mapped_data["new_value"])
    if mapped_data.get("new_description"):
        update_kwargs["description"] = mapped_data["new_description"]
    if mapped_data.get("valuation_date"):
        update_kwargs["valuation_date"] = mapped_data["valuation_date"]
    if mapped_data.get("notes") is not None:
        update_kwargs["notes"] = mapped_data["notes"]

    if not update_kwargs:
        return {"success": False, "error": "No fields provided to update."}

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        user_doc = {"user_id": user_id, "email": "", "name": ""}
    try:
        await _patch_asset(
            item_id=item_id,
            update=ScheduleAItemUpdate(**update_kwargs),
            user=user_doc,
        )
        return {"success": True, "record_id": item_id, "endpoint": "asset_patch", "action": "patched"}
    except HTTPException as e:
        return {"success": False, "error": e.detail}
    except Exception as e:
        return {"success": False, "error": f"Failed to patch asset: {str(e)}"}


async def _exec_distribution_simulation(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: distribution simulation (read-only)."""
    from distribution_simulation import simulate_distribution
    beneficiary_name = mapped_data.get("beneficiary_name", "")
    amount = float(mapped_data.get("amount", 0))
    purpose = mapped_data.get("purpose", "other")
    return await simulate_distribution(
        db=db,
        trust_id=trust_id,
        user_id=user_id,
        beneficiary_name=beneficiary_name,
        amount=amount,
        purpose=purpose,
    )


async def _exec_quarterly_review(mapped_data: dict, trust_id: str, user_id: str) -> dict:
    """Execute approved action: quarterly review wizard (read-only)."""
    from quarterly_review_wizard import build_quarterly_review
    review = await build_quarterly_review(db, trust_id, user_id)
    return {
        "success": True,
        "endpoint": "quarterly_review",
        "verified": True,
        "verification_readonly": True,
        "wizard_data": review,
    }


# 2026-10-23 council P0 (code hygiene): ACTION_DISPATCH was a DEAD dict.
# It was extracted from _execute_approved_action in commit c4dd789, then the
# whole execution path was unified onto the shared action layer in 70acc62
# (action_layer.call_action + ACTION_EXECUTION_MAP). ACTION_DISPATCH was
# left behind: nothing referenced it anywhere in the repo (verified by
# grep across the backend including tests), so it only confused maintainers
# into thinking there were two dispatch tables. It is aliased to
# ACTION_EXECUTION_MAP so any external caller importing the old name still
# resolves, and so the intent is documented in one place.
#
# NOTE: ACTION_EXECUTION_MAP maps card type -> {endpoint_type, field_map};
# the old ACTION_DISPATCH mapped endpoint_type -> handler function. The
# handler functions themselves (_exec_*) are still live — _exec_minutes is
# called directly by the minutes branch of _execute_approved_action and by
# the test suite. Only the dispatch TABLE was dead.
ACTION_DISPATCH = ACTION_EXECUTION_MAP

async def _execute_approved_action(
    action_card: dict,
    user_id: str,
    trust_id: str,
) -> dict:
    """
    Execute the real backend write operation for an approved action card.
    Creates the corresponding record in the database.

    2026-09-22: execution is unified onto the shared action layer —
    call_action() with the chat-intent actions registered in actions_seed.py
    (same layer the UI uses). Legacy envelope preserved via the adapter below;
    the 'minutes' intent keeps its dedicated chat handler (different card
    shape from the seed generate-minutes action).
    """
    card_type = action_card.get("type", "")
    action_data = action_card.get("data", {})

    # Stable idempotency key (council-required): never message_index.
    # conversation_id and assistant_message_id are taken from the action card
    # envelope when the caller provides them; otherwise they are None.
    conversation_id = action_card.get("conversation_id")
    assistant_message_id = action_card.get("assistant_message_id")
    idempotency_key = compute_idempotency_key(
        conversation_id=conversation_id or "",
        assistant_message_id=assistant_message_id,
        action_type=card_type,
        payload=action_data,
    )

    # Maintenance fail-closed gate: if the reliability program has TA under
    # maintenance, refuse all action executions with the public message.
    from ta_reliability_config import TAConfig
    if TAConfig.MAINTENANCE_MODE:
        return {
            "success": False,
            "error": TAConfig.MAINTENANCE_MESSAGE,
            "maintenance": True,
        }

    # Write-access gate: check subscription state before executing any action
    sub_state = await get_subscription_state(user_id)
    if sub_state.is_read_only:
        return {"success": False, "error": "Read-only mode: your subscription does not allow write actions."}

    # Idempotency check BEFORE executing. A completed ledger row means this
    # exact action was already executed; replay returns the stored result.
    existing_ledger = await get_ledger_record(idempotency_key)
    if existing_ledger and existing_ledger.get("status") == "completed":
        stored = existing_ledger.get("verification_result") or {}
        stored["idempotency_key"] = idempotency_key
        stored["replay"] = True
        return stored

    # Record a pending execution row to prevent racing duplicate writes.
    await record_execution_pending(
        conversation_id=conversation_id or "",
        assistant_message_id=assistant_message_id,
        action_type=card_type,
        payload=action_data,
        trust_id=trust_id,
        user_id=user_id,
    )

    async def _record_and_return(result: dict, _endpoint_type: str = "") -> dict:
        """Persist verification_result to ledger and mark success/failed."""
        success = bool(result.get("success"))
        await record_execution_outcome(idempotency_key, success, result)
        if success:
            result["idempotency_key"] = idempotency_key
            # WAVE 1: enrich verified delivery payload
            if _endpoint_type:
                from approval_handler import build_record_link, build_human_status
                from exec_hardening import READBACK_MAP
                _coll = ""
                _entry = READBACK_MAP.get(_endpoint_type)
                if _entry:
                    _coll = _entry[0] if not isinstance(_entry, list) else _entry[0][0]
                result.setdefault("deep_link", build_record_link(_endpoint_type, result))
                result.setdefault("collection", _coll)
                result.setdefault("status", result.get("status", "active"))
                result.setdefault("human_status", build_human_status(_endpoint_type, result))
        return result

    # Normalize: intent classifier sends log_minutes → log_minutes_preview
    TYPE_ALIASES = {
        "log_minutes_preview": "minutes_preview",
        "create_distribution_preview": "distribution_preview",
        "record_compensation_payment_preview": "compensation_payment_preview",
        "setup_compensation_preview": "compensation_plan_preview",
        "add_investment_preview": "investment_preview",
        # The AI sometimes returns the intent name instead of the *_preview type.
        # Map common intent-name → execution-map key aliases so approve still works.
        "contribute_asset": "contribute_asset_preview",
        "add_asset": "asset_preview",
        "update_asset": "asset_update_preview",
        "log_minutes": "minutes_preview",
        "create_distribution": "distribution_preview",
        "setup_compensation": "compensation_plan_preview",
        "record_compensation_payment": "compensation_payment_preview",
        "add_investment": "investment_preview",
        # Observed in prod card data (aggregate audit of chat_conversations):
        "add_asset_preview": "asset_preview",
        "cancel_distribution_preview": "distribution_cancel_preview",
        "remove_beneficiary_preview": "beneficiary_removal_preview",
        "schedule_task_preview": "task_preview",
        "upload_document_preview": "document_upload_preview",
        "create_beneficiary_preview": "beneficiary_preview",
        "update_beneficiary": "beneficiary_update_preview",
        "add_transaction": "transaction_preview",
        "dismiss_alert_preview": "alert_dismiss",
        "create_minutes": "minutes_preview",
        "log_distribution_minutes": "distribution_minutes_preview",
        "distribution_minutes": "distribution_minutes_preview",
        # 2026-12-23: card types found in prod that fell through to
        # "Unknown action type" because the AI emitted a natural action name
        # rather than the *_preview type the execution map keys on. Each target
        # below exists in ACTION_EXECUTION_MAP; only the spelling was missing.
        # Evidence: 9 dishonest prod cards (June-Sep 2026) that were marked
        # approved, reported failure, and could never be retried successfully.
        "update_asset_value": "asset_update_preview",
        "send_certificate_notice": "certificate_preview",
        "remove_beneficiary": "beneficiary_removal_preview",
        "create_entity": "entity_preview",
    }
    card_type = TYPE_ALIASES.get(card_type, card_type)
    
    # Guided-minutes step cards are conversation steps, not writes.
    # Found live 2027-01-02: "Log the quarterly review for Q3 2026" produced a
    # guided_minutes_logistics card. Approving it returned the raw developer
    # string "Unknown action type: guided_minutes_logistics" — member-facing
    # text that says nothing useful and looks broken. These cards advance the
    # interview (the guided session reads the member's next chat message, and
    # already treats "confirm"/"yes" as confirmation), so there is nothing to
    # execute here. Mirror the switch_trust precedent: report success, applied
    # False, client_side True, and tell the member how to continue.
    _GUIDED_STEP_CARDS = {
        "guided_minutes_logistics",
        "guided_minutes_asset",
        "guided_minutes_batch_confirm",
        "guided_minutes_decisions",
        "guided_minutes_resume",
        "guided_minutes_preview",
    }
    if card_type in _GUIDED_STEP_CARDS:
        return await _record_and_return({
            "success": True,
            "applied": False,
            "client_side": True,
            "endpoint": card_type,
            "message": (
                "That step is part of the guided minutes interview — nothing is "
                "saved until the draft is ready. Confirm the details in chat "
                "(say \"confirm\" or make a correction) and I'll continue."
            ),
        }, card_type)

    # switch_trust is a SAFE, client-side-only intent. No server-side write.
    if card_type == "switch_trust":
        return await _record_and_return({
            "success": True,
            "applied": False,
            "client_side": True,
            "target_trust_id": action_data.get("target_trust_id"),
            "target_trust_name": action_data.get("target_trust_name"),
            "endpoint": "switch_trust",
            "message": f"Switching to {action_data.get('target_trust_name', 'the selected trust')}...",
        }, "switch_trust")

    mapping = ACTION_EXECUTION_MAP.get(card_type)

    if not mapping:
        # The raw string "Unknown action type: <internal_name>" reached a member
        # in production (2027-01-02). An unmapped card type is a bug on our side
        # and must never be spoken aloud; log the internal name where engineers
        # can see it and give the member something true and actionable.
        logger.error(
            "unmapped action card type=%r — no ACTION_EXECUTION_MAP entry and no "
            "TYPE_ALIASES entry; approval cannot execute",
            card_type,
        )
        return await _record_and_return({
            "success": False,
            "error": "unknown_action_type",
            "endpoint": card_type,
            "message": (
                "I can't apply that step here — it isn't an action I can carry "
                "out from a card. Nothing was saved. Tell me what you'd like to "
                "accomplish and I'll take it from there, or try the page itself."
            ),
        }, card_type)

    endpoint_type = mapping["endpoint_type"]
    field_map = mapping["field_map"]

    # Map action_card fields to backend model fields
    mapped_data = {}
    for src_key, dst_key in field_map.items():
        if src_key in action_data and action_data[src_key] is not None:
            mapped_data[dst_key] = action_data[src_key]

    # 2027-01-01 (live walkthrough): the minutes field_map is the generic meeting
    # shell only, so every template-specific field the member supplied —
    # new_trustee_name, effective_date, situs_state, policy_amount — was dropped
    # right here, before the minutes handler could see it. The draft then had
    # nothing to render from and fell back to "[Trustee Name]" plus a gap list on
    # a record the member had fully specified.
    #
    # Carry the rest of the card verbatim for the minutes intents. The handler
    # filters to the resolved template's declared fields, so an unknown key
    # cannot become content; it is dropped downstream, not trusted here.
    if endpoint_type in ("minutes", "distribution_minutes"):
        for src_key, value in action_data.items():
            if src_key in field_map or value in (None, ""):
                continue
            mapped_data.setdefault(src_key, value)

    # 2026-09-22 unification: chat intents execute through the shared action
    # layer (action_layer.call_action) — the same registered handlers other
    # surfaces use (registered in actions_seed.py, surfaces=("chat",)).
    # trust_id is scope — the layer verifies ownership itself, and must not
    # appear as a handler param (validate_params rejects unknown fields).
    mapped_data.pop("trust_id", None)

    # 2026-10-23 council P0 — READ-BACK VERIFICATION.
    # Every exec result the member sees is read back from Mongo by its
    # primary key. A handler that reports success but wrote nothing flips
    # to success=false ("record not found after write") and fires a Discord
    # alert. See exec_hardening.verify_exec_write.
    from exec_hardening import verify_exec_write, READBACK_MISS_ERROR

    async def _verified(result: dict, retry=None) -> dict:
        if not result:
            return result
        if result.get("success") is False:
            return result
        # NOTE: no record_id early-return here. Some handlers (alert_dismiss)
        # report a criterion instead of a record_id; verify_exec_write resolves
        # those targets from READBACK_MAP and marks a truly unverifiable
        # envelope honestly (verified=false + verification_skipped).
        # 2026-12-22 (kit/fix-lane1): look the read-back map up by the CARD's
        # endpoint_type — the key READBACK_MAP/REMOVAL_MAP are built on (the
        # same key ACTION_EXECUTION_MAP uses). Handlers report a ROUTE string
        # under "endpoint" ("investments", "trusts", "trust-units/certificates",
        # ...), which is not a map key, so using it here skipped the
        # verification of real writes (success flipped to false with
        # verification_skipped on records that were correctly persisted) and
        # sent removals down the creation path. "endpoint" stays on the
        # envelope for links/logs; it is not the verification key.
        try:
            verified = await verify_exec_write(
                db,
                endpoint_type=endpoint_type,
                result=result,
                user_id=user_id,
                trust_id=trust_id,
                action_type=card_type or endpoint_type,
            )
        except Exception as e:
            logger.warning(f"Read-back verification error: {e}")
            return result
        # 2026-11-06 (Day-0 audit): on a read-back miss, retry the write ONCE
        # and re-verify. A miss means the member was about to be told
        # "created" with nothing behind it; the retry is the last chance for
        # a transient lag. Still missing -> success:false + plain failure.
        if (
            retry is not None
            and not verified.get("success")
            and verified.get("error") == READBACK_MISS_ERROR
        ):
            logger.warning(
                "EXEC_READBACK_RETRY | action=%s endpoint=%s user=%s trust=%s",
                card_type, result.get("endpoint"), user_id, trust_id,
            )
            retry_result = await retry()
            if retry_result.get("success") is False:
                return retry_result
            try:
                verified = await verify_exec_write(
                    db,
                    endpoint_type=endpoint_type,
                    result=retry_result,
                    user_id=user_id,
                    trust_id=trust_id,
                    action_type=card_type or endpoint_type,
                )
            except Exception as e:
                logger.warning(f"Read-back verification error on retry: {e}")
                return retry_result
            verified["readback_retry_attempted"] = True
        return verified

    if endpoint_type == "distribution_minutes":
        # Distribution minutes (2026-10-29): document an existing distribution
        # in the minutes book. Duplicate guard FIRST: one distribution gets
        # one minutes entry, or the double-approve path creates two records.
        # Day-0 audit: this branch used to skip verify_exec_write entirely;
        # it now goes through the same read-back + one-retry contract as
        # every other write path.
        async def _run_distribution_minutes() -> dict:
            distribution_id = mapped_data.get("distribution_id", "")
            if not distribution_id:
                return {"success": False, "error": "No distribution selected — pick the distribution this minutes entry documents."}
            dup = await db.minutes_records.find_one(
                {"trust_id": trust_id, "user_id": user_id, "distribution_id": distribution_id},
                {"_id": 0, "minutes_id": 1, "status": 1},
            )
            if dup:
                return {
                    "success": True,
                    "duplicate_guard": True,
                    "record_id": dup.get("minutes_id", ""),
                    "endpoint": "minutes",
                    "status": dup.get("status", ""),
                    "review_link": f"/minutes/{dup.get('minutes_id', '')}",
                    "message": "This distribution already has minutes on file — nothing was created twice.",
                }
            mapped_data.setdefault("minutes_type", "distribution")
            result = await _exec_minutes(mapped_data, trust_id, user_id)
            if result.get("success") and result.get("record_id"):
                link_res = await db.minutes_records.update_one(
                    {"minutes_id": result["record_id"], "user_id": user_id},
                    {"$set": {"distribution_id": distribution_id}},
                )
                if link_res.modified_count != 1:
                    logger.error(
                        "DISTRIBUTION_MINUTES_LINK_FAILED | minutes=%s distribution=%s | minutes created but distribution link missing",
                        result["record_id"], distribution_id,
                    )
                    result["distribution_link_failed"] = True
            result.pop("prefilled", None)
            return result

        result = await _run_distribution_minutes()
        verified = await _verified(result, retry=_run_distribution_minutes)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "minutes":
        # Chat minutes cards carry participants_text / decisions_text and
        # status=draft — a different shape from the seed generate-minutes
        # action — so this intent keeps its dedicated handler (which itself
        # routes through the real minutes router).
        async def _run_minutes() -> dict:
            return await _exec_minutes(mapped_data, trust_id, user_id)

        try:
            result = await _run_minutes()
        except Exception as e:
            logger.error(f"Action execution error: {type(e).__name__}: {e}")
            return await _record_and_return({"success": False, "error": str(e)})
        verified = await _verified(result, retry=_run_minutes)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "quarterly_review":
        async def _run_quarterly_review() -> dict:
            return await _exec_quarterly_review(mapped_data, trust_id, user_id)
        result = await _run_quarterly_review()
        return await _record_and_return(result, endpoint_type)

    if endpoint_type == "distribution_simulation":
        async def _run_simulation() -> dict:
            return await _exec_distribution_simulation(mapped_data, trust_id, user_id)
        result = await _run_simulation()
        return await _record_and_return(result, endpoint_type)

    # Wave 3 delete/patch handlers — route before the generic action_layer fallback
    if endpoint_type == "distribution_delete":
        async def _run_distribution_delete() -> dict:
            return await _exec_distribution_delete(mapped_data, trust_id, user_id)
        try:
            result = await _run_distribution_delete()
        except Exception as e:
            logger.error("Action execution error (distribution_delete): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_distribution_delete)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "distribution_patch":
        async def _run_distribution_patch() -> dict:
            return await _exec_distribution_patch(mapped_data, trust_id, user_id)
        try:
            result = await _run_distribution_patch()
        except Exception as e:
            logger.error("Action execution error (distribution_patch): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_distribution_patch)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "minutes_delete":
        async def _run_minutes_delete() -> dict:
            return await _exec_minutes_delete(mapped_data, trust_id, user_id)
        try:
            result = await _run_minutes_delete()
        except Exception as e:
            logger.error("Action execution error (minutes_delete): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_minutes_delete)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "minutes_patch":
        async def _run_minutes_patch() -> dict:
            return await _exec_minutes_patch(mapped_data, trust_id, user_id)
        try:
            result = await _run_minutes_patch()
        except Exception as e:
            logger.error("Action execution error (minutes_patch): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_minutes_patch)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "task_delete":
        async def _run_task_delete() -> dict:
            return await _exec_task_delete(mapped_data, trust_id, user_id)
        try:
            result = await _run_task_delete()
        except Exception as e:
            logger.error("Action execution error (task_delete): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_task_delete)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "task_patch":
        async def _run_task_patch() -> dict:
            return await _exec_task_patch(mapped_data, trust_id, user_id)
        try:
            result = await _run_task_patch()
        except Exception as e:
            logger.error("Action execution error (task_patch): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_task_patch)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "transaction_delete":
        async def _run_transaction_delete() -> dict:
            return await _exec_transaction_delete(mapped_data, trust_id, user_id)
        try:
            result = await _run_transaction_delete()
        except Exception as e:
            logger.error("Action execution error (transaction_delete): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_transaction_delete)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "transaction_patch":
        async def _run_transaction_patch() -> dict:
            return await _exec_transaction_patch(mapped_data, trust_id, user_id)
        try:
            result = await _run_transaction_patch()
        except Exception as e:
            logger.error("Action execution error (transaction_patch): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_transaction_patch)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "asset_delete":
        async def _run_asset_delete() -> dict:
            return await _exec_asset_delete(mapped_data, trust_id, user_id)
        try:
            result = await _run_asset_delete()
        except Exception as e:
            logger.error("Action execution error (asset_delete): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_asset_delete)
        return await _record_and_return(verified, endpoint_type)

    if endpoint_type == "asset_patch":
        async def _run_asset_patch() -> dict:
            return await _exec_asset_patch(mapped_data, trust_id, user_id)
        try:
            result = await _run_asset_patch()
        except Exception as e:
            logger.error("Action execution error (asset_patch): %s", e)
            return await _record_and_return({"success": False, "error": str(e)}, endpoint_type)
        verified = await _verified(result, retry=_run_asset_patch)
        return await _record_and_return(verified, endpoint_type)

    from actions_seed import get_chat_intent_action
    from action_layer import call_action

    action_name = get_chat_intent_action(endpoint_type)
    if not action_name:
        return await _record_and_return({"success": False, "error": f"Unhandled endpoint type: {endpoint_type}"})

    # Coerce card values to the action's declared field types: cards are
    # LLM-shaped and sometimes carry lists where the handler expects a
    # comma-joined string (legacy handlers did the join themselves).
    from action_layer import get_action as _get_action
    _act = _get_action(action_name)
    if _act:
        known = {f.name: f for f in _act.fields}
        coerced = {}
        for k, v in mapped_data.items():
            if k not in known:
                continue  # drop undeclared keys (validate_params would reject)
            if known[k].type == "string" and isinstance(v, list):
                v = ", ".join(str(x) for x in v)
            coerced[k] = v
        mapped_data = coerced

    async def _run_action_layer() -> dict:
        outcome = await call_action(
            action_name,
            mapped_data,
            user_id=user_id,
            trust_id=trust_id,
            user=None,  # intent handlers backfill the user doc when needed
            surface="chat",
        )
        # Adapt the layer envelope {ok, action, result|error} back to the
        # legacy {success, record_id, endpoint, ...} envelope stored on
        # action cards (frontend ActionCard.js + approval_handler.py read
        # these fields).
        if outcome.get("ok"):
            result = outcome.get("result") or {}
            result.setdefault("success", True)
            return result
        err = outcome.get("error")
        if not err:
            err = (outcome.get("result") or {}).get("error")
        if isinstance(err, dict):
            detail = err.get("detail") or err.get("code") or "Action failed"
        else:
            detail = err or "Action failed"
        logger.error(f"Action execution error (action_layer): {action_name}: {detail}")
        return {"success": False, "error": detail}

    verified = await _verified(await _run_action_layer(), retry=_run_action_layer)
    return await _record_and_return(verified, endpoint_type)


@router.post("/chat/actions/{conversation_id}/{message_index}/confirm")
async def confirm_action(
    conversation_id: str,
    message_index: int,
    request: ConfirmActionRequest,
    user: dict = Depends(require_write_access),
):
    """
    Confirm, reject, or request edits for an action card.
    
    When approved, this endpoint:
    1. Marks the action card as approved
    2. Executes the real backend write operation (creating the actual record)
    
    For reject/edit, only the action card status is updated.
    """
    user_id = user["user_id"]

    # Maintenance fail-closed gate: action execution endpoints refuse when TA
    # is in maintenance mode. Chat read/list endpoints stay live.
    from ta_reliability_config import TAConfig
    if TAConfig.MAINTENANCE_MODE:
        raise HTTPException(status_code=503, detail=TAConfig.MAINTENANCE_MESSAGE)

    conv = await db.chat_conversations.find_one(
        {"conversation_id": conversation_id, "user_id": user_id}
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    messages = conv.get("messages", [])
    if message_index < 0 or message_index >= len(messages):
        raise HTTPException(status_code=400, detail="Invalid message index")

    msg = messages[message_index]
    if msg.get("role") != "assistant" or not msg.get("action_card"):
        raise HTTPException(status_code=400, detail="No action card found at this message index")

    action_card = msg["action_card"]

    # An approval WRITES against a specific trust, so it cannot proceed without
    # one. This check used to sit after the status update below: with no pinned
    # trust the card was flipped to "approved", nothing was executed, and the
    # response still said "Action approved" — a silent no-op that looks like a
    # saved record. Refuse before touching the card instead.
    if request.action == "approve" and not conv.get("trust_id"):
        raise HTTPException(
            status_code=400,
            detail=(
                "This conversation has no trust associated with it, so the action "
                "cannot be executed. Start a new conversation from a trust to approve it."
            ),
        )

    # Update the action card status
    status_map = {"approve": "approved", "reject": "rejected", "edit": "pending"}
    new_status = status_map.get(request.action, "pending")

    # If editing, update the action card data with the edited fields
    update_fields = {
        f"messages.{message_index}.action_card.confirmation_status": new_status,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }

    if request.action == "edit" and request.edited_data:
        # Merge edited data into the existing action card data
        for key, value in request.edited_data.items():
            update_fields[f"messages.{message_index}.action_card.data.{key}"] = value
    elif request.action == "approve" and request.edited_data:
        # Allow approve to also carry corrected/ supplemental data (e.g. meeting
        # metadata for contribute_asset that the AI extractor did not capture).
        for key, value in request.edited_data.items():
            update_fields[f"messages.{message_index}.action_card.data.{key}"] = value

    await db.chat_conversations.update_one(
        {
            "conversation_id": conversation_id,
            "user_id": user_id,
        },
        {"$set": update_fields}
    )

    # Execute the real write operation on approval
    execution_result = None
    if request.action == "approve":
        trust_id = conv.get("trust_id")
        if trust_id:
            # 2026-12-23 (kit): the card is flipped to "approved" ABOVE, before
            # anything is written. An exception escaping the executor therefore
            # 500'd the request and left the card stuck "approved" with no
            # record and no retry path (observed in prod: status=approved,
            # executed_at=null, 0 assets, 0 minutes, 0 ledger rows). Catch
            # here, record the failure, and roll the card back to pending.
            try:
                execution_result = await _execute_approved_action(
                    action_card=action_card,
                    user_id=user_id,
                    trust_id=trust_id,
                )
            except Exception as e:  # noqa: BLE001 — approval must never strand a card
                logger.exception(
                    "ACTION_EXEC_UNHANDLED | user=%s conversation=%s message=%s action=%s",
                    user_id, conversation_id, message_index, action_card.get("type"),
                )
                execution_result = {
                    "success": False,
                    "error": "Something went wrong saving that. Nothing was changed — please try again.",
                    "error_detail": f"{type(e).__name__}: {e}",
                }
            # Store the execution result in the action card
            if execution_result:
                await db.chat_conversations.update_one(
                    {"conversation_id": conversation_id, "user_id": user_id},
                    {"$set": {
                        f"messages.{message_index}.action_card.execution_result": execution_result,
                        f"messages.{message_index}.action_card.executed_at": datetime.now(timezone.utc).isoformat(),
                    }}
                )
                # Day-0 audit: a failed write must roll the card back to
                # pending so the member can retry (mirrors the text-approval
                # rollback in approval_handler.handle_text_approval) and must
                # never report "Action approved".
                if execution_result.get("success") is False:
                    await db.chat_conversations.update_one(
                        {"conversation_id": conversation_id, "user_id": user_id},
                        {"$set": {
                            f"messages.{message_index}.action_card.confirmation_status": "pending",
                        }}
                    )

    logger.info(
        f"ACTION | user={user_id} | conversation={conversation_id} | "
        f"message={message_index} | action={request.action} | status={new_status} | "
        f"executed={execution_result.get('success') if execution_result else 'N/A'}"
    )

    response = {
        "message": f"Action {request.action}d",
        "action_status": new_status,
    }
    if execution_result:
        response["execution_result"] = execution_result
        # 2026-12-23 (kit): the card was rolled back to "pending" in the DB when
        # the write failed, but this response still said action_status="approved".
        # Any client that trusts the response (rather than re-reading the card)
        # rendered a failed action as approved. Report the status we actually
        # persisted.
        if execution_result.get("success") is False:
            response["action_status"] = "pending"
        # 2026-10-23 (Jerel Kratt): the button-approval path returned a bare
        # "Action approved" with no link to the record it created. Now the
        # same success message the text-approval path uses is returned, so
        # BOTH approval surfaces carry the review link.
        if execution_result.get("success") and execution_result.get("verified"):
            try:
                from approval_handler import _friendly_summary, build_success_message
                response["message"] = build_success_message(
                    _friendly_summary(action_card),
                    execution_result,
                    execution_result.get("endpoint_type", ""),
                )
            except Exception as e:  # noqa: BLE001 — never fail the approval
                logger.warning("confirm_action: could not build success message: %s", e)
        else:
            # Day-0 audit: never claim approval for a failed write. Plain
            # failure text; the card is rolled back to pending above.
            response["message"] = build_failure_message(execution_result)
            response["action_status"] = "pending"

    return response


@router.post("/chat/conversations/{conversation_id}/rename")
async def rename_conversation(
    conversation_id: str,
    title: str,
    user: dict = Depends(require_write_access),
):
    """Rename a conversation."""
    if not title or len(title.strip()) == 0 or len(title) > 100:
        raise HTTPException(status_code=400, detail="Title must be 1-100 characters")

    result = await db.chat_conversations.update_one(
        {"conversation_id": conversation_id, "user_id": user["user_id"]},
        {"$set": {"title": title.strip(), "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    if result.matched_count == 0:
        raise HTTPException(status_code=404, detail="Conversation not found")
    return {"message": "Conversation renamed", "title": title.strip()}

@router.post("/chat/conversations/{conversation_id}/upload-receipt")
async def post_upload_receipt(
    conversation_id: str,
    body: UploadReceiptBody,
    user: dict = Depends(require_write_access),
):
    """Persist an upload receipt as an assistant message in the conversation."""
    conv = await db.chat_conversations.find_one(
        {"conversation_id": conversation_id, "user_id": user["user_id"]}
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    receipt_msg = ChatMessage(
        role="assistant",
        content=f"Document uploaded to vault: {body.title}",
        card_type="upload_receipt",
        action_card=ChatAction(
            type="upload_receipt",
            data={
                "doc_id": body.doc_id,
                "title": body.title,
                "category": body.category,
                "confidence": body.confidence,
                "needs_review": body.needs_review,
                "file_name": body.file_name,
            },
            requires_confirmation=False,
        ),
        timestamp=datetime.now(timezone.utc).isoformat(),
    )
    now = datetime.now(timezone.utc).isoformat()
    await db.chat_conversations.update_one(
        {"conversation_id": conversation_id, "user_id": user["user_id"]},
        {
            "$push": {"messages": receipt_msg.model_dump()},
            "$set": {"updated_at": now},
            "$inc": {"message_count": 1},
        },
    )
    return {"message": receipt_msg.model_dump()}



@router.get("/chat/status")
async def chat_status(user: dict = Depends(require_write_access)):
    """Check if the chat feature is available to this subscription."""
    return {
        "chat_enabled": True,
        "conversation_count": await db.chat_conversations.count_documents({
            "user_id": user["user_id"],
        }),
        "max_message_length": MAX_MESSAGE_LENGTH,
        "streaming": True,
    }


@router.get("/chat/quarterly-review")
async def quarterly_review_endpoint(
    trust_id: str,
    user: dict = Depends(require_write_access),
):
    """Return the quarterly review wizard payload for a trust (read-only)."""
    from quarterly_review_wizard import build_quarterly_review
    return await build_quarterly_review(db, trust_id, user["user_id"])




@router.get("/ai/actions/recent")
async def get_recent_actions(
    trust_id: str,
    limit: int = Query(20, ge=1, le=100),
    user: dict = Depends(require_write_access),
):
    """
    Return recent action executions for a trust, with verified delivery status.
    Ordered newest-first.
    """
    owner = await db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user["user_id"]},
        {"_id": 1},
    )
    if not owner:
        raise HTTPException(status_code=403, detail="Trust not found for this user")

    from action_execution_ledger import get_recent_executions
    rows = await get_recent_executions(trust_id, user["user_id"], limit)
    items = []
    for row in rows:
        vr = row.get("verification_result") or {}
        items.append({
            "idempotency_key": row.get("idempotency_key"),
            "action_type": row.get("action_type"),
            "conversation_id": row.get("conversation_id"),
            "execution_status": row.get("status"),
            "created_at": row.get("created_at"),
            "updated_at": row.get("updated_at"),
            "record_id": vr.get("record_id"),
            "collection": vr.get("collection"),
            "deep_link": vr.get("deep_link"),
            "human_status": vr.get("human_status"),
        })
    return {"trust_id": trust_id, "items": items, "count": len(items)}

# ==================== SSE STREAMING ENDPOINT ====================

def _tool_scope(user_id: str, trust_id: str):
    """Server-derived scope for the Phase 3 tool loop, or None if unavailable.

    Never raises: the tool loop is optional, so any problem here degrades the
    turn to the existing streaming path rather than failing chat.
    """
    try:
        from tool_surface import Scope

        return Scope(user_id=user_id, trust_id=trust_id)
    except Exception as exc:  # noqa: BLE001
        logger.warning("tool scope unavailable: %s", exc)
        return None


async def _sse_event(event_type: str, data: dict) -> str:
    """Format a Server-Sent Event."""
    return f"event: {event_type}\ndata: {json.dumps(data)}\n\n"


async def _chat_stream_generator(
    user_id: str,
    message: str,
    conversation_id: Optional[str],
    trust_id: Optional[str],
):
    """
    Generator that yields SSE events for a streaming chat response.

    Event types:
    - meta: conversation_id, trust_context (sent first)
    - token: text chunk (sent as AI generates)
    - done: final metadata (action_card, citations, caveat)
    - error: error message
    """
    # 2026-10-23 council P0: start the response-time clock here so the
    # streaming route can log the same response_time_s the non-streaming
    # route logs (the streaming path had NO telemetry at all).
    stream_start_time = datetime.now(timezone.utc)
    try:
        # 1. Get active trust
        try:
            trust_id_resolved, trust_name = await _resolve_chat_trust(
                user_id, trust_id, conversation_id
            )
        except HTTPException as exc:
            yield await _sse_event("error", {"message": exc.detail, "status_code": exc.status_code})
            return
        if not trust_id_resolved:
            yield await _sse_event("error", {"message": "No trust found. Create a trust first to use the Trust Assistant."})
            return

        # 2. Get or create conversation
        conv_id, is_new = await _get_or_create_conversation(
            conversation_id, user_id, trust_id_resolved, message
        )

        # 3. Load conversation history
        conversation = await db.chat_conversations.find_one(
            {"conversation_id": conv_id, "user_id": user_id}
        )
        messages = conversation.get("messages", []) if conversation else []
        history_for_ai = []
        for m in messages[-20:]:
            entry = {"role": m.get("role"), "content": m.get("content")}
            card = m.get("action_card") if m.get("role") == "assistant" else None
            if card:
                entry["action_card"] = {
                    "type": card.get("type", "action"),
                    "confirmation_status": card.get("confirmation_status") or "pending",
                }
                # 2026-12-28: pending cards carry their fields into history.
                # Without them the model could not see what a pending card
                # already held, so it narrated an "update" it had no way to
                # make. Decided cards stay metadata-only: their payload is
                # history, not something to discuss back into existence.
                if entry["action_card"]["confirmation_status"] == "pending":
                    _pending_data = {
                        k: v
                        for k, v in (card.get("data") or {}).items()
                        if k != "dry_run_result" and not isinstance(v, (dict, list))
                    }
                    if _pending_data:
                        entry["action_card"]["data"] = _pending_data
            history_for_ai.append(entry)

        # 3b. Deterministic approval interception (same as the batch endpoint).
        # Approval/rejection by text executes the pending action card directly;
        # the LLM never re-asks. Emits an action_status event so the frontend
        # updates the original card's state, then a normal-looking response.
        if is_approval_message(message) or is_rejection_message(message):
            pending_idx, pending_card = await get_latest_pending_action(conv_id, user_id)
            if pending_idx is not None and pending_card is not None:
                if is_approval_message(message):
                    approval_result = await handle_text_approval(
                        conversation_id=conv_id,
                        message_index=pending_idx,
                        action_card=pending_card,
                        user_id=user_id,
                    )
                else:
                    approval_result = await handle_text_rejection(
                        conversation_id=conv_id,
                        message_index=pending_idx,
                        user_id=user_id,
                    )

                now = datetime.now(timezone.utc).isoformat()
                user_msg_doc = ChatMessage(role="user", content=message)
                confirm_msg_doc = ChatMessage(
                    role="assistant",
                    content=approval_result["message"],
                    action_card=None,
                    citation_note="Action card approval processed directly.",
                    unknown_note=None,
                    caveat=None,
                )
                await db.chat_conversations.update_one(
                    {"conversation_id": conv_id, "user_id": user_id},
                    {
                        "$push": {"messages": {"$each": [user_msg_doc.model_dump(), confirm_msg_doc.model_dump()]}},
                        "$set": {"updated_at": now},
                        "$inc": {"message_count": 2},
                    }
                )

                # Tell the frontend the original card changed state
                yield await _sse_event("action_status", {
                    "message_index": pending_idx,
                    "confirmation_status": "approved" if approval_result.get("success") and is_approval_message(message) else ("rejected" if is_rejection_message(message) else "pending"),
                    "execution_result": approval_result.get("execution_result"),
                })

                # Stream the confirmation text through the normal token path
                yield await _sse_event("status", {"phase": "generating"})
                text = approval_result["message"]
                for i in range(0, len(text), 80):
                    yield await _sse_event("token", {"text": text[i:i + 80]})
                yield await _sse_event("done", {
                    "action_card": None,
                    "citation_note": "Action card approval processed directly.",
                    "unknown_note": None,
                    "caveat": None,
                    "intent": "approval",
                })
                logger.info(f"CHAT_TEXT_APPROVAL | user={user_id} | conversation={conv_id} | card_index={pending_idx} | success={approval_result.get('success')}")
                return
            # No pending card: fall through to normal flow.

        # 4. Send meta event with conversation_id
        yield await _sse_event("meta", {
            "conversation_id": conv_id,
            "is_new": is_new,
        })

        # 4b. Send status event so frontend knows we're processing
        yield await _sse_event("status", {"phase": "thinking"})

        # 5. Classify intent first, then build trust context (intent-aware)
        # Previously these ran in parallel, but build_trust_context now accepts
        # intent to skip heavy DB queries for lightweight intents (ask_knowledge,
        # general_chat, emergency). Awaiting intent first adds ~1s but saves
        # 8+ DB queries for knowledge questions. (CRITICAL-3 fix)
        #
        # FIX: classify_intent + build_trust_context can take 30+ seconds
        # (AI call + multiple MongoDB queries). During this time NO SSE
        # events are sent, and Railway's proxy / browser drops idle
        # connections after ~30s, causing "The connection was interrupted."
        # Send SSE comment heartbeats every 5s while these block.
        async def _prepare_context():
            intent_result = await classify_intent(message, None)
            if not isinstance(intent_result, dict):
                intent_result = {}
            intent = intent_result.get("intent", "general_chat")
            entities = intent_result.get("entities", {}) or {}
            trust_context = await build_trust_context(
                user_id, trust_id_resolved, intent=intent
            )
            # Conversation-document content awareness (2026-12-12): same
            # injection as the non-streaming /chat path — uploaded docs in
            # this conversation get their text into context.
            try:
                trust_context["conversation_documents"] = await _load_conversation_documents(
                    db, conv_id, user_id, trust_id_resolved, messages
                )
            except Exception as e:
                logger.warning(f"conversation-document load failed (stream, non-fatal): {e}")
                trust_context["conversation_documents"] = []
            return intent, entities, trust_context

        prepare_task = asyncio.create_task(_prepare_context())
        while True:
            try:
                intent, entities, trust_context = await asyncio.wait_for(
                    asyncio.shield(prepare_task), timeout=5.0
                )
                break
            except asyncio.TimeoutError:
                # Send SSE comment (ignored by client parser, keeps
                # the connection alive through proxy idle timeouts)
                yield ": heartbeat\n\n"

        # 5b. Member report filing (2026-12-20). This is the path the Trust
        # Assistant page actually uses (useChatStream.js:540 -> POST
        # /ai/chat/stream). The earlier version only wired the non-streaming
        # chat(), whose sole caller is MinutesTemplateFormPage — so bug reports
        # from the main chat page were never filed, and the model (told to say a
        # person will review it) would cheerfully confirm a report that did not
        # exist. Filed BEFORE generation for the same reason as the non-streaming
        # path: a failed or unhelpful generation must not lose the signal.
        await _file_member_report_if_reported(
            db, user_id, message, intent, conv_id, trust_context, messages
        )

        # 5c. Preference-file interception (deterministic, Jeff 2026-12-11).
        _pref_text = await _preferences_response_text(user_id, message, intent)
        if _pref_text is not None:
            user_msg_doc = ChatMessage(role="user", content=message)
            assistant_msg_doc = ChatMessage(
                role="assistant",
                content=_pref_text,
                action_card=None,
                citation_note="Trust Assistant preference file operation.",
                unknown_note=None,
                caveat=None,
            )
            now = datetime.now(timezone.utc).isoformat()
            await db.chat_conversations.update_one(
                {"conversation_id": conv_id, "user_id": user_id},
                {
                    "$push": {"messages": {"$each": [user_msg_doc.model_dump(), assistant_msg_doc.model_dump()]}},
                    "$set": {"updated_at": now},
                    "$inc": {"message_count": 2},
                },
            )
            yield await _sse_event("status", {"phase": "generating"})
            for i in range(0, len(_pref_text), 80):
                yield await _sse_event("token", {"text": _pref_text[i:i + 80]})
            yield await _sse_event("done", {
                "action_card": None,
                "citation_note": "Trust Assistant preference file operation.",
                "unknown_note": None,
                "caveat": None,
                "intent": intent,
            })
            logger.info(f"CHAT_STREAM_PREFERENCE | user={user_id} | conversation={conv_id}")
            return

        # 6. Safe read-only intents bypass the LLM and answer deterministically.
        #
        # switch_trust: read-only (requires_write=False), so generate_action_card
        # returns None for it and no card could ever reach the member. Build the
        # switch card here from the real roster instead — a card that cannot act
        # must never be shown. See tests/test_switch_trust_routing.py.
        if intent == "switch_trust":
            _others = await db.trusts.find(
                {"user_id": user_id, "trust_id": {"$ne": trust_id_resolved}},
                {"_id": 0, "trust_id": 1, "name": 1},
            ).to_list(20)
            _others = [t for t in _others
                       if (t.get("trust_id") and (t.get("name") or "").strip())]
            _hint = (message or "").lower().strip()

            if not _others:
                _sw_text = (
                    "You only have one trust on this account, so there's nothing "
                    "to switch to. If you're expecting another trust, it may be "
                    "under a different login — or you can create one from the "
                    "trust switcher in Settings."
                )
                _sw_card = None
            else:
                # Prefer an explicit name match ("switch to Consolidation Probe ZZZ");
                # otherwise the only unambiguous case is a single alternative.
                _named = [t for t in _others
                          if (t.get("name") or "").strip().lower() in _hint]
                if len(_named) == 1:
                    _pick = _named[0]
                elif len(_others) == 1:
                    _pick = _others[0]
                else:
                    _pick = None

                if _pick:
                    _pid, _pname = _pick["trust_id"], _pick["name"].strip()
                    _sw_text = (
                        f"I can move this conversation to {_pname}. Nothing on "
                        f"either trust changes — only which trust I'm looking at. "
                        f"Confirm and I'll switch over."
                    )
                    _sw_card = {
                        "type": "switch_trust",
                        "data": {
                            "target_trust_id": _pid,
                            "target_trust_name": _pname,
                            "endpoint": "switch_trust",
                        },
                        "requires_confirmation": False,
                    }
                else:
                    _names = ", ".join(t["name"].strip() for t in _others)
                    _sw_text = (
                        f"You have more than one trust on this account: {_names}. "
                        f"Which one do you want to work on? Nothing changes until "
                        f"you pick — I'd rather ask than guess and show you the "
                        f"wrong trust's data."
                    )
                    _sw_card = None

            _sw_user = ChatMessage(role="user", content=message)
            _sw_assist = ChatMessage(
                role="assistant",
                content=_sw_text,
                action_card=_sw_card,
                citation_note="Trust roster for this account.",
                unknown_note=None,
                caveat=None,
                card_type="switch_trust",
            )
            _sw_now = datetime.now(timezone.utc).isoformat()
            await db.chat_conversations.update_one(
                {"conversation_id": conv_id, "user_id": user_id},
                {
                    "$push": {"messages": {"$each": [
                        _sw_user.model_dump(), _sw_assist.model_dump()]}},
                    "$set": {"updated_at": _sw_now},
                },
                upsert=True,
            )
            yield await _sse_event("status", {"phase": "generating"})
            for _i in range(0, len(_sw_text), 80):
                yield await _sse_event("token", {"text": _sw_text[_i:_i + 80]})
            yield await _sse_event("done", {
                "action_card": _sw_card,
                "citation_note": "Trust roster for this account.",
                "unknown_note": None,
                "caveat": None,
                "intent": intent,
            })
            logger.info(
                f"CHAT_STREAM_SWITCH_TRUST | user={user_id} | "
                f"from={trust_id_resolved} | offered={bool(_sw_card)} | "
                f"candidates={len(_others)}"
            )
            return

        if intent == "whats_needs_attention":
            findings = await scan_needs_attention(trust_id_resolved, user_id)
            summary_text = format_attention_summary(findings)
            user_msg_doc = ChatMessage(role="user", content=message)
            assistant_msg_doc = ChatMessage(
                role="assistant",
                content=summary_text,
                action_card=None,
                citation_note="Needs-Attention scan over TrustOffice records.",
                unknown_note=None,
                caveat="Based on records within TrustOffice only.",
            )
            now = datetime.now(timezone.utc).isoformat()
            await db.chat_conversations.update_one(
                {"conversation_id": conv_id, "user_id": user_id},
                {
                    "$push": {
                        "messages": {
                            "$each": [
                                user_msg_doc.model_dump(),
                                assistant_msg_doc.model_dump(),
                            ]
                        }
                    },
                    "$set": {"updated_at": now},
                    "$inc": {"message_count": 2},
                }
            )
            yield await _sse_event("status", {"phase": "generating"})
            for i in range(0, len(summary_text), 80):
                yield await _sse_event("token", {"text": summary_text[i:i + 80]})
            yield await _sse_event("done", {
                "action_card": None,
                "citation_note": "Needs-Attention scan over TrustOffice records.",
                "unknown_note": None,
                "caveat": "Based on records within TrustOffice only.",
                "intent": intent,
            })
            logger.info(f"CHAT_STREAM_ATTENTION | user={user_id} | trust={trust_id_resolved} | conversation={conv_id} | findings={len(findings)}")
            return

        # 6c. Wave 2 — Talk to Your Documents: deterministic read-only cards bypass LLM in stream.
        if intent in ("ask_document", "check_compliance", "financial_overview"):
            if intent == "ask_document":
                retrieval = await retrieve_document_passages(trust_id_resolved, user_id, message)
                if retrieval is None:
                    answer = (
                        "I don't have a trust document on file for this trust yet. "
                        "Upload your trust instrument and I'll be able to answer questions about its specific provisions."
                    )
                    citation_note = "No trust_document_analysis record found."
                    unknown_note = "Trust document not uploaded or analysis not complete."
                    document_grounded = False
                else:
                    answer, citation_note, unknown_note = build_document_qa_answer(
                        message, retrieval
                    )
                    from grounding_gates import CitationGuard
                    answer, _flagged = await CitationGuard.check(answer, trust_id_resolved, user_id)
                    document_grounded = bool(retrieval.get("passages"))
            elif intent == "check_compliance":
                answer, citation_note, unknown_note = await build_compliance_status(trust_id_resolved, user_id)
                document_grounded = None
            else:  # financial_overview
                answer, citation_note, unknown_note = await build_financial_overview(trust_id_resolved, user_id)
                document_grounded = None

            user_msg_doc = ChatMessage(role="user", content=message)
            assistant_msg_doc = ChatMessage(
                role="assistant",
                content=answer,
                action_card=None,
                citation_note=citation_note,
                unknown_note=unknown_note,
                caveat="Read-only summary based on records within TrustOffice only.",
                card_type=intent,
                document_grounded=document_grounded,
            )
            now = datetime.now(timezone.utc).isoformat()
            await db.chat_conversations.update_one(
                {"conversation_id": conv_id, "user_id": user_id},
                {
                    "$push": {
                        "messages": {
                            "$each": [
                                user_msg_doc.model_dump(),
                                assistant_msg_doc.model_dump(),
                            ]
                        }
                    },
                    "$set": {"updated_at": now},
                    "$inc": {"message_count": 2},
                }
            )
            yield await _sse_event("status", {"phase": "generating"})
            for i in range(0, len(answer), 80):
                yield await _sse_event("token", {"text": answer[i:i + 80]})
            yield await _sse_event("done", {
                "action_card": None,
                "citation_note": citation_note,
                "unknown_note": unknown_note,
                "caveat": "Read-only summary based on records within TrustOffice only.",
                "intent": intent,
                "card_type": intent,
                "document_grounded": document_grounded,
            })
            logger.info(f"CHAT_STREAM_WAVE2 | user={user_id} | trust={trust_id_resolved} | conversation={conv_id} | intent={intent}")
            return

        # 6c-ii. Live metals valuation (2026-12-28, Jeff directive).
        # Deterministic for the same reason as the non-stream path: the price
        # MUST come from the feed, never from the model's memory. Sent through
        # the LLM this intent previously answered "I don't have a live price
        # available" -- honest, but useless. Only runs when we have both a metal
        # and a quantity; otherwise it falls through and the assistant asks.
        if intent == "value_metals":
            # Deterministic parse fallback -- see the non-stream branch.
            from services.metals_prices import parse_metals_request

            _parsed = parse_metals_request(message)
            _metal = str(
                entities.get("metal") or _parsed.get("metal") or ""
            ).strip().lower()
            _troy = entities.get("troy_ounces")
            _grams = entities.get("grams")
            if _troy in (None, "") and _grams in (None, ""):
                _troy = _parsed.get("troy_ounces")
                _grams = _parsed.get("grams")
            if _metal and (_troy not in (None, "") or _grams not in (None, "")):
                from types import SimpleNamespace

                from actions_seed import _chat_value_metals

                _mv = await _chat_value_metals(
                    {
                        "metal": _metal,
                        "troy_ounces": _troy,
                        "grams": _grams,
                        "price_override": entities.get("price_override"),
                    },
                    SimpleNamespace(
                        user_id=user_id, trust_id=trust_id_resolved, user=None
                    ),
                )

                if _mv.get("success"):
                    _e = _mv["estimate"]
                    _basis = (
                        "live spot"
                        if _e["price_basis"] == "live_spot"
                        else "the price you supplied"
                    )
                    _answer = (
                        f"**{_e['quantity_troy_ounces']:g} troy oz "
                        f"{_e['metal'].title()}** at "
                        f"**${_e['usd_per_troy_ounce']:,.2f}** per troy ounce "
                        f"— an estimated holding value of "
                        f"**${_e['estimated_value_usd']:,.2f}**.\n\n"
                        f"Price basis: {_basis}, from {_e['price_source']}, "
                        f"as of {_e['price_as_of']}.\n\n"
                        f"_{_e['disclaimer']}_\n\n"
                        f"If you accept this figure, I can update the asset "
                        f"value on your Schedule A and stamp the valuation "
                        f"date — that's a separate step, and I won't change "
                        f"anything until you say so."
                    )
                    _cite = (
                        f"Reference price from {_e['price_source']} as of "
                        f"{_e['price_as_of']}. Estimate only."
                    )
                    _caveat = (
                        "Estimated value from a market reference price, not an "
                        "appraisal. Your trustee must independently verify and "
                        "decide the value to record."
                    )
                else:
                    _answer = (
                        f"{_mv.get('error', 'I could not retrieve a price.')}"
                        f"\n\n{_mv.get('hint', '')}"
                    ).strip()
                    _cite = None
                    _caveat = None

                user_msg_doc = ChatMessage(role="user", content=message)
                assistant_msg_doc = ChatMessage(
                    role="assistant",
                    content=_answer,
                    action_card=None,
                    citation_note=_cite,
                    unknown_note=None,
                    caveat=_caveat,
                    card_type="value_metals",
                )
                now = datetime.now(timezone.utc).isoformat()
                await db.chat_conversations.update_one(
                    {"conversation_id": conv_id, "user_id": user_id},
                    {
                        "$push": {
                            "messages": {
                                "$each": [
                                    user_msg_doc.model_dump(),
                                    assistant_msg_doc.model_dump(),
                                ]
                            }
                        },
                        "$set": {"updated_at": now},
                        "$inc": {"message_count": 2},
                    },
                )
                yield await _sse_event("status", {"phase": "generating"})
                for _i in range(0, len(_answer), 80):
                    yield await _sse_event(
                        "token", {"text": _answer[_i:_i + 80]}
                    )
                yield await _sse_event(
                    "done",
                    {
                        "action_card": None,
                        "citation_note": _cite,
                        "unknown_note": None,
                        "caveat": _caveat,
                        "intent": intent,
                        "card_type": "value_metals",
                    },
                )
                logger.info(
                    f"CHAT_STREAM_METALS | user={user_id} | "
                    f"trust={trust_id_resolved} | conversation={conv_id} | "
                    f"metal={_metal} | ok={_mv.get('success')}"
                )
                return

        # 6d. Guided Minutes deterministic branch (Phase 1 blocker fix, 2026-12-28).
        # Conversational minutes was wired ONLY to the non-stream /ai/chat path
        # (branch 6e there). The stream generator had no guided_minutes branch at
        # all, so a streaming request fell through to free generation and answered
        # with generic prose about what minutes cover -- no session, no state.
        # Same class of miss as value_metals: intent classified, never dispatched.
        if intent == "guided_minutes":
            _gm = await dispatch_guided_minutes(
                user_message=message,
                intent=intent,
                entities=entities,
                user_id=user_id,
                trust_id=trust_id_resolved,
                trust_context=trust_context,
                conversation_history=history_for_ai,
            )
            _gm_card_data = _gm.get("action_card") or {}
            _gm_answer = _gm.get("message", "")
            _gm_card = (
                ChatAction(
                    type=_gm_card_data.get("type", "guided_minutes_preview"),
                    data=_gm_card_data.get("data", {}),
                    requires_confirmation=_gm_card_data.get(
                        "requires_confirmation", False
                    ),
                    confirmation_status="pending",
                    conversation_id=conv_id,
                    assistant_message_id=None,
                )
                if _gm_card_data
                else None
            )
            user_msg_doc = ChatMessage(role="user", content=message)
            assistant_msg_doc = ChatMessage(
                role="assistant",
                content=_gm_answer,
                action_card=_gm_card,
                citation_note=_gm.get("citation_note"),
                unknown_note=_gm.get("unknown_note"),
                caveat=_gm.get("caveat"),
                suggested_replies=_gm.get("suggested_replies"),
                asset_progress=_gm.get("asset_progress"),
                card_type="guided_minutes",
            )
            now = datetime.now(timezone.utc).isoformat()
            await db.chat_conversations.update_one(
                {"conversation_id": conv_id, "user_id": user_id},
                {
                    "$push": {
                        "messages": {
                            "$each": [
                                user_msg_doc.model_dump(),
                                assistant_msg_doc.model_dump(),
                            ]
                        }
                    },
                    "$set": {"updated_at": now},
                    "$inc": {"message_count": 2},
                },
            )
            yield await _sse_event("status", {"phase": "generating"})
            for _i in range(0, len(_gm_answer), 80):
                yield await _sse_event("token", {"text": _gm_answer[_i:_i + 80]})
            yield await _sse_event(
                "done",
                {
                    "action_card": (
                        _gm_card.model_dump() if _gm_card else None
                    ),
                    "citation_note": _gm.get("citation_note"),
                    "unknown_note": _gm.get("unknown_note"),
                    "caveat": _gm.get("caveat"),
                    "suggested_replies": _gm.get("suggested_replies"),
                    "asset_progress": _gm.get("asset_progress"),
                    "intent": intent,
                    "card_type": "guided_minutes",
                },
            )
            logger.info(
                f"CHAT_STREAM_GUIDED_MINUTES | user={user_id} | "
                f"trust={trust_id_resolved} | conversation={conv_id} | "
                f"card={_gm_card_data.get('type')}"
            )
            return

        # 6d-i. Wave 4 read-only cards (change_brief / deadline_inbox /
        # weekly_digest). These had deterministic branches ONLY on the non-stream
        # path (branch 6d there), so a streaming request fell through to free
        # generation. Found by tests/test_chat_dual_path_dispatch.py, which asserts
        # branch parity between the two chat paths.
        if intent in ("change_brief", "deadline_inbox", "weekly_digest"):
            if intent == "change_brief":
                _rb_answer, _rb_cite, _rb_unknown = await build_change_brief(
                    trust_id_resolved, user_id
                )
                _rb_card = "change_brief"
                _rb_suggested = None
            elif intent == "deadline_inbox":
                _rb_answer, _rb_cite, _rb_unknown = await build_deadline_inbox(
                    user_id, trust_id_resolved
                )
                _rb_card = "deadline_inbox"
                _rb_suggested = None
            else:  # weekly_digest
                (
                    _rb_answer,
                    _rb_cite,
                    _rb_unknown,
                    _rb_suggested,
                ) = await build_weekly_digest(trust_id_resolved, user_id)
                _rb_card = "weekly_digest"

            user_msg_doc = ChatMessage(role="user", content=message)
            assistant_msg_doc = ChatMessage(
                role="assistant",
                content=_rb_answer,
                action_card=None,
                citation_note=_rb_cite,
                unknown_note=_rb_unknown,
                caveat="Read-only summary based on records within TrustOffice only.",
                card_type=_rb_card,
                suggested_replies=_rb_suggested,
            )
            now = datetime.now(timezone.utc).isoformat()
            await db.chat_conversations.update_one(
                {"conversation_id": conv_id, "user_id": user_id},
                {
                    "$push": {
                        "messages": {
                            "$each": [
                                user_msg_doc.model_dump(),
                                assistant_msg_doc.model_dump(),
                            ]
                        }
                    },
                    "$set": {"updated_at": now},
                    "$inc": {"message_count": 2},
                },
            )
            yield await _sse_event("status", {"phase": "generating"})
            for _i in range(0, len(_rb_answer), 80):
                yield await _sse_event("token", {"text": _rb_answer[_i:_i + 80]})
            yield await _sse_event(
                "done",
                {
                    "action_card": None,
                    "citation_note": _rb_cite,
                    "unknown_note": _rb_unknown,
                    "caveat": "Read-only summary based on records within "
                    "TrustOffice only.",
                    "suggested_replies": _rb_suggested,
                    "intent": intent,
                    "card_type": _rb_card,
                },
            )
            logger.info(
                f"CHAT_STREAM_READONLY_CARD | user={user_id} | "
                f"trust={trust_id_resolved} | conversation={conv_id} | "
                f"card={_rb_card}"
            )
            return

        # 6d-iii. Trust Funding Preparation (prepare_funding). Same asymmetry as
        # above: branch 6f existed only on the non-stream path.
        if intent == "prepare_funding":
            from funding_flow_engine import dispatch_funding_flow

            _ff = await dispatch_funding_flow(
                user_message=message,
                intent=intent,
                entities=entities,
                user_id=user_id,
                trust_id=trust_id_resolved,
                trust_context=trust_context,
                conversation_history=history_for_ai,
            )
            _ff_card_data = _ff.get("action_card") or {}
            _ff_answer = _ff.get("message", "")
            _ff_card = (
                ChatAction(
                    type=_ff_card_data.get("type", "funding_flow"),
                    data=_ff_card_data.get("data", {}),
                    requires_confirmation=_ff_card_data.get(
                        "requires_confirmation", True
                    ),
                    confirmation_status="pending",
                    conversation_id=conv_id,
                    assistant_message_id=None,
                    warning_summary=None,
                    doctrine_hint=None,
                )
                if _ff_card_data
                else None
            )
            user_msg_doc = ChatMessage(role="user", content=message)
            assistant_msg_doc = ChatMessage(
                role="assistant",
                content=_ff_answer,
                action_card=_ff_card,
                citation_note=_ff.get("citation_note"),
                unknown_note=_ff.get("unknown_note"),
                caveat=_ff.get("caveat"),
                card_type=None,
                document_grounded=None,
                suggested_replies=None,
                asset_progress=None,
            )
            now = datetime.now(timezone.utc).isoformat()
            await db.chat_conversations.update_one(
                {"conversation_id": conv_id, "user_id": user_id},
                {
                    "$push": {
                        "messages": {
                            "$each": [
                                user_msg_doc.model_dump(),
                                assistant_msg_doc.model_dump(),
                            ]
                        }
                    },
                    "$set": {"updated_at": now},
                    "$inc": {"message_count": 2},
                },
            )
            yield await _sse_event("status", {"phase": "generating"})
            for _i in range(0, len(_ff_answer), 80):
                yield await _sse_event("token", {"text": _ff_answer[_i:_i + 80]})
            yield await _sse_event(
                "done",
                {
                    "action_card": (_ff_card.model_dump() if _ff_card else None),
                    "citation_note": _ff.get("citation_note"),
                    "unknown_note": _ff.get("unknown_note"),
                    "caveat": _ff.get("caveat"),
                    "intent": intent,
                    "card_type": None,
                },
            )
            logger.info(
                f"CHAT_STREAM_FUNDING_FLOW | user={user_id} | "
                f"trust={trust_id_resolved} | conversation={conv_id} | "
                f"card={_ff_card_data.get('type')}"
            )
            return

        # 7. Stream the response tokens
        full_response_text = ""
        # On-demand retrieval (Layer 2): fetch before streaming starts so the
        # injected detail rides in the user content for this turn only.
        from trust_retrieval import retrieve_for_message, inject_into_user_content
        retrieval_block = await retrieve_for_message(
            db, trust_id, user_id, intent, message,
            # Audience grant from the trust context (WingPoint isolation,
            # 2026-10-30): empty trust_context → universal corpus only.
            allowed_audiences=list((trust_context or {}).get("audiences") or []),
        )
        # AI budget gate (2026-10-17 deep-audit C1): stream path shares the batch
        # endpoint's caps — 120/hour + 200/day + monthly budget. Recorded after
        # the stream completes, below.
        from ai_budget import guard_chat_ai_call, record_ai_usage
        # 2026-12-20: `db` must be passed or the platform daily ceiling cannot
        # read its ledger — the stream path was silently exempt from the cap
        # while the batch path was not.
        await guard_chat_ai_call(user_id, db)
        stream_gen = generate_response_stream(
            intent=intent,
            entities=entities,
            user_message=inject_into_user_content(message, retrieval_block)
            + await _education_library_block(message, intent),
            trust_context=trust_context,
            conversation_history=history_for_ai,
            ai_client_module=None,
            # Phase 3: server-derived scope so the model can never name a trust.
            # Built defensively -- a Scope error must not take down chat, so it
            # degrades to None and the streaming path runs as it does today.
            scope=_tool_scope(user_id, trust_id_resolved),
        )
        try:
            stream_ait = stream_gen.__aiter__()
            # Race the next chunk against a 5s timer. On timeout, emit an
            # SSE heartbeat comment and re-race the SAME pending task (do
            # NOT call __anext__() again — that raises RuntimeError on
            # Python <3.11 because the generator is still running).
            while True:
                next_chunk_task = asyncio.ensure_future(stream_ait.__anext__())
                while True:
                    done, pending = await asyncio.wait(
                        {next_chunk_task}, timeout=5.0,
                    )
                    if next_chunk_task in done:
                        break
                    # Timer expired — send heartbeat, keep waiting on
                    # the same task.
                    yield ": heartbeat\n\n"
                try:
                    chunk = next_chunk_task.result()
                except StopAsyncIteration:
                    break
                full_response_text += chunk
                yield await _sse_event("token", {"text": chunk})
        except (asyncio.CancelledError, GeneratorExit):
            # Client disconnected mid-stream — save partial response before propagating
            if full_response_text:
                user_msg_doc = ChatMessage(role="user", content=message)
                partial_assistant = ChatMessage(
                    role="assistant",
                    content=full_response_text,
                    action_card=None,
                    citation_note=None,
                    unknown_note=None,
                    caveat=None,
                )
                now_partial = datetime.now(timezone.utc).isoformat()
                await db.chat_conversations.update_one(
                    {"conversation_id": conv_id, "user_id": user_id},
                    {
                        "$push": {
                            "messages": {
                                "$each": [
                                    user_msg_doc.model_dump(),
                                    partial_assistant.model_dump(),
                                ]
                            }
                        },
                        "$set": {"updated_at": now_partial},
                        "$inc": {"message_count": 2},
                    },
                )
                logger.info(f"CHAT_STREAM_DISCONNECT | user={user_id} | conversation={conv_id} | partial_len={len(full_response_text)}")
            raise

        # 7. Build citations
        citation_note, unknown_note = build_citation_notes(trust_context, intent, user_message=message)

        # 6b. Usage recording (2026-10-17 deep-audit C1): after a completed stream.
        # Real token metering added 2026-12-20 — the provider's reported usage for
        # the streamed call, priced, instead of a flat per-call estimate.
        try:
            try:
                import openrouter_client as _orc
                _tok = _orc.last_token_usage()
            except Exception:
                _tok = None
            await record_ai_usage(user_id, "chat", db=db, usage=_tok)
        except Exception as usage_err:
            logger.warning(f"chat usage recording failed (non-fatal): {usage_err}")

        # 8. Determine caveat and generate action card BEFORE the done event.
        # The done event is the single signal the frontend uses to finalize the
        # assistant message, so the action card must ride on it. Previously it was
        # emitted only as a separate 'action_card' SSE event that the hook's
        # createStreamEventHandler did not handle, so cards silently disappeared
        # (QA FIX 1, 2026-11-30).
        caveat = None
        action_card = None
        action_def = get_action(intent) if intent else None
        if action_def and action_def.get("requires_write"):
            caveat = "This proposed action should be reviewed with your legal or tax professional before execution."
            try:
                action_card = await generate_action_card(
                    intent, entities, message, trust_context, full_response_text,
                    user_id=user_id, trust_id=trust_id_resolved,
                )
            except Exception as e:
                logger.warning(f"Action card generation failed: {e}")

        # 8b. Multi-turn card refinement (2026-12-28 acceptance session).
        # This turn produced no card, but the member may be answering the
        # question the *previous* card asked. Without this the follow-up took
        # general_chat, appended a new message pair, and left the pending card
        # at its old index untouched — so the model said "I've updated the
        # card" while approve executed a blank record. Re-extract over this
        # message and merge into the pending card it belongs to.
        _refine_note = None
        if action_card is None:
            try:
                from action_card_refinement import (
                    refine_pending_card,
                    persist_merged_card,
                )
                _merged, _midx, _refine_note, _blocked = await refine_pending_card(
                    db=db,
                    conversation_id=conv_id,
                    user_id=user_id,
                    message=message,
                    intent=intent,
                    entities=entities,
                    trust_context=trust_context,
                    trust_id=trust_id_resolved,
                )
                if _merged and _midx is not None:
                    await persist_merged_card(
                        db=db,
                        conversation_id=conv_id,
                        user_id=user_id,
                        index=_midx,
                        merged_card=_merged,
                    )
                if _blocked:
                    _refine_note = (
                        "The pending card could not be updated: "
                        f"{_blocked.get('reason')}. Tell the member what is "
                        "missing or wrong, and do not claim the card was updated."
                    )
            except Exception as _refine_err:
                logger.warning("card refinement failed (non-fatal): %s", _refine_err)
        if _refine_note and not action_card:
            # Only steer the model when the card in play is the refined one.
            full_response_text = f"{full_response_text}\n\n{_refine_note}"


        # Day-0 audit: no-fabricated-capability guard on the streamed reply.
        # Applied BEFORE the done event so the UI can replace the text live;
        # the same guarded text is what gets persisted below.
        execution_result_for_guard = action_card and action_card.get("execution_result")
        # Ledger pre-verify (2026-12-02 review blocker (b)): see non-stream site;
        # without this, every post-approval claim was rewritten to the honest
        # form ("Nothing was saved") even though the write really happened.
        if capability_claim_detected(full_response_text) and not execution_result_for_guard:
            try:
                if await verify_claim_against_ledger(
                    conv_id,
                    action_card.get("type") if action_card else "",
                    action_card.get("data") if action_card else {},
                ):
                    execution_result_for_guard = {"success": True, "ledger_receipt": True}
            except Exception as _ledger_err:
                logger.warning(f"Ledger claim pre-verify failed (stream): {_ledger_err}")
        # --- Phantom action-card guard (2026-12-28) ---
        # Client report: "I've prepared the card below" with action_card=None.
        # The artifact-word exclusion inside _CAPABILITY_CLAIMS is right when a
        # card exists and wrong when it does not, so this check keys on the
        # actual card presence for THIS turn, not on wording.
        if phantom_card_detected(full_response_text,
                                 card_present=bool(action_card)):
            stripped = strip_phantom_card_claims(
                full_response_text,
                action_card.get("type") if action_card else None,
            )
            _phantom_note = (
                "To be clear: no action card has been created yet — if you'd "
                "like me to prepare one, say so and I'll build it for your "
                "review."
            )
            full_response_text = (
                f"{stripped}\n\n{_phantom_note}" if stripped else _phantom_note
            )
            _phantom_rewritten = True
            logger.info(f"Phantom card claim rewritten for conv={conv_id}")
        else:
            _phantom_rewritten = False

        guarded_response_text, capability_flagged = apply_capability_guard(
            full_response_text,
            execution_result=execution_result_for_guard,
            conversation_id=conv_id,
            action_type=action_card.get("type") if action_card else None,
            action_data=action_card.get("data") if action_card else None,
        )
        capability_flagged = capability_flagged or _phantom_rewritten

        # --- Runtime grounding gates (LANE-2, 2026-12-04) ---
        # Applied after capability_guard but before done-event / persistence.
        # Each gate reads back from the DB within the same turn so claims are
        # grounded in real data, not model hallucination.
        try:
            grounded_response_text, gate_flags = await apply_grounding_gates(
                text=guarded_response_text,
                trust_id=trust_id_resolved,
                user_id=user_id,
                conversation_id=conv_id,
            )
            # Member-visible scrub (2026-12-13): strip the internal
            # [Grounding note: ...] marker from display text AFTER the flags
            # are captured — telemetry/persistence keep the metadata, members
            # get clean prose.
            grounded_response_text = _strip_grounding_note_for_member(
                grounded_response_text
            )
            # If any gate fired, treat it the same as capability_flagged for
            # telemetry and downstream correction-event emission.
            #
            # Always adopt the grounded text: `_strip_grounding_note_for_member`
            # removes the internal marker on every turn, so display must follow
            # the scrubbed string even when no gate flag is set. Previously this
            # only updated on a fired flag, leaving the marker in streamed text.
            guarded_response_text = grounded_response_text
            if any(gate_flags.values()):
                capability_flagged = True
                logger.info(
                    f"Grounding gates fired for conv={conv_id}: {gate_flags}"
                )
        except Exception as _gate_err:
            # Fail-SAFE, not fail-open (2026-12-22). A gate crash means we could
            # not verify the claims in this reply. Previously we let the text
            # through untouched and the member saw unverified assertions about
            # their own trust — the worst possible failure mode for a fiduciary
            # product. Now we record the failure as a fired gate so the
            # downstream correction path runs, and we attach an honesty marker
            # that tells the member verification did not run. We deliberately do
            # NOT swallow the text: a bare technical error is a worse experience
            # than a correct-but-unverified answer, and this path is rare.
            logger.error(
                f"Grounding gates crashed (stream) conv={conv_id}: "
                f"{type(_gate_err).__name__}: {_gate_err}"
            )
            gate_flags = {"gate_crashed": True}
            capability_flagged = True
            guarded_response_text = _fail_safe_unverified_text(guarded_response_text)
            # Audit trail: this turn bypassed verification, so record it rather
            # than leaving an unexplained gap in the gate history.
            try:
                await db.grounding_gate_failures.insert_one({
                    "conversation_id": conv_id,
                    "trust_id": trust_id_resolved,
                    "user_id": user_id,
                    "error_type": type(_gate_err).__name__,
                    "error": str(_gate_err)[:500],
                    "fail_mode": "fail_safe_unverified",
                    "at": datetime.now(timezone.utc).isoformat(),
                })
            except Exception as _audit_err:
                # Never let the audit write become a second outage.
                logger.warning(f"Could not persist gate failure audit: {_audit_err}")

        # If the guard rewrote a claim that has no ledger receipt, record the
        # block in the execution ledger so the claim cannot be later presented
        # as a success.
        if capability_flagged and action_card:
            _blocked_payload = {
                "blocked_claim": full_response_text[:200],
                "honest_form": guarded_response_text[:200],
                "guard_fired": True,
            }
            _ledger_key = await record_execution_pending(
                conversation_id=conv_id,
                assistant_message_id=action_card.get("assistant_message_id"),
                action_type=action_card.get("type", "unknown") or "unknown",
                payload=_blocked_payload,
                trust_id=trust_id,
                user_id=user_id,
            )
            await record_execution_outcome(
                _ledger_key,
                success=False,
                verification_result={
                    "success": False,
                    "error": "capability_guard_blocked",
                    "blocked_claim": _blocked_payload["blocked_claim"],
                    "maintenance": False,
                },
            )
            # Telemetry for the guard fire is added below alongside telemetry fields.

        # Apply the de-wedge guard. On repeated identical failed tool calls /
        # repeated correction loops, break with a typed refusal and stop trying to
        # execute the same broken action again for this turn. Append-only: we log
        # the suppression but never replace the original guarded text.
        if action_card and capability_flagged:
            from ta_reliability_config import TAConfig
            # (a) gate the 3-strikes breaker behind GUARD_APPEND: flag off =
            # breaker inert (REV3 rollback = flag flip, never re-deploy).
            _loop_state = (
                _update_loop_state(conv_id, action_card, guarded_response_text)
                if TAConfig.GUARD_APPEND
                else {"break": False, "identical_count": 0}
            )
            if _loop_state.get("break"):
                guarded_response_text = (
                    f"{guarded_response_text}\n\n"
                    f"[System note: I stopped after {_loop_state['identical_count']} identical attempts. "
                    f"Nothing further was attempted.]"
                )
                # Record the blocked loop so claims cannot be presented as success.
                _loop_payload = {
                    "blocked_claim": full_response_text[:200],
                    "honest_form": guarded_response_text[:200],
                    "guard_fired": True,
                    "loop_broken": True,
                    "identical_count": _loop_state["identical_count"],
                }
                _loop_key = await record_execution_pending(
                    conversation_id=conv_id,
                    assistant_message_id=action_card.get("assistant_message_id"),
                    action_type=action_card.get("type", "unknown") or "unknown",
                    payload=_loop_payload,
                    trust_id=trust_id,
                    user_id=user_id,
                )
                await record_execution_outcome(
                    _loop_key,
                    success=False,
                    verification_result={
                        "success": False,
                        "error": "de_wedge_loop_broken",
                        "blocked_claim": _loop_payload["blocked_claim"],
                        "identical_count": _loop_state["identical_count"],
                        "maintenance": False,
                    },
                )

        # 9. Send done event — carries the finalized text, action card, and
        # citation metadata so the frontend can render the card immediately.
        #
        # `content` is included ONLY when a backend guard actually rewrote the
        # reply. Tokens are streamed as they are generated (line ~4678), so the
        # member has already seen the UNGUARDED text by the time grounding,
        # capability, and de-wedge guards run. Without this field the frontend
        # keeps its own accumulated stream and the guarded correction is never
        # displayed. Omitted when unchanged to avoid duplicating every reply.
        _done_payload = {
            "action_card": action_card,
            "citation_note": citation_note,
            "unknown_note": unknown_note,
            "caveat": caveat,
            "intent": intent,
        }
        if guarded_response_text and guarded_response_text != full_response_text:
            _done_payload["content"] = guarded_response_text
            _done_payload["corrected"] = True
        yield await _sse_event("done", _done_payload)

        # 10. Persist the streamed assistant message and any action card.
        user_msg_doc = ChatMessage(role="user", content=message)

        action_card_for_db = None
        if action_card:
            # Embed stable identity for idempotency + replay protection.
            card_data = dict(action_card.get("data", {}))
            # Preserve identity if already present (dry-run payload should not leak).
            card_data.pop("conversation_id", None)
            card_data.pop("assistant_message_id", None)
            action_card_for_db = ChatAction(
                type=action_card.get("type", f"{intent}_preview"),
                data=card_data,
                requires_confirmation=action_card.get("requires_confirmation", True),
                confirmation_status="pending",
                doctrine_hint=action_card.get("doctrine_hint"),
                conversation_id=conv_id,
                assistant_message_id=None,
            )
            # Top-level identity fields for ledger idempotency (already mirrored
            # on the outgoing card above; this keeps card envelope and DB row in
            # sync).  assistant_message_id is assigned after message persistence.
            action_card["conversation_id"] = conv_id
            action_card["assistant_message_id"] = None
            # We intentionally leave these OUT of card_data payload so the
            # payload hash stays focused on the action semantics.

        assistant_msg_doc = ChatMessage(
            role="assistant",
            content=guarded_response_text,
            action_card=action_card_for_db,
            citation_note=citation_note,
            unknown_note=unknown_note,
            caveat=caveat,
        )

        now = datetime.now(timezone.utc).isoformat()
        await db.chat_conversations.update_one(
            {"conversation_id": conv_id, "user_id": user_id},
            {
                "$push": {
                    "messages": {
                        "$each": [
                            user_msg_doc.model_dump(),
                            assistant_msg_doc.model_dump(),
                        ]
                    }
                },
                "$set": {"updated_at": now},
                "$inc": {"message_count": 2},
            }
        )

        # Back-fill assistant_message_id onto the persisted action card.
        # The assistant message is the last element in the messages array.
        if action_card_for_db:
            assistant_message_index = await _get_assistant_message_index(conv_id, user_id)
            if assistant_message_index is not None:
                assistant_message_id = f"{conv_id}:{assistant_message_index}"
                await db.chat_conversations.update_one(
                    {"conversation_id": conv_id, "user_id": user_id},
                    {"$set": {
                        f"messages.{assistant_message_index}.action_card.assistant_message_id": assistant_message_id,
                    }}
                )
                # Also mirror it on the in-memory card used by the caller.
                if action_card is not None:
                    action_card["assistant_message_id"] = assistant_message_id
                if action_card_for_db is not None:
                    setattr(action_card_for_db, "assistant_message_id", assistant_message_id)

        # Honesty correction: the member must not be left looking at a claim
        # the assistant cannot back. Replace the streamed text in place.
        if capability_flagged:
            yield await _sse_event("corrected", {"content": guarded_response_text})

        logger.info(f"CHAT_STREAM | user={user_id} | conversation={conv_id} | intent={intent} | response_len={len(guarded_response_text)}")

        # --- Measurement framework telemetry (#7) ---
        # 2026-10-23 council P0: the streaming route is the ONLY route members
        # actually use, and it wrote NO telemetry — the sole insert lived in
        # the non-streaming chat() path. Every member turn was therefore
        # invisible to the measurement framework. This insert mirrors the
        # non-streaming schema (chat.py L466-480) field for field.
        # Failure is logged at WARNING (not debug): a silent telemetry gap
        # is exactly the kind of invisible failure this bundle exists to kill.
        try:
            msg_count = conversation.get("message_count", 0) if conversation else 0
            is_first_message = msg_count == 0
            health_total = (trust_context or {}).get("health_score", {}).get("total", 0)
            response_time = (datetime.now(timezone.utc) - stream_start_time).total_seconds()

            await db.chat_telemetry.insert_one({
                "timestamp": now,
                "user_id": user_id,
                "trust_id": trust_id_resolved,
                "conversation_id": conv_id,
                "intent": intent,
                "response_time_s": round(response_time, 2),
                "has_action_card": action_card is not None,
                "action_card_type": action_card.get("type") if action_card else None,
                "capability_guard_flagged": bool(capability_flagged),
                "capability_guard_honest_form": guarded_response_text if capability_flagged else None,
                "maintenance_mode": False,
                "is_first_message": is_first_message,
                "health_score": health_total,
                "message_length": len(message),
                # For fallback-rate tracking: we log whether the user subsequently
                # visits a Dashboard page after this chat message (joined at query time)
            })
        except Exception as e:
            logger.warning(f"Telemetry write failed on streaming route: {e}", exc_info=True)

    except Exception as e:
        logger.error(f"Chat stream error: {type(e).__name__}: {e}", exc_info=True)
        yield await _sse_event("error", {"message": "An error occurred while generating the response. Please try again."})


async def _get_assistant_message_index(conversation_id: str, user_id: str) -> Optional[int]:
    """Return the index of the most recent assistant message, or None.

    Review-x1 fix (2026-12-02): count MESSAGES inside the conversation
    document — the old code counted conversation documents, so every
    backfill stamped 'conv:0' and injected bogus action cards onto the
    user's first message.
    """
    # Single aggregation: count the messages array itself ($size) and grab the
    # last element — exact for every conversation shape, including legacy docs
    # without a message_count field (review x1 hardening).
    cursor = db.chat_conversations.aggregate([
        {"$match": {"conversation_id": conversation_id, "user_id": user_id}},
        {"$project": {
            "_id": 0,
            "n_messages": {"$size": {"$ifNull": ["$messages", []]}},
            "last_role": {"$arrayElemAt": [
                {"$map": {
                    "input": {"$slice": [{"$ifNull": ["$messages", []]}, -1]},
                    "as": "m",
                    "in": "$$m.role",
                }},
                0,
            ]},
        }},
    ])
    async for stat in cursor:
        if stat.get("last_role") == "assistant":
            return max(0, int(stat.get("n_messages", 0)) - 1)
        return None
    return None


@router.get("/chat/conversations/{conversation_id}/latest")
async def get_latest_assistant_message(
    conversation_id: str,
    user: dict = Depends(require_write_access),
):
    """
    Polling endpoint for disconnected clients.

    Returns the latest assistant message in a conversation. If the client
    disconnected mid-stream and reconnected, they can poll this endpoint to
    retrieve the assistant's response (full or partial).
    """
    conv = await db.chat_conversations.find_one(
        {"conversation_id": conversation_id, "user_id": user["user_id"]},
        {"_id": 0, "messages": 1, "updated_at": 1, "title": 1}
    )
    if not conv:
        raise HTTPException(status_code=404, detail="Conversation not found")

    messages = conv.get("messages", [])
    if not messages:
        raise HTTPException(status_code=404, detail="No messages in this conversation")

    # Walk backwards to find the latest assistant message
    latest_assistant = None
    latest_index = None
    for i in range(len(messages) - 1, -1, -1):
        if messages[i].get("role") == "assistant":
            latest_assistant = messages[i]
            latest_index = i
            break

    if not latest_assistant:
        raise HTTPException(status_code=404, detail="No assistant message found")

    return {
        "conversation_id": conversation_id,
        "message_index": latest_index,
        "message": {
            "role": "assistant",
            "content": latest_assistant.get("content", ""),
            "action_card": latest_assistant.get("action_card"),
            "citation_note": latest_assistant.get("citation_note"),
            "unknown_note": latest_assistant.get("unknown_note"),
            "caveat": latest_assistant.get("caveat"),
            "timestamp": latest_assistant.get("timestamp", ""),
        },
        "updated_at": conv.get("updated_at", ""),
    }


@router.post("/chat/stream")
async def chat_stream(
    request: ChatRequest,
    user: dict = Depends(require_write_access),
):
    """
    Streaming chat endpoint using Server-Sent Events (SSE).

    Returns a text/event-stream with:
    - event: meta  (conversation_id)
    - event: token (text chunk)
    - event: done  (action_card, citations, caveat)
    - event: error (error message)
    """
    user_id = user["user_id"]

    # Validate message
    if not request.message or not request.message.strip():
        raise HTTPException(status_code=400, detail="Message cannot be empty")

    if len(request.message) > MAX_MESSAGE_LENGTH:
        raise HTTPException(status_code=400, detail=f"Message exceeds maximum length of {MAX_MESSAGE_LENGTH} characters")

    return StreamingResponse(
        _chat_stream_generator(
            user_id=user_id,
            message=request.message,
            conversation_id=request.conversation_id,
            trust_id=request.trust_id,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # Disable Nginx buffering
        },
    )