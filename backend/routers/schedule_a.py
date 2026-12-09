# Schedule A router - handles trust asset ledger (Schedule A)
from fastapi import APIRouter, HTTPException, Depends, Query, Request
from pydantic import BaseModel, Field
from datetime import datetime, timezone
from typing import List, Optional
import uuid
import base64

from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors

from database import db
from dependencies import (
    get_current_user,
    require_write_access,
    should_show_watermark,
    is_white_label,
    require_org_grant,
    _toggle_institution,
)
from models import ScheduleAItemCreate, ScheduleAItemUpdate, ScheduleAItemResponse, GrantLevel
from pdf_utils import NAVY, GRAY, LIGHT_GRAY, separator_line, legal_separator_line, create_doc_template

router = APIRouter(tags=["schedule-a"])


async def _apply_schedule_a_guards(trust_id: str, user: dict, min_level) -> dict:
    """Institution guard (item 6): verify an active org grant covers trust_id at
    min_level, attaching user["org_grant"]. Owner / flag-off paths short-circuit
    inside require_org_grant and return user unchanged (legacy-identical).
    """
    return await require_org_grant(trust_id, min_level, user=user)


def _grant_lookup_query(trust_id: str, user_id: str) -> dict:
    """Base query for schedule_a_items scoped to one trust."""
    return {"trust_id": trust_id, "user_id": user_id}


# ==================== Helpers ====================

# Category display names and order for the PDF export
CATEGORY_ORDER = [
    ("real_property", "REAL PROPERTY", "Land, buildings, residences, and other real estate"),
    ("personal_property", "PERSONAL PROPERTY (TANGIBLE)", "Vehicles, furnishings, equipment, and other tangible items"),
    ("financial_accounts", "FINANCIAL ACCOUNTS", "Bank accounts, investment accounts, and brokerage accounts"),
    ("business_interests", "BUSINESS INTERESTS", "Ownership interests in LLCs, partnerships, corporations"),
    ("digital_assets", "DIGITAL ASSETS", "Cryptocurrency, NFTs, and other digital holdings"),
    ("intellectual_property", "INTELLECTUAL PROPERTY", "Trademarks, copyrights, patents, and trade secrets"),
    ("notes_receivable", "NOTES RECEIVABLE / DEBTS OWED TO GRANTOR", "Promissory notes and debts owed to the grantor"),
    ("other_property", "OTHER PROPERTY", "Precious metals, art, collectibles, and other assets"),
]

# Default fields applied for backward compatibility with legacy items that
# predate the status / disposition columns. Mutates the item dict in place.
def _apply_legacy_defaults(item):
    if "status" not in item:
        item["status"] = "active"
    if "last_valued_date" not in item:
        # Legacy items predate the valuation-freshness field. Fall back to the
        # conveyance date so the health score keeps its current meaning until
        # the user records a fresh valuation.
        item["last_valued_date"] = item.get("date_conveyed")
    if "minutes_ref" not in item:
        item["minutes_ref"] = None
    if "disposition_minutes_ref" not in item:
        item["disposition_minutes_ref"] = None
    if "disposition_date" not in item:
        item["disposition_date"] = None
    if "disposition_notes" not in item:
        item["disposition_notes"] = None
    # Per-asset resolution fields (Phase 1, 2026-12-08) — legacy rows predate
    # the resolution lifecycle entirely.
    if "resolution_status" not in item:
        item["resolution_status"] = "none"
    if "resolution_draft_version" not in item:
        item["resolution_draft_version"] = 0
    if "resolution_stale" not in item:
        item["resolution_stale"] = False
    # 2026-10-10: seeded rows (kit showcase demo) missing core string fields
    # crashed the whole list endpoint on ScheduleAItemResponse(**item) —
    # ValidationError "Input should be a valid string, input_value=None".
    # Response model keeps them required; storage tolerates absence here.
    if item.get("identifier") is None:
        item["identifier"] = ""
    if item.get("location") is None:
        item["location"] = ""
    if item.get("date_conveyed") is None:
        item["date_conveyed"] = ""
    if item.get("created_at") is None and "created_at" not in item:
        item["created_at"] = ""
    return item


# Apply the mongo status filter for GET /schedule-a to the query dict in place.
# "active" matches either explicit 'active' OR legacy items with no status field.
# No-op for status == "all" or falsy status.
def _apply_status_filter(query, status):
    if not status or status == "all":
        return
    if status == "active":
        # Active tab: show active assets AND draft assets (drafts need user confirmation)
        query["$or"] = [
            {"status": "active"},
            {"status": {"$exists": False}},
            {"status": "draft"},
        ]
    else:
        query["status"] = status


# Named predicate: is the asset already disposed?
def _is_disposed(item):
    return item.get("status") == "disposed"


# Build disposition notes from a DisposeAssetRequest.
def _build_disposition_notes(request):
    notes_parts = [f"Reason: {request.disposition_reason}"]
    if request.disposition_recipient:
        notes_parts.append(f"Recipient: {request.disposition_recipient}")
    if request.disposition_value:
        notes_parts.append(f"Value: ${request.disposition_value:,.2f}")
    if request.disposition_notes:
        notes_parts.append(request.disposition_notes)
    return ". ".join(notes_parts)


# Group items by category, preserving insertion order.
def _group_items_by_category(items):
    grouped = {}
    for item in items:
        cat = item.get("category", "other_property")
        grouped.setdefault(cat, []).append(item)
    return grouped


# Sum the approximate_value across a list of items (None-safe).
def _sum_item_values(items):
    return sum(item.get("approximate_value", 0) or 0 for item in items)


# Format a date_conveyed string into MM/DD/YYYY, tolerant of ISO and YYYY-MM-DD.
# Returns the original value on parse failure.
def _format_date_conveyed(date_conveyed):
    if not date_conveyed or date_conveyed == "—":
        return date_conveyed
    try:
        from datetime import datetime as dt
        if "T" in date_conveyed:
            return dt.fromisoformat(date_conveyed.replace("Z", "+00:00")).strftime("%m/%d/%Y")
        if "-" in date_conveyed and len(date_conveyed) == 10:
            return dt.strptime(date_conveyed, "%Y-%m-%d").strftime("%m/%d/%Y")
    except (ValueError, AttributeError):
        pass
    return date_conveyed


# Cell paragraph style for table data — enables text wrapping within cells
# so long strings never get truncated mid-word.
def _cell_style():
    return ParagraphStyle(
        'CellStyle',
        fontName='Helvetica',
        fontSize=8,
        leading=10,
        splitLongWords=True,
        allowWidows=False,
        allowOrphans=False,
    )


# Build one PDF table row for a schedule-a item.
# Returns Paragraph objects so ReportLab wraps text within cells
# instead of truncating mid-word.
def _build_item_row(item):
    desc = item.get("description", "") or "—"
    identifier = item.get("identifier", "—") or "—"
    location = item.get("location", "—") or "—"
    value = f"${item.get('approximate_value', 0):,.2f}" if item.get("approximate_value") else "N/D"
    date_conveyed = _format_date_conveyed(item.get("date_conveyed", "—"))
    cs = _cell_style()
    return [Paragraph(desc, cs), Paragraph(identifier, cs), Paragraph(location, cs), Paragraph(value, cs), Paragraph(date_conveyed, cs)]


# ==================== SCHEDULE A ENDPOINTS ====================

@router.post("/schedule-a", response_model=ScheduleAItemResponse)
async def create_schedule_a_item(item: ScheduleAItemCreate, user: dict = Depends(require_write_access)):
    """Add an asset to Schedule A"""
    # Institution guard (M1 D2): preparer org-grant may add assets; owner passes
    # unchanged. Flag off = legacy identical.
    user = await _apply_schedule_a_guards(item.trust_id, user, GrantLevel.preparer)
    trust = await db.trusts.find_one({"trust_id": item.trust_id, "user_id": user["user_id"]}, {"_id": 0})
    if not trust and user.get("org_grant"):
        trust = await db.trusts.find_one({"trust_id": item.trust_id}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    item_id = f"asset_{uuid.uuid4().hex[:12]}"
    item_doc = {
        "item_id": item_id,
        "trust_id": item.trust_id,
        "user_id": (trust["user_id"] if user.get("org_grant") else user["user_id"]),
        "category": item.category.value,
        "description": item.description,
        "identifier": item.identifier,
        "location": item.location,
        "approximate_value": item.approximate_value,
        "date_conveyed": item.date_conveyed,
        "last_valued_date": item.last_valued_date or item.date_conveyed,  # new assets: valuation = conveyance unless stated
        "notes": item.notes,
        "status": "active",
        "minutes_ref": item.minutes_ref,
        "disposition_minutes_ref": None,
        "disposition_date": None,
        "disposition_notes": None,
        "resolution_status": "none",
        "resolution_draft_version": 0,
        "resolution_stale": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": None
    }

    await db.schedule_a_items.insert_one(item_doc)

    # C (T3): org-member asset entries land in the org activity feed with
    # attribution. Additive + best-effort; owner writes stay feed-silent.
    if user.get("org_grant"):
        try:
            from services.org_activity import build_org_attribution, log_org_activity
            attribution, org_id = await build_org_attribution(item.trust_id, user)
            if attribution:
                await db.schedule_a_items.update_one(
                    {"item_id": item_doc["item_id"]},
                    {"$set": {"attribution": attribution}},
                )
                await log_org_activity(
                    trust_id=item.trust_id,
                    actor=user,
                    action="schedule_a_item_added",
                    attribution=attribution,
                    org_id=org_id,
                )
        except Exception as e:
            import logging as _logging
            _logging.getLogger(__name__).warning("org activity log failed (schedule_a create): %s", e)

    item_doc["attribution"] = item_doc.get("attribution")
    return ScheduleAItemResponse(**item_doc)

@router.get("/schedule-a")
async def get_schedule_a_items(
    trust_id: str,
    category: Optional[str] = None,
    status: Optional[str] = "active",  # Default to active only, use "all" for all assets
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    user: dict = Depends(get_current_user)
):
    """Get all Schedule A items for a trust. Use status='all' to include disposed assets (paginated)."""
    # Institution guard (M1 D2): viewer org-grant may read; owner flag-off legacy.
    user = await _apply_schedule_a_guards(trust_id, user, GrantLevel.viewer)
    query = {"trust_id": trust_id, "user_id": user["user_id"]}
    if user.get("org_grant"):
        # Granted members see the trust's ledger (guard verified access)
        query = {"trust_id": trust_id}
    if category:
        query["category"] = category

    # Handle status filtering with backward compatibility
    _apply_status_filter(query, status)

    total = await db.schedule_a_items.count_documents(query)
    items = await db.schedule_a_items.find(query, {"_id": 0}).sort("category", 1).skip(skip).limit(limit).to_list(limit)
    # Ensure backward compatibility - set defaults for items without status field
    for item in items:
        _apply_legacy_defaults(item)
    return {
        "items": [ScheduleAItemResponse(**item) for item in items],
        "total": total,
        "skip": skip,
        "limit": limit
    }

@router.get("/schedule-a/{item_id}", response_model=ScheduleAItemResponse)
async def get_schedule_a_item(item_id: str, user: dict = Depends(get_current_user)):
    """Get a single Schedule A item"""
    item = await db.schedule_a_items.find_one({"item_id": item_id, "user_id": user["user_id"]}, {"_id": 0})
    if not item and _toggle_institution():
        # Institution guard (M1 D2): resolve access from the item's trust —
        # viewer+ may read; owner passes unchanged; others 403/404 via guard.
        candidate = await db.schedule_a_items.find_one({"item_id": item_id}, {"_id": 0, "trust_id": 1})
        if candidate:
            user = await _apply_schedule_a_guards(candidate["trust_id"], user, GrantLevel.viewer)
            item = await db.schedule_a_items.find_one({"item_id": item_id}, {"_id": 0})
    if not item:
        raise HTTPException(status_code=404, detail="Asset not found")
    # Ensure backward compatibility
    _apply_legacy_defaults(item)
    return ScheduleAItemResponse(**item)

@router.put("/schedule-a/{item_id}", response_model=ScheduleAItemResponse)
async def update_schedule_a_item(item_id: str, update: ScheduleAItemUpdate, user: dict = Depends(require_write_access)):
    """Update a Schedule A item"""
    item = await db.schedule_a_items.find_one({"item_id": item_id, "user_id": user["user_id"]}, {"_id": 0})
    if not item and _toggle_institution():
        # Institution guard (M1 D2): preparer org-grant may update trust assets
        candidate = await db.schedule_a_items.find_one({"item_id": item_id}, {"_id": 0, "trust_id": 1})
        if candidate:
            user = await _apply_schedule_a_guards(candidate["trust_id"], user, GrantLevel.preparer)
            if user.get("org_grant"):
                item = await db.schedule_a_items.find_one({"item_id": item_id}, {"_id": 0})
    if not item:
        raise HTTPException(status_code=404, detail="Asset not found")

    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()

    # Stale guard (verdict § stale): a CONTENT edit after execution flips the
    # display to "Executed • Stale" WITHOUT mutating the pinned record. Only
    # fields that appear in the printed instrument count — valuation-freshness
    # pokes (last_valued_date alone) still count because the recital renders
    # the estimate "as of" that date.
    if item.get("resolution_status") == "executed":
        content_fields = {
            "description", "identifier", "location", "approximate_value",
            "date_conveyed", "last_valued_date",
        }
        if content_fields.intersection(update_data.keys()):
            update_data["resolution_stale"] = True

    await db.schedule_a_items.update_one(
        {"item_id": item_id},
        {"$set": update_data}
    )

    updated_item = await db.schedule_a_items.find_one({"item_id": item_id}, {"_id": 0})
    return ScheduleAItemResponse(**updated_item)

@router.delete("/schedule-a/{item_id}")
async def delete_schedule_a_item(
    item_id: str,
    request: Request = None,
    user: dict = Depends(require_write_access),
):
    """
    Delete a Schedule A item.

    2026-10-23 council P0 — DELETE PROVENANCE: an audit_logs row is written
    BEFORE the delete commits (actor, impersonation attribution, record
    type/id, timestamp, snapshot summary). HARD delete — schedule_a_items
    is read from a small, well-understood set of sites, and the audit row
    preserves the evidence.
    """
    from exec_hardening import audit_member_deletion

    item = await db.schedule_a_items.find_one(
        {"item_id": item_id, "user_id": user["user_id"]}, {"_id": 0}
    )
    if not item:
        raise HTTPException(status_code=404, detail="Asset not found")

    await audit_member_deletion(
        db,
        actor_user_id=user["user_id"],
        record_type="schedule_a_items",
        record_id=item_id,
        record=item,
        trust_id=item.get("trust_id", ""),
        request=request,
        action="schedule_a_item_deleted",
    )

    result = await db.schedule_a_items.delete_one({"item_id": item_id, "user_id": user["user_id"]})
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Asset not found")
    return {"message": "Asset deleted"}


@router.post("/schedule-a/{item_id}/confirm", response_model=ScheduleAItemResponse)
async def confirm_draft_asset(item_id: str, user: dict = Depends(require_write_access)):
    """Confirm a draft Schedule A asset (created from minutes) — activates it."""
    item = await db.schedule_a_items.find_one(
        {"item_id": item_id, "user_id": user["user_id"], "status": "draft"},
        {"_id": 0}
    )
    if not item and _toggle_institution():
        candidate = await db.schedule_a_items.find_one({"item_id": item_id, "status": "draft"}, {"_id": 0, "trust_id": 1})
        if candidate:
            user = await _apply_schedule_a_guards(candidate["trust_id"], user, GrantLevel.preparer)
            if user.get("org_grant"):
                item = await db.schedule_a_items.find_one({"item_id": item_id, "status": "draft"}, {"_id": 0})
    if not item:
        raise HTTPException(status_code=404, detail="Draft asset not found")
    await db.schedule_a_items.update_one(
        {"item_id": item_id},
        {"$set": {"status": "active", "updated_at": datetime.now(timezone.utc).isoformat()}}
    )
    updated = await db.schedule_a_items.find_one({"item_id": item_id}, {"_id": 0})
    _apply_legacy_defaults(updated)
    return ScheduleAItemResponse(**updated)


class DisposeAssetRequest(BaseModel):
    """Request model for disposing an asset without minutes"""
    disposition_date: str
    disposition_reason: str = "sale"  # sale, transfer, donation, destruction
    disposition_value: Optional[float] = Field(None, ge=0)
    disposition_recipient: Optional[str] = None
    disposition_notes: Optional[str] = None


@router.post("/schedule-a/{item_id}/dispose")
async def dispose_schedule_a_item(
    item_id: str,
    request: DisposeAssetRequest,
    user: dict = Depends(require_write_access)
):
    """
    Mark a Schedule A item as disposed (without creating minutes).
    This is for quick dispositions; for formal documentation, use the disposition_of_asset minutes template.
    """
    item = await db.schedule_a_items.find_one(
        {"item_id": item_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not item and _toggle_institution():
        candidate = await db.schedule_a_items.find_one({"item_id": item_id}, {"_id": 0, "trust_id": 1})
        if candidate:
            user = await _apply_schedule_a_guards(candidate["trust_id"], user, GrantLevel.preparer)
            if user.get("org_grant"):
                item = await db.schedule_a_items.find_one({"item_id": item_id}, {"_id": 0})
    if not item:
        raise HTTPException(status_code=404, detail="Asset not found")

    if _is_disposed(item):
        raise HTTPException(status_code=400, detail="Asset is already disposed")

    update_data = {
        "status": "disposed",
        "disposition_date": request.disposition_date,
        "disposition_notes": _build_disposition_notes(request),
        "updated_at": datetime.now(timezone.utc).isoformat()
    }

    await db.schedule_a_items.update_one(
        {"item_id": item_id},
        {"$set": update_data}
    )

    return {"message": "Asset marked as disposed", "item_id": item_id}

@router.get("/schedule-a/summary/{trust_id}")
async def get_schedule_a_summary(trust_id: str, user: dict = Depends(get_current_user)):
    """Get Schedule A summary with totals by category"""
    # Institution guard (M1 D2): viewer org-grant may read; owner flag-off legacy.
    user = await _apply_schedule_a_guards(trust_id, user, GrantLevel.viewer)
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]}, {"_id": 0})
    if not trust and user.get("org_grant"):
        trust = await db.trusts.find_one({"trust_id": trust_id}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    items_query = {"trust_id": trust_id, "user_id": user["user_id"]}
    if user.get("org_grant"):
        items_query = {"trust_id": trust_id}
    items = await db.schedule_a_items.find(items_query, {"_id": 0}).to_list(1000)

    # Group by category
    categories = {}
    total_value = 0

    for item in items:
        cat = item["category"]
        if cat not in categories:
            categories[cat] = {"items": [], "total_value": 0, "count": 0}
        categories[cat]["items"].append(item)
        categories[cat]["count"] += 1
        if item.get("approximate_value"):
            categories[cat]["total_value"] += item["approximate_value"]
            total_value += item["approximate_value"]

    return {
        "trust_id": trust_id,
        "trust_name": trust.get("name", ""),
        "categories": categories,
        "total_items": len(items),
        "total_value": total_value
    }


# ==================== PDF export helpers ====================

# Build the set of custom ParagraphStyles used by the PDF export.
def _build_pdf_styles(white_label: bool = False):
    """Build the Schedule A PDF styles.

    When white_label=True, brand accents (navy) are replaced with black for
    advisor-facing de-branded documents.
    """
    accent = colors.black if white_label else NAVY
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        'ScheduleTitle',
        parent=styles['Heading1'],
        fontSize=18,
        spaceAfter=6,
        textColor=accent,
        alignment=1,  # Center
        fontName='Helvetica-Bold'
    )

    subtitle_style = ParagraphStyle(
        'ScheduleSubtitle',
        parent=styles['Normal'],
        fontSize=10,
        spaceAfter=12,
        textColor=GRAY,
        alignment=1,
        fontName='Helvetica'
    )

    category_style = ParagraphStyle(
        'CategoryTitle',
        parent=styles['Heading2'],
        fontSize=12,
        spaceBefore=18,
        spaceAfter=6,
        textColor=accent,
        fontName='Helvetica-Bold'
    )

    category_desc_style = ParagraphStyle(
        'CategoryDesc',
        parent=styles['Normal'],
        fontSize=9,
        spaceAfter=8,
        textColor=colors.HexColor('#888888'),
        fontName='Helvetica-Oblique'
    )

    footer_style = ParagraphStyle(
        'ScheduleFooter',
        parent=styles['Normal'],
        fontSize=8,
        textColor=colors.HexColor('#888888'),
        alignment=1,
        fontName='Helvetica'
    )

    return {
        "title": title_style,
        "subtitle": subtitle_style,
        "category": category_style,
        "category_desc": category_desc_style,
        "footer": footer_style,
    }


# Build the asset table for one category.
def _build_category_table(cat_items, accent):
    cat_total = _sum_item_values(cat_items)
    cs = _cell_style()
    # Header row uses Paragraph objects for consistent wrapping
    header_style = ParagraphStyle(
        'HeaderCell', parent=cs, fontName='Helvetica-Bold', fontSize=8,
        alignment=1,
    )
    table_data = [[
        Paragraph("Description", header_style),
        Paragraph("Identifier", header_style),
        Paragraph("Location", header_style),
        Paragraph("Value", header_style),
        Paragraph("Date", header_style),
    ]]
    for item in cat_items:
        table_data.append(_build_item_row(item))

    # Add subtotal row
    table_data.append([
        Paragraph("", cs),
        Paragraph("", cs),
        Paragraph(f"Subtotal ({len(cat_items)} items):", cs),
        Paragraph(f"${cat_total:,.2f}", cs),
        Paragraph("", cs),
    ])

    col_widths = [2.5*inch, 1.5*inch, 1.2*inch, 0.8*inch, 0.5*inch]
    asset_table = Table(table_data, colWidths=col_widths)
    asset_table.setStyle(TableStyle([
        # Header row
        ('BACKGROUND', (0, 0), (-1, 0), accent),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 8),
        ('ALIGN', (0, 0), (-1, 0), 'CENTER'),

        # Data rows
        ('FONTNAME', (0, 1), (-1, -2), 'Helvetica'),
        ('FONTSIZE', (0, 1), (-1, -2), 8),
        ('ALIGN', (3, 1), (3, -1), 'RIGHT'),  # Value column
        ('ALIGN', (4, 1), (4, -1), 'CENTER'),  # Date column

        # Subtotal row
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, -1), (-1, -1), 8),
        ('BACKGROUND', (0, -1), (-1, -1), LIGHT_GRAY),
        ('ALIGN', (2, -1), (2, -1), 'RIGHT'),

        # Grid
        ('GRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cccccc')),
        ('BOX', (0, 0), (-1, -1), 1, accent),

        # Padding
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('LEFTPADDING', (0, 0), (-1, -1), 4),
        ('RIGHTPADDING', (0, 0), (-1, -1), 4),
    ]))
    return asset_table


# Build the story (flowables) for the Schedule A PDF.
def _build_pdf_story(trust, items, grouped, total_value, styles, hide_watermark, white_label=False):
    accent = colors.black if white_label else NAVY
    sep = legal_separator_line if white_label else separator_line
    trust_name = trust.get("name", "Private Trust")
    story = []

    # Header
    story.append(Paragraph("SCHEDULE A", styles["title"]))
    story.append(Paragraph("Initial Corpus of the Trust", styles["subtitle"]))
    story.append(Spacer(1, 6))

    # Trust info
    info_data = [
        ["Trust Name:", trust_name],
        ["Total Assets:", str(len(items))],
        ["Total Estimated Value:", f"${total_value:,.2f}" if total_value else "Not disclosed"],
    ]

    info_table = Table(info_data, colWidths=[1.5*inch, 4.5*inch])
    info_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (0, -1), 'Helvetica-Bold'),
        ('FONTNAME', (1, 0), (1, -1), 'Helvetica'),
        ('FONTSIZE', (0, 0), (-1, -1), 10),
        ('TEXTCOLOR', (0, 0), (0, -1), accent),
        ('ALIGN', (0, 0), (0, -1), 'RIGHT'),
        ('ALIGN', (1, 0), (1, -1), 'LEFT'),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 4),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
    ]))
    story.append(info_table)
    story.append(Spacer(1, 12))

    # Separator line
    story.append(sep())
    story.append(Spacer(1, 12))

    # Categories
    for cat_key, cat_name, cat_desc in CATEGORY_ORDER:
        cat_items = grouped.get(cat_key, [])
        if not cat_items:
            continue

        # Category header
        story.append(Paragraph(cat_name, styles["category"]))
        story.append(Paragraph(cat_desc, styles["category_desc"]))

        story.append(_build_category_table(cat_items, accent))
        story.append(Spacer(1, 12))

    # Grand Total
    story.append(Spacer(1, 12))
    story.append(sep(thickness=2))
    story.append(Spacer(1, 8))

    total_data = [
        ["GRAND TOTAL", f"{len(items)} Assets", f"${total_value:,.2f}"]
    ]
    total_table = Table(total_data, colWidths=[3.5*inch, 1.5*inch, 1.5*inch])
    total_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (-1, -1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), 11),
        ('TEXTCOLOR', (0, 0), (0, 0), accent),
        ('ALIGN', (1, 0), (-1, -1), 'RIGHT'),
    ]))
    story.append(total_table)

    # Footer
    story.append(Spacer(1, 24))
    if not hide_watermark:
        story.append(Paragraph(
            f"{trust_name} – Schedule A – Private Trust Document – Confidential",
            styles["footer"]
        ))
        story.append(Paragraph(
            "This document is private and confidential. Not for public disclosure.",
            styles["footer"]
        ))

    return story


@router.get("/schedule-a/export/{trust_id}/pdf")
async def export_schedule_a_pdf(trust_id: str, user: dict = Depends(get_current_user)):
    """Generate a styled PDF export of Schedule A"""
    # Institution guard (M1 D2): viewer org-grant may export; owner flag-off legacy.
    user = await _apply_schedule_a_guards(trust_id, user, GrantLevel.viewer)
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]}, {"_id": 0})
    if not trust and user.get("org_grant"):
        trust = await db.trusts.find_one({"trust_id": trust_id}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found")

    # Check if watermark should be shown (soft gating based on subscription)
    show_watermark = await should_show_watermark(user["user_id"])
    hide_watermark = not show_watermark
    white_label = await is_white_label(user["user_id"])

    items_query = {"trust_id": trust_id, "user_id": user["user_id"]}
    if user.get("org_grant"):
        items_query = {"trust_id": trust_id}
    items = await db.schedule_a_items.find(
        items_query,
        {"_id": 0}
    ).sort("category", 1).to_list(1000)

    # Group items by category and calculate totals
    grouped = _group_items_by_category(items)
    total_value = _sum_item_values(items)

    # Generate PDF
    doc, buffer = create_doc_template()
    styles = _build_pdf_styles(white_label)
    story = _build_pdf_story(trust, items, grouped, total_value, styles, hide_watermark, white_label)

    # Build PDF
    doc.build(story)
    pdf_bytes = buffer.getvalue()
    pdf_base64 = base64.b64encode(pdf_bytes).decode('utf-8')

    return {
        "pdf_base64": pdf_base64,
        "filename": f"schedule_a_{trust_id}.pdf"
    }