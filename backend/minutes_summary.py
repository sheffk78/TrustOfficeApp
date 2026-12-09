"""
Per-minutes title/summary generation — deterministic, zero-cost, instant.

SPEC
====
Derives a glanceable one-line title and a short description from
`template_data` per `template_type`.  No AI call, no randomness, no cost.
Rules are explicit so every card is testable and stable.

TITLE (one-line, ≤80 chars where possible)
------------------------------------------
acceptance_of_property / bill_of_sale / assignment_of_personal_property /
general_assignment (conveyance types):
  Single item:
    "Accepted {property_description} (est. ${value}) from {grantor_name}"
  Multi-item (property_items[]):
    "Accepted {N} properties (est. ${total}) — {item1}, {item2}, …"
  Missing description fallback:
    "Accepted property from {grantor_name}"

disposition_of_asset:
    "Disposed {disposition_asset_description} ({reason}) — est. ${value}"
  Missing asset description fallback:
    "Disposed trust asset ({reason})"

bank_account_authorization:
    "Opened {account_type} at {bank_name}"
  Missing bank_name fallback:
    "Opened {account_type} account"

distribution_to_beneficiaries:
    "Distributed ${total} to {recipient}"
  Multi-item:
    "Distributed ${total} to {N} beneficiaries"
  Missing recipient fallback:
    "Distribution of ${total}"

trustee_compensation:
    "Approved trustee compensation"

appointment_successor_trustee:
    "Appointed {new_trustee_name} as successor trustee"

appointment_additional_trustee:
    "Appointed {new_trustee_name} as additional trustee"

designation_of_beneficiaries:
    "Designated beneficiaries"

annual_review:
    "Annual Review {fiscal_year}"
  Missing fiscal_year fallback:
    "Annual Review"

quarterly_review:
    "Q{quarter} {year} Review"
  Missing quarter fallback:
    "Quarterly Review"

trust_amendment:
    "Trust Amendment"

general_meeting:
    "General Meeting — {meeting_date}"

initial_trustee_meeting:
    "Initial Trustee Meeting — {meeting_date}"

Unlisted / rare types:
    "{display_name} — {meeting_date}" + first meaningful property/counterparty found

DESCRIPTION (<280 chars)
-----------------------
Conveyance types:
  Single: "Property: {description}. Value: ${value}. Grantor: {grantor}."
  Multi:  "{N} properties accepted. Total est. value: ${total}."
  Truncated to 280 if longer.

disposition_of_asset:
  "Asset: {asset}. Reason: {reason}. Value: ${value}. Date: {date}."

bank_account_authorization:
  "Authorized {account_type} at {bank_name}. Signers: {signers}."

distribution_to_beneficiaries:
  "Total: ${total}. Characterized as {characterization}. Date: {date}."

appointment_*_trustee:
  "New trustee: {name}. Effective: {date}."

annual_review / quarterly_review:
  "Review of trust activities for {period}."

general_meeting / initial_trustee_meeting:
  "Meeting on {date} with {N} trustees present."

Unlisted / rare types:
  First 200 chars of generated_document or generic fallback.
"""

from typing import Optional


def _fmt_currency(value) -> str:
    """Format a numeric value as USD with commas, or empty string."""
    try:
        if value is None or value == "":
            return ""
        v = float(value)
        if v == 0:
            return "$0"
        return f"${v:,.0f}" if v == int(v) else f"${v:,.2f}"
    except (TypeError, ValueError):
        return ""


def _summarize_items(items: list, key: str, max_chars: int = 60) -> str:
    """Join item values for a key, truncating with '…' if over max_chars."""
    vals = [str(i.get(key, "")).strip() for i in items if i.get(key)]
    joined = ", ".join(vals)
    if len(joined) > max_chars:
        joined = joined[: max_chars - 1] + "…"
    return joined


def _property_items_from_data(data: dict) -> list:
    """Extract property items list from template_data (multi-item or legacy)."""
    pi = data.get("property_items")
    if isinstance(pi, list) and pi:
        return pi
    return [data]  # legacy single-item mode


def _build_conveyance_title(items: list, grantor: str) -> str:
    """Build title for conveyance types (acceptance, bill_of_sale, etc.)."""
    # Filter to items with at least description or value
    valid = [
        i for i in items
        if isinstance(i, dict) and (i.get("property_description") or i.get("property_value"))
    ]
    if not valid:
        grantor = grantor or "[Grantor]"
        return f"Accepted property from {grantor}"

    total = sum(
        float(i.get("property_value", 0) or 0)
        for i in valid
    )

    if len(valid) == 1:
        desc = valid[0].get("property_description", "").strip()
        val = _fmt_currency(valid[0].get("property_value"))
        grantor = grantor or "[Grantor]"
        parts = [p for p in [f"Accepted {desc}", f"est. {val}" if val else "", f"from {grantor}"] if p]
        return " ".join(parts)

    # Multi-item
    descs = _summarize_items(valid, "property_description", max_chars=50)
    total_str = _fmt_currency(total)
    return f"Accepted {len(valid)} properties ({total_str} total) — {descs}"


def _build_conveyance_description(items: list, grantor: str) -> str:
    """Build description for conveyance types."""
    valid = [
        i for i in items
        if isinstance(i, dict) and (i.get("property_description") or i.get("property_value"))
    ]
    if not valid:
        grantor = grantor or "[Grantor]"
        return f"Property accepted from {grantor}."

    total = sum(float(i.get("property_value", 0) or 0) for i in valid)
    if len(valid) == 1:
        desc = valid[0].get("property_description", "").strip() or "[Description]"
        val = _fmt_currency(valid[0].get("property_value"))
        grantor = grantor or "[Grantor]"
        return f"Property: {desc}. Value: {val}. Grantor: {grantor}."

    descs = _summarize_items(valid, "property_description", max_chars=120)
    total_str = _fmt_currency(total)
    return f"{len(valid)} properties accepted. Total est. value: {total_str}. Items: {descs}."


def build_minutes_summary(template_type: str, template_data: dict, meeting_date: Optional[str] = None) -> dict:
    """
    Return {"title": str, "description": str} for a minutes entry.
    
    Deterministic, zero-cost, instant — derives from template_data fields.
    """
    data = template_data or {}
    date = meeting_date or data.get("meeting_date", "")
    display_name = template_type.replace("_", " ").title()

    # ── Conveyance types ──
    if template_type in (
        "acceptance_of_property", "bill_of_sale",
        "assignment_of_personal_property", "general_assignment",
    ):
        items = _property_items_from_data(data)
        grantor = data.get("grantor_name", "")
        title = _build_conveyance_title(items, grantor)
        description = _build_conveyance_description(items, grantor)
        return {"title": title, "description": description}

    # ── Disposition ──
    if template_type == "disposition_of_asset":
        asset = data.get("disposition_asset_description", "").strip() or "trust asset"
        reason = data.get("disposition_reason", "sale")
        val = _fmt_currency(data.get("disposition_value"))
        date = data.get("disposition_date", date)
        title = f"Disposed {asset} ({reason})"
        if val:
            title += f" — est. {val}"
        description = f"Asset: {asset}. Reason: {reason}."
        if val:
            description += f" Value: {val}."
        if date:
            description += f" Date: {date}."
        return {"title": title, "description": description}

    # ── Bank account ──
    if template_type == "bank_account_authorization":
        bank = data.get("bank_name", "").strip()
        acct = data.get("account_type", "account")
        title = f"Opened {acct} at {bank}" if bank else f"Opened {acct} account"
        signers = ", ".join(data.get("authorized_signers", []))
        description = f"Authorized {acct} account"
        if bank:
            description += f" at {bank}"
        description += "."
        if signers:
            description += f" Signers: {signers}."
        return {"title": title, "description": description}

    # ── Distribution ──
    if template_type == "distribution_to_beneficiaries":
        total = _fmt_currency(data.get("distribution_total"))
        items = data.get("distribution_items", [])
        recipient = data.get("distribution_recipient", "").strip()
        date = data.get("distribution_date", date)
        characterization = data.get("distribution_characterization", "income")
        if items and len(items) > 1:
            title = f"Distributed {total} to {len(items)} beneficiaries"
        elif recipient:
            title = f"Distributed {total} to {recipient}"
        else:
            title = f"Distribution of {total}"
        description = f"Total: {total}. Characterized as {characterization}."
        if date:
            description += f" Date: {date}."
        return {"title": title, "description": description}

    # ── Trustee compensation ──
    if template_type == "trustee_compensation":
        return {"title": "Approved trustee compensation", "description": "Compensation arrangement approved by the trustees."}

    # ── Appointment types ──
    if template_type == "appointment_successor_trustee":
        name = data.get("new_trustee_name", "").strip() or "[New Trustee]"
        eff = data.get("effective_date", "")
        title = f"Appointed {name} as successor trustee"
        description = f"New trustee: {name}."
        if eff:
            description += f" Effective: {eff}."
        return {"title": title, "description": description}

    if template_type == "appointment_additional_trustee":
        name = data.get("new_trustee_name", "").strip() or "[New Trustee]"
        eff = data.get("effective_date", "")
        title = f"Appointed {name} as additional trustee"
        description = f"New trustee: {name}."
        if eff:
            description += f" Effective: {eff}."
        return {"title": title, "description": description}

    # ── Designation of beneficiaries ──
    if template_type == "designation_of_beneficiaries":
        return {"title": "Designated beneficiaries", "description": "Beneficiary designations recorded by the trustees."}

    # ── Annual review ──
    if template_type == "annual_review":
        fy = data.get("fiscal_year", "")
        title = f"Annual Review {fy}" if fy else "Annual Review"
        trustees = data.get("trustees_present", [])
        n = len(trustees) if isinstance(trustees, list) else 0
        description = f"Year-end review of trust activities"
        if fy:
            description += f" for fiscal year {fy}"
        description += "."
        if n:
            description += f" {n} trustee{'s' if n != 1 else ''} present."
        return {"title": title, "description": description}

    # ── Quarterly review ──
    if template_type == "quarterly_review":
        quarter = data.get("quarter")
        year = data.get("fiscal_year") or data.get("year") or ""
        if quarter and year:
            title = f"Q{quarter} {year} Review"
        elif quarter:
            title = f"Q{quarter} Review"
        else:
            title = "Quarterly Review"
        trustees = data.get("trustees_present", [])
        n = len(trustees) if isinstance(trustees, list) else 0
        description = f"Quarterly review of trust activities"
        if quarter and year:
            description += f" for Q{quarter} {year}"
        elif quarter:
            description += f" for Q{quarter}"
        description += "."
        if n:
            description += f" {n} trustee{'s' if n != 1 else ''} present."
        return {"title": title, "description": description}

    # ── Trust amendment ──
    if template_type == "trust_amendment":
        return {"title": "Trust Amendment", "description": "Trust instrument amended by trustee resolution."}

    # ── General / initial meeting ──
    if template_type == "general_meeting":
        title = f"General Meeting — {date}" if date else "General Meeting"
        trustees = data.get("trustees_present", [])
        n = len(trustees) if isinstance(trustees, list) else 0
        description = f"Meeting on {date}" if date else "Trustee meeting."
        if n:
            description += f" with {n} trustee{'s' if n != 1 else ''} present."
        return {"title": title, "description": description}

    if template_type == "initial_trustee_meeting":
        title = f"Initial Trustee Meeting — {date}" if date else "Initial Trustee Meeting"
        trustees = data.get("trustees_present", [])
        n = len(trustees) if isinstance(trustees, list) else 0
        description = f"First organizational meeting on {date}" if date else "First organizational meeting."
        if n:
            description += f" with {n} trustee{'s' if n != 1 else ''} present."
        return {"title": title, "description": description}

    # ── Fallback for unlisted / rare types ──
    title = f"{display_name} — {date}" if date else display_name
    # Try to find first meaningful property/counterparty
    fallback_desc = ""
    for key in ("property_description", "disposition_asset_description", "grantor_name",
                "new_trustee_name", "bank_name", "beneficiary_name"):
        val = data.get(key, "").strip()
        if val:
            fallback_desc = f"{key.replace('_', ' ').title()}: {val}."
            break
    if not fallback_desc:
        fallback_desc = f"{display_name} minutes recorded."
    return {"title": title, "description": fallback_desc}
