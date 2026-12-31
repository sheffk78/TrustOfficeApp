# Binder router — cover sheet data endpoint
from fastapi import APIRouter, Depends, HTTPException, Query
from datetime import datetime, timezone
from typing import List, Optional

from database import db
from dependencies import get_current_user
from trustee_utils import parse_trustees
from pydantic import BaseModel

router = APIRouter(tags=["binder"])


# Trust type enum value → human-readable label
TRUST_TYPE_LABELS = {
    "family": "Family Trust",
    "charitable": "Charitable Trust",
    "business": "Business Trust",
    "ecclesiastical": "Religious/Charitable Trust",
    "institutional": "Institutional Trust",
}

# US state code → full name (for jurisdiction display)
US_STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas",
    "CA": "California", "CO": "Colorado", "CT": "Connecticut", "DE": "Delaware",
    "FL": "Florida", "GA": "Georgia", "HI": "Hawaii", "ID": "Idaho",
    "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland",
    "MA": "Massachusetts", "MI": "Michigan", "MN": "Minnesota", "MS": "Mississippi",
    "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York",
    "NC": "North Carolina", "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma",
    "OR": "Oregon", "PA": "Pennsylvania", "RI": "Rhode Island", "SC": "South Carolina",
    "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas", "UT": "Utah",
    "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia",
    "WI": "Wisconsin", "WY": "Wyoming", "DC": "District of Columbia",
}


class BinderCoverSheetResponse(BaseModel):
    trust_name: str = ""
    ein: str = ""
    formation_date: str = ""
    trustees: List[str] = []
    trust_type: str = ""
    jurisdiction: str = ""


def format_formation_date(raw: Optional[str]) -> str:
    """Convert ISO date string to 'Month Day, Year' format. Return empty string on failure."""
    if not raw:
        return ""
    try:
        # Handle ISO format (e.g. "2024-01-15" or "2024-01-15T00:00:00")
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        return dt.strftime("%B %d, %Y").replace(" 0", " ")  # strip leading zero on day
    except (ValueError, TypeError, AttributeError):
        # Try common formats
        for fmt in ("%m/%d/%Y", "%Y-%m-%d"):
            try:
                dt = datetime.strptime(raw, fmt)
                return dt.strftime("%B %d, %Y").replace(" 0", " ")
            except ValueError:
                continue
        return ""


def format_trust_type(raw: Optional[str]) -> str:
    """Convert trust_type enum value to human-readable label."""
    if not raw:
        return ""
    return TRUST_TYPE_LABELS.get(raw, raw.replace("_", " ").title() if isinstance(raw, str) else "")


def format_jurisdiction(jurisdiction: Optional[str], state_code: Optional[str]) -> str:
    """Return the most readable jurisdiction string available."""
    # Prefer state_code for US states (full name)
    if state_code and state_code.upper() in US_STATES:
        return US_STATES[state_code.upper()]
    # If jurisdiction is a 2-letter code, expand it
    if jurisdiction and len(jurisdiction) == 2 and jurisdiction.upper() in US_STATES:
        return US_STATES[jurisdiction.upper()]
    # Otherwise return what we have
    if jurisdiction:
        return jurisdiction
    if state_code:
        return state_code
    return ""


def parse_trustees_legacy(raw: Optional[str]) -> List[str]:
    """DEPRECATED: Use trustee_utils.parse_trustees instead.
    Kept for backward compat — delegates to the shared utility."""
    return parse_trustees(raw)


@router.get("/binder/cover-sheet-data", response_model=BinderCoverSheetResponse)
async def get_binder_cover_sheet_data(
    trust_id: Optional[str] = Query(None),
    user: dict = Depends(get_current_user),
):
    """
    Return a trust's data formatted for the binder cover sheet.

    This prints a legal document — name, EIN, formation date, trustees. A wrong
    trust here is a wrong printed binder, so the trust is never guessed. An
    explicit ``trust_id`` wins; otherwise the single-trust case resolves; with
    two or more trusts we refuse and name them so the caller can pick.

    (Previously this took the "first" trust by natural order and the comment
    claimed that was insertion order. MongoDB does not guarantee natural order
    without a sort, so it could return any of the user's trusts.)
    """
    if trust_id:
        trust = await db.trusts.find_one(
            {"trust_id": trust_id, "user_id": user["user_id"]}, {"_id": 0}
        )
        if not trust:
            raise HTTPException(status_code=404, detail="Trust not found")
    else:
        owned = await db.trusts.find(
            {"user_id": user["user_id"]}, {"_id": 0}
        ).to_list(2)
        if not owned:
            return BinderCoverSheetResponse()
        if len(owned) > 1:
            raise HTTPException(
                status_code=400,
                detail=(
                    "trust_id is required: this account has more than one trust. "
                    f"Pass one of: {', '.join(t['trust_id'] for t in owned)}"
                ),
            )
        trust = owned[0]

    return BinderCoverSheetResponse(
        trust_name=trust.get("name", ""),
        ein=trust.get("ein") or "",
        formation_date=format_formation_date(trust.get("start_date")),
        trustees=parse_trustees(trust.get("trustees")),
        trust_type=format_trust_type(trust.get("trust_type")),
        jurisdiction=format_jurisdiction(trust.get("jurisdiction"), trust.get("state_code")),
    )