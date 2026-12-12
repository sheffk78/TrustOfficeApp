"""Static, versioned copy pack for Trust Funding Preparation flow (v1).

All user-visible strings in the funding flow come from this module.
The LLM classifies intent/slots but NEVER authors step copy.

HARD COUNCIL RAILS (tested):
- No state representing transfer-complete/funded.
- v1 creates NO Schedule A entries; member selects EXISTING Schedule A assets.
- NO extraction from uploaded documents into instrument fields.
- Flow copy is 100% static; assert no LLM client call participates in flow-step generation.
- Software-only footer adjacent to, never part of, any instrument text.
"""

import hashlib
import json

FUNDING_COPY_VERSION = "funding_copy_v1.0"

# ── Intro ──
INTRO_HEADING = "Trust Funding Preparation"
INTRO_BODY = (
    "This assistant helps you prepare to transfer an asset into your trust. "
    "It will guide you through selecting the asset, confirming details, and — "
    "if you choose — preparing a trustee resolution after the transfer is "
    "complete.\n\n"
    "TrustOffice is software only. It does not provide legal advice and cannot "
    "verify any signature or recording."
)

# ── Asset class selection ──
ASSET_CLASS_PROMPT = "What type of asset are you funding into the trust?"
ASSET_CLASS_OPTIONS = {
    "real_property": "Real property (land, residence, commercial building)",
    "securities": "Securities or financial account (stocks, bonds, brokerage account)",
    "vehicle": "Vehicle (car, truck, boat, aircraft)",
    "tangible": "Tangible personal property (equipment, furnishings, collectibles)",
}

# ── Asset selection (existing Schedule A) ──
def asset_select_prompt(asset_class: str, trust_name: str) -> str:
    label = ASSET_CLASS_OPTIONS.get(asset_class, "this asset")
    return (
        f"Select an existing {label} from {trust_name}'s Schedule A, "
        f"or exit to add or edit assets in the trust records."
    )

ASSET_SELECT_EXIT_TEXT = (
    "Exit to Schedule A — add or edit assets in the trust records."
)

# ── Trust confirmation ──
def trust_confirm_prompt(trust_name: str) -> str:
    return (
        f"Preparing funding steps for trust: {trust_name}.\n\n"
        f"Confirm this is the correct trust to proceed."
    )

# ── Document attach (optional) ──
DOC_ATTACH_PROMPT = (
    "You may attach a supporting document (deed, bill of sale, statement, etc.) "
    "to keep with the trust records. This is optional.\n\n"
    "The document will be filed in your vault with automatic classification. "
    "It will NOT be read into any instrument fields."
)
DOC_ATTACH_SKIP = "Skip document attachment and continue."

# ── Per-asset-class static checklists (education-only) ──
CHECKLIST_REAL_PROPERTY = [
    "Confirm the legal description matches the recorded deed.",
    "Verify the grantor's name matches the current title record.",
    "Obtain any required titleholder consent or lender approval before conveying.",
    "Sign the deed before a notary; record it with the county recorder.",
    "Note the recording date and instrument number for your records.",
]

CHECKLIST_SECURITIES = [
    "Confirm the account registration and taxpayer ID on file with the custodian.",
    "Request a transfer-to-trust form from the brokerage or issuer.",
    "Submit the form with a copy of the trust instrument or certification.",
    "Retain the confirmation of transfer for your records.",
    "Update the trust's investment policy if the holding changes strategy.",
]

CHECKLIST_VEHICLE = [
    "Confirm the VIN and current registered owner match the title.",
    "Obtain any required lienholder consent before conveying.",
    "Complete the title transfer with your state's motor vehicle agency.",
    "Retain the new title showing trust ownership for your records.",
    "Update insurance to reflect trust ownership if required by the carrier.",
]

CHECKLIST_TANGIBLE = [
    "Describe the item clearly (make, model, serial number if any).",
    "Identify the current owner of record.",
    "Prepare a bill of sale or assignment signed by the grantor.",
    "Deliver possession to the trustee and document the handoff.",
    "Retain the signed bill of sale with the trust records.",
]

CHECKLISTS = {
    "real_property": CHECKLIST_REAL_PROPERTY,
    "securities": CHECKLIST_SECURITIES,
    "vehicle": CHECKLIST_VEHICLE,
    "tangible": CHECKLIST_TANGIBLE,
}

def build_checklist_text(asset_class: str) -> str:
    items = CHECKLISTS.get(asset_class, [])
    if not items:
        return ""
    lines = ["Before proceeding, review the following checklist:"]
    for i, item in enumerate(items, 1):
        lines.append(f"{i}. {item}")
    lines.append(
        "\nThis is a general reference only. It is not legal advice, and it does "
        "not cover every situation (for example, it does not address quitclaim vs. "
        "warranty deeds, due-on-sale clauses, or tax consequences). Consult an "
        "attorney for guidance specific to your asset."
    )
    return "\n".join(lines)

# ── Resolution offer ──
RESOLUTION_OFFER_HEADING = "Trustee Resolution"
RESOLUTION_OFFER_BODY = (
    "After the deed or transfer instrument is signed and recorded, you may generate "
    "a trustee resolution that memorializes the acceptance of this asset into the trust.\n\n"
    "The resolution recites the date you supplied above and presumes the conveyance "
    "has already occurred. It does not transfer the asset itself.\n\n"
    "Would you like to prepare the resolution now?"
)

RESOLUTION_OFFER_FLAG_DISABLED = (
    "Resolution preparation is available after your transfer records are complete. "
    "Return to this assistant when the conveyance is finished to generate the resolution."
)

# ── Terminal ──
TERMINAL_HEADING = "Funding Preparation Complete"
TERMINAL_BODY = (
    "No transfer has occurred; the asset remains titled as before.\n\n"
    "When you have completed the actual conveyance (signed deed, recorded title, "
    "or transferred account), return to generate the trustee resolution if desired."
)

# ── Software-only footer (matches asset_resolution.py style) ──
SOFTWARE_FOOTER = (
    "This guide was prepared using TrustOffice software. TrustOffice is software only: "
    "it does not provide legal advice, does not verify the facts stated above, and "
    "cannot verify any signature or recording. Consult an attorney for advice specific "
    "to your situation."
)

# ── Required fields per asset class (server-side validation) ──
REQUIRED_FIELDS = {
    "real_property": {"description", "identifier", "date_conveyed"},
    "securities": {"description", "identifier", "approximate_value", "date_conveyed"},
    "vehicle": {"description", "identifier", "date_conveyed"},
    "tangible": {"description", "date_conveyed"},
}


def _copy_pack() -> dict:
    """Return the complete static copy pack as a canonical dict for hashing."""
    return {
        "version": FUNDING_COPY_VERSION,
        "intro_heading": INTRO_HEADING,
        "intro_body": INTRO_BODY,
        "asset_class_prompt": ASSET_CLASS_PROMPT,
        "asset_class_options": ASSET_CLASS_OPTIONS,
        "asset_select_exit_text": ASSET_SELECT_EXIT_TEXT,
        "doc_attach_prompt": DOC_ATTACH_PROMPT,
        "doc_attach_skip": DOC_ATTACH_SKIP,
        "resolution_offer_heading": RESOLUTION_OFFER_HEADING,
        "resolution_offer_body": RESOLUTION_OFFER_BODY,
        "resolution_offer_flag_disabled": RESOLUTION_OFFER_FLAG_DISABLED,
        "terminal_heading": TERMINAL_HEADING,
        "terminal_body": TERMINAL_BODY,
        "software_footer": SOFTWARE_FOOTER,
        "checklists": CHECKLISTS,
        "required_fields": {k: sorted(v) for k, v in REQUIRED_FIELDS.items()},
    }


def get_copy_hash() -> str:
    """Return SHA-256 of the canonical copy pack."""
    payload = json.dumps(_copy_pack(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
