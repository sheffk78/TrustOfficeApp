"""Needs-Attention scan — deterministic trust health checks.

Scans the real Mongo collections for a single trust and returns a list of
attention items.  No scores, no all-clear, no legal conclusions: every finding
uses "not recorded in TrustOffice" / "no record in TrustOffice" wording.
"""
import os
import re
import sqlite3
from datetime import datetime, timezone, timedelta
from typing import Optional, List, Dict, Any

from database import db


def _kb_db_path() -> str:
    env = os.environ.get("TRUST_KNOWLEDGE_DB")
    if env:
        return env
    # <backend>/data/trust_knowledge.db
    return os.path.join(os.path.dirname(__file__), "data", "trust_knowledge.db")


_DOCTRINE_EXCERPT_CACHE: Dict[str, Dict[str, str]] = {}


def _load_kb_excerpt(topic_id: str) -> Dict[str, str]:
    """Return {topic_id, title, text} from the SQLite KB, with short cache."""
    cache = _DOCTRINE_EXCERPT_CACHE
    if topic_id in cache:
        return cache[topic_id]
    db_path = _kb_db_path()
    title = topic_id
    text = ""
    if os.path.isfile(db_path):
        try:
            con = sqlite3.connect(db_path)
            row = con.execute(
                "SELECT title, body FROM documents WHERE document_id = ?",
                (topic_id,),
            ).fetchone()
            con.close()
            if row:
                title, body = row
                text = _first_paragraphs(body)
        except Exception:
            text = ""
    cache[topic_id] = {"topic_id": topic_id, "title": title or topic_id, "text": text}
    return cache[topic_id]


def _first_paragraphs(body: str, min_chars: int = 160, max_chars: int = 420) -> str:
    cleaned = re.sub(r"\*\*", "", body or "")
    paras = [p.strip() for p in cleaned.split("\n\n") if p.strip()]
    out = []
    length = 0
    skipped_title = False
    for para in paras:
        if not skipped_title and re.match(r"^#\s+", para) and "\n" not in para:
            skipped_title = True
            continue
        para = re.sub(r"(?m)^#+\s*", "", para).strip()
        if para.lower() == "overview":
            continue
        para = re.sub(r"(?i)^overview\s*\n+", "", para).strip()
        if not para:
            continue
        lines = para.splitlines()
        first = lines[0].strip()
        if len(first) < 60 and len(lines) > 1:
            if first.endswith("?") and len(first) > 12:
                pass
            elif not re.search(r"[.!?]$", first):
                para = "\n".join(lines[1:]).strip()
        if not para:
            continue
        out.append(para)
        length += len(para)
        if length >= min_chars:
            break
    text = " ".join(out)
    if len(text) > max_chars:
        trunc = text[:max_chars]
        m = re.search(r"[.!?][\s\"\']*$", trunc)
        text = trunc[:m.end()] if m else trunc
    return text.strip()


# Map action-card / intent shapes to KB topic excerpts.
DOCTRINE_HINT_TOPICS = {
    "distribution_preview": "01-hems-standard",
    "distribution_minutes_preview": "05-trust-minutes",
    "asset_preview": "04-schedule-a-assets",
    "contribute_asset_preview": "04-schedule-a-assets",
    "asset_update_preview": "04-schedule-a-assets",
    "minutes_preview": "05-trust-minutes",
    "log_minutes": "05-trust-minutes",
    "compensation_plan_preview": "03-trustee-duties",
    "compensation_payment_preview": "03-trustee-duties",
    "create_beneficiary": "23-beneficiary-types-and-allocations",
    "beneficiary_preview": "23-beneficiary-types-and-allocations",
    "update_beneficiary": "23-beneficiary-types-and-allocations",
    "remove_beneficiary": "23-beneficiary-types-and-allocations",
    "upload_document": None,
    "document_upload_preview": None,
    "create_entity": "20-trust-lifecycle-stages",
    "entity_preview": "20-trust-lifecycle-stages",
    "add_investment": "03-trustee-duties",
    "investment_preview": "03-trustee-duties",
    "change_settings": "16-trust-amendments",
    "settings_update_preview": "16-trust-amendments",
    "check_amendment_preconditions": "16-trust-amendments",
}

_GUARDRAIL_SENTENCE = "General fiduciary standards — confirm with your counsel or the trust instrument."


def doctrine_hint_for_action(action_type: str) -> Optional[Dict[str, str]]:
    """Return a doctrine_hint dict for an action-card type, or None."""
    topic_id = DOCTRINE_HINT_TOPICS.get(action_type)
    if not topic_id:
        return None
    excerpt = _load_kb_excerpt(topic_id)
    text = excerpt["text"] or f"See {excerpt['title']}."
    text = f"{text} {_GUARDRAIL_SENTENCE}"
    return {
        "topic_id": topic_id,
        "title": excerpt["title"],
        "text": text,
        "cite": topic_id,
    }


def _parse_iso_date(date_str: Optional[str]) -> Optional[datetime]:
    if not date_str:
        return None
    try:
        if "T" in date_str:
            return datetime.fromisoformat(date_str.replace("Z", "+00:00"))
        return datetime.fromisoformat(date_str).replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _fmt_date(date_str: Optional[str]) -> str:
    if not date_str:
        return "never recorded"
    return date_str[:10]


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def _is_dismissed(check_id: str, trust_id: str, user_id: str, now: datetime) -> bool:
    doc = await db.attention_dismissals.find_one(
        {"check_id": check_id, "trust_id": trust_id, "user_id": user_id}
    )
    if not doc:
        return False
    until = _parse_iso_date(doc.get("dismissed_until"))
    if until and until > now:
        return True
    return False


async def scan_needs_attention(trust_id: str, user_id: str) -> List[Dict[str, Any]]:
    """Deterministic attention scan over real collections for one trust."""
    findings: List[Dict[str, Any]] = []
    now = _now()
    cutoff_minutes = now - timedelta(days=90)
    cutoff_assets = now - timedelta(days=365)

    # a) Minutes cadence
    latest_minutes = await db.minutes_records.find_one(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0, "meeting_date": 1},
        sort=[("meeting_date", -1)],
    )
    if not latest_minutes or not latest_minutes.get("meeting_date"):
        last_date_label = "no minutes recorded in TrustOffice"
        stale = True
    else:
        last_date = _parse_iso_date(latest_minutes["meeting_date"])
        last_date_label = _fmt_date(latest_minutes["meeting_date"])
        stale = (last_date is None) or (last_date < cutoff_minutes)

    if stale:
        check_id = "minutes-cadence"
        if not await _is_dismissed(check_id, trust_id, user_id, now):
            findings.append({
                "check_id": check_id,
                "title": "Minutes not recorded recently",
                "detail": f"Last trust minutes: {last_date_label}.",
                "why_it_matters": (
                    "Contemporaneous minutes support your fiduciary record. cite: 05-trust-minutes"
                ),
                "evidence": [{"label": "Last minutes", "value": last_date_label}],
                "deep_link": "/minutes",
                "checked_at": now.isoformat(),
                "severity": "attention",
            })

    # b) Asset valuations
    stale_assets = []
    async_cursor = db.schedule_a_items.find(
        {"trust_id": trust_id, "user_id": user_id, "status": "active"},
        {"_id": 0, "description": 1, "last_valued_date": 1, "date_conveyed": 1},
    )
    async for asset in async_cursor:
        desc = asset.get("description") or "Unnamed asset"
        valued = _parse_iso_date(asset.get("last_valued_date"))
        conveyed = _parse_iso_date(asset.get("date_conveyed"))
        last_event = max((d for d in (valued, conveyed) if d), default=None)
        if last_event is None:
            stale_assets.append({"name": desc, "date": "never recorded"})
        elif last_event < cutoff_assets:
            stale_assets.append({"name": desc, "date": _fmt_date(asset.get("last_valued_date") or asset.get("date_conveyed"))})
        if len(stale_assets) >= 5:
            break

    if stale_assets:
        check_id = "asset-valuation"
        if not await _is_dismissed(check_id, trust_id, user_id, now):
            details = ", ".join(
                f"{a['name']} (last valuation: {a['date']})" for a in stale_assets
            )
            findings.append({
                "check_id": check_id,
                "title": "Asset valuations pending",
                "detail": f"Assets with no recent valuation record in TrustOffice: {details}.",
                "why_it_matters": (
                    "Current valuations help you make informed distribution and tax decisions. cite: 04-schedule-a-assets"
                ),
                "evidence": [
                    {"label": a["name"], "value": a["date"]} for a in stale_assets
                ],
                "deep_link": "/schedule-a",
                "checked_at": now.isoformat(),
                "severity": "attention",
            })

    # c) Distribution documentation
    undocumented = []
    async_cursor = db.distribution_records.find(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0, "distribution_id": 1, "beneficiary_name": 1, "amount": 1, "date": 1, "minutes_record_id": 1},
    ).sort("date", -1)
    async for dist in async_cursor:
        if not dist.get("minutes_record_id"):
            undocumented.append({
                "id": dist.get("distribution_id"),
                "label": f"{dist.get('beneficiary_name', 'Unknown')} — ${dist.get('amount', 0):,.2f} on {dist.get('date', 'unknown')}",
            })
        if len(undocumented) >= 5:
            break

    if undocumented:
        check_id = "distribution-documentation"
        if not await _is_dismissed(check_id, trust_id, user_id, now):
            details = "; ".join(d["label"] for d in undocumented)
            findings.append({
                "check_id": check_id,
                "title": "Distributions without linked documents",
                "detail": f"Distributions with no linked minutes record in TrustOffice: {details}.",
                "why_it_matters": (
                    "Linking distributions to minutes helps document the decision behind the disbursement. cite: 07-distributions"
                ),
                "evidence": [
                    {"label": "Distribution", "value": d["label"]} for d in undocumented
                ],
                "deep_link": "/distributions",
                "checked_at": now.isoformat(),
                "severity": "attention",
            })

    return findings


def format_attention_summary(findings: List[Dict[str, Any]]) -> str:
    """One-line-per-finding summary for the chat response."""
    if not findings:
        return "No attention items found based on records within TrustOffice."
    lines = []
    for f in findings:
        lines.append(f"• {f['title']}: {f['detail']}")
    links = ", ".join(sorted({f["deep_link"] for f in findings}))
    lines.append(f"\nOpen the matching pages: {links}.")
    lines.append("Based on records within TrustOffice only.")
    return "\n".join(lines)
