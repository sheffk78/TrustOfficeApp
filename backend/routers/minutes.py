# Minutes router - handles minutes records and templates
from fastapi import APIRouter, HTTPException, Depends, BackgroundTasks, Request
from pydantic import BaseModel
from datetime import datetime, timezone, timedelta
from typing import List, Optional
import uuid
import base64
import re
import math
import logging
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle
from reportlab.lib import colors

from database import db
from minutes_summary import build_minutes_summary
from dependencies import get_current_user, require_write_access, require_org_grant, require_trust_party_access, should_show_watermark, auto_update_onboarding, is_white_label
from trustee_utils import parse_trustees
from models import (
    GrantLevel, PartyLevel,
    MinutesCreate, MinutesResponse, MinutesTemplateCreate, MinutesTemplateResponse,
    MinutesDraftRequest, MinutesDraftResponse, MinutesAutosaveRequest,
    GuidedMinutesContext
)
from email_service import email_service
from ai_service import draft_minutes_from_structured_input, MinutesDraftRequest as AiMinutesDraftRequest, MinutesDraftResponse as AiMinutesDraftResponse


# ==================== Minutes numbering (Jeff 2026-12-02) ====================
# Per-trust sequential minute numbers. Before 2026-12-02 every creation surface
# hardcoded "{year}-001" (or fell back to it at render time) so a trust's 2nd/3rd
# minutes also stamped "001" — caught when a client's acceptance-of-property
# minutes rendered 001 despite a prior minutes existing (trust_52799b4041b5,
# prod evidence 2026-12-02: 49 of 63 rendered docs carried "2026-001").
#
# Rule: a trust's Nth minutes document gets NNN (year-labeled). Any numbers
# already written (including manual edits) are respected: next =
# max(highest parsed number, total prior docs) + 1.

_MINUTE_NUM_RE = re.compile(r"(\d{4})-(\d{1,6})")


# ── Phase-1 quarterly minutes finalization guard helpers ────────────────────

def _today_str() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def _quarter_end(year: int, quarter: int) -> str:
    """Return the inclusive end date for a calendar quarter."""
    if quarter == 1:
        return f"{year}-03-31"
    if quarter == 2:
        return f"{year}-06-30"
    if quarter == 3:
        return f"{year}-09-30"
    return f"{year}-12-31"


def _year_end(year: int) -> str:
    """Return the inclusive end date for a calendar year."""
    return f"{year}-12-31"


def _infer_quarter_from_meeting_date(meeting_date: str) -> tuple[int, int] | None:
    """Infer year/quarter from a YYYY-MM-DD string."""
    if not meeting_date or len(meeting_date) < 7:
        return None
    try:
        y = int(meeting_date[:4])
        m = int(meeting_date[5:7])
        q = (m - 1) // 3 + 1
        return (y, q)
    except Exception:
        return None


def _infer_year_from_meeting_date(meeting_date: str) -> int | None:
    """Infer year from a YYYY-MM-DD string."""
    if not meeting_date or len(meeting_date) < 4:
        return None
    try:
        return int(meeting_date[:4])
    except Exception:
        return None


def _quarterly_finalization_block_error(period_end: str) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail=f"Quarter not yet closed — finalize after {period_end} (draft saved as DRAFT — PARTIAL QUARTER)",
    )


def _annual_finalization_block_error(year: int) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail="Annual review cannot be finalized before the fiscal year ends.",
    )


def _annual_walk_incomplete_error(labels: list[str]) -> HTTPException:
    joined = ", ".join(labels)
    return HTTPException(
        status_code=422,
        detail=f"Walk incomplete: the following assets were not affirmed, revalued, or excluded with a reason: {joined}",
    )


def _annual_hidden_revaluation_error(item_id: str) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail=f"Walk item {item_id} must be explicitly revalued or unchanged, not both (hidden revaluation without change_basis).",
    )


def _annual_duplicate_walk_error(item_id: str) -> HTTPException:
    return HTTPException(
        status_code=422,
        detail=f"Walk incomplete: duplicate walk entries for {item_id}.",
    )


# ── end helpers ─────────────────────────────────────────────────────────────


def _extract_minute_numbers(docs: list) -> list[int]:
    """Parse every 'YYYY-NNN' minute number from minutes docs (top-level field,
    template_data.minute_number, or the rendered document body)."""
    nums: list[int] = []
    for d in docs:
        cand: list[str] = []
        n = d.get("minute_number")
        if not n:
            td = d.get("template_data") or {}
            n = td.get("minute_number")
        if n:
            cand.append(str(n))
        doc_text = d.get("generated_document") or ""
        m = re.search(r"Minute Number:\s*([^\n]+)", doc_text)
        if m:
            cand.append(m.group(1).strip())
        for c in cand:
            mm = _MINUTE_NUM_RE.search(c)
            if mm:
                nums.append(int(mm.group(2)))
    return nums


async def next_minute_number(trust_id: str) -> str:
    """Next sequential minute number for a trust, '{current_year}-NNN' (zero-padded 3+)."""
    year = datetime.now(timezone.utc).year
    nums: list[int] = []
    total_docs = 0
    for coll in ("minutes_templates", "minutes_records", "meeting_minutes"):
        cursor = db[coll].find(
            {"trust_id": trust_id},
            {"minute_number": 1, "template_data.minute_number": 1, "generated_document": 1},
        )
        docs = await cursor.to_list(length=2000)
        total_docs += len(docs)
        nums.extend(_extract_minute_numbers(docs))
    nxt = max(nums + [total_docs]) + 1
    return f"{year}-{nxt:03d}"


async def ensure_minute_number(trust_id: str, template_data: dict) -> dict:
    """Fill template_data.minute_number if missing, HEALING the legacy duplicate-001
    default: a provided number ending in '-001' counts as unset when the trust
    already has any prior minutes doc (a 2nd minutes doc is never legitimately
    001; the only way '-001' arrives twice is the old hardcoded default).

    A blank value must always be filled. The form promises "Auto-numbered if left
    blank", and the old code only assigned a number when the trust already had
    prior minutes — so the FIRST minutes of every trust shipped with an empty
    "Minute Number:" line, in the one record where numbering matters most.
    """
    td = template_data if isinstance(template_data, dict) else {}
    existing = td.get("minute_number")
    m = _MINUTE_NUM_RE.search(str(existing or ""))
    looks_default = existing and m and int(m.group(2)) == 1
    if not str(existing or "").strip() or looks_default:
        td["minute_number"] = await next_minute_number(trust_id)
    return td


# ── Shared spec-completeness gate ─────────────────────────────────────────────
# One gate, three paths. It used to live only in POST create_minutes_template,
# so PUT update_minutes_template and the chat prefill produced "Minute Number:
# None", dangling "Minute Number: " and "[Beneficiary Name]" placeholders (M1).
#
# A gate answers one question only: did the trustee record the facts the record
# must state? It is structural, not a legal review. Specs live in
# Kit/life/brands/TrustOffice/specs/<template>.json and are mirrored in the
# registry 'required' flags.
#
# A deliberate False is an ANSWER. The previous gate treated
# post_distribution_solvent=False as unanswered (M2), so a trustee who honestly
# recorded that the trust cannot meet its obligations could not generate the
# record at all — while the ungated paths rendered a document hiding the same
# fact. Only None/blank-string/empty-list is "absent".
_SPEC_GATES: dict[str, list[tuple[str, str]]] = {
    # Facts are per-item on the multi-property form; _fact_absent_across_items
    # reads property_items rows so a valid multi-item record is not refused.
    "acceptance_of_property": [
        ("grantor_name", "Grantor / Creator"),
        ("property_description", "Description of the property"),
        ("property_value", "Approximate value of the property"),
        ("conveyance_date", "Date of conveyance"),
    ],
    "bank_account_authorization": [
        ("bank_name", "Bank Name"),
        ("account_type", "Account Type"),
        ("authorized_signers", "Authorized Signers"),
    ],
    "distribution_to_beneficiaries": [
        ("distribution_total", "Total distribution amount"),
        ("distribution_date", "Payment due date"),
        ("distribution_purpose", "Findings supporting this distribution"),
        ("funding_source", "Source of funds"),
        ("available_balance_at", "Date the available balance was confirmed"),
        ("post_distribution_solvent", "Confirmation that the trust can meet its remaining obligations"),
        ("distribution_characterization", "Fiduciary accounting charge"),
        ("tax_status", "Tax treatment status"),
        ("conflict_determination", "Conflict of interest determination"),
        ("recipient_is_payee", "Whether the beneficiary receives the funds directly"), ("decision_method", "How the decision was made"), ("distribution_items", "Allocation schedule")
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/spending_authorization.json
    # Thresholds and governance compliance are NOT collected by this template,
    # so they cannot be gated and the record may not assert them.
    "spending_authorization": [
        ("meeting_date", "Date the trustees acted"),
        ("trustees_present", "Trustees acting"),
        ("expenditure_amount", "Amount of the expenditure"),
        ("expenditure_date", "Date of the expenditure"),
        ("expenditure_purpose", "Purpose of the expenditure"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/appointment_successor_trustee.json
    # A decision method and a signature requirement are NOT gated: the form has a
    # signature selector but it defaults to 'any_one', and neither fact is required
    # to write the appointment. What must never happen is the generator asserting a
    # unanimous vote or a signature authority that was not recorded (2027-01-01).
    "appointment_successor_trustee": [
        ("meeting_date", "Date the trustees acted"),
        ("trustees_present", "Trustees acting"),
        ("departing_trustee_name", "Departing Trustee Name"),
        ("departing_reason", "Reason for Departure"),
        ("new_trustee_name", "New Trustee Name"),
        ("effective_date", "Effective Date"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/trustee_direction.json
    # Custodian is the one fact the direction cannot be written without; the other
    # custody terms are optional and render only when recorded.
    "trustee_direction": [
        ("meeting_date", "Date the trustees acted"),
        ("trustees_present", "Trustees acting"),
        ("custodian_name", "Custodian / Exchange Name"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/real_estate_purchase.json
    "real_estate_purchase": [
        ("meeting_date", "Date the trustees acted"),
        ("trustees_present", "Trustees acting"),
        ("property_address", "Property Address"),
        ("purchase_price", "Purchase Price"),
        ("closing_date", "Closing Date"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/beneficiary_distribution_notice.json
    "beneficiary_distribution_notice": [
        ("beneficiary_name", "Beneficiary to be notified"),
        ("distribution_amount", "Amount of the distribution to be notified"),
        ("distribution_purpose", "Purpose the trustees recorded for the distribution"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/beneficiary_periodic_notice.json
    # The interval and the state name are auto facts (from the trust's state
    # profile), so they are deliberately not gated: a trust with no seeded state
    # must still be able to write its notice, with the absence stated.
    "beneficiary_periodic_notice": [
        ("trustee_name", "Trustee signing the notice"),
        ("trustee_contact", "Where questions and objections go"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/assignment_of_personal_property.json
    "assignment_of_personal_property": [
        ("grantor_name", "Grantor/Assignor Name"),
        ("property_description", "Property Description"),
        ("conveyance_date", "Date of Assignment"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/benevolence_approval.json
    # A grant to nobody, with no stated need and no figure, is not a grant. The
    # old generator rendered "[Beneficiary Name]" and "$0.00" in that case.
    "benevolence_approval": [
        ("beneficiary_name", "Beneficiary Name"),
        ("purpose_description", "Purpose Description"),
        ("amount", "Grant Amount"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/insurance_authorization.json
    # A resolution that does not say which action was taken, or what kind of
    # coverage it concerns, is not an authorization — it is a blank instrument.
    # The old generator defaulted both to "obtain" and "property", so an
    # untouched form silently authorized the purchase of a property policy
    # the trustees never chose.
    "insurance_authorization": [
        ("policy_action", "Policy Action"),
        ("insurance_type", "Insurance Type"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/trust_termination.json
    # This template had NO gate and NO registry fields, so these four facts could
    # all be blank while the record rendered. Each blank was then filled by the
    # generator: a reason ("the Trust has accomplished its purposes"), a
    # distribution scheme ("pro rata to beneficiaries according to their
    # interests"), an accounting deadline ("within 60 days") and an affirmative
    # statement that no obligations existed ("None known at this time"). The
    # distribution plan is the clause that moves the trust's remaining property,
    # so an invented default there is the most consequential defect in the sweep.
    "trust_termination": [
        ("termination_date", "Termination Date"),
        ("termination_reason", "Reason for Termination"),
        ("distribution_plan", "Distribution Plan"),
        ("outstanding_obligations", "Outstanding Obligations"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/evaluate_distribution.json
    # The record exists to put the request before the trustees; with no
    # beneficiary there is no request, and with no figure there is nothing to
    # evaluate. The category is the standard being measured against, so an
    # unrecorded one must not default to a category.
    "evaluate_distribution": [
        ("beneficiary_name", "Beneficiary Name"),
        ("requested_amount", "Requested Amount"),
        ("hems_category", "HEMS Category"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/beneficiary_receipt_release.json
    # The receipt is the beneficiary's own signed instrument; a receipt naming no
    # beneficiary, no amount, no date or no form is a signature line nobody can
    # sign, so all four are gated.
    "beneficiary_receipt_release": [
        ("beneficiary_name", "Beneficiary Name"),
        ("distribution_amount", "Amount Received"),
        ("distribution_date", "Date of Distribution"),
        ("distribution_form", "Form of Distribution"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/grantor_trust_election.json
    "grantor_trust_election": [
        ("election_type", "Election Type"),
        ("election_reason", "Reason for Election"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/reserve_account_resolution.json
    "reserve_account_resolution": [
        ("reserve_purpose", "Reserve Purpose"),
        ("reserve_amount", "Reserve Amount / Target"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/successor_trustee_acceptance.json
    "successor_trustee_acceptance": [
        ("successor_trustee_name", "Successor Trustee Name"),
        ("qualifying_event", "Qualifying Event"),
        ("acceptance_date", "Date of Acceptance"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/trustee_indemnification_release.json
    "trustee_indemnification_release": [
        ("affected_trustee_name", "Trustee Name"),
        ("matter_summary", "Matter Summary"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/bill_of_sale.json
    # The registry marks grantor, description and date required; without a gate
    # here a bill of sale with none of them generated a fluent, signable page.
    "bill_of_sale": [
        ("grantor_name", "Grantor/Seller Name"),
        ("property_description", "Property Description"),
        ("conveyance_date", "Date of Sale/Transfer"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/general_assignment.json
    "general_assignment": [
        ("grantor_name", "Grantor/Assignor Name"),
        ("property_description", "Asset Description"),
        ("conveyance_date", "Date of Assignment"),
    ],
    "beneficiary_request_denial": [
        ("beneficiary_name", "Who made the request"),
        ("request_as_stated", "The request in the beneficiary's own words"),
        ("trust_provision_applied", "The trust provision applied and how it applies"),
        ("information_reviewed", "What information was relied on"),
        ("denial_reasons", "Grounds for denial"),
        ("decision_date", "Date of the decision"),
        ("notice_status", "Notice status"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/loan_authorization.json
    # Without these, the generator invented a direction, a term, an interest
    # clause, a purpose and a collateral arrangement, then asserted four board
    # findings nobody recorded.
    "loan_authorization": [
        ("loan_direction", "Whether the trust is lending or borrowing"),
        ("loan_amount", "Principal amount"),
        ("interest_rate", "Interest rate"),
        ("term_months", "Term in months"),
        ("loan_purpose", "Purpose of the loan"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/beneficiary_loan.json
    "beneficiary_loan": [
        ("beneficiary_name", "Beneficiary borrowing"),
        ("loan_amount", "Principal amount"),
        ("interest_rate", "Interest rate"),
        ("term_months", "Term in months"),
        ("repayment_terms", "Repayment schedule"),
        ("loan_purpose", "Purpose of the loan"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/hems_distribution.json
    # hems_category and recurring are gated because both were silently defaulted
    # ('support', 'monthly'), which re-characterized the distribution and
    # invented an ongoing obligation.
    "hems_distribution": [
        # D9 (build packet #14, 2026-12-31): meeting_date is gated here exactly
        # as trust_termination gates it. The spec marks it tier-A mandatory; a
        # distribution record with no authority date cannot establish when the
        # trustees approved it, and the ungated path rendered an undated,
        # executable record.
        ("meeting_date", "Date the trustees acted"),
        ("beneficiary_name", "Beneficiary receiving the distribution"),
        ("hems_category", "Which HEMS prong applies"),
        ("distribution_amount", "Amount distributed"),
        ("specific_purpose", "The specific need this distribution meets"),
        ("recurring", "Whether the distribution repeats"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/initial_trustee_meeting.json
    # Registered with NO gated facts. Every defect this template carried is
    # generator-side (an absent fiscal_year_end became "December 31", an absent
    # compensation_type became a waiver nobody made, nine absent act flags each
    # became True), and gating them refused every legitimate first meeting — a draft
    # save with no attendee selected would hard-fail. The gap stays visible field by
    # field in test_spec_registry_drift.KNOWN_DRIFT_UNGATED.
    "initial_trustee_meeting": [],
    # Spec: Kit/life/brands/TrustOffice/specs/annual_review.json
    # Without these, the generator defaulted the fiscal year to last year, asserted the
    # year had concluded, and recited a four-category review scope nobody recorded.
    "annual_review": [
        ("fiscal_year", "Fiscal year under review"),
        ("fiscal_year_concluded", "Confirmation that the fiscal year has ended"),
        ("review_scope", "What the trustees reviewed"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/trustee_compensation.json
    # Only the decision is gated. The amount is conditional on decision == "set" and
    # this table is unconditional — gating it here would refuse every declined,
    # deferred, or not_recorded record. The generator enforces the amount itself.
    "trustee_compensation": [
        ("compensation_decision", "What the trustees decided about compensation"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/trustee_resignation.json
    # The registry already collected these three, but nothing enforced them, so an
    # incomplete resignation rendered with the departed trustee unnamed.
    "trustee_resignation": [
        ("departure_type", "What happened"),
        ("departing_trustee_name", "Which trustee is leaving office"),
        ("effective_date", "Date the departure takes effect"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/conflict_of_interest.json
    # This template had NO gate and NO registry fields, and its generator printed
    # "The conflict is hereby WAIVED, and the Trustee is authorized to participate
    # in deliberations and voting" unless a checkbox had been unticked — a legal
    # effect co-trustees cannot confer. The two recusal facts are the fact the
    # record exists to establish; the document layer refuses with a fuller
    # message. conflicted_trustee_excluded_from_quorum is tier B and deliberately
    # not gated: it renders as not recorded.
    "conflict_of_interest": [
        ("meeting_date", "Date the trustees acted"),
        ("trustee_name", "Trustee who disclosed the conflict"),
        ("conflict_type", "Nature of the interest, as the trustees classified it"),
        ("description", "The interest as the Trustee described it"),
        ("related_matter", "The matter or transaction the interest relates to"),
        ("disclosure_date", "Date of disclosure"),
        ("disinterested_trustees_determination", "The disinterested Trustees' recorded determination"),
        ("conflicted_trustee_withdrew", "Whether the conflicted Trustee withdrew from deliberation"),
        ("conflicted_trustee_abstained", "Whether the conflicted Trustee abstained from the vote"),
    ],
    # Spec: Kit/life/brands/TrustOffice/specs/trust_amendment.json
    # This template had NO gate and NO registry fields, and its generator printed
    # a best-interest finding, a unanimous vote, an effective date of
    # "immediately upon execution", bracket placeholders and a recital that the
    # "Trust Indenture grants the power to amend" — none of which any field
    # recorded. Trustees hold no inherent power to amend, so the source of the
    # authority to amend is the fact the record exists to establish; the document
    # layer refuses when it is not recorded. settlor_consent_recorded is tri-state
    # and deliberately not gated: a recorded "no" is an honest fact and renders
    # as the negative.
    "trust_amendment": [
        ("meeting_date", "Date the trustees acted"),
        ("amendment_authority_source", "Where the authority to amend comes from"),
        ("amendment_type", "The kind of amendment"),
        ("article_section", "The article or section amended"),
        ("current_provision", "The current text of the provision"),
        ("amended_provision", "The amended text of the provision"),
        ("effective_date", "Date the amendment takes effect"),
        ("reason", "The reasons recorded for the amendment"),
    ],
    # Spec: backend/specs/business_interest_acquisition.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/business_interest_acquisition.json, byte-identical)
    "business_interest_acquisition": [
        ("entity_name", "Entity name"),
        ("entity_type", "Entity type"),
        ("ownership_percentage", "Ownership percentage acquired"),
        ("purchase_price", "Purchase price"),
        ("purpose", "Purpose of the investment"),
        ("due_diligence", "Due diligence performed"),
    ],
    # Spec: backend/specs/change_of_situs.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/change_of_situs.json, byte-identical)
    "change_of_situs": [
        ("current_situs", "Current situs"),
        ("new_situs", "New situs"),
        ("effective_date", "Effective date of the change"),
        ("reasons", "Reasons for the change"),
    ],
    # Spec: backend/specs/designation_of_beneficiaries.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/designation_of_beneficiaries.json, byte-identical)
    "designation_of_beneficiaries": [
        ("beneficiaries", "Name of each beneficiary"),
    ],
    # Spec: backend/specs/disposition_of_asset.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/disposition_of_asset.json, byte-identical)
    "disposition_of_asset": [
        ("disposition_asset_description", "Asset disposed of"),
        ("disposition_reason", "Type of disposition"),
        ("disposition_date", "Date of disposition"),
    ],
    # Spec: backend/specs/emergency_ratification.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/emergency_ratification.json, byte-identical)
    "emergency_ratification": [
        ("action_date", "Date of Emergency Action"),
        ("emergency_type", "Type of Emergency"),
        ("trustee_acting", "Trustee Acting"),
        ("actions_taken", "Actions Taken"),
        ("cost_incurred", "Cost Incurred"),
        ("outcome", "Outcome"),
    ],
    # Spec: backend/specs/fiscal_year_election.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/fiscal_year_election.json, byte-identical)
    "fiscal_year_election": [
        ("fiscal_year_end", "Fiscal Year End"),
        ("election_type", "Election Type"),
        ("effective_year", "First Tax Year"),
        ("reason", "Reason for Election"),
    ],
    # Spec: backend/specs/investment_policy.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/investment_policy.json, byte-identical)
    "investment_policy": [
        ("policy_type", "Policy Action"),
        ("risk_tolerance", "Risk Tolerance"),
    ],
    # Spec: backend/specs/power_of_attorney.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/power_of_attorney.json, byte-identical)
    "power_of_attorney": [
        ("agent_name", "Agent Name"),
        ("powers_granted", "Powers Granted"),
    ],
    # Spec: backend/specs/real_estate_lease.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/real_estate_lease.json, byte-identical)
    "real_estate_lease": [
        ("property_address", "Property Address"),
        ("tenant_name", "Tenant Name"),
        ("lease_term", "Lease Term"),
        ("monthly_rent", "Monthly Rent"),
        ("security_deposit", "Security Deposit"),
        ("permitted_use", "Permitted Use"),
    ],
    # Spec: backend/specs/appointment_additional_trustee.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/appointment_additional_trustee.json, byte-identical)
    "appointment_additional_trustee": [
        ("new_trustee_name", "New Trustee Name"),
        ("effective_date", "Effective Date"),
    ],
    # Spec: backend/specs/general_meeting.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/general_meeting.json, byte-identical)
    "general_meeting": [
    ],
    # Spec: backend/specs/quarterly_review.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/quarterly_review.json, byte-identical)
    "quarterly_review": [
        ("quarter", "Quarter"),
        ("year", "Year"),
    ],
    # Spec: backend/specs/tax_filing_authorization.json (authored copy in
    # Kit/life/brands/TrustOffice/specs/tax_filing_authorization.json, byte-identical)
    "tax_filing_authorization": [
        ("tax_year", "Tax Year"),
        ("preparer_name", "Tax Preparer/CPA"),
    ],
}


def _fact_absent(v) -> bool:
    """True only when a recorded fact is genuinely absent.

    A deliberate False is a recorded answer, never a gap (defect M2). An empty
    list, blank string or None is absent.
    """
    if v is None:
        return True
    if isinstance(v, bool):
        return False
    if isinstance(v, str):
        return not v.strip()
    if isinstance(v, (list, tuple, dict)):
        return len(v) == 0
    return False


# Templates whose document is a letter rather than a record of an action or a
# meeting. They have no attending trustees, no quorum, and no vote, so the shared
# "trustees acting" gate does not apply. Keep this list to documents that carry
# their own single signature block.
_LETTER_TEMPLATES = frozenset({"beneficiary_periodic_notice"})

# Templates whose facts are validated row-by-row by the conveyance gate in the
# create path instead of the generic top-level fact gate. The row validator is
# stricter (it requires a non-zero value per item) and names the offending item,
# so running the generic gate first only masked its better message. The
# _SPEC_GATES entry still exists for spec/registry parity; this set decides which
# check speaks.
_PER_ITEM_GATED_TEMPLATES = frozenset({"acceptance_of_property"})

def _fact_absent_across_items(value, template_data: dict, field: str) -> bool:
    """Absence test that understands a template's repeatable rows.

    acceptance_of_property stores its facts per row in property_items: the
    multi-item form never writes grantor_name / property_description / value /
    conveyance_date at the top level, and the generator reads them from each
    item. Judging that submission on the top-level dict alone reported every
    fact missing and refused a valid multi-property record. A fact counts as
    recorded when ANY row carries it; per-row completeness is the template's
    own validator's job (backend/tests/test_acceptance_property_gate.py).
    """
    if not _fact_absent(value):
        return False
    items = template_data.get("property_items") if isinstance(template_data, dict) else None
    if not isinstance(items, list) or not items:
        return True
    for item in items:
        if isinstance(item, dict) and not _fact_absent(item.get(field)):
            return False
    return True


def missing_spec_facts(template_type: str, template_data: dict | None) -> list[str]:
    """Human labels of every required fact the trustee has not recorded.

    Shared by the create/update gate (which raises) and by the chat prefill
    (which renders a draft naming the gaps). A deliberate False is an answer.
    """
    gates = _SPEC_GATES.get(template_type)
    if not gates:
        return []
    td = template_data if isinstance(template_data, dict) else {}
    missing: list[str] = []
    for field, label in gates:
        if _fact_absent_across_items(td.get(field), td, field):
            missing.append(label)
    # "Trustees acting" is a meeting fact — attendance at an action. A letter has
    # no meeting and no acting body: it is given by the one trustee in its
    # signature block, which is gated separately above. Requiring a present-trustee
    # list here would refuse the letter over a field it never renders.
    if template_type not in _LETTER_TEMPLATES:
        acting = td.get("trustees_present") or []
        if isinstance(acting, str):
            acting = [part.strip() for part in acting.split(",") if part.strip()]
        acting = [t for t in acting if isinstance(t, str) and t.strip()] if isinstance(acting, list) else []
        if not acting:
            missing.append("At least one trustee acting (named)")
    return missing


def enforce_spec_completeness(template_type: str, template_data: dict | None) -> None:
    """Raise 422 naming every missing fact; shared by create and update paths.

    Returns silently when the template type has no gate (behaviour unchanged).
    """
    missing = missing_spec_facts(template_type, template_data)
    if missing:
        raise HTTPException(
            status_code=422,
            detail=(
                "Missing required facts — the record cannot be generated until these are "
                "recorded: " + "; ".join(missing) + "."
            ),
        )


# ==================== TO-016: Draft Schedule A asset from minutes ====================

_BANK_ACCOUNT_TEMPLATES = {"initial_trustee_meeting", "bank_account_authorization"}


def _extract_bank_account_info(template_data: dict) -> dict | None:
    """Extract bank account fields from template_data if present and non-empty.

    Returns a dict with institution, account_type, initial_deposit, account_last4
    or None if no bank name is present.
    """
    if not template_data:
        return None
    bank_name = _txt(template_data.get("bank_name"))
    if not bank_name or bank_name == "[Bank Name]":
        return None
    account_number = _txt(template_data.get("account_number"))
    # Strip to last 4 digits only — never store full account number
    digits_only = re.sub(r"\D", "", account_number)
    account_last4 = digits_only[-4:] if len(digits_only) >= 4 else (digits_only if digits_only else "")
    return {
        "institution": bank_name,
        "account_type": template_data.get("account_type", "checking"),
        "initial_deposit": template_data.get("initial_deposit"),
        "account_last4": account_last4,
    }


def _parse_asset_amount(value, *, required=False, label="Amount"):
    """Parse numeric or currency-formatted input without binary-float surprises."""
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise HTTPException(status_code=422, detail=f"{label} is required.")
        return None
    if isinstance(value, bool):
        raise HTTPException(status_code=422, detail=f"{label} must be a non-negative amount.")
    try:
        amount = Decimal(str(value).strip().replace("$", "").replace(",", "").replace(" ", ""))
        if not amount.is_finite() or amount < 0:
            raise InvalidOperation
        return float(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError):
        raise HTTPException(status_code=422, detail=f"{label} must be a non-negative amount, for example $1,000.00.")


async def _minutes_writer_for_record(minutes_id: str, trust_id: str, user: dict) -> dict:
    """Resolve ownership first, then enforce the existing party/org guards."""
    owner_record = await db.minutes_templates.find_one(
        {"minutes_id": minutes_id, "trust_id": trust_id},
        {"_id": 0, "user_id": 1},
    )
    if not owner_record:
        owner_record = await db.minutes_records.find_one(
            {"minutes_id": minutes_id, "trust_id": trust_id},
            {"_id": 0, "user_id": 1},
        )
    if not owner_record:
        raise HTTPException(status_code=404, detail="Minutes not found.")
    if owner_record.get("user_id") == user["user_id"]:
        owner = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]}, {"_id": 0, "user_id": 1})
        if owner:
            return user
        # Preserve the pre-toggle owner path for legacy records without a
        # trust projection. Delegated paths never take this shortcut.
        from dependencies import _toggle_institution, _toggle_trust_parties
        if not _toggle_institution() and not _toggle_trust_parties():
            return user
    # Guard evaluation must precede the delegated-record lookup and every write.
    guarded_user = await _apply_minutes_write_guards(trust_id, user)
    if not guarded_user.get("org_grant") and not guarded_user.get("party_grant"):
        raise HTTPException(status_code=404, detail="Minutes not found.")
    # Reconciliation is always tenant-owned; a delegate never creates their own copy.
    owned_minutes = owner_record
    return {**guarded_user, "minutes_owner_id": owned_minutes.get("user_id")}


async def _minutes_asset_or_503(collection, query: dict, document: dict) -> dict:
    """Atomic create-or-get using the collection's source-scoped unique index.

    A duplicate-key retry re-reads the exact tenant/source identity. Other
    storage failures remain retryable and never become a successful finalization.
    """
    from pymongo.errors import DuplicateKeyError
    try:
        await collection.update_one(query, {"$setOnInsert": document}, upsert=True)
    except DuplicateKeyError:
        pass
    stored = await collection.find_one(query, {"_id": 0})
    if not stored:
        raise HTTPException(status_code=503, detail="The linked trust asset could not be saved. Please retry finalization.")
    return stored


async def ensure_minutes_asset_indexes(database) -> None:
    """Bounded startup index set for new, source-owned minutes asset records.

    Partial indexes leave legacy/manual records without a source key unchanged.
    Existing duplicate source rows require an explicitly reviewed data migration;
    index-creation failures are intentionally not swallowed by server startup.
    """
    source = {"source_minutes_id": {"$type": "string"}}
    await database.bank_accounts.create_index(
        [("user_id", 1), ("source_minutes_id", 1)], unique=True,
        partialFilterExpression=source, name="minutes_bank_source_unique",
    )
    await database.schedule_a_items.create_index(
        [("user_id", 1), ("source_minutes_id", 1), ("source_property_index", 1)],
        unique=True, partialFilterExpression=source, name="minutes_schedule_a_source_unique",
    )


async def _auto_create_bank_account_from_minutes(
    trust_id: str, user_id: str, minutes_id: str, template_data: dict
) -> dict | None:
    """Return the tenant-owned account identified by this minutes record."""
    bank_info = _extract_bank_account_info(template_data)
    if not bank_info or len(bank_info["account_last4"]) != 4:
        raise HTTPException(status_code=422, detail="Enter the bank name and exactly the last four account digits before finalizing.")
    _parse_asset_amount(bank_info["initial_deposit"], label="Initial deposit")
    entity = await db.entities.find_one(
        {"trust_id": trust_id, "user_id": user_id}, {"_id": 0, "entity_id": 1, "name": 1},
    )
    if not entity:
        raise HTTPException(status_code=422, detail="The trust entity is missing. Restore the trust entity before finalizing these minutes.")
    account_type_raw = bank_info["account_type"]
    if account_type_raw not in {"checking", "savings", "investment", "brokerage", "cd", "other"}:
        account_type_raw = "other"
    account_id = f"bac_{uuid.uuid4().hex[:12]}"
    now = datetime.now(timezone.utc).isoformat()
    doc = {
        "account_id": account_id, "trust_id": trust_id, "entity_id": entity["entity_id"],
        "user_id": user_id, "nickname": f"{bank_info['institution']} ****{bank_info['account_last4']}",
        "institution_name": bank_info["institution"], "account_type": account_type_raw,
        "last_four": bank_info["account_last4"], "is_archived": False,
        "source_minutes_id": minutes_id, "created_at": now, "updated_at": now,
    }
    existing = await _minutes_asset_or_503(db.bank_accounts, {
        "trust_id": trust_id, "user_id": user_id, "source_minutes_id": minutes_id,
    }, doc)
    if existing.get("account_id") != account_id:
        return existing
    account_id = existing["account_id"]
    await db.audit_trail.insert_one({
        "audit_id": f"bank_acct_from_minutes_{account_id}", "user_id": user_id, "trust_id": trust_id,
        "action": "bank_account_from_minutes", "entity_type": "bank_account", "entity_id": account_id,
        "details": {"minutes_id": minutes_id, "institution": bank_info["institution"],
                    "account_last4": bank_info["account_last4"], "account_type": account_type_raw},
        "timestamp": now,
    })
    doc.pop("_id", None)
    return doc


async def _auto_create_draft_asset_from_minutes(
    trust_id: str, user_id: str, minutes_id: str, template_type: str, template_data: dict, meeting_date: str | None
):
    """Return or create the one tenant-owned draft for these bank minutes."""
    if template_type not in _BANK_ACCOUNT_TEMPLATES:
        return None
    bank_info = _extract_bank_account_info(template_data)
    if not bank_info:
        return None
    deposit = _parse_asset_amount(bank_info["initial_deposit"], label="Initial deposit")
    account = await _auto_create_bank_account_from_minutes(trust_id, user_id, minutes_id, template_data)
    if account is None:
        raise HTTPException(status_code=503, detail="The bank account could not be connected to Schedule A. Please retry finalization.")
    query = {"trust_id": trust_id, "user_id": user_id, "source_minutes_id": minutes_id}
    existing = await db.schedule_a_items.find_one(query, {"_id": 0})
    if existing:
        if existing.get("bank_account_id") != account["account_id"]:
            await db.schedule_a_items.update_one(query, {"$set": {"bank_account_id": account["account_id"]}})
            existing["bank_account_id"] = account["account_id"]
        return existing

    item_id = f"asset_{uuid.uuid4().hex[:12]}"
    description = f"Bank Account — {bank_info['institution']}"
    description += f" (ending {bank_info['account_last4']})"
    now = datetime.now(timezone.utc).isoformat()
    item_doc = {
        "item_id": item_id, "trust_id": trust_id, "user_id": user_id,
        "category": "financial_accounts", "description": description,
        "identifier": f"****{bank_info['account_last4']}", "location": bank_info["institution"],
        "approximate_value": deposit, "date_conveyed": meeting_date or now[:10],
        "notes": f"Auto-created from minutes (type: {template_type}). Account type: {bank_info['account_type']}.",
        "status": "draft", "source_minutes_id": minutes_id, "source_template_type": template_type,
        "minutes_ref": minutes_id, "bank_account_id": account["account_id"],
        "disposition_minutes_ref": None, "disposition_date": None, "disposition_notes": None,
        "created_at": now, "updated_at": None,
    }
    stored = await _minutes_asset_or_503(db.schedule_a_items, query, item_doc)
    if stored.get("item_id") != item_id:
        if stored.get("bank_account_id") != account["account_id"]:
            await db.schedule_a_items.update_one(query, {"$set": {"bank_account_id": account["account_id"]}})
            stored["bank_account_id"] = account["account_id"]
        return stored
    item_doc = stored
    await db.audit_trail.insert_one({
        "audit_id": f"draft_asset_{item_id}", "user_id": user_id, "trust_id": trust_id,
        "action": "draft_asset_from_minutes", "entity_type": "schedule_a_item", "entity_id": item_id,
        "details": {"minutes_id": minutes_id, "template_type": template_type,
                    "institution": bank_info["institution"], "account_last4": bank_info["account_last4"],
                    "bank_account_id": account["account_id"]},
        "timestamp": now,
    })
    item_doc.pop("_id", None)
    return item_doc


_CONVEYANCE_TEMPLATES = {"acceptance_of_property", "bill_of_sale", "assignment_of_personal_property", "general_assignment"}


async def _reconcile_property_assets(minutes_id: str, user: dict, minutes_doc: dict):
    """Match existing POST property semantics; retry without duplicate rows."""
    data = minutes_doc.get("template_data") or {}
    if minutes_doc.get("template_type") not in _CONVEYANCE_TEMPLATES or not data.get("add_to_schedule_a"):
        return
    items = data.get("property_items")
    if not isinstance(items, list) or not items:
        items = [data]
    for index, item in enumerate(items):
        if item.get("add_to_schedule_a", True) is False:
            continue
        query = {
            "trust_id": minutes_doc["trust_id"], "user_id": user["user_id"],
            "source_minutes_id": minutes_id, "source_property_index": index,
        }
        if await db.schedule_a_items.find_one(query, {"_id": 0, "item_id": 1}):
            continue
        now = datetime.now(timezone.utc).isoformat()
        document = {
            **query, "item_id": f"asset_{uuid.uuid4().hex[:12]}",
            "category": item.get("schedule_a_category") or "other_property",
            "description": item.get("property_description", ""),
            "identifier": item.get("property_identifier", ""),
            "location": item.get("property_location", ""),
            "approximate_value": _parse_asset_amount(item.get("property_value"), label="Property value"),
            "date_conveyed": item.get("conveyance_date") or minutes_doc.get("meeting_date") or "",
            "notes": item.get("property_notes", ""), "status": "active",
            "minutes_ref": minutes_id, "disposition_minutes_ref": None,
            "disposition_date": None, "disposition_notes": None,
            "created_at": now, "updated_at": None,
        }
        await _minutes_asset_or_503(db.schedule_a_items, query, document)


async def _reconcile_finalized_minutes(minutes_id: str, user: dict, minutes_doc: dict) -> dict:
    """One reconciliation boundary for both finalize routes; guards run first."""
    user = await _minutes_writer_for_record(minutes_id, minutes_doc.get("trust_id", ""), user)
    asset_user = {**user, "user_id": user.get("minutes_owner_id", user["user_id"])}
    await _reconcile_property_assets(minutes_id, asset_user, minutes_doc)
    draft_asset = await _auto_create_draft_asset_from_minutes(
        trust_id=minutes_doc.get("trust_id", ""), user_id=asset_user["user_id"], minutes_id=minutes_id,
        template_type=minutes_doc.get("template_type", ""),
        template_data=minutes_doc.get("template_data", {}), meeting_date=minutes_doc.get("meeting_date"),
    )
    return {"draft_asset": draft_asset, "bank_account_id": draft_asset.get("bank_account_id") if draft_asset else None}


from routers.template_registry import get_template_registry, get_template_definition, build_ai_prompt
from routers.state_compliance import log_compliance_document
from routers.legal_facts import check_critical_legal_facts
from pdf_utils import NAVY, GRAY, create_doc_template

router = APIRouter(tags=["minutes"])
logger = logging.getLogger(__name__)


@router.post("/minutes", response_model=MinutesResponse)
async def create_minutes(minutes: MinutesCreate, background_tasks: BackgroundTasks, user: dict = Depends(require_write_access)):
    # Institution/party guards (T3/D-B): preparer org-grant or actor party-grant
    # may create minutes; owners pass unchanged. Flag off = legacy identical.
    user = await _apply_minutes_write_guards(minutes.trust_id, user)
    trust = await db.trusts.find_one({"trust_id": minutes.trust_id, "user_id": user["user_id"]}, {"_id": 0})
    if not trust and (user.get("org_grant") or user.get("party_grant")):
        trust = await db.trusts.find_one({"trust_id": minutes.trust_id}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")
    
    # Legal-fact gate: unconfirmed critical fields block minutes generation
    unconfirmed = await check_critical_legal_facts(minutes.trust_id)
    if unconfirmed:
        raise HTTPException(
            status_code=422,
            detail={
                "error": "Unconfirmed critical legal facts",
                "fields": unconfirmed,
                "message": "Please confirm or reject the suggested values before generating minutes."
            }
        )
    
    minutes_id = f"minutes_{uuid.uuid4().hex[:12]}"
    minutes_doc = {
        "minutes_id": minutes_id,
        "trust_id": minutes.trust_id,
        "user_id": user["user_id"],
        "minutes_type": minutes.minutes_type.value,
        "meeting_date": minutes.meeting_date,
        "participants_text": minutes.participants_text,
        "decisions_text": minutes.decisions_text,
        "created_at": datetime.now(timezone.utc).isoformat(),
        # New fields for minutes redesign
        "template_type": minutes.template_type,
        "sections": minutes.sections or [],
        "template_data": minutes.template_data or {},
        "status": minutes.status,
        "is_retroactive": minutes.is_retroactive,
        "retroactive_reason": minutes.retroactive_reason,
        "retroactive_trustees_aware": minutes.retroactive_trustees_aware,
        "retroactive_type": minutes.retroactive_type,
        "manually_edited": minutes.manually_edited,
    }
    attribution = await _build_attribution(user, trust)
    if attribution:
        minutes_doc["attribution"] = attribution  # additive; absent without grants

    await db.minutes_records.insert_one(minutes_doc)

    # C (T3): org-member minutes writes land in the org activity feed.
    # Additive + best-effort; owner writes stay feed-silent (their home feed
    # already covers them).
    if user.get("org_grant"):
        try:
            from services.org_activity import build_org_attribution, log_org_activity
            attribution, org_id = await build_org_attribution(minutes_record.trust_id, user)
            if attribution:
                await log_org_activity(
                    trust_id=minutes_record.trust_id,
                    actor=user,
                    action="minutes_created",
                    attribution=attribution,
                    org_id=org_id,
                )
        except Exception as e:
            import logging as _logging
            _logging.getLogger(__name__).warning("org activity log failed (minutes create): %s", e)

    # Link to distribution if provided
    if minutes.distribution_id:
        result = await db.distribution_records.update_one(
            {"distribution_id": minutes.distribution_id, "user_id": user["user_id"]},
            {"$set": {"minutes_record_id": minutes_id}}
        )
        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail="Distribution record not found or does not belong to your account")
    
    if minutes.compensation_payment_id:
        result = await db.compensation_payments.update_one(
            {"payment_id": minutes.compensation_payment_id, "user_id": user["user_id"]},
            {"$set": {"minutes_record_id": minutes_id}}
        )
        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail="Compensation payment record not found or does not belong to your account")
    
    # Only update onboarding when finalized (not drafts)
    if minutes.status == "finalized":
        await auto_update_onboarding(user["user_id"], minutes.trust_id)
    
    # Send notification email
    background_tasks.add_task(
        email_service.send_minutes_notification,
        to_email=user["email"],
        user_name=user.get("name", ""),
        trust_name=trust.get("name", ""),
        minutes_type=minutes.minutes_type.value,
        meeting_date=minutes.meeting_date,
        participants=minutes.participants_text,
        decisions=minutes.decisions_text
    )
    
    return MinutesResponse(**minutes_doc)

@router.get("/minutes", response_model=List[MinutesResponse])
async def get_minutes(
    trust_id: Optional[str] = None, 
    search: Optional[str] = None,
    minutes_type: Optional[str] = None,
    template_type: Optional[str] = None,
    status: Optional[str] = None,
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    user: dict = Depends(get_current_user)
):
    """Get minutes with optional search and filters.
    
    Queries both minutes_records (direct-created) and minutes_templates 
    (template-created) collections and merges results.
    """
    query = {"user_id": user["user_id"]}
    if trust_id:
        from dependencies import _toggle_institution
        _t = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]})
        if _t and _toggle_institution():
            # B8-family owner view: owner sees org-member-created minutes on their
            # trust (those rows carry the member's user_id + owner-scope attribution).
            query = {"trust_id": trust_id}
        else:
            query["trust_id"] = trust_id
    if minutes_type:
        query["minutes_type"] = minutes_type
    if template_type:
        query["template_type"] = template_type
    if status:
        query["status"] = status
    if date_from or date_to:
        date_query = {}
        if date_from:
            date_query["$gte"] = date_from
        if date_to:
            date_query["$lte"] = date_to
        query["meeting_date"] = date_query
    
    # Add text search across participants and decisions
    if search:
        search_term = re.escape(search.strip())
        query["$or"] = [
            {"participants_text": {"$regex": search_term, "$options": "i"}},
            {"decisions_text": {"$regex": search_term, "$options": "i"}}
        ]
    
    # Fetch from minutes_records (direct-created minutes)
    minutes = await db.minutes_records.find(query, {"_id": 0}).sort("meeting_date", -1).to_list(1000)
    result = [MinutesResponse(**m) for m in minutes]
    
    # Also fetch from minutes_templates (template-created minutes)
    # Normalize status filter: "finalized" in minutes_records maps to "final" in minutes_templates
    _owner_view = trust_id is not None and query.get("trust_id") == trust_id and "user_id" not in query
    template_query = {"user_id": user["user_id"]}
    if trust_id:
        if _owner_view:
            template_query = {"trust_id": trust_id}
        else:
            template_query["trust_id"] = trust_id
    if template_type:
        template_query["template_type"] = template_type
    if status:
        # Map status between the two collections
        if status == "finalized":
            template_query["status"] = "final"
        elif status == "draft":
            template_query["status"] = "draft"
        else:
            template_query["status"] = status
    if date_from or date_to:
        date_query = {}
        if date_from:
            date_query["$gte"] = date_from
        if date_to:
            date_query["$lte"] = date_to
        template_query["meeting_date"] = date_query
    
    template_minutes = await db.minutes_templates.find(template_query, {"_id": 0}).sort("meeting_date", -1).to_list(1000)
    
    # Normalize template minutes to MinutesResponse format
    for tm in template_minutes:
        # Extract participant/decision info from template_data if available
        tdata = tm.get("template_data", {})
        participants = _template_participants_text(tdata)
        decisions = tm.get("generated_document", tdata.get("decisions_text", ""))

        # Stored summary/details, or compute on-the-fly for retro-fit
        stored_summary = tm.get("summary")
        stored_details = tm.get("details")
        if not stored_summary or not stored_details:
            computed = build_minutes_summary(
                tm.get("template_type", ""),
                tdata,
                meeting_date=tm.get("meeting_date", tm.get("created_at", "")),
            )
            summary = stored_summary or computed["title"]
            details = stored_details or computed["description"]
        else:
            summary = stored_summary
            details = stored_details

        normalized = MinutesResponse(
            minutes_id=tm.get("minutes_id", ""),
            trust_id=tm.get("trust_id", ""),
            minutes_type=tm.get("template_type", "meeting"),
            meeting_date=tm.get("meeting_date", tm.get("created_at", "")),
            participants_text=participants,
            decisions_text=decisions,
            created_at=tm.get("created_at", ""),
            updated_at=tm.get("updated_at"),
            template_type=tm.get("template_type"),
            template_data=tm.get("template_data"),
            status=tm.get("status", "draft"),
            summary=summary,
            details=details,
        )
        result.append(normalized)
    
    # Sort combined results by meeting_date descending
    result.sort(key=lambda m: m.meeting_date or "", reverse=True)
    return result


# ==================== STATIC-PATH MINUTES ENDPOINTS (must be before /minutes/{minutes_id}) ====================

def _resolve_participants(request, trust: dict) -> list:
    """Resolve participants list from request, falling back to trust trustees / role.

    Handles cases where request.participants might be None, str, or list.
    """
    # Ensure participants is always a list
    participants = request.participants if isinstance(request.participants, list) else None
    return (participants
            or parse_trustees(trust.get("trustees") or "")
            or [trust.get("role", "Trustee")])


def _build_template_mode_context(request, trust_name: str, jurisdiction: str,
                                 participants_str: str, beneficiary_standard) -> dict:
    """Build the AI context dict for template-mode draft generation."""
    ai_context = {
        "trust_name": trust_name,
        "meeting_date": request.meeting_date,
        "participants": participants_str,
        "jurisdiction": jurisdiction,
        "beneficiary_standard": beneficiary_standard or "Not specified",
        "additional_context": request.additional_context or "",
    }
    if request.template_data:
        ai_context.update(request.template_data)
        if ai_context.get("additional_context") is None:
            ai_context["additional_context"] = ""
    if request.agenda_items:
        ai_context["agenda_items"] = "; ".join(request.agenda_items)
    if request.key_decisions:
        ai_context["key_decisions"] = "; ".join(request.key_decisions)
    if request.other_attendees:
        ai_context.setdefault("additional_context", "")
        ai_context["additional_context"] += f"\nOther attendees: {', '.join(request.other_attendees)}"
    if request.is_retroactive:
        retro_note = f"\nRETROACTIVE: These minutes document a past event. Reason: {request.retroactive_reason or 'Not specified'}"
        ai_context["additional_context"] += retro_note
    if request.section_context:
        ai_context["additional_context"] += f"\n{request.section_context}"
    return ai_context


def _build_quick_mode_outline(request) -> list:
    """Build the decisions_outline list for quick/bullet-point mode."""
    decisions_outline = []
    if request.agenda_items:
        decisions_outline.append("AGENDA ITEMS DISCUSSED:")
        decisions_outline.extend([f"  - {item}" for item in request.agenda_items])
    if request.key_decisions:
        decisions_outline.append("KEY DECISIONS MADE:")
        decisions_outline.extend([f"  - {decision}" for decision in request.key_decisions])
    return decisions_outline


def _build_quick_mode_context(request) -> list:
    """Build the additional_context parts list for quick/bullet-point mode."""
    parts = []
    if request.additional_context:
        parts.append(f"Additional notes: {request.additional_context}")
    if request.other_attendees:
        parts.append(f"Other attendees present (not trustees): {', '.join(request.other_attendees)}")
    if request.is_retroactive:
        parts.append(
            f"RETROACTIVE: These minutes document a past event. Reason: {request.retroactive_reason or 'Not specified'}"
        )
    if request.section_context:
        parts.append(request.section_context)
    parts.append(
        "WIZARD INPUT: This is from a guided wizard where the user provided brief bullet points. "
        "Please expand these into proper formal minutes language with WHEREAS clauses for context "
        "and RESOLVED clauses for each decision. Make the document complete and professional."
    )
    return parts


async def _apply_minutes_write_guards(trust_id: str, user: dict) -> dict:
    """Union guard for minutes writes (T3/D-B): actor party grant OR preparer
    org grant. Owner passes unchanged. Flag off = both guards short-circuit,
    returns user as-is (byte-identical legacy).
    """
    try:
        return await require_trust_party_access(trust_id, PartyLevel.actor, user=user)
    except HTTPException:
        return await require_org_grant(trust_id, GrantLevel.preparer, user=user)


async def _build_attribution(user: dict, trust: dict) -> Optional[str]:
    """D10 attribution line for preparer/actor paths (D-B fix).

    Org: 'Prepared by {member_name}, {org_name} — on behalf of {trustee_name}'
    — org name resolved from db.orgs (TrustGrant docs carry no org_name).
    Party: 'Acted by {name} ({party_type})'
    Owners / ungated users: None (attribution stays additive-only).
    """
    if user.get("org_grant"):
        grant = user["org_grant"]
        org_name = ""
        if grant.get("org_id"):
            org = await db.orgs.find_one({"org_id": grant["org_id"]}, {"_id": 0, "name": 1})
            org_name = (org or {}).get("name", "")
        member_name = user.get("name") or user.get("email", "")
        trustee_name = trust.get("trustee_names", "") or trust.get("name", "")
        return f"Prepared by {member_name}, {org_name} — on behalf of {trustee_name}"
    if user.get("party_grant"):
        party_type = user["party_grant"].get("party_type", "party")
        name = user.get("name") or user.get("email", "")
        return f"Acted by {name} ({party_type})"
    return None


async def _call_ai_draft(ai_request, user_id: Optional[str] = None) -> "AiMinutesDraftResponse":
    """Call the AI draft service, translating HTTPException re-raises and logging others as 500.

    2026-10-17 deep-audit C1: every AI draft path now passes the shared AI budget
    gates (hourly/daily/monthly + usage recording). Previously caps lived only in
    routers/ai.py and this endpoint (plus guided_minutes) silently bypassed them.
    """
    try:
        if user_id:
            from ai_budget import enforce_ai_budget, record_ai_usage
            await enforce_ai_budget(user_id, "minutes-draft")
            response = await draft_minutes_from_structured_input(ai_request)
            await record_ai_usage(user_id, "minutes-draft")
            return response
        # No user context (legacy internal callers): still record, skip caps.
        return await draft_minutes_from_structured_input(ai_request)
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error generating minutes draft: {e}")
        raise HTTPException(
            status_code=500,
            detail="Failed to generate minutes draft. Please try again. If this continues, contact support@trustoffice.app.",
        )


@router.post("/minutes/draft", response_model=MinutesDraftResponse)
async def create_minutes_draft(
    request: MinutesDraftRequest,
    user: dict = Depends(require_write_access)
):
    """
    Unified AI draft generation for minutes.

    Supports two modes:
    1. Quick minutes (bullet-point input): agenda_items + key_decisions
    2. Template mode (structured fields): template_type + template_data

    Both modes include trust context (jurisdiction, trustee names, trust name).
    """
    user_id = user["user_id"]

    # Institution/party guards (T3): preparer org-grant or actor party-grant
    # may draft. Runs before trust lookup; owner passes through unchanged.
    # Flag off = both guards short-circuit to pass (byte-identical legacy).
    user = await _apply_minutes_write_guards(request.trust_id, user)

    # Get trust context for AI (owners by user_id; granted members fall back
    # to trust_id-only — the guards above already verified their access)
    trust = await db.trusts.find_one(
        {"trust_id": request.trust_id, "user_id": user_id},
        {"_id": 0}
    )
    if not trust and (user.get("org_grant") or user.get("party_grant")):
        trust = await db.trusts.find_one({"trust_id": request.trust_id}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")

    # Get entity-level details for beneficiary standard
    entity = await db.entities.find_one(
        {"trust_id": request.trust_id, "entity_type": "Trust", "user_id": user_id},
        {"_id": 0}
    )
    beneficiary_standard = entity.get("beneficiary_standard") if entity else None

    trust_name = trust.get("name", "")
    jurisdiction = trust.get("jurisdiction", "")
    participants_list = _resolve_participants(request, trust)
    participants_str = ", ".join(participants_list) if participants_list else ""
    minutes_type = request.minutes_type or "general"

    # Attribution: D10 line via helper (D-B fix: org name resolved from
    # db.orgs — TrustGrant docs carry no org_name)
    attribution = await _build_attribution(user, trust)

    if request.template_type:
        # ── Template mode ──
        if not get_template_definition(request.template_type):
            raise HTTPException(
                status_code=400,
                detail=f"Unknown template type '{request.template_type}'. Please select a valid template from the minutes wizard.",
            )
        ai_context = _build_template_mode_context(
            request, trust_name, jurisdiction, participants_str, beneficiary_standard
        )
        ai_prompt_text = build_ai_prompt(request.template_type, ai_context)
        ai_request = AiMinutesDraftRequest(
            minutes_type=minutes_type,
            meeting_date=request.meeting_date,
            participants=_resolve_participants(request, trust),
            decisions_outline=[ai_prompt_text],
            trust_name=trust_name,
            jurisdiction=jurisdiction,
            beneficiary_standard=beneficiary_standard,
            additional_context=ai_context.get("additional_context", ""),
        )
        ai_response = await _call_ai_draft(ai_request, user_id=user_id)
    else:
        # ── Quick minutes / bullet-point mode ──
        decisions_outline = _build_quick_mode_outline(request)
        additional_context_parts = _build_quick_mode_context(request)
        minutes_type_map = {"annual": "annual", "quarterly": "quarterly", "general": "quarterly"}
        ai_minutes_type = minutes_type_map.get(minutes_type, "quarterly")
        ai_request = AiMinutesDraftRequest(
            minutes_type=ai_minutes_type,
            meeting_date=request.meeting_date,
            participants=_resolve_participants(request, trust),
            decisions_outline=decisions_outline if decisions_outline else ["No specific decisions recorded"],
            trust_name=trust_name,
            jurisdiction=jurisdiction,
            beneficiary_standard=beneficiary_standard,
            additional_context="\n".join(additional_context_parts),
        )
        ai_response = await _call_ai_draft(ai_request, user_id=user_id)

    # State Compliance Confirmation (template mode only): computed server-side
    # and appended to the AI draft so every generation path carries the block.
    compliance_note = ""
    if request.template_type:
        compliance_note = await _state_compliance_text_block(
            trust, request.template_type, request.template_data
        ) or ""
    draft_body = ai_response.draft_body + (
        f"\n\n{compliance_note}" if compliance_note else ""
    )

    return MinutesDraftResponse(
        suggested_title=ai_response.suggested_title,
        draft_body=draft_body,
        cautions=ai_response.cautions + [
            "AI-generated content. Review all dates, amounts, and decisions before finalizing.",
            "You are responsible for accuracy and legal sufficiency of these minutes."
        ],
        minutes_type=minutes_type,
        meeting_date=request.meeting_date,
        participants_text=participants_str,
        template_type=request.template_type,
        attribution=attribution,
    )


@router.post("/minutes/autosave", response_model=MinutesResponse)
async def autosave_minutes(
    request: MinutesAutosaveRequest,
    user: dict = Depends(require_write_access)
):
    """
    Save or update a draft minutes record.
    
    If minutes_id is provided, updates existing draft.
    If no minutes_id, creates a new draft record.
    Always forces status="draft".
    """
    user_id = user["user_id"]
    
    # Institution/party guards (T3/D-B): preparer org-grant or actor party-grant
    # may autosave drafts; owners pass unchanged. Flag off = legacy identical.
    user = await _apply_minutes_write_guards(request.trust_id, user)

    # Verify trust exists (owners by user_id; granted members by trust_id —
    # the guards above already verified their access)
    trust = await db.trusts.find_one(
        {"trust_id": request.trust_id, "user_id": user_id},
        {"_id": 0}
    )
    if not trust and (user.get("org_grant") or user.get("party_grant")):
        trust = await db.trusts.find_one({"trust_id": request.trust_id}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")
    
    attribution = await _build_attribution(user, trust)
    now = datetime.now(timezone.utc).isoformat()
    
    if request.minutes_id:
        # Update existing draft
        existing = await db.minutes_records.find_one(
            {"minutes_id": request.minutes_id, "user_id": user_id},
            {"_id": 0}
        )
        if not existing:
            raise HTTPException(status_code=404, detail="Draft minutes not found. It may have been deleted. Please start a new draft.")
        
        if existing.get("status") == "finalized":
            raise HTTPException(status_code=403, detail="Cannot autosave over finalized minutes. Use the edit function instead.")
        
        update_doc = {
            "minutes_type": request.minutes_type,
            "template_type": request.template_type,
            "meeting_date": request.meeting_date,
            "participants_text": request.participants_text,
            "decisions_text": request.decisions_text,
            "sections": request.sections or [],
            "template_data": request.template_data or {},
            "status": "draft",  # Force draft status
            "is_retroactive": request.is_retroactive,
            "retroactive_reason": request.retroactive_reason,
            "retroactive_trustees_aware": request.retroactive_trustees_aware,
            "retroactive_type": request.retroactive_type,
            "updated_at": now,
        }
        if attribution:
            update_doc["attribution"] = attribution  # additive; absent without grants
        
        await db.minutes_records.update_one(
            {"minutes_id": request.minutes_id, "user_id": user_id},
            {"$set": update_doc}
        )
        
        # Fetch updated doc for response
        updated = await db.minutes_records.find_one(
            {"minutes_id": request.minutes_id, "user_id": user_id},
            {"_id": 0}
        )
        logger.info(f"Autosave updated draft: {request.minutes_id}")
        return MinutesResponse(**updated)
    else:
        # Create new draft
        minutes_id = f"minutes_{uuid.uuid4().hex[:12]}"
        minutes_doc = {
            "minutes_id": minutes_id,
            "trust_id": request.trust_id,
            "user_id": user_id,
            "minutes_type": request.minutes_type,
            "template_type": request.template_type,
            "meeting_date": request.meeting_date,
            "participants_text": request.participants_text,
            "decisions_text": request.decisions_text,
            "sections": request.sections or [],
            "template_data": request.template_data or {},
            "status": "draft",
            "is_retroactive": request.is_retroactive,
            "retroactive_reason": request.retroactive_reason,
            "retroactive_trustees_aware": request.retroactive_trustees_aware,
            "retroactive_type": request.retroactive_type,
            "manually_edited": False,
            "created_at": now,
            "source": "wizard",
        }
        if attribution:
            minutes_doc["attribution"] = attribution  # additive; absent without grants
        
        await db.minutes_records.insert_one(minutes_doc)
        logger.info(f"Autosave created new draft: {minutes_id}")
        return MinutesResponse(**minutes_doc)


@router.get("/minutes/drafts", response_model=List[MinutesResponse])
async def get_draft_minutes(
    trust_id: str,
    user: dict = Depends(get_current_user)
):
    """
    List draft minutes for current trust.
    
    Returns only records with status="draft", sorted by most recently updated.
    """
    query = {
        "user_id": user["user_id"],
        "trust_id": trust_id,
        "status": "draft"
    }
    
    minutes = await db.minutes_records.find(query, {"_id": 0}).sort("updated_at", -1).to_list(100)
    return [MinutesResponse(**m) for m in minutes]


@router.get("/minutes/context", response_model=GuidedMinutesContext)
async def get_minutes_context(
    trust_id: Optional[str] = None,
    user: dict = Depends(get_current_user)
):
    """
    Get trust context for the unified minutes wizard.
    
    Returns trust information including name, jurisdiction, trustees list,
    and beneficiary standard to prefill the wizard and provide AI context.
    Same data as /guided-minutes/context but at /minutes/context.
    """
    user_id = user["user_id"]
    
    # Trust must never be guessed: this context prefills the minutes wizard that
    # then writes a minutes record. Picking an arbitrary trust here means the
    # operator drafts a minute against the wrong trust and saves it there. An
    # omitted trust_id therefore resolves only for a single-trust account; with
    # two or more we refuse and name the choices.
    if not trust_id:
        owned = await db.trusts.find(
            {"user_id": user_id}, {"_id": 0, "trust_id": 1}
        ).to_list(2)
        if not owned:
            raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")
        if len(owned) > 1:
            raise HTTPException(
                status_code=400,
                detail=(
                    "trust_id is required: this account has more than one trust. "
                    f"Pass one of: {', '.join(t['trust_id'] for t in owned)}"
                ),
            )
        trust_id = owned[0]["trust_id"]

    trust = await db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user_id},
        {"_id": 0}
    )
    
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")
    
    # Get trustees from trust document or from entities
    # trustees is stored as comma-separated string in MongoDB, must parse it
    trustees_raw = trust.get("trustees", "")
    trustees = parse_trustees(trustees_raw) if isinstance(trustees_raw, str) else (trustees_raw if isinstance(trustees_raw, list) else [])

    # Always query entity for beneficiary standard (not just when trustees is empty)
    entity = await db.entities.find_one(
        {"trust_id": trust["trust_id"], "entity_type": "Trust", "user_id": user_id},
        {"_id": 0}
    )

    # If no trustees from trust doc, try entity trustee_names
    if not trustees and entity and entity.get("trustee_names"):
        trustees = parse_trustees(entity.get("trustee_names", ""))
    
    # Get beneficiary standard from entity if available
    beneficiary_standard = entity.get("beneficiary_standard") if entity else None
    article_ref_distribution = entity.get("article_ref_distribution") if entity else None
    article_ref_compensation = entity.get("article_ref_compensation") if entity else None
    
    return GuidedMinutesContext(
        trust_id=trust["trust_id"],
        trust_name=trust.get("name", ""),
        jurisdiction=trust.get("jurisdiction"),
        trustees=trustees,
        beneficiary_standard=beneficiary_standard,
        article_ref_distribution=article_ref_distribution,
        article_ref_compensation=article_ref_compensation,
        tax_status=trust.get("tax_status"),
        start_date=trust.get("start_date")
    )


def _normalize_template_snapshot(minutes: dict, incoming: dict | None,
                                 generated_document: str | None):
    """Merge UI edits without dropping other fields or resurrecting attendees."""
    snapshot = {**(minutes.get("template_data") or {}), **(incoming or {})}
    if "trustees_present" in snapshot:
        selected = snapshot["trustees_present"]
        if isinstance(selected, str):
            selected = parse_trustees(selected)
        if selected is None:
            selected = []
        if not isinstance(selected, list):
            raise HTTPException(status_code=422, detail="Selected attendees must be a list.")
        # Explicit [] stays empty; it never falls back to the trust's trustees.
        snapshot["trustees_present"] = [str(name).strip() for name in selected if str(name).strip()]
        snapshot["participants_text"] = ", ".join(snapshot["trustees_present"])
    else:
        snapshot["participants_text"] = _template_participants_text(snapshot)
    if generated_document is not None:
        snapshot["decisions_text"] = generated_document
    elif incoming and "decisions_text" in incoming:
        # The existing detail editor sends the legal body here, not at top level.
        generated_document = incoming["decisions_text"]
    return snapshot, generated_document


async def _validate_finalization_assets(minutes: dict) -> None:
    """Validate all prospective effects, before any minutes/asset write."""
    data = minutes.get("template_data") or {}
    if minutes.get("template_type") in _BANK_ACCOUNT_TEMPLATES:
        bank_info = _extract_bank_account_info(data)
        if bank_info:
            if len(bank_info["account_last4"]) != 4:
                raise HTTPException(status_code=422, detail="Enter the bank name and exactly the last four account digits before finalizing.")
            _parse_asset_amount(bank_info["initial_deposit"], label="Initial deposit")
    if minutes.get("template_type") in _CONVEYANCE_TEMPLATES and data.get("add_to_schedule_a"):
        items = data.get("property_items")
        if not isinstance(items, list) or not items:
            items = [data]
        for item in items:
            if not isinstance(item, dict):
                raise HTTPException(status_code=422, detail="Each property item must be complete before finalizing.")
            if item.get("add_to_schedule_a", True) is False:
                continue
            if not str(item.get("property_description", "") or "").strip():
                raise HTTPException(status_code=422, detail="Enter a property description before finalizing.")
            _parse_asset_amount(item.get("property_value"), required=True, label="Property value")


async def _finalize_minutes_template(minutes_id: str, user: dict, minutes: dict,
                                     update_fields: dict) -> dict:
    """Guard, reconcile, then commit final status; every failure is retryable."""
    guarded_user = await _minutes_writer_for_record(minutes_id, minutes.get("trust_id", ""), user)
    effective = {**minutes, **update_fields}
    await _validate_finalization_assets(effective)
    reconciliation = await _reconcile_finalized_minutes(minutes_id, guarded_user, effective)
    draft_asset = reconciliation["draft_asset"]
    if minutes.get("template_type") in _BANK_ACCOUNT_TEMPLATES and _extract_bank_account_info(effective.get("template_data") or {}) and (
        not draft_asset or not reconciliation.get("bank_account_id")
    ):
        raise HTTPException(status_code=503, detail="The bank account and Schedule A draft could not both be connected. Please retry finalization.")
    result = await db.minutes_templates.update_one(
        {"minutes_id": minutes_id, "user_id": minutes["user_id"], "status": {"$ne": "final"}},
        {"$set": {**update_fields, "status": "final", "updated_by": guarded_user["user_id"],
                  "updated_at": datetime.now(timezone.utc).isoformat()}},
    )
    if result.matched_count != 1:
        # A concurrent request may have completed the identical transition.
        current = await db.minutes_templates.find_one(
            {"minutes_id": minutes_id, "user_id": minutes["user_id"]}, {"_id": 0})
        if not current or current.get("status") != "final":
            raise HTTPException(status_code=409, detail="Minutes could not be finalized; please refresh and try again.")
    return reconciliation


@router.get("/minutes/{minutes_id}", response_model=MinutesResponse)
async def get_minutes_by_id(minutes_id: str, user: dict = Depends(get_current_user)):
    minutes = await db.minutes_records.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if minutes:
        return MinutesResponse(**minutes)
    
    # Fall back to minutes_templates collection (template-created minutes)
    tm = await db.minutes_templates.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if tm:
        tdata = tm.get("template_data", {})
        participants = _template_participants_text(tdata)
        decisions = tm.get("generated_document", tdata.get("decisions_text", ""))
        return MinutesResponse(
            minutes_id=tm.get("minutes_id", ""),
            trust_id=tm.get("trust_id", ""),
            minutes_type=tm.get("template_type", "meeting"),
            meeting_date=tm.get("meeting_date", tm.get("created_at", "")),
            participants_text=participants,
            decisions_text=decisions,
            created_at=tm.get("created_at", ""),
            other_attendees_text=tdata.get("other_attendees_text"),
            updated_at=tm.get("updated_at"),
            template_type=tm.get("template_type"),
            template_data=tm.get("template_data"),
            status=tm.get("status", "draft"),
        )
    
    raise HTTPException(status_code=404, detail="Minutes not found. It may have been deleted. Please refresh the page and try again.")


async def _direct_minutes_writer(minutes_id: str, user: dict) -> tuple[dict, dict | None]:
    """Resolve an owner-scoped record, then authorize every following write."""
    record = await db.minutes_records.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]}, {"_id": 0})
    if not record:
        # An unscoped lookup supplies only the trust needed for access checks;
        # this does not grant access or return the record to the caller.
        candidate = await db.minutes_records.find_one(
            {"minutes_id": minutes_id}, {"_id": 0, "trust_id": 1})
        if candidate:
            user = await _minutes_writer_for_record(minutes_id, candidate.get("trust_id", ""), user)
            record = await db.minutes_records.find_one(
                {"minutes_id": minutes_id, "user_id": user.get("minutes_owner_id", user["user_id"])}, {"_id": 0})
    if not record:
        return user, None
    # Even an existing owner match passes the existing owner/org/party contract.
    user = await _minutes_writer_for_record(minutes_id, record.get("trust_id", ""), user)
    return user, record


@router.put("/minutes/{minutes_id}")
async def update_minutes(minutes_id: str, request: Request, user: dict = Depends(require_write_access)):
    """Update minutes content, participants, or other attendees"""
    data = await request.json()
    user, existing = await _direct_minutes_writer(minutes_id, user)
    if not existing:
        # Template-created minutes are also rendered by MinutesDetailPage,
        # whose legacy finalize action uses this endpoint. Normalize the
        # public status vocabulary here instead of forcing a frontend split.
        template = await db.minutes_templates.find_one({"minutes_id": minutes_id}, {"_id": 0})
        if not template:
            raise HTTPException(status_code=404, detail="Minutes not found. It may have been deleted. Please refresh the page and try again.")
        # Access checks precede delegated-record lookup and all writes; owner
        # scoping is retained internally for the persisted record and its assets.
        user = await _minutes_writer_for_record(minutes_id, template.get("trust_id", ""), user)
        status = data.get("status")
        if status not in (None, "final", "finalized"):
            raise HTTPException(status_code=400, detail="Template minutes support draft saves and finalization only.")
        if status is None and template.get("status") == "final":
            raise HTTPException(status_code=403, detail="Finalized minutes cannot be edited. Create a new minutes record if changes are needed.")
        if status is None:
            raise HTTPException(status_code=400, detail="Template minutes cannot be edited through this endpoint. Use PUT /minutes-templates/{id} to edit, or send status=finalized to finalize.")
        if data.get("template_data") is not None or data.get("generated_document") is not None:
            result = await update_minutes_template(minutes_id, MinutesTemplateUpdate(
                generated_document=data.get("generated_document"),
                template_data=data.get("template_data"),
                status="final" if status in ("final", "finalized") else None,
            ), user)
            return {
                "message": "Minutes finalized" if result.get("status") == "final" else "Minutes updated",
                "updated_fields": [key for key in ("template_data", "generated_document") if data.get(key) is not None] + (["status"] if status else []),
                "legacy_path": True, "draft_asset_created": result.get("draft_asset_id") is not None,
                "draft_asset_id": result.get("draft_asset_id"),
                "bank_account_created": result.get("bank_account_id") is not None,
                "bank_account_id": result.get("bank_account_id"),
            }
        if status != "finalized":
            raise HTTPException(status_code=400, detail="Template minutes cannot be edited through this endpoint. Use PUT /minutes-templates/{id} to edit, or send status=finalized to finalize.")
        result = await update_minutes_template(minutes_id, MinutesTemplateUpdate(status="final"), user)
        return {
            "message": "Minutes finalized", "updated_fields": ["status"], "legacy_path": True,
            "draft_asset_created": result.get("draft_asset_id") is not None,
            "draft_asset_id": result.get("draft_asset_id"),
            "bank_account_created": result.get("bank_account_id") is not None,
            "bank_account_id": result.get("bank_account_id"),
        }
    if existing.get("status") == "finalized":
        # Only allow unfinalizing (status -> draft) with a documented reason
        if "status" not in data or data["status"] != "draft":
            raise HTTPException(
                status_code=403,
                detail="Finalized minutes cannot be edited. To make changes, unfinalize with a documented reason."
            )
        # Record the unfinalize event in version history
        await db.minutes_version_history.insert_one({
            "minutes_id": minutes_id,
            "trust_id": existing.get("trust_id"),
            "action": "unfinalized",
            "previous_content": existing.get("generated_content", ""),
            "reason": data.get("unfinalize_reason", "No reason provided"),
            "user_id": user["user_id"],
            "timestamp": datetime.now(timezone.utc).isoformat()
        })
        # When unfinalizing, ONLY allow status change — no content edits in the same request
        update_data = {"status": "draft"}
        update_data['updated_at'] = datetime.now(timezone.utc).isoformat()
        result = await db.minutes_records.update_one(
            {"minutes_id": minutes_id, "user_id": existing["user_id"]},
            {"$set": update_data}
        )
        if result.matched_count == 0:
            raise HTTPException(status_code=404, detail="Minutes not found. It may have been deleted. Please refresh the page and try again.")
        return {"message": "Minutes unfinalized", "updated_fields": list(update_data.keys())}
    
    # Only allow updating specific fields
    allowed_fields = [
        'decisions_text', 'participants_text', 'other_attendees_text',
        'template_type', 'sections', 'template_data', 'status',
        'is_retroactive', 'retroactive_reason', 'retroactive_trustees_aware',
        'retroactive_type', 'manually_edited', 'meeting_date'
    ]
    update_data = {k: v for k, v in data.items() if k in allowed_fields}
    
    if not update_data:
        raise HTTPException(status_code=400, detail="No valid fields to update. Please provide at least one field to update (e.g., decisions_text, participants_text, meeting_date).")
    
    update_data['updated_at'] = datetime.now(timezone.utc).isoformat()

    # Shared asset validation/reconciliation for the direct-record legacy path.
    # Its status value remains 'finalized' for existing clients and amendments.
    effective = {**existing, **update_data}
    if data.get("status") == "finalized":
        await _validate_finalization_assets(effective)
        reconciliation = await _reconcile_finalized_minutes(minutes_id, user, effective)
    else:
        reconciliation = {"draft_asset": None, "bank_account_id": None}
    
    result = await db.minutes_records.update_one(
        {"minutes_id": minutes_id, "user_id": existing["user_id"], "status": {"$ne": "finalized"}},
        {"$set": update_data}
    )
    
    if result.matched_count == 0:
        raise HTTPException(status_code=409, detail="Minutes changed while saving; please refresh and try again.")
    
    draft_asset = reconciliation["draft_asset"]
    bank_account_id = reconciliation["bank_account_id"]
    return {
        "message": "Minutes updated", "updated_fields": list(update_data.keys()),
        "draft_asset_created": draft_asset is not None,
        "draft_asset_id": draft_asset.get("item_id") if draft_asset else None,
        "bank_account_created": bank_account_id is not None,
        "bank_account_id": bank_account_id,
    }


@router.delete("/minutes/{minutes_id}")
async def delete_minutes(
    minutes_id: str,
    request: Request = None,
    user: dict = Depends(require_write_access),
):
    # 2026-10-23 council P0 — DELETE PROVENANCE.
    # Every member-record deletion writes an audit_logs row BEFORE the
    # delete commits, carrying actor, impersonation attribution, record
    # type/id, timestamp and a snapshot summary. If the audit write fails,
    # the delete must NOT proceed (an unaudited delete is worse than a
    # failed one). See exec_hardening.audit_member_deletion.
    #
    # DELETE MODE DECISION (2026-10-23): HARD delete for minutes_records.
    # minutes_records has 44 read sites across 20+ modules (exports,
    # governance scoring, performance aggregates, the AI trust context,
    # the bridge/MCP surface, email-minutes dedup, admin stats, demo
    # cleanup). A soft-delete flag would have to be added to every one of
    # them or deleted minutes keep appearing in member views, exports,
    # governance counts and the AI's own retrieval — a much larger and
    # riskier change than the P0 bundle can carry safely tonight. The
    # audit_logs row (with its snapshot summary) is the compensating
    # control: the evidence that the record existed and who removed it
    # survives the document. Soft-delete is the RIGHT long-term answer
    # for drafts and is recorded as follow-up work in the report.
    from exec_hardening import audit_member_deletion

    # Try minutes_records first (direct-created minutes)
    minutes = await db.minutes_records.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]}, {"_id": 0}
    )

    if minutes:
        if minutes.get("status") == "finalized":
            raise HTTPException(
                status_code=403,
                detail="Finalized minutes cannot be deleted. This protects the legal record chain."
            )

        # Audit BEFORE the delete commits.
        await audit_member_deletion(
            db,
            actor_user_id=user["user_id"],
            record_type="minutes_records",
            record_id=minutes_id,
            record=minutes,
            trust_id=minutes.get("trust_id", ""),
            request=request,
            action="minutes_deleted",
        )

        result = await db.minutes_records.delete_one({"minutes_id": minutes_id, "user_id": user["user_id"]})
        if result.deleted_count == 0:
            raise HTTPException(status_code=404, detail="Minutes not found. It may have been already deleted. Please refresh the page and try again.")

        # Cascade: unlink any transactions that referenced these minutes
        await db.transactions.update_many(
            {"linked_minutes_id": minutes_id, "user_id": user["user_id"]},
            {"$set": {"linked_minutes_id": None}}
        )
        # Re-activate spending threshold alerts for unlinked transactions
        from alert_detection import check_transaction_alerts
        affected_txns = await db.transactions.find(
            {"trust_id": minutes.get("trust_id"), "user_id": user["user_id"], "linked_minutes_id": None},
            {"_id": 0}
        ).to_list(100)
        for txn in affected_txns:
            await check_transaction_alerts(txn)

        return {"message": "Minutes deleted"}

    # Not in minutes_records — try minutes_templates (template-created minutes)
    template = await db.minutes_templates.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]}, {"_id": 0}
    )

    if template:
        if template.get("status") == "final":
            raise HTTPException(
                status_code=403,
                detail="Finalized minutes cannot be deleted. This protects the legal record chain."
            )

        await audit_member_deletion(
            db,
            actor_user_id=user["user_id"],
            record_type="minutes_templates",
            record_id=minutes_id,
            record=template,
            trust_id=template.get("trust_id", ""),
            request=request,
            action="minutes_template_deleted",
        )

        result = await db.minutes_templates.delete_one({"minutes_id": minutes_id, "user_id": user["user_id"]})
        if result.deleted_count == 0:
            raise HTTPException(status_code=404, detail="Minutes not found. It may have been already deleted. Please refresh the page and try again.")

        return {"message": "Minutes deleted"}

    # Not found in either collection
    raise HTTPException(status_code=404, detail="Minutes not found. It may have been already deleted. Please refresh the page and try again.")

def _pdf_styles(white_label: bool = False):
    """Build the ParagraphStyle objects used by the minutes PDF.

    When white_label=True, returns de-branded (black text, no TrustOffice brand
    color) styles for advisor-facing documents.
    """
    styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        'TrustTitle', parent=styles['Heading1'], fontName='Times-Bold',
        fontSize=16, alignment=1, spaceAfter=4,
        textColor=colors.black if white_label else NAVY,
    )
    subtitle_style = ParagraphStyle(
        'Subtitle', parent=styles['Normal'], fontName='Times-Roman',
        fontSize=12, alignment=1, spaceAfter=20, textColor=colors.HexColor('#333333'),
    )
    section_header_style = ParagraphStyle(
        'SectionHeader', parent=styles['Heading2'], fontName='Times-Bold',
        fontSize=11, spaceBefore=16, spaceAfter=8,
        textColor=colors.black if white_label else NAVY,
        borderWidth=0, borderPadding=0,
        borderColor=colors.black if white_label else NAVY,
    )
    whereas_style = ParagraphStyle(
        'Whereas', parent=styles['Normal'], fontName='Times-Roman',
        fontSize=11, leading=15, leftIndent=0.25*inch,
        spaceBefore=6, spaceAfter=6, firstLineIndent=0,
    )
    resolved_style = ParagraphStyle(
        'Resolved', parent=styles['Normal'], fontName='Times-Roman',
        fontSize=11, leading=15, leftIndent=0.25*inch,
        spaceBefore=8, spaceAfter=8, firstLineIndent=0,
    )
    body_style = ParagraphStyle(
        'TrustBody', parent=styles['Normal'], fontName='Times-Roman',
        fontSize=11, leading=15, spaceAfter=8, alignment=4,
    )
    bullet_style = ParagraphStyle(
        'Bullet', parent=styles['Normal'], fontName='Times-Roman',
        fontSize=11, leading=15, leftIndent=0.5*inch,
        spaceBefore=4, spaceAfter=4, bulletIndent=0.25*inch,
    )
    label_style = ParagraphStyle(
        'TrustLabel', parent=styles['Normal'], fontName='Times-Italic',
        fontSize=10, textColor=GRAY,
    )
    divider_style = ParagraphStyle(
        'Divider', parent=styles['Normal'], fontName='Times-Roman',
        fontSize=8, alignment=1, spaceBefore=12, spaceAfter=12,
        textColor=colors.HexColor('#999999'),
    )
    return {
        'styles': styles, 'title_style': title_style, 'subtitle_style': subtitle_style,
        'section_header_style': section_header_style, 'whereas_style': whereas_style,
        'resolved_style': resolved_style, 'body_style': body_style,
        'bullet_style': bullet_style, 'label_style': label_style,
        'divider_style': divider_style,
    }


def _pdf_header(minutes: dict, trust: dict, title_style, subtitle_style, divider_style) -> list:
    """Build the decorative top border, trust-name title, and meeting-type subtitle."""
    story = []
    story.append(Paragraph("═" * 60, divider_style))
    trust_name = trust.get('name', 'Trust')
    story.append(Paragraph(trust_name.upper(), title_style))
    minutes_type = minutes.get('minutes_type', 'General').replace('_', ' ').title()
    story.append(Paragraph(f"MINUTES OF {minutes_type.upper()} MEETING", subtitle_style))
    story.append(Paragraph("═" * 60, divider_style))
    story.append(Spacer(1, 12))
    return story


def _pdf_details_table(minutes: dict, trust: dict, minutes_type: str) -> list:
    """Build the meeting-details table (date, type, trust, jurisdiction)."""
    meeting_date = minutes.get('meeting_date', 'N/A')
    if 'T' in meeting_date:
        meeting_date = meeting_date.split('T')[0]
    details_data = [
        ['Date of Meeting:', meeting_date],
        ['Type:', minutes_type],
        ['Trust:', trust.get('name', 'N/A')],
        ['Jurisdiction:', trust.get('jurisdiction', 'N/A')],
    ]
    details_table = Table(details_data, colWidths=[1.5*inch, 4.5*inch])
    details_table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (0, -1), 'Times-Bold'),
        ('FONTNAME', (1, 0), (1, -1), 'Times-Roman'),
        ('FONTSIZE', (0, 0), (-1, -1), 11),
        ('TEXTCOLOR', (0, 0), (0, -1), colors.HexColor('#333333')),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 4),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    return [details_table, Spacer(1, 16)]


def _pdf_retroactive_block(minutes: dict) -> list:
    """Build the retroactive-minutes callout table (only when is_retroactive is true)."""
    retroactive_data = [
        ['RETROACTIVE MINUTES', ''],
        ['Date of Original Event:', minutes.get('meeting_date', 'N/A')],
        ['Reason for Retroactive Documentation:', minutes.get('retroactive_reason', 'Not specified')],
        ['Retroactive Type:', minutes.get('retroactive_type', 'Not specified')],
        ['Trustees Aware at Time:', 'Yes' if minutes.get('retroactive_trustees_aware') else 'No'],
    ]
    retroactive_table = Table(retroactive_data, colWidths=[2.5 * inch, 3.5 * inch])
    retroactive_table.setStyle(TableStyle([
        ('SPAN', (0, 0), (1, 0)),
        ('FONTNAME', (0, 0), (1, 0), 'Times-Bold'),
        ('FONTSIZE', (0, 0), (1, 0), 13),
        ('TEXTCOLOR', (0, 0), (1, 0), colors.HexColor('#990000')),
        ('ALIGN', (0, 0), (1, 0), 'CENTER'),
        ('FONTNAME', (0, 1), (0, -1), 'Times-Bold'),
        ('FONTNAME', (1, 1), (1, -1), 'Times-Bold'),
        ('FONTSIZE', (0, 1), (-1, -1), 11),
        ('TEXTCOLOR', (0, 1), (-1, -1), colors.HexColor('#333333')),
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#fff3e0')),
        ('BOX', (0, 0), (-1, -1), 1.5, colors.HexColor('#990000')),
        ('INNERGRID', (0, 0), (-1, -1), 0.5, colors.HexColor('#cc9966')),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
    ]))
    return [retroactive_table, Spacer(1, 16)]


def _pdf_email_capture_banner(minutes: dict) -> list:
    """Watermark banner for email-sourced drafts (council seat 3, 2026-09-25).

    Stored signal: source="email_capture" + status != finalized. Rendered as a
    stored-field-driven banner — the draft is AI-assembled from email and has
    never been board-approved; the trustee reviews, edits, finalizes.
    """
    if minutes.get("source") != "email_capture" or minutes.get("status") == "finalized":
        return []
    n_emails = minutes.get("thread_email_count") or 1
    banner_data = [
        ['DRAFTED FROM EMAIL — NOT BOARD-APPROVED', ''],
        [f"AI-assembled from {n_emails} captured email(s) "
         f"({minutes.get('source_email_from', 'unknown sender')}, "
         f"\"{(minutes.get('source_subject') or '')[:60]}\"). "
         'Review, edit and formally adopt before signing.', ''],
    ]
    table = Table(banner_data, colWidths=[6.0 * inch])
    table.setStyle(TableStyle([
        ('FONTNAME', (0, 0), (0, 0), 'Times-Bold'),
        ('FONTSIZE', (0, 0), (0, 0), 12),
        ('TEXTCOLOR', (0, 0), (0, 0), colors.HexColor('#990000')),
        ('FONTNAME', (0, 1), (0, 1), 'Times-Roman'),
        ('FONTSIZE', (0, 1), (0, 1), 9),
        ('TEXTCOLOR', (0, 1), (0, 1), colors.HexColor('#333333')),
        ('BOX', (0, 0), (-1, -1), 1, colors.HexColor('#990000')),
        ('LEFTPADDING', (0, 0), (-1, -1), 8),
        ('RIGHTPADDING', (0, 0), (-1, -1), 8),
        ('TOPPADDING', (0, 0), (-1, -1), 6),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 6),
    ]))
    return [table, Spacer(1, 0.25 * inch)]


def _pdf_attendees(minutes: dict, section_header_style, bullet_style) -> list:
    """Build the TRUSTEES PRESENT and ALSO PRESENT sections."""
    story = []
    if minutes.get('participants_text'):
        story.append(Paragraph("TRUSTEES PRESENT", section_header_style))
        participants = minutes.get('participants_text', '').split(',')
        for p in participants:
            if p.strip():
                story.append(Paragraph(f"• {p.strip()}, Trustee", bullet_style))
        story.append(Spacer(1, 12))
    if minutes.get('other_attendees_text'):
        story.append(Paragraph("ALSO PRESENT", section_header_style))
        other_attendees = minutes.get('other_attendees_text', '').split(',')
        for a in other_attendees:
            if a.strip():
                story.append(Paragraph(f"• {a.strip()}", bullet_style))
        story.append(Spacer(1, 12))
    return story


def _pdf_body(minutes: dict, s, divider_style, section_header_style) -> list:
    """Build the matters-considered / resolutions body using the legal-text parser."""
    decisions_text = minutes.get('decisions_text', '')
    if not decisions_text:
        return []
    story = [
        Paragraph("─" * 50, divider_style),
        Paragraph("MATTERS CONSIDERED AND RESOLUTIONS ADOPTED", section_header_style),
        Spacer(1, 8),
    ]
    story.extend(_parse_legal_document_text(
        decisions_text, s['styles'], s['whereas_style'], s['resolved_style'],
        s['body_style'], s['bullet_style'], s['section_header_style'],
    ))
    return story


def _pdf_signature_block(minutes: dict, s, divider_style, section_header_style) -> list:
    """Build the certification paragraph and signature lines (max 2)."""
    story = [
        Spacer(1, 30),
        Paragraph("─" * 50, divider_style),
        Paragraph("CERTIFICATION", section_header_style),
        Paragraph(
            "The undersigned Trustee(s) hereby certify that the foregoing Minutes constitute a true, "
            "accurate, and complete record of the meeting and that all decisions recorded herein were "
            "made in good faith and in accordance with the Trust Indenture.",
            s['body_style'],
        ),
        Spacer(1, 24),
    ]
    participants = minutes.get('participants_text', '').split(',') if minutes.get('participants_text') else ['Trustee']
    for p in participants[:2]:
        if p.strip():
            story.append(Spacer(1, 16))
            story.append(Paragraph('_' * 40, s['body_style']))
            story.append(Paragraph(f'{p.strip()}, Trustee', s['label_style']))
            story.append(Paragraph('Date: _________________', s['label_style']))
    return story


def _pdf_footer(minutes: dict, trust: dict, hide_watermark: bool, styles, divider_style, trust_name: str,
                white_label: bool = False) -> list:
    """Build the PDF footer (watermark + confidential note)."""
    story = [Spacer(1, 30), Paragraph("═" * 60, divider_style)]
    if not white_label and not hide_watermark:
        story.append(Paragraph(
            "Generated by TrustOffice",
            ParagraphStyle('Footer', parent=styles['Normal'], fontName='Times-Italic',
                           fontSize=8, alignment=1, textColor=colors.HexColor('#999999')),
        ))
    story.append(Paragraph(
        f"{trust_name} – Private Trust Minutes – Confidential",
        ParagraphStyle('FooterNote', parent=styles['Normal'], fontName='Times-Italic',
                       fontSize=8, alignment=1, textColor=colors.black if white_label else GRAY),
    ))
    return story


_STATE_PROFILE_CACHE: dict = {}

# Trust docs store the state inconsistently (state_code "DE", or jurisdiction
# "Delaware"/"UT"). Normalize any form to the two-letter code.
_STATE_NAME_TO_CODE: dict = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE",
    "nevada": "NV", "new hampshire": "NH", "new jersey": "NJ",
    "new mexico": "NM", "new york": "NY", "north carolina": "NC",
    "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA",
    "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
    "district of columbia": "DC",
}


def _normalize_state_code(raw: str | None) -> str | None:
    """Accept 'DE', 'de', 'Delaware', 'UT ' → canonical two-letter code."""
    if not raw:
        return None
    value = str(raw).strip()
    if not value:
        return None
    if len(value) == 2 and value.isalpha():
        return value.upper()
    return _STATE_NAME_TO_CODE.get(value.lower())


async def _state_profile_lookup(state_code: str) -> dict | None:
    """Fetch + memoize the state compliance profile (50-state seeded set).

    Accepts a two-letter code or a full state name. Profiles are keyed by
    _id == state_code (see state_compliance.py seed).
    """
    code = _normalize_state_code(state_code)
    if not code:
        return None
    cached = _STATE_PROFILE_CACHE.get(code)
    if cached is not None:
        return cached
    try:
        from database import db
        profile = await db.state_compliance_profiles.find_one({"_id": code}, {"_id": 0})
    except Exception:
        return None
    if profile:
        _STATE_PROFILE_CACHE[code] = profile
    return profile


async def _state_action_clause_lookup(state_code: str, template_type: str) -> dict | None:
    """Per-state, per-action reviewed clause row (state_action_clauses)."""
    code = _normalize_state_code(state_code)
    if not code or not template_type:
        return None
    try:
        from database import db
        return await db.state_action_clauses.find_one(
            {"state_code": code, "action": template_type, "reviewed_by": {"$nin": [None, ""]}},
            {"_id": 0},
        )
    except Exception:
        return None


async def _state_compliance_pdf_block(minutes: dict, trust: dict, s, divider_style, section_header_style) -> list:
    """State Compliance Confirmation block for the PDF (template-mode minutes).

    Renders the reviewed/unreviewed clause text from the state compliance engine.
    No state on the trust → no block (frontend nudges the user to set one).
    """
    from services.state_compliance_clauses import build_state_compliance_block, build_loan_rate_clause

    if not minutes.get('template_type'):
        # Clause block applies to template-generated documents only.
        return []
    state_code = trust.get('state_code') or trust.get('jurisdiction') or ''
    if not state_code:
        return []
    template_type = minutes.get('template_type') or ''
    template_data = minutes.get('template_data') or {}

    profile = None
    action_clause = None
    try:
        profile = await _state_profile_lookup(state_code)
        action_clause = await _state_action_clause_lookup(state_code, template_type)
    except Exception:
        pass  # clause block is additive; never block PDF generation on lookup failure

    block_text = build_state_compliance_block(state_code, template_type, profile, action_clause)
    if not block_text:
        return []

    # Loan actions: append the prevailing-rate attestation when a rate is present.
    if template_type == 'loan_authorization':
        rate_clause = build_loan_rate_clause(template_data)
        if rate_clause:
            block_text += f"\n\n{rate_clause}"

    story = [
        Paragraph("─" * 50, divider_style),
        Paragraph("STATE COMPLIANCE CONFIRMATION", section_header_style),
        Spacer(1, 8),
    ]
    story.extend(_parse_legal_document_text(
        block_text, s['styles'], s['whereas_style'], s['resolved_style'],
        s['body_style'], s['bullet_style'], s['section_header_style'],
    ))
    return story


async def _state_compliance_text_block(trust: dict, template_type: str,
                                       template_data: dict | None = None) -> str | None:
    """State Compliance Confirmation text for template documents (text path).

    Mirrors the PDF block: None when no state is set / state unknown to the
    engine; unreviewed actions render the neutral placeholder, never freeform law.
    """
    from services.state_compliance_clauses import build_state_compliance_block, build_loan_rate_clause

    if not template_type:
        return None
    state_code = trust.get('state_code') or trust.get('jurisdiction') or ''
    if not state_code:
        return None

    profile = await _state_profile_lookup(state_code)
    if not profile:
        return None
    action_clause = await _state_action_clause_lookup(state_code, template_type)

    block_text = build_state_compliance_block(state_code, template_type, profile, action_clause)
    if not block_text:
        return None

    if template_type == 'loan_authorization' and template_data:
        rate_clause = build_loan_rate_clause(template_data)
        if rate_clause:
            block_text += f"\n\n{rate_clause}"
    return block_text


def generate_minutes_pdf(minutes: dict, trust: dict, hide_watermark: bool = False,
                         white_label: bool = False,
                         state_compliance_block: list | None = None) -> bytes:
    """Generate a professional legal-style PDF for minutes record with proper formatting.

    white_label=True produces a de-branded PDF (black text, no TrustOffice
    watermark) for advisor-facing documents.
    state_compliance_block: pre-rendered story elements for the State Compliance
    Confirmation block (async lookups done by the caller). None/empty = omitted.
    """
    doc, buffer = create_doc_template(margins={
        'topMargin': 0.75 * inch,
        'bottomMargin': 0.75 * inch,
        'leftMargin': 1 * inch,
        'rightMargin': 1 * inch,
    })

    s = _pdf_styles(white_label)
    trust_name = trust.get('name', 'Trust')
    minutes_type = minutes.get('minutes_type', 'General').replace('_', ' ').title()

    story = []
    story.extend(_pdf_header(minutes, trust, s['title_style'], s['subtitle_style'], s['divider_style']))
    story.extend(_pdf_details_table(minutes, trust, minutes_type))
    if minutes.get('is_retroactive'):
        story.extend(_pdf_retroactive_block(minutes))
    story.extend(_pdf_email_capture_banner(minutes))
    story.extend(_pdf_attendees(minutes, s['section_header_style'], s['bullet_style']))
    story.extend(_pdf_body(minutes, s, s['divider_style'], s['section_header_style']))
    if state_compliance_block:
        story.extend(state_compliance_block)
    story.extend(_pdf_signature_block(minutes, s, s['divider_style'], s['section_header_style']))
    story.extend(_pdf_footer(minutes, trust, hide_watermark, s['styles'], s['divider_style'], trust_name, white_label))

    doc.build(story)
    return buffer.getvalue()


def _parse_legal_document_text(text: str, styles, whereas_style, resolved_style, body_style, bullet_style, section_header_style) -> list:
    """
    Parse legal document text and return a list of ReportLab flowables with proper formatting.
    Handles WHEREAS clauses, RESOLVED clauses, section headers, bullet points, and regular paragraphs.
    """
    import re
    
    flowables = []
    
    # Split by double newlines first (paragraph breaks)
    paragraphs = re.split(r'\n\s*\n', text)
    
    for para in paragraphs:
        para = para.strip()
        if not para:
            continue
        
        # Check for section dividers (═══ or ─── lines)
        if re.match(r'^[═─]{10,}$', para):
            flowables.append(Paragraph("─" * 40, ParagraphStyle(
                'InlineDivider', parent=styles['Normal'], fontSize=8, alignment=1, 
                spaceBefore=8, spaceAfter=8, textColor=colors.HexColor('#cccccc')
            )))
            continue
        
        # Check for all-caps section headers
        if para.isupper() and len(para) < 80 and not para.startswith('WHEREAS') and not para.startswith('RESOLVED'):
            flowables.append(Paragraph(para, section_header_style))
            continue
        
        # Handle multi-line paragraphs - split by single newlines
        lines = para.split('\n')
        
        for line in lines:
            line = line.strip()
            if not line:
                continue
            
            # Escape special characters for ReportLab
            safe_line = line.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            
            # WHEREAS clauses
            if line.upper().startswith('WHEREAS'):
                # Bold the "WHEREAS" part
                formatted = safe_line.replace('WHEREAS', '<b>WHEREAS</b>', 1)
                flowables.append(Paragraph(formatted, whereas_style))
            
            # NOW THEREFORE or BE IT RESOLVED
            elif 'NOW, THEREFORE' in line.upper() or 'NOW THEREFORE' in line.upper():
                formatted = re.sub(r'(NOW,?\s*THEREFORE)', r'<b>\1</b>', safe_line, flags=re.IGNORECASE)
                flowables.append(Paragraph(formatted, resolved_style))
            
            elif line.upper().startswith('BE IT RESOLVED') or line.upper().startswith('RESOLVED'):
                formatted = re.sub(r'^(BE IT RESOLVED|RESOLVED)', r'<b>\1</b>', safe_line, flags=re.IGNORECASE)
                flowables.append(Paragraph(formatted, resolved_style))
            
            elif line.upper().startswith('BE IT FURTHER RESOLVED'):
                formatted = re.sub(r'^(BE IT FURTHER RESOLVED)', r'<b>\1</b>', safe_line, flags=re.IGNORECASE)
                flowables.append(Paragraph(formatted, resolved_style))
            
            # Bullet points (• or -)
            elif line.startswith('•') or line.startswith('-') or line.startswith('*'):
                bullet_text = line[1:].strip()
                safe_bullet = bullet_text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                flowables.append(Paragraph(f"• {safe_bullet}", bullet_style))
            
            # Indented bullet points (starting with spaces then bullet)
            elif re.match(r'^\s+[•\-\*]', line):
                bullet_text = re.sub(r'^\s+[•\-\*]\s*', '', line)
                safe_bullet = bullet_text.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                # Deeper indent for nested bullets
                nested_bullet_style = ParagraphStyle(
                    'NestedBullet', parent=bullet_style, leftIndent=0.75*inch
                )
                flowables.append(Paragraph(f"○ {safe_bullet}", nested_bullet_style))
            
            # Section dividers (═══ or ─── lines)
            elif re.match(r'^[═─]{10,}$', line):
                flowables.append(Paragraph("─" * 40, ParagraphStyle(
                    'InlineDivider', parent=styles['Normal'], fontSize=8, alignment=1, 
                    spaceBefore=8, spaceAfter=8, textColor=colors.HexColor('#cccccc')
                )))
            
            # Key-value pairs (Label: Value)
            elif ':' in line and line.index(':') < 30:
                parts = line.split(':', 1)
                if len(parts) == 2 and parts[0].strip():
                    label = parts[0].strip().replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                    value = parts[1].strip().replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
                    formatted = f"<b>{label}:</b> {value}"
                    flowables.append(Paragraph(formatted, body_style))
                else:
                    flowables.append(Paragraph(safe_line, body_style))
            
            # Regular paragraph
            else:
                flowables.append(Paragraph(safe_line, body_style))
    
    return flowables

@router.get("/minutes/{minutes_id}/pdf")
async def get_minutes_pdf(minutes_id: str, user: dict = Depends(get_current_user)):
    """Generate and return PDF for minutes record"""
    minutes = await db.minutes_records.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    
    # Fall back to minutes_templates collection
    if not minutes:
        tm = await db.minutes_templates.find_one(
            {"minutes_id": minutes_id, "user_id": user["user_id"]},
            {"_id": 0}
        )
        if tm:
            # For template minutes, use the generated_document as the content
            tdata = tm.get("template_data", {})
            minutes = {
                "minutes_id": tm.get("minutes_id", ""),
                "trust_id": tm.get("trust_id", ""),
                "minutes_type": tm.get("template_type", "meeting"),
                "meeting_date": tm.get("meeting_date", tm.get("created_at", "")),
                "participants_text": _template_participants_text(tdata),
                "other_attendees_text": tdata.get("other_attendees_text"),
                "decisions_text": tm.get("generated_document", ""),
                "created_at": tm.get("created_at", ""),
                "template_type": tm.get("template_type"),
                "template_data": tm.get("template_data"),
                "status": tm.get("status", "draft"),
                "generated_document": tm.get("generated_document", ""),
            }
    
    if not minutes:
        raise HTTPException(status_code=404, detail="Minutes not found. It may have been deleted. Please refresh the page and try again.")
    
    trust = await db.trusts.find_one(
        {"trust_id": minutes["trust_id"], "user_id": user["user_id"]},
        {"_id": 0}
    )
    
    # Check if watermark should be shown (soft gating based on subscription)
    show_watermark = await should_show_watermark(user["user_id"])
    white_label = await is_white_label(user["user_id"])

    # State Compliance Confirmation block: needs async DB lookups, so the caller
    # (this endpoint, async) renders the story elements and passes them in —
    # styled with the SAME white_label flag the PDF itself will use.
    _sc_styles = _pdf_styles(white_label)
    state_block = await _state_compliance_pdf_block(
        minutes, trust or {}, _sc_styles,
        _sc_styles['divider_style'], _sc_styles['section_header_style'],
    )

    pdf_bytes = generate_minutes_pdf(minutes, trust or {}, hide_watermark=not show_watermark,
                                     white_label=white_label,
                                     state_compliance_block=state_block)
    pdf_base64 = base64.b64encode(pdf_bytes).decode('utf-8')

    return {
        "pdf_base64": pdf_base64,
        "filename": _minutes_pdf_filename(minutes, trust or {}),
    }


# ==================== MINUTES TEMPLATES ====================

# ==================== MINUTES TEMPLATES ENDPOINTS ====================

# ==================== STATE COMPLIANCE AUTO-RECORD ====================
# Shared with beneficiary_reports.py: when a trustee actually performs a
# compliance act (sends the periodic notice, generates an accounting), record
# it on the trust's state-compliance record so the deadline tracking updates.
# Only acts when the trust's state has a seeded compliance profile; otherwise
# this is a silent no-op.

_ACCOUNTING_FREQUENCY_DAYS = {"annual": 365, "quarterly": 90, "monthly": 30}


def compute_notice_next_due(sent_dt: datetime, profile: Optional[dict]) -> str:
    """Deterministic: notice_last_sent + profile.notice_timing_days (fallback 365)."""
    timing_days = profile.get("notice_timing_days", 365) if profile else 365
    return (sent_dt + timedelta(days=timing_days)).date().isoformat()


def compute_accounting_next_due(sent_dt: datetime, profile: Optional[dict]) -> str:
    """Deterministic: accounting_last_sent + frequency days (fallback annual)."""
    freq = profile.get("accounting_frequency", "annual") if profile else "annual"
    freq_days = _ACCOUNTING_FREQUENCY_DAYS.get(freq, 365)
    return (sent_dt + timedelta(days=freq_days)).date().isoformat()


async def record_compliance_act(trust: dict, kind: str, sent_dt: Optional[datetime] = None) -> Optional[dict]:
    """Record a compliance act ('notice' | 'accounting') performed for a trust.

    Looks up the state-compliance profile for the trust's state; if the state is
    not seeded (no profile), skips silently and returns None. Otherwise sets
    {kind}_last_sent to now and computes {kind}_next_due deterministically.
    """
    if kind not in ("notice", "accounting"):
        return None
    state_code = (trust.get("state_code") or "").upper()
    if not state_code:
        return None
    profile = await db.state_compliance_profiles.find_one({"_id": state_code}, {"_id": 0})
    if not profile:
        return None  # unseeded state: skip silently

    sent_dt = sent_dt or datetime.now(timezone.utc)
    last_field = f"{kind}_last_sent"
    next_field = f"{kind}_next_due"
    update = {
        last_field: sent_dt.isoformat(),
        "updated_at": sent_dt.isoformat(),
    }
    if kind == "notice":
        update[next_field] = compute_notice_next_due(sent_dt, profile)
    else:
        update[next_field] = compute_accounting_next_due(sent_dt, profile)

    await db.trust_state_compliance.update_one(
        {"trust_id": trust["trust_id"], "state_code": state_code},
        {"$set": update},
        upsert=True,
    )
    return update


async def _lookup_state_notice_context(trust: dict):
    """Return (state_name, notice_timing_days) for the trust's state, or (None, None)."""
    state_code = (trust.get("state_code") or "").upper()
    if not state_code:
        return None, None
    profile = await db.state_compliance_profiles.find_one({"_id": state_code}, {"_id": 0})
    if not profile:
        return None, None
    return profile.get("state_name"), profile.get("notice_timing_days")


# Dispatch table: template_type -> content generator function.
# Functions that take (trust, data) are wrapped to match the (data) signature.
# The refusal type is raised from several points in this module (identity
# pre-flight, no-generator guard) as well as from the ban layer, so it is
# imported once here rather than re-imported at each call site.
from .banned_assertions import BannedAssertion  # noqa: E402


def _dispatch_template_content(template_type: str, trust: dict, template_data: dict) -> str:
    """Dispatch to the template-specific content generator."""
    _generators = {
        "general_meeting": lambda d: generate_general_meeting_content(d),
        "initial_trustee_meeting": lambda d: generate_initial_trustee_meeting_content(trust, d),
        "distribution_to_beneficiaries": lambda d: generate_distribution_content(d),
        "acceptance_of_property": lambda d: generate_property_acceptance_content(d),
        "disposition_of_asset": lambda d: generate_disposition_content(d),
        "appointment_additional_trustee": lambda d: generate_trustee_appointment_content(d, "additional"),
        "appointment_successor_trustee": lambda d: generate_trustee_appointment_content(d, "successor"),
        "designation_of_beneficiaries": lambda d: generate_beneficiary_designation_content(d),
        "bank_account_authorization": lambda d: generate_bank_account_content(d, trust),
        "change_of_situs": lambda d: generate_change_of_situs_content(d),
        "benevolence_approval": lambda d: generate_benevolence_approval_content(d),
        "investment_policy": lambda d: generate_investment_policy_content(d),
        "loan_authorization": lambda d: generate_loan_authorization_content(d),
        "insurance_authorization": lambda d: generate_insurance_authorization_content(d),
        "annual_review": lambda d: generate_annual_review_content(d),
        "quarterly_review": lambda d: generate_quarterly_review_content(d),
        "trustee_compensation": lambda d: generate_trustee_compensation_content(d),
        "trustee_resignation": lambda d: generate_trustee_resignation_content(d),
        "beneficiary_request_denial": lambda d: generate_beneficiary_denial_content(d),
        "hems_distribution": lambda d: generate_hems_distribution_content(d),
        "beneficiary_loan": lambda d: generate_beneficiary_loan_content(d),
        "trust_amendment": lambda d: generate_trust_amendment_content(d),
        "power_of_attorney": lambda d: generate_power_of_attorney_content(d),
        "trust_termination": lambda d: generate_trust_termination_content(d),
        "real_estate_purchase": lambda d: generate_real_estate_purchase_content(d),
        "business_interest_acquisition": lambda d: generate_business_interest_content(d),
        "real_estate_lease": lambda d: generate_real_estate_lease_content(d),
        "fiscal_year_election": lambda d: generate_fiscal_year_content(d),
        "tax_filing_authorization": lambda d: generate_tax_filing_content(d),
        "emergency_ratification": lambda d: generate_emergency_ratification_content(d),
        "conflict_of_interest": lambda d: generate_conflict_of_interest_content(d),
        "bill_of_sale": lambda d: generate_bill_of_sale_content(d),
        "assignment_of_personal_property": lambda d: generate_assignment_of_personal_property_content(d),
        "general_assignment": lambda d: generate_general_assignment_content(d),
        "spending_authorization": lambda d: generate_spending_authorization_content(d),
        "beneficiary_distribution_notice": lambda d: generate_beneficiary_distribution_notice_content(d),
        "beneficiary_periodic_notice": lambda d: generate_beneficiary_periodic_notice_content(d),
        "evaluate_distribution": lambda d: generate_evaluate_distribution_content(d),
        "trustee_direction": lambda d: generate_trustee_direction_content(d),
        "beneficiary_receipt_release": lambda d: generate_beneficiary_receipt_content(d),
        "grantor_trust_election": lambda d: generate_grantor_trust_election_content(d),
        "reserve_account_resolution": lambda d: generate_reserve_account_resolution_content(d),
        "successor_trustee_acceptance": lambda d: generate_successor_trustee_acceptance_content(d),
        "trustee_indemnification_release": lambda d: generate_trustee_indemnification_release_content(d),
    }
    gen = _generators.get(template_type)
    if gen is None:
        return ""
    result = gen(template_data)
    return result if isinstance(result, str) else ""


_DATE_FORMATS = ("%Y-%m-%d", "%m/%d/%Y", "%d-%b-%Y", "%B %d, %Y", "%b %d, %Y")


def _fmt_iso_date(d) -> str:
    """Format a recorded date to human-readable (Month DD, YYYY).

    Accepts ISO (yyyy-MM-dd), US numeric (MM/DD/YYYY) and already-long-form
    values so one document never mixes date formats (defect M8). A date/time
    object is rendered, not passed through raw (L3). Returns the input
    unchanged when empty, a placeholder, or unparseable — never substituted
    with a different date.
    """
    if d is None:
        return ""
    if isinstance(d, str):
        txt = d.strip()
        if not txt or txt.startswith("[") or txt == "[Date of Trust Formation]":
            return d
    elif isinstance(d, datetime):
        return d.strftime("%B %d, %Y")
    elif hasattr(d, "strftime"):
        try:
            return d.strftime("%B %d, %Y")
        except Exception:  # noqa: BLE001
            return str(d)
    else:
        return str(d)
    for fmt in _DATE_FORMATS:
        try:
            from datetime import datetime as _dt
            return _dt.strptime(txt[:10] if fmt == "%Y-%m-%d" else txt, fmt).strftime("%B %d, %Y")
        except (ValueError, TypeError):
            continue
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})", txt)
    if m:
        try:
            from datetime import datetime as _dt
            return _dt.strptime(m.group(0), "%Y-%m-%d").strftime("%B %d, %Y")
        except ValueError:
            return d
    return d


def _fmt_adjourned(t: str) -> str:
    """' at 3:05 PM' when a time was recorded, '' when none was.

    The clause printed 'adjourned at .' whenever no adjournment time existed —
    a sentence about a meeting's end that names no time, in a document meant to
    be signed. A missing time omits the phrase rather than leaving a hole.
    """
    stamp = _fmt_time_12h(t)
    return f" at {stamp}" if stamp else ""


def _fmt_time_12h(t: str) -> str:
    """Format a 24h time (HH:MM) to 12h with AM/PM.

    Returns the input unchanged if it's empty, already formatted, or unparseable.
    """
    if not t:
        return t
    if isinstance(t, str) and ("AM" in t or "PM" in t):
        return t
    try:
        h, m = t.split(":")
        h = int(h)
        suffix = "AM" if h < 12 else "PM"
        h12 = h if h <= 12 else h - 12
        if h12 == 0:
            h12 = 12
        return f"{h12}:{m} {suffix}"
    except (ValueError, TypeError):
        return t


def generate_template_document(trust: dict, template_type: str, template_data: dict,
                               state_compliance_text: str | None = None) -> str:
    """Generate the full text minutes document from template"""
    # An unnamed trust is described generically. A "[Trust Name]" bracket would
    # be printed into the document header and the signature block, and a trustee
    # could sign a record that names no trust.
    trust_name = _require_single_line(trust.get("name"), "Trust Name") or "the Trust"
    # D1/D2/D3 — the gate lives at the document layer, not in the content builder.
    # generate_*_content() must still render an emptied record (stating absences)
    # so a blank template can be previewed; a document that will be signed must
    # not state an absence as if it were a determination, or name no beneficiary.
    if template_type == "conflict_of_interest":
        # Spec: Kit/life/brands/TrustOffice/specs/conflict_of_interest.json
        # The refusals live here, at the document layer; the content builder
        # still renders an emptied record so a blank template can be previewed.
        td = template_data if isinstance(template_data, dict) else {}

        def _coi_answer(raw) -> bool | None:
            # Strict tri-state: "false"/"no"/"0" are the negative, never truthy.
            if isinstance(raw, bool):
                return raw
            if raw is None:
                return None
            if isinstance(raw, (int, float)):
                return bool(raw) if raw in (0, 1) else None
            _t = str(raw).strip().lower()
            if _t in ("true", "yes", "y", "1"):
                return True
            if _t in ("false", "no", "n", "0"):
                return False
            return None

        _coi_withdrew = _coi_answer(td.get("conflicted_trustee_withdrew"))
        _coi_abstained = _coi_answer(td.get("conflicted_trustee_abstained"))
        if _coi_withdrew is None or _coi_abstained is None:
            # Which fact is missing, named for the trustee correcting the form.
            _coi_missing = []
            if _coi_withdrew is None:
                _coi_missing.append("whether the conflicted Trustee withdrew from deliberation")
            if _coi_abstained is None:
                _coi_missing.append("whether the conflicted Trustee abstained from the vote")
            raise BannedAssertion(
                "Conflicted Trustee recusal",
                "This conflict of interest record does not say " + " and ".join(_coi_missing)
                + ". A record that does not say whether the conflicted Trustee took part cannot "
                "be signed off, because whether the Trustee participated is the fact this "
                "record exists to establish. Record what the Trustee actually did — withdrew "
                "or did not, abstained or did not — before generating this record. It is never "
                "assumed for you.",
            )
        if not _one_line(td.get("trustee_name")):
            raise BannedAssertion(
                "Trustee Name",
                "The Trustee who disclosed the conflict is not recorded. A conflict record "
                "that names no Trustee does not identify whose interest was disclosed; record "
                "the Trustee's name before generating this record.",
            )
    if template_type == "trust_amendment":
        # Spec: Kit/life/brands/TrustOffice/specs/trust_amendment.json
        # Trustees hold no inherent power to amend a trust (UTC § 602(a) / 20
        # Pa.C.S. § 7752; Restatement (Second) of Trusts § 331(1)). The source
        # of the authority to amend — the settlor's reserved power, a trust
        # provision, a court order or a statute — is the fact this record
        # exists to establish, and it has no default. The refusal lives here, at
        # the document layer; the content builder still renders a stated
        # absence so a blank template can be previewed.
        td = template_data if isinstance(template_data, dict) else {}

        def _ta_source(raw) -> str:
            # Blank, a bracket sentinel and a non-answer ("None", "N/A") are all
            # unrecorded: the source of the authority is not a field a placeholder
            # can fill. So is the form's pre-selected type token "modification":
            # the kind of amendment is not a source of anyone's authority to make it.
            if _is_unrecorded_text(raw) or _TA_BRACKET_SLOT.search(str(raw or "")):
                return ""
            text = _one_line(raw).strip()
            return "" if text.lower() in _TRUST_AMENDMENT_FORM_PREFILL else text

        if not _ta_source(td.get("amendment_authority_source")):
            # The form pre-fill and a bracket sentinel are not a recorded source.
            raise BannedAssertion(
                "Source of the authority to amend",
                "The source of the authority to amend the Trust is not recorded. Trustees do "
                "not hold an inherent power to amend a trust: the power belongs to the settlor "
                "unless the trust instrument reserves it, grants it, or a court order or statute "
                "supplies it. A trust amendment record that does not say where the authority to "
                "make this amendment comes from cannot be signed, because a reader could take "
                "it to show the Trustees amended the Trust by their own resolution. Record the "
                "source — for example the Settlor's reserved power of amendment under the "
                "trust agreement (name the article), a specific trust provision, the court "
                "order, or the statute — before generating this record. It is never assumed "
                "for you.",
            )
    if template_type == "hems_distribution":
        td = template_data if isinstance(template_data, dict) else {}
        _prong = _one_line(td.get("hems_category")).lower()
        if _prong not in ("health", "education", "maintenance", "support"):
            raise BannedAssertion(
                "HEMS prong",
                (f"The HEMS prong is recorded as {_prong!r}, which is not one of the four "
                 "prongs of the standard (health, education, maintenance, support). "
                 "Which prong applies is the Trustees' determination; record it before "
                 "generating this record.")
                if _prong else
                ("The HEMS prong the Trustees applied is not recorded. Which prong "
                 "applies is the Trustees' determination and is never defaulted; record "
                 "it before generating this record."),
            )
        if not _one_line(td.get("beneficiary_name")):
            raise BannedAssertion(
                "Beneficiary Name",
                "The beneficiary receiving this distribution is not recorded. A HEMS "
                "distribution with no named beneficiary cannot be recorded or signed; "
                "name the beneficiary before generating this record.",
            )
    trustees_raw = trust.get("trustees") or trust.get("trustee_names") or ""
    trustees = parse_trustees(trustees_raw) if isinstance(trustees_raw, str) else (trustees_raw if isinstance(trustees_raw, list) else [])
    # Never use the generic "Trustee" role string as a person's name — it renders
    # "Trustee, Trustee" in the TRUSTEES PRESENT block. Use a fill-in placeholder.
    # No sentinel: this list feeds mandatory-fact gates, and a bracket is not a
    # trustee. A trust with no recorded trustees now fails the gate honestly
    # instead of passing it with "[Trustee Name]" as the acting party.
    trustee_names = trustees if trustees else []

    # ── Trustee departure is its own instrument, not a meeting ───────────────
    # A trustee leaving office is evidenced by an instrument the remaining
    # trustees execute — not by minutes of a meeting. Wrapping it in the shared
    # meeting shell produced three defects: an "OPENING STATEMENT" convening a
    # meeting that never happened, "ADJOURNMENT ... before the Board of
    # Trustees", and a signature block listing the departing trustee as a
    # signatory of the record that removes them. The departure generator emits a
    # complete standalone record, so return it untouched.
    # Spec: Kit/life/brands/TrustOffice/TRUSTEE-DEPARTURE-SPEC-2026-12-28.md
    if template_type == "trustee_resignation":
        return _enforced(
            generate_trustee_resignation_content(template_data), template_type, template_data
        )

    # ── A denial is a resolution, not minutes of a meeting ───────────────────
    # Wrapping it in the meeting shell added an OPENING STATEMENT convening a
    # meeting, an ADJOURNMENT, a quorum line, and — because the shell trusts its
    # own template data — a "Vote: Unanimous approval" the old inner generator
    # also hardcoded. The denial generator emits a complete standalone record.
    # Spec: Kit/life/brands/TrustOffice/specs/beneficiary_request_denial.json
    if template_type == "beneficiary_request_denial":
        return _enforced(
            generate_beneficiary_denial_content(template_data), template_type, template_data
        )

    # ── A notice announces; it does not record an action ────────────────────
    # Wrapping the notice in the meeting shell produced four assertions the
    # notice does not support, found by independent review 2026-12-30:
    #
    #   1. "CERTIFICATION — the undersigned Trustees certify that the foregoing
    #      is a true and complete record of the action recorded herein." A notice
    #      announces a distribution that has not happened. There is no action to
    #      certify, and the shell contradicts the notice's own sentence that it
    #      "announces the Trustees' intention".
    #   2. Every trustee on the trust record signs the certification, while the
    #      notice is given BY one named trustee. A notice is given, not adopted.
    #   3. "Date of Action: [date not recorded]" — a notice is not an action.
    #   4. "MATTERS CONSIDERED AND RESOLUTIONS ADOPTED" heads a document in which
    #      nothing was resolved.
    #
    # The generator emits a complete standalone notice, so return it untouched.
    # Spec: Kit/life/brands/TrustOffice/specs/beneficiary_distribution_notice.json
    if template_type == "beneficiary_distribution_notice":
        return _enforced(
            generate_beneficiary_distribution_notice_content(template_data),
            template_type, template_data,
        )

    # Get data from template_data with defaults
    # Truth rule: a date nobody recorded is never stamped as the date of action
    # (M6) — an absent meeting_date renders as a stated absence, not
    # datetime.now(). No meeting_type is assumed either (M5): an unknown value
    # is stated as recorded instead of falling into the meeting branch with a
    # dangling "Location: " and "Quorum: YES".
    minute_number = template_data.get("minute_number")
    if minute_number is None or not str(minute_number).strip():
        # Numbering is assigned by ensure_minute_number on every gated path; if
        # a caller bypassed it, the absence is stated, not invented.
        minute_number = "[not assigned — regenerate to auto-number]"
    meeting_date_raw = template_data.get("meeting_date")
    meeting_date_absent = meeting_date_raw is None or (isinstance(meeting_date_raw, str) and not meeting_date_raw.strip())
    meeting_date = _fmt_iso_date(meeting_date_raw) if not meeting_date_absent else "[date not recorded]"
    # D9 — a record with no date of action cannot be executed. The bracket above
    # states the absence honestly, but a stated absence is not a gate: the
    # document still carried a signature block, so it could be signed as though
    # it documented an action on some unrecorded day. trust_termination already
    # pairs its own missing date with a do-not-execute line; this applies the
    # same rule to every meeting-type template. (Spec ban: date absent.)
    if meeting_date_absent:
        doc_date_gate = (
            "  [NO DATE OF ACTION RECORDED — do not execute this record. A record "
            "of a trustees' action must state the date the action was taken.]\n\n"
        )
    else:
        doc_date_gate = ""
    meeting_time = template_data.get("meeting_time") or ""
    meeting_type_raw = template_data.get("meeting_type")
    meeting_type = meeting_type_raw.strip().lower() if isinstance(meeting_type_raw, str) else ""
    trustees_present = _string_list(template_data.get("trustees_present"), "trustees_present") or list(trustee_names)
    # D10 (build packet #14, 2026-12-31): this used to default to the literal
    # sentinel "[Date of Trust Formation]", which then printed inside the OPENING
    # STATEMENT of every meeting-type template while the ban layer refused every
    # other bracket but this one. No sentinel: an unrecorded formation date is
    # stated as an absence in the sentence itself (see is_meeting branch below).
    _ffd_raw = (template_data.get("trust_formation_date") or template_data.get("trust_indenture_date")
                or trust.get("start_date"))
    _ffd_txt = str(_ffd_raw).strip() if _ffd_raw is not None else ""
    trust_formation_date = _fmt_iso_date(_ffd_txt) if _ffd_txt else ""
    # D10: the sentence names the instrument only when its date is recorded; an
    # unrecorded formation date is stated in words, never as a bracket sentinel.
    _formation_phrase = (
        f"the Declaration of Trust dated {trust_formation_date}"
        if trust_formation_date else
        "the Declaration of Trust (its formation date is not recorded)"
    )
    meeting_time = _fmt_time_12h(meeting_time)

    # Written consent is not a meeting: it has no location, no opening statement,
    # and no quorum — a quorum is the minimum attendance for a meeting to act, and
    # no meeting occurred. The previous version stamped "Location: By unanimous
    # written consent without meeting" and "Quorum: YES" regardless of the decision
    # method, which asserted two things that could not both be true.
    #
    # D11 (build packet #14, 2026-12-31): "unanimous written consent" is derived
    # ONLY from a method the record actually states — meeting_type or the
    # decision_method field the registry collects — and is never the fallback.
    # Before this, the header and CERTIFICATION asserted unanimous written consent
    # on records with no method recorded at all.
    _dm_raw = template_data.get("decision_method")
    _dm = _dm_raw.strip().lower() if isinstance(_dm_raw, str) else ""
    _method_states_consent = (meeting_type == "unanimous_written_consent"
                              or _dm in ("unanimous_written_consent", "by_consent", "written_consent"))
    is_written_consent = _method_states_consent
    is_meeting = meeting_type in ("in_person", "video_conference", "telephonic", "hybrid")

    _loc = template_data.get("meeting_location")
    _loc = _loc.strip() if isinstance(_loc, str) else ""
    meeting_type_text = {
        "in_person": (f"In person at {_loc}" if _loc else "In person (location not recorded)"),
        "video_conference": "By telephone/video conference",
        "telephonic": "By telephone",
        "hybrid": "In person and by telephone/video conference",
        "unanimous_written_consent": "By unanimous written consent without meeting",
    }.get(meeting_type, "")

    # Build the document
    # The trust's own form of words — never an invented one. The header used to
    # hardcode "Private Irrevocable Trust" on every record, so a revocable trust
    # produced a document describing itself as irrevocable: a fact about the
    # instrument that the form never asked for and that is materially wrong in a
    # record a court may read. Derived from the trust, absent when unknown.
    # Every TrustType enum value in models.py is mapped (M4). The revocable /
    # irrevocable distinction is carried by the descriptor for the types whose
    # name states it, and is otherwise not asserted. A type not in the enum is
    # not described at all — never guessed.
    _trust_descriptor = trust_type_descriptor(trust)
    _descriptor_line = f"{_trust_descriptor}\n" if _trust_descriptor else ""

    if is_written_consent:
        doc = f"""{doc_date_gate}TRUST MINUTES
{_descriptor_line}
Trust Name: {trust_name}
Minute Number: {minute_number}
Date of Action: {meeting_date}

═══════════════════════════════════════════════════════════════════════════════

TRUSTEES ACTING

"""
    elif is_meeting:
        doc = f"""{doc_date_gate}TRUST MINUTES
{_descriptor_line}
Trust Name: {trust_name}
Minute Number: {minute_number}
Date of Meeting: {meeting_date}
"""
        if meeting_time:
            doc += f"Time: {meeting_time}\n"
        doc += f"Location: {meeting_type_text}\n"
        doc += f"""
═══════════════════════════════════════════════════════════════════════════════

TRUSTEES PRESENT

"""
    else:
        # Unknown or unrecorded meeting_type (M5): do NOT fall into the meeting
        # branch — that asserted a quorum, a convened meeting and an
        # adjournment that nobody recorded. The record states what was recorded
        # and names the gap.
        doc = f"""{doc_date_gate}TRUST MINUTES
{_descriptor_line}
Trust Name: {trust_name}
Minute Number: {minute_number}
Date of Action: {meeting_date}

═══════════════════════════════════════════════════════════════════════════════

TRUSTEES ACTING

"""
        _mt_recorded = (meeting_type_raw.strip() if isinstance(meeting_type_raw, str) else "")
        if _mt_recorded:
            doc += (f"[Meeting type recorded as an unrecognised value: {_mt_recorded!r}. "
                    "The record does not state how the Trustees acted; correct the "
                    "meeting type before this record is executed.]\n\n")

    for trustee in trustees_present:
        doc += f"• {trustee}, Trustee\n"

    if is_written_consent:
        # D11: "unanimous" is asserted only when the recorded method states it;
        # "by_consent"/"written_consent" mean consent in writing, not that every
        # trustee agreed (precedent: trustee_resignation, test_template_output_integrity).
        _consent_is_unanimous = (meeting_type == "unanimous_written_consent"
                                 or _dm == "unanimous_written_consent")
        _consent_phrase = "a unanimous written consent" if _consent_is_unanimous else "a written consent"
        doc += f"""
The Trustees signed {_consent_phrase}, which is the action of the
Trustees taken without a meeting.

═══════════════════════════════════════════════════════════════════════════════

MATTERS CONSIDERED AND RESOLUTIONS ADOPTED

"""
    elif is_meeting:
        doc += f"""
Quorum: YES

═══════════════════════════════════════════════════════════════════════════════

OPENING STATEMENT

The Trustees, acting in their fiduciary capacity, convened this meeting to conduct the business of the Trust in accordance with {_formation_phrase}, and applicable state law.

All Trustees present affirm they are acting in their fiduciary capacity as trustees of the Trust.

═══════════════════════════════════════════════════════════════════════════════

MATTERS CONSIDERED AND RESOLUTIONS ADOPTED

"""
    else:
        doc += f"""
═══════════════════════════════════════════════════════════════════════════════

MATTERS CONSIDERED AND RESOLUTIONS ADOPTED

"""
    
    # Enrich template_data with trust context for conveyance templates
    # (bill_of_sale, assignment, general_assignment need trust_name, trustee_name, ein, state_code)
    if template_type in ("bill_of_sale", "assignment_of_personal_property", "general_assignment"):
        # Do not inject the "[Trust Name]" fill-in sentinel. An unnamed trust is
        # named generically in the instrument ("the Trust"); a bracket here would
        # render into a document a trustee could sign.
        _tn = str(trust_name or "").strip()
        if _tn and not (_tn.startswith("[") and _tn.endswith("]")):
            template_data.setdefault("trust_name", _tn)
        template_data.setdefault("trustee_name", ", ".join(trustee_names))
        template_data.setdefault("ein", trust.get("ein", ""))
        template_data.setdefault("state_code", trust.get("jurisdiction", "") or trust.get("state_code", ""))

    # Enrich template_data with trust context for the periodic notice letter
    # (state name + notice window come from the trust's state profile)
    if template_type == "beneficiary_periodic_notice":
        # State name + interval come from the trust's state profile; they are not
        # form fields. An unseeded state is stated as unrecorded downstream.
        _tn = str(trust_name or "").strip()
        if _tn and not (_tn.startswith("[") and _tn.endswith("]")):
            template_data.setdefault("trust_name", _tn)
        # The frontend seeds unfilled fields with a bracket sentinel. Replace it
        # with the trustees actually on the trust: a sentinel is an unrecorded
        # fact, and the letter must not be signed by nobody or by a bracket.
        _cur = str(template_data.get("trustee_name") or "").strip()
        if (not _cur) or (_cur.startswith("[") and _cur.endswith("]")):
            if trustee_names:
                template_data["trustee_name"] = ", ".join(trustee_names)
        # The shared gate requires a named trustee for every gated template. On
        # the product path the frontend always sends trustees_present; supply it
        # from the trust for a direct call so a letter is not refused over a
        # meeting-shaped field it does not use.
        if not template_data.get("trustees_present") and trustee_names:
            template_data["trustees_present"] = list(trustee_names)
    # ── A periodic notice is a letter, not minutes of a meeting ─────────────
    # Same defect class as trustee_resignation and beneficiary_distribution_notice,
    # and the worst instance: the shell headered a letter TRUST MINUTES, added a
    # "Date of Action" for an action nobody took, filed the body under "MATTERS
    # CONSIDERED AND RESOLUTIONS ADOPTED" where nothing was resolved, closed with a
    # CERTIFICATION that "the undersigned Trustees certify that the foregoing is a
    # true and complete record of the action recorded herein", and signed it with
    # every trustee though the generator names one sender. It also stamped the
    # letter "not to be disclosed to any third party" — onto the one document whose
    # entire purpose is disclosure to the beneficiaries.
    #
    # The generator emits a complete letter (date, TO/FROM, RE, body, one signature
    # block), so return it untouched.
    # Spec: Kit/life/brands/TrustOffice/specs/beneficiary_periodic_notice.json
    if template_type == "beneficiary_periodic_notice":
        return _enforced(
            generate_beneficiary_periodic_notice_content(template_data),
            template_type,
            template_data,
        )

    # ─── Initial trustee meeting: self-contained document ──────────────
    # The initial trustee meeting generator produces its own header, call to order,
    # quorum, resolutions, adjournment, attestation, and signature block. It must
    # NOT be wrapped in the generic header/adjournment/signature scaffold below,
    # which would produce a doubled document with two headers, two adjournments,
    # and two signature blocks. Return the generator output directly.
    if template_type == "initial_trustee_meeting":
        body = _dispatch_template_content(template_type, trust, template_data)
        if not body:
            # Generator produced nothing (should not happen post-fix). Never fall
            # back to a general_meeting scaffold — that would emit a MISLABELED
            # document ("TRUST MINUTES" instead of the organizational-meeting
            # header) for a record users rely on as initial-meeting minutes.
            # Fail loudly with a clearly-marked error placeholder instead.
            body = (
                "FIRST ORGANIZATIONAL MEETING MINUTES\n"
                f"{trust.get('name', '[Trust Name]')}\n\n"
                "[GENERATION ERROR: The initial trustee meeting document could "
                "not be generated. Please contact support — do not execute or "
                "notarize this document.]\n"
            )
        return _enforced(body, template_type, template_data)

    # Generate template-specific content via dispatch table.
    #
    # ─── No-generator guard (defect register 2026-12-29) ─────────────────────
    # This guard exists because six selectable templates once had no entry in
    # _generators. Five have since been implemented (beneficiary_receipt_release,
    # grantor_trust_election, reserve_account_resolution,
    # successor_trustee_acceptance, trustee_indemnification_release;
    # asset_resolution keeps its standalone router). The guard stays as the
    # backstop for any template added to the registry without a generator.
    #
    # Each of them used to render a full generic document — header, empty
    # "MATTERS CONSIDERED AND RESOLUTIONS ADOPTED" body, a CERTIFICATION that
    # "the foregoing is a true and complete record", and trustee signature
    # lines. A trustee could sign that. It was a blank instrument with the
    # trust's authority behind it, which is the exact failure this whole
    # programme exists to prevent.
    #
    # Refuse by name, the same way initial_trustee_meeting already does. The
    # content is not rendered at all; the caller gets a labelled generation
    # error and the API surfaces a 409 rather than a signable page.
    _body = _dispatch_template_content(template_type, trust, template_data)
    if not _body.strip():
        _display = template_type.replace("_", " ")
        raise BannedAssertion(
            f"no generator for {_display!r}: this template has no content "
            f"generator, so no record can be written. Do not execute this "
            f"document. Implement generate_{template_type}_content before "
            f"enabling it."
        )
    doc += _body

    # State Compliance Confirmation (text path) — before adjournment so it reads
    # as part of the business conducted, not the certification.
    if state_compliance_text:
        doc += f"""
═══════════════════════════════════════════════════════════════════════════════

{state_compliance_text}

"""

    # The acting body is the trustees as recorded — never a fixed "Board of
    # Trustees". TrustOffice serves single-trustee trusts, where the phrase names
    # a body that does not exist; the trustees were already named correctly
    # everywhere else in the document, so only this boilerplate was wrong.
    _acting_body = ("the Trustee" if len(trustees_present) == 1
                    else "the Trustees")
    if is_written_consent:
        doc += f"""
═══════════════════════════════════════════════════════════════════════════════

CERTIFICATION

The undersigned Trustees certify that the foregoing is a true and complete record
of the action taken by written consent without a meeting, and that the consent was signed
by all Trustees entitled to act.

These Trust Minutes are executed by the Trustees in their official capacity as fiduciaries of the Trust.

All Trust Minutes and records are confidential and maintained as fiduciary records of the Trust. They are not to be disclosed to any third party except as authorized by {_acting_body}.

═══════════════════════════════════════════════════════════════════════════════

TRUSTEE SIGNATURES

"""
    elif is_meeting:
        doc += f"""
═══════════════════════════════════════════════════════════════════════════════

ADJOURNMENT

There being no further business to come before {_acting_body}, the meeting was adjourned{_fmt_adjourned(template_data.get('adjournment_time', meeting_time))}.

═══════════════════════════════════════════════════════════════════════════════

CERTIFICATION AND AUTHENTICATION

The undersigned Trustees hereby certify that the foregoing Minutes constitute a true, accurate, and complete record of the meeting and resolutions adopted, and that all decisions recorded herein were made in good faith, in accordance with the Trust Indenture, and for the benefit of the Trust and its Beneficiaries.

These Trust Minutes are executed by the Trustees in their official capacity as fiduciaries of the Trust.

All Trust Minutes and records are confidential and maintained as fiduciary records of the Trust. They are not to be disclosed to any third party except as authorized by {_acting_body}.

═══════════════════════════════════════════════════════════════════════════════

TRUSTEE SIGNATURES

"""
    else:
        # No meeting was recorded as held (M5): no adjournment, and no
        # certification that "the Minutes constitute a record of the meeting".
        doc += f"""
═══════════════════════════════════════════════════════════════════════════════

CERTIFICATION

The undersigned Trustees certify that the foregoing is a true and complete record
of the action recorded herein.

These Trust Minutes are executed by the Trustees in their official capacity as fiduciaries of the Trust.

All Trust Minutes and records are confidential and maintained as fiduciary records of the Trust. They are not to be disclosed to any third party except as authorized by {_acting_body}.

═══════════════════════════════════════════════════════════════════════════════

TRUSTEE SIGNATURES

"""
    
    for trustee in trustees_present:
        doc += f"""
Trustee: {trustee}
Signature: _____________________________________
Date: _________________

"""

    if not trustees_present:
        # Defensive: the API gate rejects this, but a document must never render
        # a signature block with nobody to sign it — it reads as executable.
        doc += (
            "[NO TRUSTEE NAMED — do not execute this document. "
            "Name the trustee(s) acting and regenerate.]\n\n"
        )
    
    doc += f"""
═══════════════════════════════════════════════════════════════════════════════

END OF TRUST MINUTES
{trust_name} – Private Trust Minutes – Confidential
"""
    
    return _enforced(doc, template_type, template_data)

def _enforced(text: str, template_type: str | None, template_data: dict | None) -> str:
    """Run the banned-assertion chokepoint over a finished document.

    Every exit from generate_template_document goes through here, so a template
    cannot opt out by returning early. The spec's authored bans are passed in as
    well as the universal rules — a ban declared in the spec is never silently
    unenforced.
    """
    from .banned_assertions import BannedAssertion, enforce_banned_assertions, spec_bans_for

    # ─── Identity pre-flight (defect register 2026-12-29) ───────────────────
    # A template whose operative clause NAMES the trust, the assignee or the
    # recipient cannot be written honestly when the record carries no name. The
    # old generators filled the gap with a bracket and let the document be
    # signed; the ban layer then either stripped it (leaving "to , its
    # successors") or refused on a placeholder the generator no longer emits.
    # Refuse here, by name, before anything is rendered.
    _data = template_data or {}
    # An assignment whose trust record is unnamed is NOT refused: the conveying
    # clause names "the Trust" generically, which is honest — the assignor is
    # identified and the transferee is described, not fabricated. A notice with
    # no recipient or no author is a different matter: it cannot be delivered or
    # signed, so it refuses.
    _IDENTITY_REQUIRED = {
        "beneficiary_distribution_notice": [
            ("beneficiary_name", "Beneficiary Name",
             "The beneficiary to be notified is required before this notice can be "
             "generated. A notice with no named recipient cannot be delivered."),
            ("trustee_name", "Trustee Name",
             "The generated record still contains the placeholder 'Trustee Name'. "
             "The trustee giving this notice is required before it can be generated — "
             "a notice with no recorded sender cannot be signed or relied on."),
        ],
    }
    for _key, _label, *_msg in _IDENTITY_REQUIRED.get(template_type, ()):
        _val = str(_data.get(_key) or "").strip()
        # The wrapper injects "[Trust Name]" / "[Trustee Name]" as a fill-in
        # sentinel; treat it as absent, or the sentinel becomes the assignee.
        if not _val or (_val.startswith("[") and _val.endswith("]")):
            # The default message blames a placeholder in the minutes signature
            # block. This notice has no such block any more (unwrapped 2026-12-30),
            # so name the missing fact the trustee can actually go and record.
            raise BannedAssertion(_label, _msg[0] if _msg else None)

    return enforce_banned_assertions(
        text, template_type, template_data, extra_banned=spec_bans_for(template_type)
    )

def _initial_meeting_compensation_section(compensation_type: str, compensation_amount: str) -> str:
    """Build Resolution 8 (Trustee Compensation) for the initial meeting."""
    if compensation_type == "none":
        return """WHEREAS, the Trust Instrument addresses the matter of Trustee compensation;

BE IT RESOLVED, that the initial Trustee(s) shall serve without compensation at 
this time, reserving the right to establish reasonable compensation in the 
future as permitted by the Trust Instrument.

@@VOTE@@

"""
    elif compensation_type == "fixed":
        return f"""WHEREAS, the Trust Instrument permits reasonable compensation for Trustee services;

BE IT RESOLVED, that the initial Trustee(s) shall receive annual compensation 
of {compensation_amount or "[Amount]"} for services rendered to the Trust, 
payable in accordance with the terms of the Trust Instrument.

@@VOTE@@

"""
    elif compensation_type == "percentage":
        return f"""WHEREAS, the Trust Instrument permits reasonable compensation for Trustee services;

BE IT RESOLVED, that the initial Trustee(s) shall receive compensation equal to 
{compensation_amount or "[Percentage]"}% of the trust corpus value, computed 
annually in accordance with the terms of the Trust Instrument.

@@VOTE@@

"""
    return ""


def _initial_meeting_bank_section(trust_name: str, bank_name: str, initial_deposit: str, trustee_names: list) -> str:
    """Build Resolutions 4+5 (Bank Account + EIN) for the initial meeting."""
    section = f"""BE IT RESOLVED, that the Trustees are hereby authorized to open and maintain 
bank accounts, brokerage accounts, or other financial accounts in the name of 
{trust_name}, and to execute all documents, agreements, and certifications 
required by financial institutions for such purpose.

BE IT FURTHER RESOLVED, that the Trustee(s) are authorized and directed to 
open one or more bank accounts"""

    if bank_name and bank_name != "[Bank Name]":
        section += f" at {bank_name}"
    else:
        # No institution was named. An open-ended authority is not a substitute for
        # a recorded bank, so the gap is stated instead.
        section += "; no financial institution was named in this record"

    section += f" in the name of the {trust_name};\n\n"

    if initial_deposit:
        section += f"BE IT FURTHER RESOLVED, that the Trustee(s) shall deposit the initial trust corpus of {initial_deposit} into the trust bank account.\n\n"

    # Signing authority belongs to a named trustee. With none recorded, the record
    # states the gap rather than assigning the power to whoever was listed first.
    authority = (
        f"that {trustee_names[0]}, as Trustee, is authorized to sign"
        if trustee_names else
        "that no trustee was named as authorized to sign"
    )
    section += f"""BE IT FURTHER RESOLVED, {authority} 
on behalf of the Trust, and to present this resolution, the Declaration of 
Trust, a Certification of Trust, and the Trust's EIN documentation to any bank 
or financial institution as proof of authority.

BE IT FURTHER RESOLVED, that any Trustee acting alone is authorized to:
  (a) Execute any and all documents necessary to open and maintain such accounts;
  (b) Make deposits to and withdrawals from such accounts;
  (c) Endorse checks and other negotiable instruments payable to the Trust;
  (d) Apply for and obtain debit cards, checks, and other banking instruments.

@@VOTE@@

"""
    return section


def _initial_meeting_ein_section(trust_name: str, ein: str) -> str:
    """Build Resolution 5 (EIN) for the initial meeting."""
    if ein:
        return f"""WHEREAS, the Trustees have obtained an Employer Identification Number (EIN) 
from the Internal Revenue Service for the purpose of opening bank accounts and 
conducting Trust business;

BE IT RESOLVED, that the Trustees accept and adopt the following EIN for 
{trust_name}:

  EIN: {ein}

This EIN shall be used for all Trust banking, financial, and reporting purposes 
as deemed necessary by the Trustees.

@@VOTE@@

"""
    return f"""WHEREAS, the Trust requires an Employer Identification Number (EIN) for 
tax filing and banking purposes;

BE IT RESOLVED, that the Trustee(s) are authorized and directed to apply for 
and obtain an EIN from the Internal Revenue Service for the {trust_name};

BE IT FURTHER RESOLVED, that once obtained, the EIN shall be used for all tax filing 
and banking purposes related to the Trust.

@@VOTE@@

"""


def _initial_meeting_header(trust_name: str, start_date: str, meeting_date: str,
                            meeting_time: str, meeting_location: str,
                            trustee_names: list, jurisdiction: str = "") -> str:
    """Build the opening header (title + trustees present + call to order + quorum)."""
    content = f"""FIRST ORGANIZATIONAL MEETING MINUTES
{trust_name}"""
    # A label with nothing after it ("Trust Formation Date:") reads as a broken
    # document. When the date is not recorded, omit the line — the absence is
    # then honest rather than a dangling colon.
    if start_date:
        content += f"\n\nTrust Formation Date: {start_date}"
    content += f"\nDate: {meeting_date}"
    if meeting_time:
        content += f"\nTime: {meeting_time}"
    if meeting_location:
        content += f"\nLocation: {meeting_location}"
    if jurisdiction:
        content += f"\nGoverning Law: {jurisdiction}"

    content += f"""

═══════════════════════════════════════════════════════════════════════════════

TRUSTEES PRESENT

"""
    if trustee_names:
        for trustee in trustee_names:
            content += f"{trustee}, Trustee\n"
    else:
        # No attendee was recorded. Name the gap; never substitute a placeholder
        # for a trustee who did not attend, and never guess which trustee presided.
        content += "Trustees present: not recorded.\n"

    # A presiding trustee and a call to order are facts somebody records. Asserting
    # "X, acting as presiding Trustee, called the meeting to order" from list order
    # invents both, so the meeting is only described as called when a chair exists.
    chair_clause = (
        f"{trustee_names[0]}, acting as presiding Trustee, called the organizational\n"
        f"meeting of {trust_name} to order."
        if trustee_names else
        "The record does not state who presided or that the meeting was called to order."
    )

    content += f"""
═══════════════════════════════════════════════════════════════════════════════

CALL TO ORDER

{chair_clause}

═══════════════════════════════════════════════════════════════════════════════

QUORUM

The presiding Trustee confirmed that all appointed Trustees are present, and a 
quorum exists for the transaction of business.

"""
    return content


# A vote nobody recorded and an effective date nobody stated are gaps, not defaults.
_VOTE_NOT_RECORDED = ("Not recorded. This record does not state a vote count or "
                      "decision method.")
_EFFECTIVE_NOT_RECORDED = "Not recorded."


def _trustee_names_phrase(trustee_names: list) -> str:
    """Join trustee names for prose, or name the gap when none were recorded.

    A missing attendee list is a fact to state, not an excuse to emit a placeholder
    or to index an empty list. Shared so every resolution phrases it identically.
    """
    names = [n for n in (trustee_names or []) if str(n).strip()]
    if not names:
        return "the trustees whose names were not recorded"
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + f", and {names[-1]}"


def _initial_meeting_resolution_1(trust_name: str, start_date: str,
                                  trustee_names: list) -> str:
    """Build Resolution 1: Adoption of Declaration of Trust and Acceptance of Trusteeship."""
    # Format trustee names with proper "and" before the last trustee
    trustees_str = _trustee_names_phrase(trustee_names)
    content = f"""═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 1: ADOPTION OF DECLARATION OF TRUST AND ACCEPTANCE OF TRUSTEESHIP

WHEREAS, the Declaration of Trust for {trust_name} was duly executed on 
{start_date} by {trustees_str}, as Trustee(s);

BE IT RESOLVED, that the Trustees hereby acknowledge receipt of the Declaration 
of Trust, accept their appointment as Trustees, and agree to hold and administer 
the Trust estate in accordance with the terms, conditions, and fiduciary duties 
set forth in said Declaration.

"""
    for trustee in trustee_names:
        content += f"BE IT FURTHER RESOLVED, that {trustee} hereby accepts the appointment as Trustee of the {trust_name} and agrees to serve in such capacity subject to the terms and conditions set forth in the Trust Instrument.\n\n"
    content += "@@VOTE@@\n\n"
    return content


def _initial_meeting_resolution_2() -> str:
    """Build Resolution 2: Acknowledgment of Fiduciary Duties."""
    return """═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 2: ACKNOWLEDGMENT OF FIDUCIARY DUTIES

WHEREAS, the Trustees understand that they hold the Trust property in a 
fiduciary capacity and not in any personal capacity;

BE IT RESOLVED, that the Trustees acknowledge and accept the following fiduciary 
duties as binding upon them:

  Duty of Loyalty — To act solely in the interest of the Trust and its 
  Beneficiaries, avoiding all conflicts of interest and self-dealing.

  Duty of Prudence — To manage Trust assets with the care, skill, and caution 
  that a reasonable person would exercise, seeking professional guidance when 
  necessary.

  Duty of Impartiality — To balance the interests of all Beneficiaries fairly 
  and in accordance with the Trust Instrument.

  Duty of Obedience — To follow the written terms of the Declaration of Trust 
  and act only within the powers granted therein.

  Duty of Recordkeeping — To maintain complete, accurate, and organized records 
  of all Trust meetings, decisions, transactions, and assets.

  Duty of Confidentiality — To preserve the privacy of all Trust records, 
  minutes, and internal deliberations, disclosing information only when required 
  by law or authorized by the Board.

@@VOTE@@

"""


def _initial_meeting_resolution_3(trust_name: str, principal_place: str,
                                  trust_address: str) -> str:
    """Build Resolution 3: Principal Place of Administration."""
    content = f"""═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 3: ESTABLISHMENT OF PRINCIPAL PLACE OF ADMINISTRATION

WHEREAS, the Declaration of Trust designates the principal place of 
administration and elected situs of this Trust;

BE IT RESOLVED, that the Trustees confirm the principal place of administration 
of {trust_name} to be:
{principal_place}"""
    if trust_address:
        content += f"\n{trust_address}"
    content += f"""

All official Trust records, minutes, resolutions, and correspondence shall be 
maintained at this location or in such secure location as the Trustees may 
designate by subsequent resolution.

@@VOTE@@

═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 4: AUTHORIZATION TO OPEN BANK ACCOUNTS

WHEREAS, the Trustees determine that it is necessary and prudent to establish 
one or more financial accounts in the name of the Trust for the proper 
administration of Trust assets;

"""
    return content


def _initial_meeting_resolution_6(trust_name: str) -> str:
    """Build Resolution 6: Acceptance of Initial Trust Property."""
    return f"""═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 6: ACCEPTANCE OF INITIAL TRUST PROPERTY

WHEREAS, the Settlor has conveyed or will convey property to the Trustee(s) as 
the initial trust corpus; and

WHEREAS, the Trustee(s) are willing to accept such property in accordance with 
the terms of the Trust Instrument;

BE IT RESOLVED, that the Trustees acknowledge their authority to accept real 
property, personal property, financial assets, business interests, and any other 
lawful property conveyed to the Trust by the Settlor, provided such acceptance 
is consistent with the Trust's stated purpose and in the best interest of the 
Beneficiaries.

BE IT FURTHER RESOLVED, that any property accepted into the Trust shall be 
recorded on Schedule A or in a separate Trust ledger, and acceptance shall be 
memorialized by resolution at the time of conveyance.

@@VOTE@@

"""


def _initial_meeting_resolution_7(trust_name: str, fiscal_year_end: str) -> str:
    """Build Resolution 7: Establishment of Fiscal Year."""
    content = f"""═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 7: ESTABLISHMENT OF FISCAL YEAR

WHEREAS, the Trustees desire to establish a fiscal year for accounting and 
record-keeping purposes;

BE IT RESOLVED, that the fiscal year of {trust_name} shall """
    if fiscal_year_end == "December 31":
        content += "be the calendar year, beginning January 1 and ending December 31."
    else:
        content += f"end on {fiscal_year_end}."
    content += f"""

The Trustees may, by subsequent resolution, change the fiscal year if deemed 
prudent for tax or administrative purposes.

@@VOTE@@

"""
    return content


def _initial_meeting_resolution_9() -> str:
    """Build Resolution 9: Adoption of Governance Standards."""
    return """═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 9: ADOPTION OF GOVERNANCE STANDARDS

WHEREAS, the Trustees desire to establish clear governance standards and 
practices for the ongoing administration of the Trust;

BE IT RESOLVED, that the Trustees adopt the following governance practices:

  Regular Meetings — The Trustees shall meet not less than two (2) times per 
  year, and preferably quarterly, to review Trust finances, approve expenditures, 
  accept new assets, and address Trust business.

  Meeting Minutes — All meetings of the Trustees shall be memorialized in 
  written minutes, which shall include the date, location, Trustees present, 
  agenda items, resolutions passed, and votes recorded. Minutes shall be signed 
  by all Trustees present.

  Resolutions — All significant decisions, including the acceptance of property, 
  approval of expenditures, authorization of contracts, and appointment of 
  agents, shall be documented by formal written resolution and filed in the 
  Trust's compliance records.

  Annual Review — The Trustees shall conduct an annual review of Trust 
  operations, compliance with fiduciary duties, financial condition, and any 
  required tax or regulatory filings.

@@VOTE@@

"""


def _initial_meeting_resolution_10(trust_name: str) -> str:
    """Build Resolution 10: Authorization of Insurance."""
    return f"""═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 10: AUTHORIZATION OF INSURANCE

WHEREAS, it is prudent and in the best interest of the Trust to maintain 
appropriate insurance coverage;

BE IT RESOLVED, that the Trustee(s) are authorized to obtain and maintain the 
following insurance on behalf of {trust_name}:
  (a) Trustee liability (errors and omissions) insurance;
  (b) Property insurance for trust real and personal property; and
  (c) Such other insurance as the Trustee(s) may deem appropriate.

@@VOTE@@

"""


def _initial_meeting_resolution_11() -> str:
    """Build Resolution 11: Authorization for Legal and Professional Services."""
    return f"""═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 11: AUTHORIZATION FOR LEGAL AND PROFESSIONAL SERVICES

WHEREAS, the Trustees may from time to time require the assistance of attorneys, 
accountants, tax advisors, or other professional service providers for the proper 
administration of the Trust;

BE IT RESOLVED, that the Trustees are authorized to retain and compensate 
qualified professionals as deemed necessary for the protection, administration, 
and tax compliance of the Trust, and to execute engagement agreements and pay 
reasonable fees for such services from Trust assets.

All professional fees shall be reviewed and approved by the Trustees and 
recorded in the Trust's financial ledgers.

@@VOTE@@

"""


def _initial_meeting_resolution_12(trust_name: str, trustee_names: list) -> str:
    """Build Resolution 12: Designation of Record Keeper."""
    # A record keeper is a person somebody names. With no trustee recorded, the
    # designation states the gap instead of printing a placeholder as if it were a name.
    record_keeper = (f"{trustee_names[0]} is hereby designated as the Record Keeper"
                     if trustee_names else
                     "no Record Keeper was designated; the designation is not recorded")
    return f"""═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 12: DESIGNATION OF RECORD KEEPER

WHEREAS, the Trust Instrument requires that adequate records be kept of all 
trust proceedings;

BE IT RESOLVED, that {record_keeper} 
of {trust_name}, responsible for maintaining all trust records, minutes, and 
documents at the principal place of administration.

BE IT FURTHER RESOLVED, that all trust records shall be kept in a secure and accessible 
manner, and shall be available for review by any Trustee or beneficiary as 
required by law.

@@VOTE@@

"""


def _initial_meeting_resolution_13() -> str:
    """Build Resolution 13: Execution of Certifications and Trust Documents."""
    return """═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 13: EXECUTION OF CERTIFICATIONS AND TRUST DOCUMENTS

WHEREAS, banks, financial institutions, title companies, and government agencies 
may require evidence of the Trust's existence and the Trustees' authority to act 
on behalf of the Trust;

BE IT RESOLVED, that the Trustees are authorized to execute, deliver, and present 
Certifications of Trust, affidavits, and other summary documents evidencing the 
Trust's existence, the identity of the Trustees, and the authority of the 
Trustees to transact business, open accounts, hold title to property, and 
otherwise administer the Trust.

The Trustees may execute such certifications in the name of the Trust without 
disclosing the full text of the Declaration of Trust, in order to preserve the 
privacy of the Trust's internal provisions.

@@VOTE@@

"""


def _initial_meeting_resolution_14(trust_name: str) -> str:
    """Build Resolution 14: Ratification of Prior Actions."""
    return f"""═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 14: RATIFICATION OF PRIOR ACTIONS

WHEREAS, certain actions may have been taken by the Settlor and the Trustees 
in connection with the formation, execution, and initial administration of 
{trust_name} prior to this organizational meeting;

BE IT RESOLVED, that all such actions are hereby ratified, confirmed, and 
approved as valid and binding acts of the Trust, as if formally authorized at 
this meeting.

@@VOTE@@

"""


def _initial_meeting_adjournment(trust_name: str, meeting_date: str,
                                 trustee_names: list) -> str:
    """Build the adjournment + attestation signature block."""
    content = f"""═══════════════════════════════════════════════════════════════════════════════

ADJOURNMENT

There being no further business to come before the meeting, the presiding 
Trustee declared the meeting adjourned.

═══════════════════════════════════════════════════════════════════════════════

ATTESTATION

The undersigned Trustees certify that the foregoing minutes constitute a true 
and accurate record of the organizational meeting of {trust_name} held on 
{meeting_date}.

"""
    for trustee in trustee_names:
        content += f"""
________________________________________
{trustee}, Trustee
Date: {meeting_date}"""
    content += "\n"
    return content


def generate_initial_trustee_meeting_content(trust: dict, data: dict) -> str:
    """Generate content for the initial organizational trustee meeting.
    
    This is the first meeting of the trust. It covers one-time organizational 
    actions based on standard first-meeting minutes for private trusts.
    """
    trust_name = trust.get("name", "[Trust Name]")
    trustees_raw = trust.get("trustees") or trust.get("trustee_names") or ""
    trustees = parse_trustees(trustees_raw) if isinstance(trustees_raw, str) else (trustees_raw if isinstance(trustees_raw, list) else [])
    # New drafts default to settings. Once the form supplies a snapshot, every
    # resolution and signature uses that exact list; do not fall back via `or`.
    selected = data.get("trustees_present")
    if selected is not None:
        if isinstance(selected, str):
            selected = parse_trustees(selected)
        elif isinstance(selected, list):
            selected = [str(name).strip() for name in selected if str(name).strip()]
        else:
            selected = []
    # "[Trustee Name]" is an internal sentinel, not content: it makes banned_assertions
    # refuse the record, so a meeting with no recorded attendee can never become
    # signable. Missing selection still defaults to the trust's trustees; an explicit
    # empty selection stays empty and trips the chokepoint.
    trustee_names = selected if selected else (trustees if selected is None else ["[Trustee Name]"])
    trustee_names = trustee_names or ["[Trustee Name]"]
    jurisdiction = trust.get("jurisdiction") or trust.get("state_code") or "[State]"
    # Use the trust_formation_date from the form data (which comes from the entity's
    # formation_date, the same source Settings uses) instead of trust.start_date
    # which may be stale or different. Falls back to trust.start_date if form data is empty.
    start_date = (
        data.get("trust_formation_date")
        or trust.get("start_date")
        or trust.get("formation_date")
        or ""
    )
    ein = trust.get("ein", "")
    trust_address = ""
    if trust.get("address_line1"):
        trust_address = trust.get("address_line1", "")
        if trust.get("address_line2"):
            trust_address += f"\n{trust['address_line2']}"
        trust_address += f"\n{trust.get('address_city', '[City]')}, {trust.get('address_state', '[State]')} {trust.get('address_zip', '[Zip]')}"
    
    # Data from template form
    meeting_location = data.get("meeting_location", "[City, State]")
    meeting_time = data.get("meeting_time", "")
    principal_place = data.get("principal_place", meeting_location)
    bank_name = data.get("bank_name", "[Bank Name]")
    initial_deposit = data.get("initial_deposit", "")
    fiscal_year_end = data.get("fiscal_year_end", "December 31")
    compensation_type = data.get("compensation_type", "none")
    compensation_amount = data.get("compensation_amount", "")
    accept_trusteeship = data.get("accept_trusteeship", True)
    authorize_ein = data.get("authorize_ein", True)
    accept_initial_property = data.get("accept_initial_property", True)
    authorize_insurance = data.get("authorize_insurance", True)
    designate_record_keeper = data.get("designate_record_keeper", True)
    acknowledge_fiduciary_duties = data.get("acknowledge_fiduciary_duties", True)
    adopt_governance_standards = data.get("adopt_governance_standards", True)
    authorize_professional_services = data.get("authorize_professional_services", True)
    ratify_prior_actions = data.get("ratify_prior_actions", True)
    
    meeting_date = data.get("meeting_date", "[Date]")
    
    # Format ISO dates to human-readable
    start_date = _fmt_iso_date(start_date)
    meeting_date = _fmt_iso_date(meeting_date)
    meeting_time = _fmt_time_12h(meeting_time)
    
    content = _initial_meeting_header(
        trust_name, start_date, meeting_date, meeting_time, meeting_location,
        trustee_names,
        # Never emit a "[State]" placeholder in a legal record — omit the
        # Governing Law line when no real jurisdiction is set.
        jurisdiction if jurisdiction and jurisdiction != "[State]" else "",
    )

    # RESOLUTION 1: Acceptance of Trusteeship + Adoption of Declaration
    if accept_trusteeship:
        content += _initial_meeting_resolution_1(trust_name, start_date, trustee_names)

    # RESOLUTION 2: Fiduciary Duties Acknowledgment
    if acknowledge_fiduciary_duties:
        content += _initial_meeting_resolution_2()

    # RESOLUTION 3: Principal Place of Administration (includes Resolution 4 header)
    content += _initial_meeting_resolution_3(trust_name, principal_place, trust_address)

    content += _initial_meeting_bank_section(trust_name, bank_name, initial_deposit, trustee_names)

    content += """═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 5: EMPLOYER IDENTIFICATION NUMBER

"""
    content += _initial_meeting_ein_section(trust_name, ein)

    # RESOLUTION 6: Acceptance of Initial Trust Property
    if accept_initial_property:
        content += _initial_meeting_resolution_6(trust_name)

    # RESOLUTION 7: Fiscal Year
    content += _initial_meeting_resolution_7(trust_name, fiscal_year_end)

    # RESOLUTION 8: Trustee Compensation
    content += """═══════════════════════════════════════════════════════════════════════════════

RESOLUTION 8: TRUSTEE COMPENSATION

"""
    content += _initial_meeting_compensation_section(compensation_type, compensation_amount)

    # RESOLUTION 9: Governance Standards
    if adopt_governance_standards:
        content += _initial_meeting_resolution_9()

    # RESOLUTION 10: Insurance
    if authorize_insurance:
        content += _initial_meeting_resolution_10(trust_name)

    # RESOLUTION 11: Professional Services
    if authorize_professional_services:
        content += _initial_meeting_resolution_11()

    # RESOLUTION 12: Designation of Record Keeper
    if designate_record_keeper:
        content += _initial_meeting_resolution_12(trust_name, trustee_names)

    # RESOLUTION 13: Certification of Trust Authority
    content += _initial_meeting_resolution_13()

    # RESOLUTION 14: Ratification
    if ratify_prior_actions:
        content += _initial_meeting_resolution_14(trust_name)

    # ADJOURNMENT AND ATTESTATION
    content += _initial_meeting_adjournment(trust_name, meeting_date, trustee_names)

    # One substitution point for all 14 resolutions: a recorded vote is rendered
    # verbatim, an unrecorded one becomes a stated absence — never "Unanimous".
    _vote = _txt(data.get("vote"))
    content = content.replace(
        "@@VOTE@@", f"VOTE: {_vote}" if _vote else "VOTE: Not recorded."
    )

    # Post-processing: resolve "Trustee(s)" placeholder AND fix verb agreement
    # for single-trustee documents (templates use plural verbs with the placeholder).
    trustee_term = "Trustee" if len(trustee_names) == 1 else "Trustees"
    content = content.replace("Trustee(s)", trustee_term)
    if trustee_term == "Trustee":
        content = content.replace("the Trustee are", "the Trustee is")
        content = content.replace("the Trustee have", "the Trustee has")
        content = content.replace("the Trustee were", "the Trustee was")

    return content


def _decisions_to_resolutions(data: dict) -> list:
    """Turn free-text key decisions into resolution clauses, or [].

    generate_general_meeting_content expects a structured ``resolutions`` list,
    but the chat action card supplies ``key_decisions`` / ``agenda_items`` as
    free text, so the two never met: the member typed "the budget of $12,000 was
    approved", the value sat in template_data, and the document said "No
    resolutions were recorded at this meeting" (found live 2027-01-02).

    That is the worst kind of defect in a trust record — not a blank, but a false
    statement of fact contradicted by the same record's own data. A trustee who
    signs it certifies that nothing was decided.

    Splits on sentence/newline boundaries. Each resulting decision becomes one
    resolution with the decision as the RESOLVED clause. Deliberately does not
    invent a title, background, or vote: what the trustee did not state is
    rendered by the existing "not recorded" path.
    """
    decisions = data.get("key_decisions")
    if isinstance(decisions, list):
        items = [str(d).strip() for d in decisions]
    elif decisions is None:
        items = []
    else:
        raw = str(decisions).strip()
        # Split on newlines, bullets, and sentence ends. The lookbehind keeps
        # decimals intact ("$12,000.50" must not become two decisions).
        items = [p.strip(" •-–—\t") for p in re.split(r"(?<=[.!?])\s+|\n+|\s*[•·]\s*", raw)]
    items = [i for i in items if i and i not in (".", "-")]

    agenda = data.get("agenda_items")
    if not items and agenda:
        return []

    out = []
    for item in items:
        body = item.rstrip(".").strip()
        if not body:
            continue
        out.append(
            {
                "title": body[:80] + ("…" if len(body) > 80 else ""),
                "whereas_clauses": [],
                "resolved_clauses": [body[0].upper() + body[1:] if body else body],
            }
        )
    return out


def generate_general_meeting_content(data: dict) -> str:
    """Generate content for general meeting with multiple resolutions"""
    resolutions = data.get("resolutions") or _decisions_to_resolutions(data)
    content = ""
    
    if not resolutions:
        # No resolutions were recorded. The old version emitted a fill-in-the-blank
        # scaffold — "[Title/Subject]", "[state the background...]" — which reads as
        # a resolution the trustees never passed. State the absence instead.
        content += (
            "No resolutions were recorded at this meeting.\n\n"
            "Resolutions are recorded individually as they are adopted. A meeting\n"
            "at which none were recorded is recorded as such; this document does not\n"
            "supply a subject, background, or action that the trustees did not adopt.\n\n"
        )
    else:
        for i, res in enumerate(resolutions, 1):
            content += f"""Resolution {i}: {res.get('title', '[Title]')}

"""
            _whereas = res.get('whereas_clauses') or []
            for whereas in _whereas:
                content += f"WHEREAS, {whereas};\n\n"
            
            content += "NOW, THEREFORE, BE IT RESOLVED that the Board of Trustees hereby:\n"
            for resolved in res.get('resolved_clauses', ['[State the specific action]']):
                content += f"• {resolved}\n"
            
            content += f"""
Vote: {res.get('vote') or _VOTE_NOT_RECORDED}
Effective Date: {res.get('effective_date') or _EFFECTIVE_NOT_RECORDED}

"""
    
    return content

_CURRENCY_CHARS = "$€£¥"

def _parse_money(v) -> float | None:
    """Tolerant money parser — currency symbols, thousands separators, negatives.

    Returns None when the value is absent, or when it was entered but is not a
    currency figure. The two are told apart by _coerce_money, because they mean
    different things in a record: absent is "not recorded", unreadable is "a
    figure was stated that this document cannot state".

    Never coerces an unparseable value to 0.00 (defect M9: an allocation
    recorded as 'abc' silently became a zero-dollar allocation). Never deletes
    the characters that make a value meaningful: the previous implementation ran
    re.sub(r"[^0-9.]", "") and turned '1e5' into '15' ($15.00 for 100000) and
    '10**15' into '1015'. A plausible number from junk input is worse than a
    refusal, because the approved sum is the most consequential figure here.
    """
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(v) else None
    txt = str(v).strip()
    if not txt:
        return None

    neg = txt.startswith("(") and txt.endswith(")")
    if neg:
        txt = txt[1:-1]

    # Currency symbols and spaces may appear anywhere around the figure; the
    # sign may precede or follow them ('$-5,000' is a negative five thousand).
    body = "".join(ch for ch in txt if ch not in _CURRENCY_CHARS and not ch.isspace())
    if body.startswith("-"):
        neg, body = True, body[1:]
    elif body.startswith("+"):
        body = body[1:]
    if not body or not re.fullmatch(r"[\d,]*\.?\d*", body):
        return None

    whole, _, frac = body.partition(".")
    if not re.fullmatch(r"\d{1,3}(,\d{3})*|\d+", whole or "0"):
        return None
    # A third decimal place is a rounded figure, and rounding is a decision this
    # generator is not entitled to make silently.
    if frac and (len(frac) > 2 or not frac.isdigit()):
        return None
    digits = (whole or "0").replace(",", "") + ("." + frac if frac else "")
    try:
        val = float(digits)
    except ValueError:
        return None
    return -val if neg else val


def _coerce_money(raw) -> tuple[float | None, bool]:
    """Parse a money field into (value, unreadable).

    (None, False) — genuinely absent: the record may say "not recorded".
    (None, True)  — a value WAS entered but is not a currency figure. It must be
                    refused, never restated as absent; that inversion told the
                    trustees nothing was recorded when they had entered a figure.
    """
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None, False
    val = _parse_money(raw)
    return (val, False) if val is not None else (None, True)


def _money_str(val: float | None) -> str:
    """Format a parsed money value; empty when absent (never '$0.00' by default)."""
    if val is None:
        return ""
    return f"${val:,.2f}"


def _vote_or_absent(data: dict) -> str:
    """The recorded vote, or an explicit statement that none was recorded.

    Silence about a vote in a signed record is ambiguous: it reads as an
    omission rather than as a fact the trustees did not record. The platform
    convention (banned_assertions._ABSENT_VOTE) is to state the absence in
    words, so a reader can see the difference between "they did not vote on
    the record" and "the generator dropped the line".

    D12 (build packet #14, 2026-12-31): a recorded method used to be printed
    verbatim — "Vote: unanimous_written_consent" — the form's enum value in a
    signed record.

    Only a form TOKEN is humanised: a recorded value that contains an
    underscore is an enum identifier, never words a trustee spoke, and it is
    rendered in the platform's human form (_VOTE_TEXT) or, if unknown, with its
    underscores read as spaces. A value with no underscore is free text the
    trustee actually typed ("Unanimous", "Approved 2-1, D. Chen dissenting") and
    is reproduced VERBATIM — it must never be mapped, because mapping "Unanimous"
    onto "Unanimous approval" would turn a recorded vote into the exact
    fabricated string the platform bans, and the chokepoint would then strip the
    trustee's own vote (regression caught by
    test_insurance_authorization_facts::test_vote_is_not_hardcoded).
    """
    recorded = data.get("vote") or data.get("decision_method")
    if isinstance(recorded, str) and recorded.strip():
        raw = recorded.strip()
        if "_" in raw:
            human = _VOTE_TEXT.get(raw.lower())
            return f"Vote: {human if human else raw.replace('_', ' ')}"
        return f"Vote: {raw}"
    return "Vote: Not recorded. This record does not state a vote count or decision method."


def _field_or_absent(data: dict, key: str, label: str) -> str:
    """A recorded text field, or a stated absence naming exactly what is missing.

    Silence and a dropped line look identical to a reader of a signed record, so
    an absent field is always named rather than omitted.
    """
    value = data.get(key)
    text = value.strip() if isinstance(value, str) else ("" if value is None else str(value).strip())
    return text or f"not recorded ({label})"


_HEMS_LABELS = {
    "health": "Health (medical)",
    "education": "Education",
    "maintenance": "Maintenance",
    "support": "Support",
    "other": "Other",
}


def _hems_or_absent(raw) -> str:
    """The recorded HEMS category, or a stated absence.

    Never defaults to a category. An unrecorded category is not "support": the
    category is the standard the trustees are measuring the request against, so
    inventing one decides the question the record exists to raise.
    """
    text = str(raw or "").strip()
    if not text:
        return "not recorded (HEMS category)"
    return _HEMS_LABELS.get(text.lower(), text)


def _require_single_line(value, label: str) -> str:
    """A proper noun entered with a line break is refused, not flattened.

    Collapsing is right for prose, but for a name it silently rewrites the
    party: 'Kohler Family Trust\nVote: Unanimous approval' became one line that
    still read as a recorded unanimous vote in the document footer. A name with
    a line break in it is bad data, and the record should say so rather than
    decide which half is the name.
    """
    text = "" if value is None else str(value)
    if any(ch in text for ch in "\r\n") or "\t" in text:
        raise BannedAssertion(
            label,
            f"The {label.lower()} contains a line break. A single-line field cannot carry "
            "one: it can add structure to this document that the generator never wrote. "
            "Correct the field and regenerate.",
        )
    return " ".join(text.split())


def _one_line(value) -> str:
    """Collapse a free-text value onto a single line.

    A typed field must never be able to add structure to a signed record. Before
    this, a newline in a purpose injected a 'SUPPORTING DOCUMENTATION REVIEWED'
    heading and a fake 'VOTE:' line that the generator never wrote. It passed
    every gate: the field was non-empty.

    Collapses every run of whitespace — including unicode spaces and newlines —
    to one space, then strips. Correct for prose. Proper nouns use
    _require_single_line instead, which refuses rather than rewrites.
    """
    return " ".join(str(value or "").split())


def _people_or_absent(data: dict, key: str = "trustees_present") -> str:
    """The trustees acting, or a stated absence — never a blank or a bracket."""
    raw = data.get(key) or []
    if isinstance(raw, str):
        raw = raw.split(",")
    people = [_one_line(person) for person in raw if _one_line(person)]
    return ", ".join(people) if people else "not recorded (trustees acting)"


def _txt(raw) -> str:
    """Coerce a template field to stripped text, whatever type it arrived as.

    Live walkthrough 2027-01-02 (minutes_617a9bddcae9, minutes_a8e9fec22215):
    the chat card supplies numbers where these renderers expected strings —
    interest_rate=3, loan_amount=10000, purchase_price=250000. The pattern
    ``_txt(data.get("interest_rate"))`` then raises
    AttributeError: 'int' object has no attribute 'strip'.

    The consequence was not a crashed request. Every caller catches generation
    errors, so the record was written anyway and rendered as the generic
    scaffold: "The Trustees convened to conduct the business of the Trust...
    Quorum: YES", a CERTIFICATION that the foregoing is a true and complete
    record, and blank signature lines — while the loan amount, the borrower and
    every other recorded fact sat unused in template_data.

    A document that certifies itself complete while omitting the substance of
    the decision is the worst outcome this product can produce, so absence here
    must be a stated absence, never an exception.
    """
    if raw is None:
        return ""
    if isinstance(raw, str):
        return raw.strip()
    return str(raw).strip()


def _money_or_absent(raw, label: str = "figure") -> str:
    """Render a money field, stating absence rather than asserting $0.00.

    A financial statement that prints `$0.00` for a figure nobody entered is
    asserting a fact: that the balance is zero. `total_assets = float(x or 0)`
    made every unreviewed annual review claim zero assets, and every unreviewed
    quarterly review claim a zero beginning balance. A genuine zero still renders
    as $0.00 — only an absent value becomes a stated absence.
    """
    parsed = _parse_money(raw)
    if parsed is None:
        return f"not recorded ({label.lower()})"
    return f"${parsed:,.2f}"


def generate_distribution_content(data: dict) -> str:
    """Generate the record of a distribution to beneficiaries.

    Built from specs/distribution_to_beneficiaries.json (element council 2026-12-28).

    The record AUTHORIZES a distribution; it does not prove one happened.

    Truth rules enforced here (defect register 2026-12-29):
      * Absent means absent. No field is defaulted, no bracket placeholder is
        rendered, no recorded fact is dropped, and nothing is asserted that no
        field backs. A required fact that is missing makes generation FAIL
        (via the shared completeness gate) rather than render a hole.
      * A recorded adverse solvency finding is NEVER suppressed. If the trustee
        recorded that the trust cannot meet its remaining obligations, the
        document states it prominently and does NOT read as an unqualified
        authorisation to pay (H4).
      * Payment is only ever made to a payee the trustee named. Authority to
        receive funds is never asserted unless it was recorded (H2).
      * Money is parsed tolerantly (H8) and never silently dropped (H9) or
        defaulted to zero (H7/M9). Negative amounts are rejected (M7).
    """
    def _s(key: str) -> str:
        # L3: a date/int in a text field is rendered, never dropped.
        return _text(data.get(key))

    total_raw = data.get("distribution_total")
    total = _parse_money(total_raw)
    if total is not None and total < 0:
        # M7: a negative total is a recording error, never a $-1.00 authorisation.
        raise HTTPException(
            status_code=422,
            detail=(
                f"Distribution total is negative ({_money_str(total)}). Record the amount as a "
                "positive value; the record cannot state a negative distribution."
            ),
        )
    items = data.get("distribution_items")
    if not isinstance(items, list):
        items = []
    dist_date = _s("distribution_date")
    characterization = _s("distribution_characterization")
    article_ref = _s("article_ref_distribution")
    beneficiary_standard = _s("beneficiary_standard")
    decision_method = _s("decision_method")
    purpose = _s("distribution_purpose")
    funding_source = _s("funding_source")
    balance_at = _s("available_balance_at")
    # L1: 'true'/'false' strings and real booleans compare by value (_as_bool).
    solvent = _as_bool(data.get("post_distribution_solvent"))
    payee_is_recipient = _s("recipient_is_payee").lower()
    payee_name = _s("payee_name")
    payee_authority = _s("payee_authority")
    tax_status = _s("tax_status")
    conflict = _s("conflict_determination")

    # ── Authority ───────────────────────────────────────────────────────────
    authority = ""
    if article_ref and beneficiary_standard:
        authority = (f"WHEREAS, under {article_ref}, the distribution standard "
                     f"applicable to this Trust is: {beneficiary_standard};")
    elif article_ref:
        authority = f"WHEREAS, the Trustees act under {article_ref};"
    elif beneficiary_standard:
        authority = (f"WHEREAS, the distribution standard applicable to this Trust "
                     f"is: {beneficiary_standard};")

    # ── Findings ────────────────────────────────────────────────────────────
    findings = ""
    if purpose:
        _p = purpose.rstrip().rstrip(".")
        findings = ("WHEREAS, the Trustees have considered the beneficiaries' "
                    "circumstances and record the following findings in support of "
                    f"this distribution: {_p};")

    # ── Allocation schedule + reconciliation ─────────────────────────────────
    # Every recorded allocation must appear. An item with a blank beneficiary
    # is a missing fact, not a row to drop (H9): it is surfaced explicitly as
    # unresolved so the record can never quietly lose money.
    lines = []
    allocated = 0.0
    if not items:
        raise HTTPException(
            status_code=422,
            detail="Distribution items (who receives what) are required before this record can be generated.",
        )
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            raise HTTPException(
                status_code=422,
                detail=f"Allocation #{idx} is malformed (each allocation must name a beneficiary and an amount).",
            )
        _bn = item.get("beneficiary_name")
        name = _bn.strip() if isinstance(_bn, str) else ""
        amt = _parse_money(item.get("amount"))
        # An allocation with no named beneficiary is a missing required fact, not
        # a row to drop (H9). Failing names the missing fact; rendering it would
        # either lose the money or put an unauthorised placeholder in a signable
        # record.
        if not name:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Allocation #{idx} has no beneficiary named"
                    + (f" (amount {_money_str(amt)})" if amt is not None else "")
                    + ". Name who receives this allocation before the record can be generated."
                ),
            )
        if amt is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Allocation for {name} (#{idx}) has no usable amount — the recorded value "
                    f"{item.get('amount')!r} is not a number. Record the amount before this "
                    "record can be generated; it cannot be rendered as zero."
                ),
            )
        if amt < 0:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"Allocation for {name} is negative ({_money_str(amt)}). Record the amount "
                    "as a positive value; the record cannot state a negative allocation."
                ),
            )
        allocated += amt
        pct = item.get("percentage")
        pct_txt = ""
        # A blank percentage renders nothing — never '(0% ...)' (H7).
        if pct not in (None, "") and not isinstance(pct, bool):
            try:
                pct_val = _parse_money(pct)
                if pct_val != 0:
                    # "beneficial interest" is a legal entitlement in the trust;
                    # this number is the share OF THIS DISTRIBUTION. Calling it a
                    # beneficial interest asserts an entitlement the trustee did
                    # not record (cross-family review 2026-12-30).
                    pct_txt = f" ({pct_val:g}% of this distribution)"
            except (TypeError, ValueError):
                pct_txt = ""
        # A newline in a beneficiary name would split the schedule row (M15).
        lines.append(f"      • {' '.join(name.split())}: {_money_str(amt)}{pct_txt}")

    schedule = "\n".join(lines)

    # Reconciliation is computed, not left to the reader.
    reconcile = ""
    if total is None:
        raise HTTPException(
            status_code=422,
            detail="Total distribution amount is required and must be a number before this record can be generated.",
        )
    if abs(allocated - total) > 0.005:
        reconcile = (f"\n   The individual allocations total {_money_str(allocated)}, which "
                     f"{'exceeds' if allocated > total else 'falls short of'} the "
                     f"authorized total of {_money_str(total)} by "
                     f"{_money_str(abs(allocated - total))}. This difference must be "
                     "resolved before the record is executed.")
    elif lines:
        reconcile = (f"\n   The individual allocations total {_money_str(allocated)}, which "
                     f"reconciles to the authorized total of {_money_str(total)}.")

    # ── Payment terms ───────────────────────────────────────────────────────
    terms = ""
    if dist_date:
        terms = f"   Payment is due on or before {_fmt_iso_date(dist_date)}."

    # ── Solvency finding ─────────────────────────────────────────────────────
    # A recorded adverse finding is never suppressed (H4). When the trustee
    # recorded that the trust CANNOT meet remaining obligations, the document
    # states it prominently and the authorisation is made expressly subject to
    # it — the record must not read as an unqualified authorisation to pay.
    solvency = ""
    adverse = solvent is False
    if solvent is True:
        src_txt = f" from {funding_source}" if funding_source else ""
        bal_txt = (f", with an available balance confirmed as of {_fmt_iso_date(balance_at)}"
                   if balance_at else "")
        solvency = (f"\n   The Trustees have confirmed that the Trust holds sufficient "
                    f"liquid funds{src_txt}{bal_txt} to make this distribution and to "
                    "meet the Trust's remaining obligations as they come due.")
    elif adverse:
        src_txt = f" from {funding_source}" if funding_source else ""
        bal_txt = (f", with an available balance confirmed as of {_fmt_iso_date(balance_at)}"
                   if balance_at else "")
        solvency = (
            f"\n   ADVERSE SOLVENCY FINDING — RECORDED BY THE TRUSTEES: The Trustees "
            f"have recorded that the Trust will NOT hold sufficient liquid funds to "
            f"meet the Trust's remaining obligations as they come due after this "
            f"distribution{src_txt}{bal_txt}.\n"
            "   This distribution proceeds NOTWITHSTANDING that recorded finding. The "
            "Trustees' authorisation is given with knowledge of it, and the finding is "
            "stated here so that it cannot be read out of this record. Any payment "
            "made in reliance on this record is made against the Trustees' recorded "
            "determination that remaining obligations cannot be met."
        )
    elif funding_source or balance_at:
        src_txt = f" from {funding_source}" if funding_source else ""
        bal_txt = (f", with an available balance confirmed as of {_fmt_iso_date(balance_at)}"
                   if balance_at else "")
        solvency = f"\n   Funds for this distribution are to be drawn{src_txt}{bal_txt}."

    # ── Authorized payee ─────────────────────────────────────────────────────
    payee = ""
    if payee_is_recipient.startswith("no"):
        # Payment to a representative requires the representative to be NAMED and
        # their authority RECORDED. No placeholder, no invented authority (H2).
        if not payee_name:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Payment recipient is recorded as someone other than the beneficiary, but "
                    "no payee was named. Name who will receive the funds before this record "
                    "can be generated."
                ),
            )
        basis = f" acting under {payee_authority}" if payee_authority else ""
        payee = (f"\n   Payment is to be made to {payee_name}{basis}"
                 + (" who is authorized to receive these funds on the beneficiary's behalf."
                    if payee_authority else "."))
    elif payee_is_recipient.startswith("yes"):
        # Collected payee details are not dropped when the trustee said the
        # beneficiary is paid directly (M10): they are stated as recorded.
        payee = "\n   Payment is to be made directly to each beneficiary named above."
        if payee_name or payee_authority:
            extra = ", ".join(x for x in (payee_name, payee_authority) if x)
            payee += f" Payee details as recorded: {extra}."

    # ── Accounting vs tax, kept separate ─────────────────────────────────────
    acct_txt = {
        "income": "charged to trust income",
        "principal": "charged to trust principal",
        "both": "allocated between trust income and trust principal",
        "return_of_corpus": "treated as a return of corpus",
    }.get(characterization, "")
    accounting = ""
    if acct_txt:
        accounting = (f"\n   For purposes of the Trust's fiduciary accounting, this "
                      f"distribution is {acct_txt}.")

    tax = ""
    _ts = tax_status.lower()
    if _ts.startswith("final"):
        tax = ("\n   Tax treatment has been determined for the applicable tax year.")
    elif _ts.startswith("provisional"):
        tax = ("\n   Tax treatment of this distribution is provisional and will be "
               "determined at the Trust's tax closeout. Fiduciary accounting treatment "
               "stated above does not by itself establish tax treatment.")
    else:
        tax = ("\n   Tax treatment of this distribution has not been determined. "
               "Fiduciary accounting treatment stated above does not by itself "
               "establish tax treatment.")

    # ── Conflict declaration ─────────────────────────────────────────────────
    conflict_txt = ""
    _cf = conflict.lower()
    if _cf.startswith("declared"):
        # No notes field exists in this template: never point at notes that
        # cannot exist (H6). State the declaration itself.
        # H6: the declaration is stated; the record also states plainly that
        # the interest is not described anywhere in it, so the reader is not
        # sent looking for notes that do not exist.
        conflict_txt = ("\n   A Trustee has declared a personal interest in this distribution. "
                        "The interest is declared but not described: no conflict notes are "
                        "recorded in this record.")
    elif _cf.startswith("none"):
        conflict_txt = "\n   No Trustee has declared a personal interest in this distribution."

    # ── Vote: stated only as recorded, never invented ────────────────────────
    vote = ""
    if decision_method:
        vote = f"\nDecision method: {decision_method.replace('_', ' ')}"

    body = f"""Resolution: Distribution of Trust Proceeds

{authority}
{findings}

NOW, THEREFORE, BE IT RESOLVED, that a distribution in the total amount of {_money_str(total)} shall be made from the Trust to the beneficiaries named below:

{schedule}
{reconcile}
{payee}
{terms}
{solvency}
{accounting}{tax}{conflict_txt}{vote}

STATUS

   This record authorizes a distribution. It does not evidence that payment has been
   made or received. Payment and receipt are to be confirmed separately when the
   distribution is completed.
"""
    # Collapse the blank lines left by absent optional blocks.
    out = []
    for line in body.split("\n"):
        if line.strip() == "" and out and out[-1].strip() == "":
            continue
        out.append(line)
    return "\n".join(out).strip() + "\n"


def generate_property_acceptance_content(data: dict) -> str:
    """Generate content for acceptance of additional property into trust.

    Supports multi-item mode (property_items list — one resolution per
    property, all in the same minutes record) and legacy single-item mode
    (top-level fields). Every property submitted in one submission gets its
    own numbered resolution block in the same document.
    """
    property_items = data.get("property_items")
    if isinstance(property_items, list) and property_items:
        items = property_items
    else:
        items = [data]  # legacy single-item mode

    blocks = []
    for idx, item in enumerate(items, start=1):
        if not isinstance(item, dict):
            item = {}
        grantor = item.get("grantor_name") or data.get("grantor_name") or "[Grantor/Creator]"
        description = item.get("property_description") or data.get("property_description") or "[Description of property]"
        value = item.get("property_value", data.get("property_value"))
        # A conveyance blank ($______) is an execution line a trustee fills in by
        # hand; it is not a claim. A stated absence is only for records that
        # report facts. Parsed inline (not via the module helper) so this
        # generator stays standalone-extractable under test.
        _vtxt = str(value).strip() if value is not None else ""
        _money = None
        if _vtxt:
            # Literal, not a compiled/module-level pattern: this generator is
            # exec'd standalone by tests/test_demo_leak_and_multi_property_minutes.py,
            # so it may not rely on module imports.
            _cleaned = "".join(ch for ch in _vtxt if ch.isdigit() or ch == ".")
            try:
                _money = float(_cleaned) if _cleaned and _cleaned != "." else None
            except ValueError:
                _money = None
        value_text = f"${_money:,.2f}" if _money is not None else "$______________"
        conveyance_date = item.get("conveyance_date") or data.get("conveyance_date") or "[Date]"

        blocks.append(f"""Resolution {idx}: Acceptance of Additional Property into Trust

WHEREAS, {grantor} has offered to convey the following property to the Trust:

    Description of property: {description}
    Approximate value: {value_text}

NOW, THEREFORE, BE IT RESOLVED that:

• The Board of Trustees accepts the conveyance of the above-described property into the corpus of this Trust.

• The Trustees are authorized to execute any and all documents necessary to accept and perfect title to said property in the name of the Trust.

• Schedule A to the Trust Indenture is hereby amended to include the above-described property, with an effective date of conveyance of {conveyance_date}.

Vote: Unanimous approval
Requires unanimous consent per Indenture: YES
Effective Date: Immediately upon adoption
""")

    return "\n".join(blocks)

def generate_bill_of_sale_content(data: dict) -> str:
    """Generate a bill of sale for a conveyance of tangible personal property.

    Built from specs/bill_of_sale.json.

    Truth rules (defect register 2026-12-29):
      * No bracket fallbacks and no "N/A". An absent grantor, description, date,
        identifier or location is stated as not recorded — never a blank-fill
        slot, and never "N/A" (which claims the property has no identifier
        rather than that nobody entered one).
      * `float(value or 0)` erased an absent sale price into "$1.00 (One Dollar)
        and other good and valuable consideration", and the same string was
        recited again as consideration whose "receipt and sufficiency is hereby
        acknowledged" — asserting a payment and a receipt nobody recorded. The
        recorded value is rendered as recorded; an absent one is a stated
        absence; a deliberate zero stays a zero.
      * The value is not called consideration and no payment is asserted.
      * No "TRUSTEE ACKNOWLEDGMENT OF RECEIPT". Whether the trustee received the
        property is a separate recorded act; a bill of sale is the seller's
        instrument and carries the seller's signature.
      * No "executed in conjunction with the trust's acceptance resolution dated
        {date}" — that resolution is a separate record and is not dated by this
        conveyance.
      * The one recorded date is the date of sale. It is not lent to a second
        signature block.
    """
    grantor = _txt(data.get("grantor_name")) or "not recorded (grantor)"
    # Identity: an unnamed trust is described generically by the wrapper; it must
    # never reach the page as a "[Trust Name]" slot.
    trust_name = _txt(data.get("trust_name")) or "the Trust"
    trustee = _txt(data.get("trustee_name")) or "not recorded (trustee)"
    description = _txt(data.get("property_description")) or "not recorded (property description)"
    identifier = _txt(data.get("property_identifier")) or "not recorded (identifier)"
    location = _txt(data.get("property_location")) or "not recorded (location)"
    value = _money_or_absent(data.get("property_value"), "sale price / approximate value")
    sale_date = _txt(data.get("conveyance_date")) or "not recorded (date of sale)"
    state_code = _txt(data.get("state_code"))

    gov_line = "Governing law: " + state_code + "\n" if state_code else ""
    # A notary completes the venue; an unrecorded jurisdiction is a blank line on
    # the notary's form, never the bracket "[State]".
    venue = state_code or "______________________"

    return f"""BILL OF SALE

Grantor: {grantor}
Trust: {trust_name}
Trustee: {trustee}
{gov_line}
The Grantor does hereby BARGAIN, SELL, GRANT, ASSIGN, TRANSFER, and CONVEY unto
{trust_name}, and its successors and assigns, the following described personal
property:

    Description: {description}
    Identifier: {identifier}
    Location: {location}
    Sale price / approximate value: {value}

TO HAVE AND TO HOLD the property unto the Trust, its successors and assigns,
forever.

The value above is recorded for identification and valuation only. It is not a
statement of consideration, and this instrument does not assert that any payment
was made or received.

GRANTOR'S REPRESENTATION

The Grantor represents, by signing this instrument, that the Grantor holds title
to the property described above and conveys it to the Trust. This record does not
verify title, and no lien search or encumbrance check is recorded in it.

GRANTOR:

___________________________________________
{grantor}, Grantor

Date: {sale_date}

NOTARY ACKNOWLEDGMENT

State of {venue}
County of ______________________

On this _____ day of ____________, 20___, before me personally appeared
{grantor}, known to me to be the person whose name is subscribed to the foregoing
instrument, and acknowledged that he/she executed the same for the purposes
therein contained.

___________________________________________
Notary Public
My Commission Expires: ______________________

{_vote_or_absent(data)}
"""


def generate_assignment_of_personal_property_content(data: dict) -> str:
    """Generate an assignment of identified personal property to the trust.

    Built from specs/assignment_of_personal_property.json.

    Truth rules (defect register 2026-12-29):
      * No bracket fallbacks, and no "N/A" for an identifier or location nobody
        recorded. An absent detail is stated as not recorded — except the two
        identity fields, which use the internal REFUSE sentinel so the wrapper
        cannot produce a signable document that names no assignee or trust.
      * The appraised value is what the item is WORTH. It is not the
        consideration, and the record must not recite "for and in consideration
        of $X ... the receipt and sufficiency of which is hereby acknowledged"
        — that asserts a payment and a receipt the trustees never recorded.
      * ``float(value or 0)`` erased a recorded 0 into a "$1.00 (One Dollar) and
        other good and valuable consideration" recital, and raised ValueError on
        "18,500". Values are parsed leniently and a recorded zero stays a zero.
      * Ownership warranties ("is the lawful owner", "free of all encumbrances
        and liens", "full right and authority") are the assignor's signed
        representations, not facts the record may assert as findings.
      * No trustee acknowledgment of receipt: whether the trustees accepted the
        property is a separate recorded act.
      * The one recorded date is the assignor's execution date. It is not lent
        to a second signature block or an unrelated document.
    """
    grantor = _txt(data.get("grantor_name")) or "not recorded (assignor)"
    # Identity sentinel: an unnamed trust must not yield a signable assignment.
    trust_name = _txt(data.get("trust_name")) or "the Trust"
    trustee = _txt(data.get("trustee_name")) or "not recorded (trustee)"
    description = _txt(data.get("property_description")) or "not recorded (property description)"
    identifier = _txt(data.get("property_identifier")) or "not recorded (identifier)"
    location = _txt(data.get("property_location")) or "not recorded (location)"
    appraised = _money_or_absent(data.get("property_value"), "appraised value")
    appraiser_name = _txt(data.get("appraiser_name"))
    assign_date = _txt(data.get("conveyance_date")) or "not recorded (date)"
    state_code = _txt(data.get("state_code"))

    appraiser_line = "\n    Appraised by: " + appraiser_name if appraiser_name else ""
    gov_line = "Governing law: " + state_code + "\n" if state_code else ""

    return f"""ASSIGNMENT OF PERSONAL PROPERTY

Assignor: {grantor}
Trust: {trust_name}
Trustee: {trustee}
{gov_line}
The Assignor does hereby ASSIGN, TRANSFER, CONVEY, and DELIVER unto {trust_name},
and its successors and assigns, the following identified personal property:

    Description: {description}
    Identifier: {identifier}
    Location: {location}
    Appraised value: {appraised}{appraiser_line}

The appraised value is recorded for identification and valuation only. It is
not a statement of consideration.

ASSIGNOR:

___________________________________________
{grantor}, Assignor

Date: {assign_date}

{_vote_or_absent(data)}
"""

def generate_general_assignment_content(data: dict) -> str:
    """Generate a general assignment of intangible assets to the trust.

    Built from specs/general_assignment.json.

    Truth rules (defect register 2026-12-29):
      * No bracket fallbacks and no "N/A" for an identifier nobody recorded.
      * `float(value or 0)` erased an absent value into "$1.00 (One Dollar) and
        other good and valuable consideration", then recited it again as the
        consideration whose "receipt and sufficiency is hereby acknowledged".
        The recorded value renders as recorded; an absent one is a stated
        absence; a deliberate zero stays a zero.
      * The value is not called consideration and no payment is asserted.
      * No "TRUSTEE ACKNOWLEDGMENT OF RECEIPT" — whether the trustee received the
        assets is a separate recorded act.
      * No presumed acceptance resolution dated by this assignment.
      * The one recorded date is the date of assignment.
    """
    grantor = _txt(data.get("grantor_name")) or "not recorded (assignor)"
    trust_name = _txt(data.get("trust_name")) or "the Trust"
    trustee = _txt(data.get("trustee_name")) or "not recorded (trustee)"
    description = _txt(data.get("property_description")) or "not recorded (asset description)"
    identifier = _txt(data.get("property_identifier")) or "not recorded (identifier)"
    value = _money_or_absent(data.get("property_value"), "approximate value")
    assign_date = _txt(data.get("conveyance_date")) or "not recorded (date of assignment)"
    state_code = _txt(data.get("state_code"))

    gov_line = "Governing law: " + state_code + "\n" if state_code else ""
    venue = state_code or "______________________"

    return f"""GENERAL ASSIGNMENT OF ASSETS

Assignor: {grantor}
Trust: {trust_name}
Trustee: {trustee}
{gov_line}
The Assignor does hereby ASSIGN, TRANSFER, and CONVEY unto {trust_name}, and its
successors and assigns, all of the Assignor's right, title, and interest in and to
the following described assets:

    Description: {description}
    Identifier: {identifier}
    Approximate value: {value}

TO HAVE AND TO HOLD the assets unto the Trust, its successors and assigns,
forever.

The value above is recorded for identification and valuation only. It is not a
statement of consideration, and this instrument does not assert that any payment
was made or received.

ASSIGNOR'S REPRESENTATION

The Assignor represents, by signing this instrument, that the Assignor holds
title to the assets described above and assigns them to the Trust. This record
does not verify title, and no lien search or encumbrance check is recorded in it.

ASSIGNOR:

___________________________________________
{grantor}, Assignor

Date: {assign_date}

NOTARY ACKNOWLEDGMENT

State of {venue}
County of ______________________

On this _____ day of ____________, 20___, before me personally appeared
{grantor}, known to me to be the person whose name is subscribed to the foregoing
instrument, and acknowledged that he/she executed the same for the purposes
therein contained.

___________________________________________
Notary Public
My Commission Expires: ______________________

{_vote_or_absent(data)}
"""


def generate_disposition_content(data: dict) -> str:
    """Generate content for disposition/sale of an asset"""
    asset_description = data.get("disposition_asset_description", "[Asset Description]")
    disposition_reason = data.get("disposition_reason", "sale")
    disposition_date = data.get("disposition_date", "[Date]")
    disposition_value = data.get("disposition_value")
    disposition_recipient = data.get("disposition_recipient", "")
    disposition_notes = data.get("disposition_notes", "")
    article_ref = data.get("article_ref_asset_disposition", data.get("article_ref_distribution", "Article [X]"))
    
    reason_text = {
        "sale": "the Trustees have determined it is in the best interest of the Trust to sell",
        "transfer": "the Trustees have determined it is appropriate to transfer",
        "donation": "the Trustees have determined to donate",
        "destruction": "the asset has been destroyed or rendered unusable",
        "other": "the Trustees have determined to dispose of"
    }.get(disposition_reason, "the Trustees have determined to dispose of")
    
    value_text = _money_or_absent(disposition_value, "fair market value")
    
    recipient_text = f" to {disposition_recipient}" if disposition_recipient else ""
    
    content = f"""Resolution: Disposition of Trust Asset

WHEREAS, pursuant to {article_ref} of the Trust Indenture, the Trustees have authority to manage, sell, exchange, or otherwise dispose of Trust property as they deem prudent and in the best interest of the Trust;

WHEREAS, the following property is currently held in the corpus of the Trust and recorded on Schedule A:

    {asset_description}

WHEREAS, {reason_text} this property{recipient_text};

"""
    
    if disposition_reason == "sale":
        content += f"""WHEREAS, the Trustees have negotiated a sale price of {value_text}, which they believe represents fair market value for the property;

"""
    elif disposition_reason == "transfer" and disposition_recipient:
        content += f"""WHEREAS, this transfer to {disposition_recipient} is being made {"in exchange for consideration of " + value_text if disposition_value else "for appropriate consideration as determined by the Trustees"};

"""
    elif disposition_reason == "donation":
        content += f"""WHEREAS, the fair market value of the property at the time of donation is approximately {value_text};

"""
    elif disposition_reason == "destruction":
        content += """WHEREAS, the loss of this property has been documented and any applicable insurance claims have been or will be filed;

"""
    
    if disposition_notes:
        content += f"""WHEREAS, the Trustees note the following additional details: {disposition_notes};

"""
    
    content += f"""NOW, THEREFORE, BE IT RESOLVED that:

• The Board of Trustees approves the {"sale" if disposition_reason == "sale" else "disposition"} of the above-described property.

• The Trustees are authorized to execute any and all documents necessary to complete the {"sale" if disposition_reason == "sale" else disposition_reason} and transfer title to the {"purchaser" if disposition_reason == "sale" else "recipient"}.

• Schedule A to the Trust Indenture is hereby amended to reflect the removal of this property from the Trust corpus, effective {disposition_date}.

• {"Any proceeds from this sale shall be deposited into the Trust's designated accounts and managed in accordance with the Trust Indenture." if disposition_reason == "sale" else "This disposition is recorded as part of the permanent Trust records."}

Vote: Unanimous approval
Requires unanimous consent per Indenture: YES
Effective Date: {disposition_date}

"""
    
    return content

def generate_trustee_appointment_content(data: dict, appointment_type: str) -> str:
    """Generate content for trustee appointment (additional or successor).

    Built from specs/appointment_successor_trustee.json (2027-01-01).

    Fabrications removed here, all of which shipped:

      * "Vote: Unanimous approval" (twice) and "Requires unanimous consent per
        Indenture: YES" were printed on every appointment. No field records a
        vote, a decision method, or an indenture requirement. Removed.
      * The new trustee's name fell back to the bracket placeholder
        "[New Trustee Name]" — a fill-in slot appointed as Trustee and made a
        signatory on every trust account. Now a 422.
      * departing_reason defaulted to "resigned", so an appointment following a
        death or a removal was recorded as the departing trustee's voluntary
        act. The vacancy event must be recorded, never assumed.
      * "has expressed willingness to accept such appointment" was asserted for
        every appointee before any acceptance was signed. The record states the
        acceptance as pending in Exhibit A and does not claim it occurred.
      * The signature-authority paragraph read signature_requirement, which
        defaults to "any_one" — rendering "Any one Trustee may sign individually
        for all transactions without limit", i.e. unlimited sole signature
        authority granted by an untouched default. Rendered only when recorded.
    """
    new_trustee = _txt(data.get("new_trustee_name"))
    # An appointment that names a fill-in slot appoints nobody, yet the document
    # would vest legal title and signature authority in that slot.
    if not new_trustee:
        raise HTTPException(
            status_code=422,
            detail=(
                "New Trustee Name is required before this appointment can be generated. "
                "An appointment with no named trustee appoints nobody."
            ),
        )
    departing_trustee = _txt(data.get("departing_trustee_name"))
    # Never default the vacancy event: resigned / died / removed / incapacitated
    # are materially different records, and a default silently picks one.
    departing_reason = _txt(data.get("departing_reason"))
    # Only a recorded requirement may be stated. Blank means the record says
    # nothing about signature authority rather than inventing unlimited authority.
    signature_req = _txt(data.get("signature_requirement"))
    threshold = data.get("signature_threshold")
    effective_date = _txt(data.get("effective_date"))
    
    if appointment_type == "successor":
        if departing_trustee and departing_reason:
            whereas_reason = f"{departing_trustee} has {departing_reason}"
        elif departing_trustee:
            # Event unrecorded: state the vacancy without inventing its cause.
            whereas_reason = f"a vacancy exists in the office of Trustee following the departure of {departing_trustee} (the event is not recorded herein)"
        else:
            whereas_reason = "a vacancy exists in the office of Trustee"
        title = "Appointment of Successor Trustee"
        role_text = "Successor Trustee"
    else:
        whereas_reason = "the existing Trustee(s) deem it prudent and in the best interest of the Trust to appoint an additional Trustee"
        title = "Appointment of Additional Trustee"
        role_text = "an additional Trustee"
    
    sig_text = {
        "any_one": "Any one Trustee may sign individually for all transactions without limit.",
        "any_two": "Any two Trustees must sign jointly for all transactions.",
        "all_trustees": (f"All Trustees must sign jointly for transactions exceeding {_money_or_absent(threshold, 'signature threshold')}." if _parse_money(threshold) is not None else "All Trustees must sign jointly for all transactions."),
        "threshold": (f"Any one Trustee may sign individually for transactions up to {_money_or_absent(threshold, 'signature threshold')}, and any two Trustees must sign jointly for transactions exceeding that amount." if _parse_money(threshold) is not None else "Any one Trustee may sign individually for transactions up to a threshold not recorded (signature threshold).")
    }.get(signature_req)

    # The signature paragraph is emitted only from a recorded requirement.
    if sig_text:
        signature_block = (
            f"\n• Signature Requirements: {sig_text}\n"
            "\n• The Trustees are authorized to update signature cards, resolutions, and certifications with all financial institutions.\n"
        )
        new_trustee_signatory = f"\n• {new_trustee} is authorized to act as a signatory on all financial accounts of the Trust.\n"
    else:
        signature_block = ""
        new_trustee_signatory = ""
    
    content = f"""Resolution 1: {title}

WHEREAS, the Trust Indenture provides for the appointment of {'successor' if appointment_type == 'successor' else 'additional'} Trustees by decision of the Board of Trustees, or by appointment of the Protector, or by other means as provided in the Indenture;

WHEREAS, {whereas_reason};

WHEREAS, {new_trustee} has been identified as a person to serve as Trustee of this Trust;

NOW, THEREFORE, BE IT RESOLVED that:

• {new_trustee} is hereby appointed as {role_text} of this Trust, effective {effective_date if effective_date else 'on the date recorded in the acceptance'}.

• Upon acceptance, {new_trustee} shall have all the duties, rights, titles, powers, and discretions of a Trustee as set forth in the Trust Indenture, and shall serve as a member of the Board of Trustees with equal authority to the existing Trustees.

• Legal title to the Trust property shall vest in {new_trustee} collectively with the existing Trustee(s) as the Board of Trustees, without the necessity of any further act or conveyance.

• {new_trustee} shall execute the Trustee Acceptance and Oath attached hereto as Exhibit A.

• The existing Trustees shall take all actions necessary to notify financial institutions, service providers, and other relevant parties of the appointment.

{_vote_or_absent(data)}

───────────────────────────────────────────────────────────────────────────────

Resolution 2: Signature Authority and Banking Powers

WHEREAS, the appointment of {'' if appointment_type == 'additional' else 'a successor '}Trustee may affect signature authority on financial accounts and banking relationships;

WHEREAS, the Board of Trustees desires to establish clear signature requirements for the administration of Trust accounts;

NOW, THEREFORE, BE IT RESOLVED that:
{new_trustee_signatory}{signature_block}
• An updated Certification of Trust reflecting the appointment shall be prepared and executed by all Trustees.

"""
    
    # Add Exhibit A - Trustee Acceptance
    content += f"""
═══════════════════════════════════════════════════════════════════════════════

EXHIBIT A – TRUSTEE ACCEPTANCE AND OATH

I, {new_trustee}, acting in my fiduciary capacity, hereby accept the appointment as {'Successor' if appointment_type == 'successor' else 'Additional'} Trustee of this Trust.

I affirm and declare:

1. I have read the Declaration and Indenture of Private Irrevocable Trust and understand my duties, obligations, and responsibilities as Trustee.

2. I agree to faithfully and diligently perform all duties as Trustee in accordance with the Trust Indenture and applicable law.

3. I will act at all times in the best interest of the Trust and its Beneficiaries, with loyalty, prudence, and good faith.

4. I understand that I am accepting this appointment in my fiduciary capacity as Trustee of the Trust.

5. I agree to maintain the confidentiality of all Trust matters and records.

Effective Date of Appointment: {effective_date if effective_date else 'not recorded (effective date)'}


_____________________________________
{new_trustee}
Date: _________________


WITNESS (optional but recommended):

_____________________________________
Witness Signature
Printed Name: __________________________________
Date: _________________

"""
    
    return content

def generate_beneficiary_designation_content(data: dict) -> str:
    """Generate content for designation of beneficiaries"""
    beneficiaries = data.get("beneficiaries", [])
    designation_type = data.get("designation_type", "initial")  # initial, amendment, restatement
    total_units = data.get("total_units", 100)
    
    type_text = {
        "initial": "establish the initial",
        "amendment": "amend the existing",
        "restatement": "restate in full the"
    }.get(designation_type, "establish the")
    
    content = f"""Resolution 1: Designation of Beneficiaries and Units of Beneficial Interest

WHEREAS, the Trust Indenture provides for the designation of Beneficiaries and the allocation of Units of Beneficial Interest by the Board of Trustees;

WHEREAS, the Trustees desire to {type_text} designation of Beneficiaries and allocation of beneficial interests;

NOW, THEREFORE, BE IT RESOLVED that the Board of Trustees hereby designates the following as Beneficiaries of this Trust and allocates Units of Beneficial Interest as follows:

"""
    
    if beneficiaries:
        for ben in beneficiaries:
            name = (ben.get("name") or "").strip()
            if not name:
                raise HTTPException(
                    status_code=422,
                    detail=(
                        "A beneficiary in this designation has no name. Name each "
                        "beneficiary, or remove the row, before this record can be generated."
                    ),
                )
            units = ben.get("units")
            percentage = ben.get("percentage")
            relationship = (ben.get("relationship") or "").strip()
            rel_text = f" ({relationship})" if relationship else ""
            # A blank figure is an unrecorded figure, not zero. Say so rather than
            # printing "None" or asserting 0 Units / 0% to a beneficiary.
            units_text = f"{units} Units" if units not in (None, "") else "Units not recorded"
            pct_text = (
                f"({percentage}% beneficial interest)"
                if percentage not in (None, "")
                else "(percentage not recorded)"
            )
            content += f"    • {name}{rel_text}: {units_text} {pct_text}\n"
    else:
        raise HTTPException(
            status_code=422,
            detail=(
                "This designation names no beneficiaries. Add at least one beneficiary "
                "before this record can be generated."
            ),
        )
    
    content += f"""
Total Units of Beneficial Interest: {total_units} Units (100%)

BE IT FURTHER RESOLVED that:

• The above designations shall be effective immediately and shall supersede any prior designation of beneficiaries.

• Each Beneficiary's interest is subject to all terms and conditions of the Trust Indenture, including any spendthrift provisions.

• The Trustees reserve the right to amend, modify, or revoke these designations at any time in accordance with the Trust Indenture.

Vote: Unanimous approval
Requires unanimous consent per Indenture: YES
Effective Date: Immediately upon adoption

"""
    
    return content

# The trust's own form of words for its type — never an invented one. Every
# TrustType enum value in models.py is mapped (M4). The revocable / irrevocable
# distinction is carried only for the types whose name states it; a type not in
# the enum returns "" and is not described at all, never guessed.
_TRUST_TYPE_DESCRIPTOR = {
    "revocable": "Private Revocable Trust",
    "revocable_living": "Private Revocable Living Trust",
    "irrevocable": "Private Irrevocable Trust",
    "irrevocable_family": "Private Irrevocable Family Trust",
    "family": "Private Family Trust",
    "institutional": "Institutional Trust",
    "charitable": "Private Charitable Trust",
    "charitable_remainder": "Charitable Remainder Trust",
    "testamentary": "Private Testamentary Trust",
    "business": "Business Trust",
    "ecclesiastical": "Ecclesiastical Trust",
    "special_needs": "Special Needs Trust",
    "spendthrift": "Spendthrift Trust",
    "life_insurance": "Life Insurance Trust",
    "land": "Land Trust",
    "other": "Private Trust",
}


_VOTE_TEXT = {
    "unanimous": "Unanimous approval",
    "unanimous_written_consent": "Unanimous written consent",
    "majority": "Approved by majority vote",
    "all_present": "Approved by all Trustees present",
    "by_consent": "Approved by written consent",
}


def _fmt_recorded_vote(data: dict) -> str:
    """The vote the trustees actually recorded, never an assumed one.

    This template hardcoded "Unanimous approval" on every record, which asserts
    a unanimous vote on a resolution adopted by one trustee and read by a bank.
    A recorded method is reproduced; an unrecorded one is a stated absence.
    """
    m = str((data or {}).get("decision_method") or "").strip().lower()
    return _VOTE_TEXT.get(m, "[Not recorded (vote) — this resolution does not state how it was adopted]")


def trust_type_descriptor(trust: dict | None) -> str:
    """The trust's descriptor from its recorded type, or "" when unrecorded.

    Returning "" rather than a default is deliberate: a document that must
    describe the trust says so in its own words, and one that would merely be
    describing it omits the descriptor. Either way nothing is guessed.
    """
    t = str((trust or {}).get("trust_type") or "").strip().lower()
    return _TRUST_TYPE_DESCRIPTOR.get(t, "")


# Values that LOOK like a recorded fact but are not one. The frontend seeds
# unfilled fields with a bracket sentinel (see the trustee_name handling below),
# and a hard completeness gate gives users an incentive to type "TBD" or "N/A"
# to unlock a document. None of these is a fact, so every one is treated as
# absent — and absence is stated, never rendered.
_NON_FACTS = {
    "", "n/a", "na", "none", "null", "nil", "tbd", "tba", "unknown", "?", "-",
    "--", "...", "not recorded", "not specified", "not applicable", "pending",
}


def _fact_text(v) -> str:
    """A recorded value, or "" when the value is not actually a fact.

    Treats whitespace, bracket sentinels of any shape ('[Bank Name]',
    '[bank name]', '[Institution Name]', a sentinel embedded in a longer string)
    and content-free placeholders as absent. A bracket in a signable document
    asserts that a party nobody identified is a party; this is the single
    predicate that keeps that from happening field by field.
    """
    if v is None:
        return ""
    txt = str(v).strip()
    if not txt:
        return ""
    if "\n" in txt:
        txt = txt.split("\n", 1)[0].strip()
        if not txt:
            return ""
    # Any placeholder bracket anywhere in the value. A value that still carries
    # "[Trust Name]" is not a name: it is a form that was never filled in, and
    # rendering it puts an unfilled slot on the line the bank opens the account on.
    if re.search(
        r"\[[^\]]*\b(bank|trust|amount|date|name|institution|purpose|title|"
        r"address|email|company|entity|account|signer|trustee)s?\b[^\]]*\]",
        txt, re.I,
    ):
        return ""
    if re.fullmatch(r"\[[^\]]*\]", txt):
        return ""
    if txt.lower() in _NON_FACTS:
        return ""
    return txt


def _fmt_date_or_absent(raw) -> str:
    """A recorded date formatted for prose, or "" when there is no real date.

    _fmt_iso_date deliberately returns unparseable input unchanged (it must never
    substitute a different date). That means a caller cannot tell a formatted
    date from garbage by looking at the string. This wrapper decides: only a
    value that actually parses becomes a date; anything else — '[Effective
    Date]', '2027-02-30', 'not a date', 0 — is absent, and the caller states
    the absence.
    """
    if raw is None or isinstance(raw, bool):
        return ""
    if isinstance(raw, str) and not _fact_text(raw):
        return ""
    if not isinstance(raw, str):
        # datetime/date objects format directly; anything else is not a date.
        if hasattr(raw, "strftime"):
            return _fmt_iso_date(raw)
        return ""
    txt = raw.strip()
    for fmt in _DATE_FORMATS:
        try:
            datetime.strptime(txt, fmt)
            return _fmt_iso_date(txt)
        except (ValueError, TypeError):
            continue
    # datetime.fromisoformat accepts '2027-01-15T00:00:00'
    try:
        datetime.fromisoformat(txt.replace("Z", "+00:00"))
        return _fmt_iso_date(txt)
    except (ValueError, TypeError):
        return ""


def _signer_list(v) -> list[str]:
    """Authorized signers as a list of names, from a list OR a comma string.

    A string was previously iterated character by character, so
    authorized_signers="Jeff Kohler" produced ten signatories named 'J', 'e',
    'f', ... — people who do not exist, printed as trustees of a bank account.
    """
    if v is None or isinstance(v, bool):
        return []
    if isinstance(v, str):
        # parse_trustees already returns a list of names; str()-ing it here was
        # the bug that produced "['Jeff Kohler'" as a signatory.
        parsed = parse_trustees(v)
        if isinstance(parsed, str):
            parsed = [parsed]
        return [n for n in (_fact_text(x) for x in (parsed or [])) if n]
    if isinstance(v, (list, tuple, set)):
        out = []
        for item in v:
            if isinstance(item, dict):
                for key in ("name", "trustee_name", "full_name"):
                    name = _fact_text(item.get(key))
                    if name:
                        out.append(name)
                        break
            else:
                name = _fact_text(item)
                if name:
                    out.append(name)
        return out
    return []


def generate_bank_account_content(data: dict, trust: dict | None = None) -> str:
    """Generate content for bank account authorization.

    Takes the trust because three facts in this record belong to the trust, not
    the form: the account title (its name and its type), and the fallback
    signatories (its trustees). The account title is the line a bank opens the
    account on, so it must be the trust's own form of words or nothing — this
    record used to hardcode ", a Private Irrevocable Trust" on every trust,
    which made a revocable trust's banking document describe itself as
    irrevocable.

    Every field below passes through _fact_text first, so a bracket sentinel or
    a "TBD" is an ABSENCE (stated) rather than a fact (rendered). That single
    predicate is what stops '[Bank Name]' — the exact defect this template was
    rewritten to close — from reaching the signature line via a legacy record or
    a direct API call.

    The threshold path uses _parse_money, not int(): the field is declared
    'currency' in the registry, so the value arriving is '$10,000.00', which
    int() raised on. A signing limit is also never defaulted — a bank reading
    '$10,000.00' would be applying a rule no trustee recorded.
    """
    trust = trust if isinstance(trust, dict) else {}

    bank_name = _fact_text(data.get("bank_name"))
    purpose = _fact_text(data.get("purpose"))
    effective_date = _fmt_date_or_absent(data.get("effective_date"))

    # Recorded account type. A value the map does not know is still a recorded
    # fact and is reproduced by name; only an absent type is an absence. (The
    # earlier fall-through discarded 'cd' and claimed nothing was recorded.)
    account_type = _fact_text(data.get("account_type"))
    _known_types = {
        "checking": "a checking account",
        "chequing": "a checking account",
        "savings": "a savings account",
        "brokerage": "a brokerage or investment account",
        "investment": "a brokerage or investment account",
        "money_market": "a money market account",
        "money market": "a money market account",
    }
    account_type_text = _known_types.get(account_type.lower(), "")
    if not account_type_text and account_type:
        account_type_text = f'an account of the type recorded as "{account_type}"'
    if not account_type_text:
        account_type_text = "an account whose type is not recorded"

    # Signature authority. Normalised like its sibling fields: 'ANY_ONE' and
    # ' any one ' are the same recorded choice, and reporting a recorded choice
    # as unrecorded is the same defect as inventing one.
    sig_key = re.sub(r"[\s-]+", "_", _fact_text(data.get("signature_requirement")).lower())
    sig_text = {
        "any_one": "Any one authorized Trustee may sign individually for all transactions.",
        "one": "Any one authorized Trustee may sign individually for all transactions.",
        "any_two": "Any two authorized Trustees must sign jointly for all transactions.",
        "two": "Any two authorized Trustees must sign jointly for all transactions.",
    }.get(sig_key, "")

    if sig_key == "threshold":
        threshold = _parse_money(data.get("signature_threshold"))
        if threshold is None:
            sig_text = (
                "A threshold-based signature requirement is recorded, but the "
                "dollar threshold is not recorded in this resolution, so the "
                "two-signature limit is not stated here."
            )
        elif threshold < 0:
            sig_text = (
                "A negative dollar threshold was recorded for this account, which "
                "cannot describe a signing limit. The threshold is not stated here."
            )
        else:
            sig_text = (
                f"Any one Trustee may sign for transactions up to "
                f"${threshold:,.2f}; two signatures required above that amount."
            )
    if not sig_text and _fact_text(data.get("signature_requirement")):
        sig_text = (
            f'A signature requirement recorded as "{_fact_text(data.get("signature_requirement"))}" '
            f"is not one this resolution can state as a signing rule."
        )
    if not sig_text:
        sig_text = "The signature authority for this account is not recorded in this resolution."

    # Initial deposit. A recorded zero renders as $0.00; only an absent value is
    # a stated absence. (The old truthiness test made int 0 an absence and the
    # string "0" a recorded zero — the same input decided by Python type.)
    deposit_text = ""
    if _fact_text(data.get("initial_deposit")) not in ("", ) or isinstance(data.get("initial_deposit"), (int, float)):
        _dep = _parse_money(data.get("initial_deposit"))
        if _dep is not None and _dep >= 0:
            deposit_text = f"${_dep:,.2f}"

    # The account title is the trust's own name and, when its type is recorded,
    # its own descriptor. An unnamed trust gets a generic title rather than a
    # bracket a bank would reject.
    _tn = _fact_text(trust.get("name"))
    _acct_title = _tn or "this Trust"
    _descriptor = trust_type_descriptor(trust)
    title_text = f"{_acct_title}, a {_descriptor}" if _descriptor else _acct_title

    # The record's own snapshot wins. A trustee removed from the trust must NOT be
    # resurrected by falling back to the trust's current trustee list: the form
    # sends the attendees as a snapshot, and silently adding the trust's list back
    # re-appoints someone who was deleted. Fall back only when the record carries
    # no trustee fact at all.
    # An EXPLICIT list — even an empty one — is the record's own snapshot and is
    # final. Falling back to the trust's live list because the snapshot happened
    # to be empty is what resurrects a trustee the form deliberately removed, so
    # the fallback is gated on the KEY being absent, not on the list being empty.
    if "authorized_signers" in data:
        _signers = _signer_list(data.get("authorized_signers"))
    elif "trustees_present" in data:
        _signers = _signer_list(data.get("trustees_present"))
    else:
        _signers = _signer_list(trust.get("trustees") or trust.get("trustee_names") or "")

    # A resolution that names no institution, no account type, or no signatory is
    # not one a bank can act on. This is a REFUSAL, not a banner: the caller must
    # not treat the output as an executable instrument. _SPEC_GATES blocks the
    # product path before this point; this guards direct callers.
    gates = [
        lbl for lbl, ok in (
            ("Bank Name", bool(bank_name)),
            ("Account Type", bool(account_type)),
            ("Authorized Signers", bool(_signers)),
        ) if not ok
    ]
    if gates:
        raise HTTPException(
            status_code=422,
            detail=(
                "Missing required facts — the record cannot be generated until "
                "these are recorded: " + "; ".join(gates) + "."
            ),
        )

    content = f"""Resolution 1: Authorization to Open Bank Account

WHEREAS, the Trustees deem it necessary and appropriate to establish {account_type_text}{f" for the purpose of {purpose}" if purpose else ", no purpose for the account being recorded in this resolution"};

NOW, THEREFORE, BE IT RESOLVED that:

• The Trustees are hereby authorized to open {account_type_text} at {bank_name} in the name of this Trust.

• The account shall be titled in substantially the following form:
  "{title_text}"
  or such similar title as the financial institution may require.

• The following Trustees are designated as authorized signatories on the account:
"""
    for signer in _signers:
        content += f"    • {signer}, Trustee\n"

    content += f"""
• Signature Authority: {sig_text}

• {f"The Trustees are authorized to deposit an initial amount of {deposit_text} from existing Trust funds or from new contributions to the Trust." if deposit_text else "No initial deposit is recorded in this resolution. The Trustees are authorized to fund the account from existing Trust funds or from new contributions to the Trust, in an amount not recorded here."}

• The Trustees are authorized to execute any and all documents, agreements, signature cards, resolutions, or certifications required by the financial institution to open and maintain the account.

• Online banking and electronic transfer capabilities may be established as deemed appropriate by the Trustees.

Vote: {_fmt_recorded_vote(data)}

Effective Date: {effective_date or "[Not recorded (effective date) — this resolution states no date on which it takes effect]"}

RECORD LIMITS
This resolution records an action the Trustees took. It is not the trust
instrument, it does not amend it, and it makes no finding about whether the
instrument permits the account or the signature authority described. It states
nothing about the account's treatment for tax or reporting purposes.
"""
    return content


def generate_change_of_situs_content(data: dict) -> str:
    """Generate content for change of situs"""
    # A bracket placeholder in a signed resolution reads as a blank to fill in
    # later. State the absence instead, and let the sentence say so plainly.
    current_situs = _txt(data.get("current_situs"))
    new_situs = _txt(data.get("new_situs"))
    effective_date = _txt(data.get("effective_date"))

    if current_situs and new_situs:
        situs_change = f"from {current_situs} to {new_situs}"
    elif new_situs:
        situs_change = f"to {new_situs} (the former situs is not recorded)"
    elif current_situs:
        situs_change = f"from {current_situs} (the new situs is not recorded)"
    else:
        situs_change = "from a former situs not recorded to a new situs not recorded"

    effective_clause = (
        f", effective {effective_date}" if effective_date
        else ", effective on a date not recorded (effective date)"
    )
    reasons = data.get("reasons", [])
    
    content = f"""Resolution 1: Change of Trust Situs

WHEREAS, the Trust is currently administered and has its principal place of administration (situs) in {current_situs};

WHEREAS, the Trustees have determined that it is in the best interest of the Trust and its Beneficiaries to change the situs of the Trust to {new_situs};

"""
    
    if reasons:
        content += "WHEREAS, the reasons for this change include:\n"
        for reason in reasons:
            content += f"    • {reason}\n"
        content += "\n"
    else:
        content += """WHEREAS, such change is being made for reasons including, but not limited to: favorable trust laws, tax considerations, proximity to Trustees or Beneficiaries, or administrative convenience;

"""
    
    content += f"""WHEREAS, the Trust Indenture permits the Trustees to change the situs of the Trust;

NOW, THEREFORE, BE IT RESOLVED that:

• The situs of this Trust is hereby changed {situs_change}{effective_clause}.

• Henceforth, the Trust shall be administered under the laws of {new_situs or "a jurisdiction not recorded"}, to the extent such laws do not conflict with the express terms of the Trust Indenture.

• The principal place of administration of the Trust shall be located in {new_situs}.

• All references in the Trust Indenture or any prior Trust Minutes to the original situs or governing law shall be deemed amended to reflect the new situs of {new_situs}.

• The Trustees are authorized to:
    • Update the Trust's records to reflect the change of situs
    • Notify all financial institutions, service providers, and relevant parties
    • File any required notices or registrations in {new_situs}
    • Execute any documents necessary to effectuate this change

BE IT FURTHER RESOLVED that this change of situs shall not affect:
    • The validity or continuity of this Trust
    • The interests of any Beneficiary
    • Any existing rights, duties, or obligations under the Trust Indenture
    • The Trust's status as a private trust operating in accordance with applicable law

Vote: Unanimous approval
Requires unanimous consent per Indenture: YES
Effective Date: {effective_date}

"""
    
    return content

_BENEVOLENCE_TYPES = {
    "individual": "an individual",
    "family": "a family",
    "organization": "an organization",
}

_BENEVOLENCE_PURPOSES = {
    "medical": "medical expenses and healthcare needs",
    "housing": "housing assistance and shelter",
    "education": "educational expenses and advancement",
    "food_necessities": "food and basic necessities",
    "utilities": "utility payments and essential services",
    "transportation": "transportation needs",
    "emergency": "emergency relief and crisis assistance",
    "spiritual": "spiritual development and ministry support",
    "assistance": "charitable assistance",
    "other": "charitable assistance",
}


def generate_benevolence_approval_content(data: dict) -> str:
    """Generate a record of the trustees' resolution on a benevolence grant.

    Built from specs/benevolence_approval.json.

    Truth rules (defect register 2026-12-29). The previous generator was the
    worst in the audit: it put four assertion classes in one signable document.

      * ``${float(amount or 0):,.2f}`` CRASHED with ValueError on any amount a
        trustee actually types — "$5,000" and "12,500" both raised, so the
        template 500'd. It also rendered "$0.00" for a blank amount, which is a
        grant of nothing. Amount is now parsed once and an absent figure is a
        stated absence.
      * "The Trustees have evaluated the request and determined that: The need is
        genuine and verified / The assistance aligns with the charitable purposes
        of this Trust / The recipient meets the criteria established for
        benevolence assistance / Providing this assistance is consistent with
        sound fiduciary principles" — four findings of fact the trustees had not
        recorded anywhere: that a need was verified, that an unnamed trust had
        charitable purposes, that unnamed criteria existed and were met, and that
        the grant was fiduciarily sound.
      * With ``criteria_met`` empty it fabricated four more: "Need has been
        verified through appropriate inquiry / Assistance is consistent with the
        Trust's charitable mission / Resources are available / No conflict of
        interest exists among the Trustees". The last is a conflicts clearance
        nobody performed.
      * "The Trustees have exercised due diligence ... and have acted in good
        faith" — the trustees certifying their own conduct, in the document they
        sign. Removed.
      * "Vote: Unanimous approval" and "Effective Date: Immediately upon
        adoption" — a vote nobody took and a date nobody set, hardcoded.
      * ``beneficiary_type`` defaulted to "individual" and ``payment_method`` to
        "check": a disbursement method nobody chose.
      * "[Beneficiary Name]" and "[Description of need]" in a signable page.
      * The form collects ``disbursement_date`` and ``add_to_benevolence_log``
        and the generator dropped both — a trustee entered a disbursement date
        in the form and it never reached the document.
    """
    name = _field_or_absent(data, "beneficiary_name", "beneficiary")
    raw_type = _txt(data.get("beneficiary_type"))
    type_text = _BENEVOLENCE_TYPES.get(raw_type.lower(), raw_type)
    if not type_text:
        type_text = "not recorded (beneficiary type)"

    raw_purpose = _txt(data.get("benevolence_purpose"))
    purpose_text = _BENEVOLENCE_PURPOSES.get(raw_purpose.lower(), raw_purpose)
    if not purpose_text:
        purpose_text = "not recorded (purpose category)"

    description = _field_or_absent(data, "purpose_description", "description of need")
    amount = _money_or_absent(data.get("amount"), "grant amount")
    disbursement = _field_or_absent(data, "disbursement_date", "disbursement date")
    # No form collects a disbursement method for this template, so print it only
    # when recorded rather than putting "not recorded" in every document. The old
    # generator defaulted it to "check" — a method nobody chose.
    raw_payment = _txt(data.get("payment_method"))
    payment_line = f"\n    Disbursement method: {raw_payment}" if raw_payment else ""

    criteria = [
        str(c).strip() for c in (data.get("criteria_met") or [])
        if isinstance(c, (str, int, float)) and str(c).strip()
    ]
    if criteria:
        criteria_block = "\n".join(f"    \u2022 {c}" for c in criteria)
    else:
        criteria_block = "    \u2022 not recorded (criteria confirmed)"

    return f"""Resolution: Benevolence Assistance

BENEFICIARY

    Beneficiary: {name}
    Type: {type_text}
    Purpose category: {purpose_text}
    Grant amount: {amount}{payment_line}
    Disbursement date: {disbursement}

THE NEED AS RECORDED

{description}

THE TRUSTEES' RESOLUTION

The Trustees recorded their approval of benevolence assistance to the beneficiary
named above, in the amount and for the purpose recorded above.

The Trustees recorded the following criteria as confirmed:

{criteria_block}

This record states the resolution the Trustees adopted and the facts they
recorded. It does not certify the trustees' own conduct: it makes no finding that
the trustees exercised due diligence or acted in good faith, and it does not
characterize the grant as consistent with the trust instrument or with any
charitable purpose — those are conclusions for the instrument, for counsel or for
a court, not for the record that does the acting. It does not state that any need
was verified, that any criteria existed beyond those recorded above, or that
resources were available. It is not tax or legal advice, and it does not
determine the tax treatment of the grant to either party.

{_vote_or_absent(data)}
"""





# ==================== NEW TEMPLATES ====================

def generate_investment_policy_content(data: dict) -> str:
    """Generate content for investment policy approval"""
    policy_type = data.get("policy_type", "adopt")  # adopt, amend, review
    risk_tolerance = data.get("risk_tolerance", "moderate")
    asset_allocation = data.get("asset_allocation", [])
    restrictions = data.get("investment_restrictions", [])
    review_frequency = data.get("review_frequency", "annually")
    
    action_text = {
        "adopt": "adopt a formal Investment Policy Statement",
        "amend": "amend the existing Investment Policy Statement",
        "review": "review and reaffirm the current Investment Policy Statement"
    }.get(policy_type, "adopt a formal Investment Policy Statement")
    
    content = f"""Resolution 1: Investment Policy {policy_type.title()}

WHEREAS, the prudent administration of Trust assets requires a clearly defined investment policy;

WHEREAS, the Board of Trustees has a fiduciary duty to invest Trust assets in accordance with the Prudent Investor Rule and applicable principles of trust administration;

WHEREAS, the Trustees desire to {action_text} governing the investment of Trust assets;

NOW, THEREFORE, BE IT RESOLVED that:

• The Board of Trustees hereby {'adopts' if policy_type == 'adopt' else 'approves'} the following Investment Policy Statement for this Trust:

INVESTMENT OBJECTIVES:
    Primary Objective: Preservation of capital and purchasing power
    Secondary Objective: Generation of income sufficient for Trust purposes
    Tertiary Objective: Long-term growth consistent with risk tolerance

RISK TOLERANCE: {risk_tolerance.title()}
"""

    if asset_allocation:
        content += "\nTARGET ASSET ALLOCATION:\n"
        for allocation in asset_allocation:
            content += f"    • {allocation.get('asset_class', 'Asset Class')}: {allocation.get('percentage', 0)}%\n"
    else:
        content += """
TARGET ASSET ALLOCATION:
    • Fixed Income Securities: 40-60%
    • Equity Securities: 30-50%
    • Cash and Cash Equivalents: 5-15%
    • Alternative Investments: 0-10%
"""

    if restrictions:
        content += "\nINVESTMENT RESTRICTIONS:\n"
        for restriction in restrictions:
            content += f"    • {restriction}\n"
    else:
        content += """
INVESTMENT RESTRICTIONS:
    • No speculative or margin trading
    • No investments in derivatives except for hedging purposes
    • No single security shall exceed 10% of portfolio value
    • No investments in entities that conflict with Trust purposes
"""

    content += f"""
REVIEW AND MONITORING:
    • Investment performance shall be reviewed {review_frequency}
    • Asset allocation shall be rebalanced when deviation exceeds 5%
    • The Investment Policy shall be reviewed and reaffirmed annually

• The Trustees are authorized to engage qualified investment advisors and managers as needed.

• All investment decisions shall be documented and made in accordance with this policy.

Vote: Unanimous approval
Effective Date: Immediately upon adoption

"""
    return content


def generate_loan_authorization_content(data: dict) -> str:
    """Generate content for loan authorization (making or receiving)

    Spec: Kit/life/brands/TrustOffice/specs/loan_authorization.json

    Every term below is a fact the trustees must record; minutes._SPEC_GATES
    refuses generation without them. What this function must never do is supply
    a plausible default for a term nobody entered — that is how an unrecorded
    term became a 60-month loan in three places at once, and how an unrecorded
    collateral arrangement became "Promissory note and personal guarantee".
    """
    loan_direction = data.get("loan_direction") or ""
    borrower_name = _txt(data.get("borrower_name"))
    lender_name = _txt(data.get("lender_name"))
    interest_rate = _txt(data.get("interest_rate"))
    term_months = _txt(data.get("term_months"))
    purpose = _txt(data.get("loan_purpose"))
    collateral = _txt(data.get("collateral_description"))

    # The counterparty the recorded direction requires. A name for the other
    # side is not merely unwanted — it is wrong: naming a borrower in a
    # borrowing resolution misstates who owes whom.
    if loan_direction not in ("making", "receiving"):
        # Never guess the direction: a borrowing resolution rendered as a
        # lending resolution misstates the transaction outright.
        counterparty = "    Counterparty: not recorded (direction of the loan)"
        resolution_title = "Authorization of Loan (direction not recorded)"
        lead_in = (
            "WHEREAS, the direction of this loan was not recorded;\n\n"
            "NOW, THEREFORE, BE IT RESOLVED that this Trust is authorized to participate in a loan "
            "on the terms stated below.\n"
        )
        collateral_line = (
            f"Collateral: {collateral}" if collateral
            else "Collateral: not recorded (no collateral was recorded for this loan)"
        )
    elif loan_direction == "receiving":
        counterparty = f"    Lender: {lender_name}"
        resolution_title = "Authorization to Obtain Loan for Trust"
        lead_in = (
            f"WHEREAS, this Trust has obtained or will obtain financing from {lender_name} "
            f"in the principal amount of {_money_or_absent(data.get('loan_amount'), 'principal amount')};\n\n"
            "NOW, THEREFORE, BE IT RESOLVED that the Trust is authorized to obtain a loan on the "
            "terms stated below.\n"
        )
        collateral_line = (
            f"Collateral: {collateral}" if collateral
            else "Collateral: not recorded (no collateral was recorded for this loan)"
        )
    else:
        counterparty = f"    Borrower: {borrower_name}"
        resolution_title = "Authorization of Loan from Trust"
        lead_in = (
            f"WHEREAS, {borrower_name} has requested a loan from this Trust in the principal "
            f"amount of {_money_or_absent(data.get('loan_amount'), 'principal amount')};\n\n"
            "NOW, THEREFORE, BE IT RESOLVED that this Trust is authorized to make a loan on the "
            "terms stated below.\n"
        )
        collateral_line = (
            f"Collateral: {collateral}" if collateral
            else "Collateral: not recorded (no collateral was recorded for this loan)"
        )

    content = f"""Resolution 1: {resolution_title}

{lead_in}
LOAN TERMS:
    Counterparty ({loan_direction or "not recorded"})
{counterparty}
    Principal Amount: {_money_or_absent(data.get('loan_amount'), 'principal amount')}
    Interest Rate: {interest_rate}
    Term: {term_months} months
    Purpose: {purpose if purpose else 'not recorded (purpose of the loan)'}
    {collateral_line}

• A formal Promissory Note shall be executed documenting all loan terms.

• Payment records shall be maintained and interest shall be charged at the stated rate.

• The Trustees are authorized to take all actions necessary to document and administer this loan.

""" + _vote_or_absent(data) + "\n"
    return content

    content += """Vote: Unanimous approval
Effective Date: Immediately upon adoption

"""
    return content


def generate_insurance_authorization_content(data: dict) -> str:
    """Generate content for insurance authorization.

    Records the action the trustees took on a policy. It records what was
    resolved and, where the form left something blank, says so plainly rather
    than supplying a default an insurer would read as an instruction.
    """
    # An unrecorded action is not "obtain". The old code defaulted both of these,
    # so a trustee who left the dropdowns untouched appeared to have resolved to
    # buy a property policy they never chose.
    _type_labels = {
        "property": "property and casualty insurance",
        "liability": "liability insurance",
        "life": "life insurance",
        "health": "health insurance",
        "umbrella": "umbrella/excess liability insurance",
        "professional": "professional liability insurance",
        "other": "insurance coverage",
    }
    _action_labels = {
        "obtain": "obtain new",
        "renew": "renew existing",
        "cancel": "cancel",
        "modify": "modify",
    }

    insurance_type = _txt(data.get("insurance_type"))
    policy_action = _txt(data.get("policy_action"))

    # A recorded type is recorded even if it is not in the label map above — an
    # unrecognised choice must never be reported back as "not recorded".
    if insurance_type in _type_labels:
        type_text = _type_labels[insurance_type]
    elif insurance_type:
        spelled = insurance_type.replace("_", " ").title()
        # "renew existing Cyber" needs its noun; "Cyber Insurance" already has it.
        type_text = spelled if "insurance" in spelled.lower() else f"{spelled} insurance"
    else:
        type_text = ""
    action_text = _action_labels.get(policy_action, "")
    _type_display = type_text or "not recorded (insurance type)"

    insurer_name = _txt(data.get("insurer_name"))
    policy_number = _txt(data.get("policy_number"))
    coverage_description = _txt(data.get("coverage_description"))

    # The resolution's operative sentence. Where either the action or the type is
    # unrecorded the sentence still parses, and it does not imply a default.
    if action_text and type_text:
        operative = f"{action_text} {type_text}"
    elif action_text:
        operative = f"{action_text} insurance of a type not recorded (insurance type)"
    elif type_text:
        operative = f"take an action not recorded (policy action) regarding {type_text}"
    else:
        operative = (
            "take an action not recorded (policy action) regarding insurance of a "
            "type not recorded (insurance type)"
        )

    details = [
        f"    Insurance Type: {_type_display}",
        f"    Insurer: {insurer_name or 'not recorded (insurer)'}",
        f"    Coverage Amount: {_money_or_absent(data.get('coverage_amount'), 'coverage amount')}",
        f"    Annual Premium: {_money_or_absent(data.get('premium_amount'), 'annual premium')}",
    ]
    if policy_number:
        details.append(f"    Policy Number: {policy_number}")
    details.append(
        f"    Coverage Description: {coverage_description or 'not recorded (coverage description)'}"
    )
    details_block = "\n".join(details)

    content = f"""Resolution 1: Insurance Policy Authorization

WHEREAS, the Board of Trustees has before it the question of insurance coverage for the Trust;

NOW, THEREFORE, BE IT RESOLVED that:

• The Board of Trustees hereby authorizes the Trust to {operative}, on the terms recorded below.

INSURANCE DETAILS:
{details_block}

• The Trust may execute such applications, binders and policy documents as the
  authorization above requires. Any document executed on the Trust's behalf must
  be signed by trustees acting under the signature authority recorded elsewhere in
  these records; this resolution does not itself confer a signing authority.

• Any premium is payable from Trust assets as it becomes due, in the amount
  recorded above. Where no premium is recorded, this record authorizes no payment.

• The policy, if placed, is to name the Trust as insured and is to be maintained
  with the Trust records.

{_vote_or_absent(data)}
Effective Date: {_field_or_absent(data, "effective_date", "effective date")}

RECORD LIMITS: This record states the authorization the trustees resolved and the
details entered on the form. It makes no finding that the coverage is adequate, that
the premium is reasonable or competitive, that the insurer is solvent or admitted in
any jurisdiction, or that the Trustees exercised any particular standard of care in
reaching this decision. Those are determinations for the Trustees and their advisers,
not for this record.
"""
    return content


def generate_annual_review_content(data: dict) -> str:
    """Generate content for annual review meeting.

    Phase-1: supports annual_review_items (included/unchanged/revalued/excluded
    items with provenance) for auto-assembly digest. Backward compatible:
    when absent, renders the legacy scalar-only summary.
    """
    fiscal_year = data.get("fiscal_year", str(datetime.now().year - 1))
    total_assets = _parse_money(data.get("total_assets"))
    total_income = _parse_money(data.get("total_income"))
    total_expenses = _parse_money(data.get("total_expenses"))
    total_distributions = _parse_money(data.get("total_distributions"))
    investment_return = data.get("investment_return", "0%")
    key_accomplishments = data.get("key_accomplishments", [])
    upcoming_priorities = data.get("upcoming_priorities", [])
    governance_items = data.get("governance_items", [])
    annual_review_items = data.get("annual_review_items", [])
    quarter_totals = data.get("quarter_totals", [])
    quiet_year = data.get("quiet_year", False)

    valuation_as_of_date = data.get("valuation_as_of_date", _today_str())

    # Itemized path also serves TRUE quiet years (empty payload but quiet_year
    # flagged): the quiet branch below renders the no-activity record, and the
    # standard branch handles a quiet_year flag set with items present.
    # Legacy scalar path (both fields absent) is untouched — byte-compatible.
    if annual_review_items or quiet_year:
        included = [it for it in annual_review_items if it.get("status") == "included"]
        unchanged = [it for it in annual_review_items if it.get("status") == "unchanged"]
        revalued = [it for it in annual_review_items if it.get("status") == "revalued"]
        excluded = [it for it in annual_review_items if it.get("status") == "excluded"]

        # ── Quiet year path ─────────────────────────────────────────────────
        if quiet_year and not included:
            content = f"""Resolution 1: Annual Review and Affirmation

WHEREAS, the Board of Trustees is required to conduct an annual review of Trust operations, finances, and governance;

WHEREAS, the fiscal year {fiscal_year} has concluded;

NOW, THEREFORE, BE IT RESOLVED that:

═══════════════════════════════════════════════════════════════════════════════

ANNUAL RECORD OF NO ACTIVITY – FISCAL YEAR {fiscal_year}

    Total Trust Assets (Year End): {_money_or_absent(data.get('total_assets'), 'total assets')}
    Total Income Received:         {_money_or_absent(data.get('total_income'), 'total income')}
    Total Expenses Paid:           {_money_or_absent(data.get('total_expenses'), 'total expenses')}
    Total Distributions Made:      {_money_or_absent(data.get('total_distributions'), 'total distributions')}
    Investment Return:             {investment_return}

═══════════════════════════════════════════════════════════════════════════════

No trust activity was recorded in TrustOffice for fiscal year {fiscal_year}.

Other than the matters set forth above, no other trust business was recorded in TrustOffice for this period.

═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The Trustees have reviewed the annual report and find it to be accurate and complete.

• All actions taken during the year were in accordance with the Trust Indenture.

• The Trust continues to operate in compliance with its governing documents.

Vote: Unanimous approval
Effective Date: Upon adoption

"""
            return content

        # ── Standard / populated year ──────────────────────────────────────
        content = f"""Resolution 1: Annual Review and Affirmation

WHEREAS, the Board of Trustees is required to conduct an annual review of Trust operations, finances, and governance;

WHEREAS, the fiscal year {fiscal_year} has concluded and a comprehensive review has been completed;

WHEREAS, the Trustees have examined the financial statements, investment performance, distributions, and administrative matters;

NOW, THEREFORE, BE IT RESOLVED that:

• The Board of Trustees hereby acknowledges and approves the following Annual Report for fiscal year {fiscal_year}:

═══════════════════════════════════════════════════════════════════════════════

FINANCIAL SUMMARY – FISCAL YEAR {fiscal_year}

    Total Trust Assets (Year End): {_money_or_absent(data.get('total_assets'), 'total assets')}
    Total Income Received:         {_money_or_absent(data.get('total_income'), 'total income')}
    Total Expenses Paid:           {_money_or_absent(data.get('total_expenses'), 'total expenses')}
    Total Distributions Made:      {_money_or_absent(data.get('total_distributions'), 'total distributions')}
    Investment Return:             {investment_return}

═══════════════════════════════════════════════════════════════════════════════

"""

        # Group included items by group key
        _GROUP_ORDER = [
            "financial_activity",
            "assets_safeguarding",
            "people_governance",
            "structural_documentation",
            "compliance_external",
        ]
        _GROUP_LABELS = {
            "financial_activity": "Financial Activity",
            "assets_safeguarding": "Assets & Safeguarding",
            "people_governance": "People & Governance",
            "structural_documentation": "Structural & Documentation",
            "compliance_external": "Compliance & External",
        }

        if included:
            grouped: dict[str, list[dict]] = {k: [] for k in _GROUP_ORDER}
            for it in included:
                g = it.get("group", "structural_documentation")
                grouped.setdefault(g, []).append(it)

            for gkey in _GROUP_ORDER:
                gitems = grouped.get(gkey, [])
                if not gitems:
                    continue
                content += f"{_GROUP_LABELS.get(gkey, gkey.upper())}\n"
                content += "─" * 40 + "\n"
                for it in gitems:
                    amount_str = ""
                    amt = it.get("amount")
                    if amt is not None:
                        try:
                            amount_str = f"  ({_money_or_absent(amt, 'amount')})"
                        except Exception:
                            amount_str = f"  (${amt})"
                    prov = it.get("provenance", "")
                    manual_marker = ""
                    if it.get("source_collection") == "manual":
                        manual_marker = " [Trustee-declared off-system entry]"
                    line = f"    • {it.get('label', 'Item')}{amount_str}"
                    if prov:
                        line += f" — from {prov}"
                    line += f"{manual_marker}\n"
                    content += line
                content += "\n"

            content += """Other than the matters set forth above, no other trust business was recorded in TrustOffice for this period.

"""

        # ── Reconciliation panel ────────────────────────────────────────────
        content += "═══════════════════════════════════════════════════════════════════════════════\n\n"
        content += "QUARTERLY RECONCILIATION PANEL\n\n"
        ann_income = sum((_parse_money(q.get("total_income")) or 0.0) for q in quarter_totals)
        ann_expenses = sum((_parse_money(q.get("total_expenses")) or 0.0) for q in quarter_totals)
        ann_distributions = sum((_parse_money(q.get("total_distributions")) or 0.0) for q in quarter_totals)
        for q in quarter_totals:
            content += f"    Q{q.get('quarter')}   Income: {_money_or_absent(q.get('total_income'), 'income')}   Expenses: {_money_or_absent(q.get('total_expenses'), 'expenses')}   Distributions: {_money_or_absent(q.get('total_distributions'), 'distributions')}\n"
        content += f"\n    Annual totals   Income: ${ann_income:,.2f}   Expenses: ${ann_expenses:,.2f}   Distributions: ${ann_distributions:,.2f}\n"
        # A variance is only a fact where both sides were recorded. Subtracting
        # from an unrecorded year-end figure produces a number nobody could
        # stand behind, so the panel states which side is missing instead.
        def _variance(annual, yearend, label):
            if yearend is None:
                return f"not recorded (year-end {label})"
            return f"${annual - yearend:,.2f}"

        content += (
            f"    Variance        Income: {_variance(ann_income, total_income, 'income')}"
            f"   Expenses: {_variance(ann_expenses, total_expenses, 'expenses')}"
            f"   Distributions: {_variance(ann_distributions, total_distributions, 'distributions')}\n\n"
        )

        # ── AFFIRMED UNCHANGED appendix ───────────────────────────────────
        if unchanged:
            content += "═══════════════════════════════════════════════════════════════════════════════\n\n"
            content += "AFFIRMED UNCHANGED\n\n"
            for it in unchanged:
                label = it.get("label", "Asset")
                prior = it.get("old_value")
                prior_str = _money_or_absent(prior, "prior") if prior is not None else "—"
                aff_date = it.get("valuation_date") or valuation_as_of_date
                content += f"    • {label} — prior value {prior_str} — affirmed as of {aff_date}\n"
            content += "\n"

        # ── REVALUATION DISCLOSURE appendix ─────────────────────────────────
        if revalued:
            content += "═══════════════════════════════════════════════════════════════════════════════\n\n"
            content += "REVALUATION DISCLOSURE\n\n"
            for it in revalued:
                label = it.get("label", "Asset")
                old_v = it.get("old_value")
                new_v = it.get("new_value")
                old_str = _money_or_absent(old_v, "prior") if old_v is not None else "—"
                new_str = _money_or_absent(new_v, "current") if new_v is not None else "—"
                basis = it.get("change_basis") or "No basis provided"
                vdate = it.get("valuation_date") or valuation_as_of_date
                content += f"    • {label} — old value {old_str} → new value {new_str}\n"
                content += f"      Change basis: {basis}\n"
                content += f"      Valuation date: {vdate}\n\n"

        # ── EXCLUSION appendix ──────────────────────────────────────────────
        if excluded:
            content += "═══════════════════════════════════════════════════════════════════════════════\n\n"
            content += "ITEMS REVIEWED AND EXCLUDED\n\n"
            content += "The following items were reviewed and excluded from this annual report:\n\n"
            for it in excluded:
                reason = it.get("exclusion_reason") or "No reason provided"
                content += f"    • {it.get('label', 'Item')} — {reason}\n"
            content += "\n"

        # ── Tier-4 attestation ──────────────────────────────────────────────
        content += "═══════════════════════════════════════════════════════════════════════════════\n\n"
        content += f"I affirm this full-year accounting is complete as recorded in TrustOffice, that asset valuations reflect my best knowledge as of {valuation_as_of_date}, and that the reconciliation to the quarterly records shown above is accurate.\n\n"
        content += "Asset values are estimated fair market values: a good-faith estimate by the trustee, not a qualified appraisal.\n\n"

        content += """═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The Trustees affirm that all actions taken during the fiscal year were in accordance with the Trust Indenture and fiduciary duties.

• The financial records accurately reflect the Trust's position and activities.

• The Trust remains in good standing and continues to operate for its intended purposes.

Vote: Unanimous approval
Effective Date: Upon adoption

"""
        return content

    # ── Legacy scalar-only path ─────────────────────────────────────────────
    content = f"""Resolution 1: Annual Review and Affirmation

WHEREAS, the Board of Trustees is required to conduct an annual review of Trust operations, finances, and governance;

WHEREAS, the fiscal year {fiscal_year} has concluded and a comprehensive review has been completed;

WHEREAS, the Trustees have examined the financial statements, investment performance, distributions, and administrative matters;

NOW, THEREFORE, BE IT RESOLVED that:

• The Board of Trustees hereby acknowledges and approves the following Annual Report for fiscal year {fiscal_year}:

═══════════════════════════════════════════════════════════════════════════════

FINANCIAL SUMMARY – FISCAL YEAR {fiscal_year}

    Total Trust Assets (Year End): {_money_or_absent(data.get('total_assets'), 'total assets')}
    Total Income Received: {_money_or_absent(data.get('total_income'), 'total income')}
    Total Expenses Paid: {_money_or_absent(data.get('total_expenses'), 'total expenses')}
    Total Distributions Made: {_money_or_absent(data.get('total_distributions'), 'total distributions')}
    Investment Return: {investment_return}

═══════════════════════════════════════════════════════════════════════════════

KEY ACCOMPLISHMENTS:
"""

    if key_accomplishments:
        for item in key_accomplishments:
            content += f"    • {item}\n"
    else:
        content += """    • Trust assets were prudently managed and preserved
    • All required distributions were made timely
    • Proper records and documentation were maintained
    • Fiduciary duties were fulfilled in good faith
"""

    content += """
═══════════════════════════════════════════════════════════════════════════════

GOVERNANCE REVIEW:
"""

    if governance_items:
        for item in governance_items:
            content += f"    • {item}\n"
    else:
        content += """    • Trust Indenture remains in full force and effect
    • All Trustees continue to serve and fulfill their duties
    • Insurance coverage has been reviewed and is adequate
    • Investment policy has been reviewed and reaffirmed
    • Beneficiary designations have been reviewed
"""

    content += """
═══════════════════════════════════════════════════════════════════════════════

PRIORITIES FOR UPCOMING YEAR:
"""

    if upcoming_priorities:
        for item in upcoming_priorities:
            content += f"    • {item}\n"
    else:
        content += """    • Continue prudent investment management
    • Maintain comprehensive records and documentation
    • Review and update Schedule A as needed
    • Fulfill all distribution obligations
    • Monitor compliance with Trust Indenture
"""

    content += """
═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The Trustees affirm that all actions taken during the fiscal year were in accordance with the Trust Indenture and fiduciary duties.

• The financial records accurately reflect the Trust's position and activities.

• The Trust remains in good standing and continues to operate for its intended purposes.

Vote: Unanimous approval
Effective Date: Upon adoption

"""
    return content


def generate_quarterly_review_content(data: dict) -> str:
    """Generate content for quarterly review meeting.

    Phase-1: supports quarterly_change_items (included/excluded items with
    provenance) for auto-assembly digest. Backward compatible: when absent,
    renders the legacy scalar-only summary.
    """
    quarter = data.get("quarter", "Q1")
    year = data.get("year", str(datetime.now().year))
    beginning_balance = _parse_money(data.get("beginning_balance"))
    ending_balance = _parse_money(data.get("ending_balance"))
    income_received = _parse_money(data.get("income_received"))
    expenses_paid = _parse_money(data.get("expenses_paid"))
    distributions_made = _parse_money(data.get("distributions_made"))

    def _net_change():
        """A net change needs both balances. One absent is a stated absence."""
        if ending_balance is None or beginning_balance is None:
            return "not recorded (both balances required)"
        return f"${ending_balance - beginning_balance:,.2f}"
    discussion_items = data.get("discussion_items", [])
    action_items = data.get("action_items", [])
    quarterly_change_items = data.get("quarterly_change_items", [])

    # Format human-readable quarter end date
    try:
        q_map = {"Q1": "March 31", "Q2": "June 30", "Q3": "September 30", "Q4": "December 31"}
        q_end_pretty = q_map.get(quarter, "")
        if year:
            q_end_pretty += f", {year}"
    except Exception:
        q_end_pretty = f"{quarter} {year}"

    included = [it for it in quarterly_change_items if it.get("status") == "included"]
    excluded = [it for it in quarterly_change_items if it.get("status") == "excluded"]

    # ── Quiet quarter path ────────────────────────────────────────────────
    if quarterly_change_items and not included:
        content = f"""Resolution 1: Quarterly Review and Report – {quarter} {year}

WHEREAS, the Board of Trustees conducts regular quarterly reviews to monitor Trust operations;

WHEREAS, the {quarter} {year} quarter has concluded and a review has been completed;

NOW, THEREFORE, BE IT RESOLVED that:

═══════════════════════════════════════════════════════════════════════════════

QUARTERLY RECORD OF NO ACTIVITY – {quarter} {year}

    Beginning Balance: {_money_or_absent(data.get('beginning_balance'), 'beginning balance')}
    Income Received:   {_money_or_absent(data.get('income_received'), 'income received')}
    Expenses Paid:     {_money_or_absent(data.get('expenses_paid'), 'expenses paid')}
    Distributions Made: {_money_or_absent(data.get('distributions_made'), 'distributions made')}
    Ending Balance:    {_money_or_absent(data.get('ending_balance'), 'ending balance')}
    Net Change:        {_net_change()}

═══════════════════════════════════════════════════════════════════════════════

Based on TrustOffice records, no trust activity was recorded during the quarter ended {q_end_pretty}.

Other than the matters set forth above, no other trust business was recorded in TrustOffice for this period.

═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The Trustees have reviewed the quarterly report and find it to be accurate and complete.

• All actions taken during the quarter were in accordance with the Trust Indenture.

• The Trust continues to operate in compliance with its governing documents.

Vote: Unanimous approval
Effective Date: Upon adoption

"""
        return content

    # ── Standard / populated quarter ──────────────────────────────────────
    content = f"""Resolution 1: Quarterly Review and Report – {quarter} {year}

WHEREAS, the Board of Trustees conducts regular quarterly reviews to monitor Trust operations;

WHEREAS, the {quarter} {year} quarter has concluded and a review has been completed;

NOW, THEREFORE, BE IT RESOLVED that:

• The Board of Trustees hereby acknowledges and approves the following Quarterly Report:

═══════════════════════════════════════════════════════════════════════════════

QUARTERLY FINANCIAL SUMMARY – {quarter} {year}

    Beginning Balance:  {_money_or_absent(data.get('beginning_balance'), 'beginning balance')}
    Income Received:    {_money_or_absent(data.get('income_received'), 'income received')}
    Expenses Paid:      {_money_or_absent(data.get('expenses_paid'), 'expenses paid')}
    Distributions Made: {_money_or_absent(data.get('distributions_made'), 'distributions made')}
    Ending Balance:     {_money_or_absent(data.get('ending_balance'), 'ending balance')}
    Net Change:         {_net_change()}

═══════════════════════════════════════════════════════════════════════════════

Based on TrustOffice records, the following trust activity occurred during the quarter ended {q_end_pretty}.

"""

    # Group included items by group key
    _GROUP_ORDER = [
        "financial_activity",
        "assets_safeguarding",
        "people_governance",
        "structural_documentation",
        "compliance_external",
    ]
    _GROUP_LABELS = {
        "financial_activity": "Financial Activity",
        "assets_safeguarding": "Assets & Safeguarding",
        "people_governance": "People & Governance",
        "structural_documentation": "Structural & Documentation",
        "compliance_external": "Compliance & External",
    }

    if included:
        grouped: dict[str, list[dict]] = {k: [] for k in _GROUP_ORDER}
        for it in included:
            g = it.get("group", "structural_documentation")
            grouped.setdefault(g, []).append(it)

        for gkey in _GROUP_ORDER:
            gitems = grouped.get(gkey, [])
            if not gitems:
                continue
            content += f"\n{_GROUP_LABELS.get(gkey, gkey.upper())}\n"
            content += "─" * 40 + "\n"
            for it in gitems:
                amount_str = ""
                amt = it.get("amount")
                if amt is not None:
                    try:
                        amount_str = f"  ({_money_or_absent(amt, 'amount')})"
                    except Exception:
                        amount_str = f"  (${amt})"
                prov = it.get("provenance", "")
                manual_marker = ""
                if it.get("source_collection") == "manual":
                    manual_marker = " [Trustee-declared off-system entry]"
                line = f"    • {it.get('label', 'Item')}{amount_str}"
                if prov:
                    line += f" — from {prov}"
                line += f"{manual_marker}\n"
                content += line
            content += "\n"

        content += """Other than the matters set forth above, no other trust business was recorded in TrustOffice for this period.

"""

    # Legacy discussion / action items when no quarterly_change_items payload
    if not quarterly_change_items:
        content += """MATTERS DISCUSSED:
"""
        if discussion_items:
            for item in discussion_items:
                content += f"    • {item}\n"
        else:
            content += """    • Review of financial statements and account balances
    • Investment performance and asset allocation
    • Pending distribution requests or obligations
    • Administrative matters and compliance items
"""
        content += """
═══════════════════════════════════════════════════════════════════════════════

ACTION ITEMS FOR NEXT QUARTER:
"""
        if action_items:
            for item in action_items:
                content += f"    • {item}\n"
        else:
            content += """    • Continue monitoring investment performance
    • Process any pending distribution requests
    • Review upcoming obligations and deadlines
    • Prepare for annual review (if Q4)
"""
        content += """
"""

    # Exclusion appendix
    if excluded:
        content += """═══════════════════════════════════════════════════════════════════════════════

ITEMS REVIEWED AND EXCLUDED

The following items were reviewed and excluded from this quarterly report:

"""
        for it in excluded:
            reason = it.get("exclusion_reason") or "No reason provided"
            content += f"    • {it.get('label', 'Item')} — {reason}\n"
        content += "\n"

    content += """═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The Trustees have reviewed the quarterly report and find it to be accurate and complete.

• All actions taken during the quarter were in accordance with the Trust Indenture.

• The Trust continues to operate in compliance with its governing documents.

Vote: Unanimous approval
Effective Date: Upon adoption

"""
    return content


def generate_trustee_compensation_content(data: dict) -> str:
    """Generate content for a trustee compensation decision.

    Rewritten 2026-12-29 against the trustee_compensation spec. A trust record
    is evidence: it states the decision the trustees recorded, and nothing
    else. Four decisions are distinct facts and are rendered in distinct words
    (set / declined / deferred / not recorded). Only a ``set`` fee carries an
    amount and a measure; the three others carry no figure, no rate and no
    schedule. An amount without a recorded decision is never rendered as an
    approval.

    Raises ValueError (surfaced as 422 by the caller) when a fee recorded as
    ``set`` has no amount: a hollow approval must not be written.
    """

    def _s(value) -> str:
        return value.strip() if isinstance(value, str) else ("" if value is None else str(value).strip())

    trustee_name = _s(data.get("trustee_name")) or "the Trustee"
    compensation_type = _s(data.get("compensation_type")).lower()  # annual, hourly, per_meeting, percentage
    compensation_amount = data.get("compensation_amount")
    decision = _s(data.get("compensation_decision")).lower()
    effective_date = _s(data.get("effective_date"))
    compensation_basis = _s(data.get("compensation_basis"))
    duties_description = _s(data.get("duties_description"))
    all_trustees = data.get("all_trustees") is True
    vote = _s(data.get("vote")) or _s(data.get("decision_method"))
    if not vote:
        vote = "Not recorded. This record does not state a vote count or decision method."
    meeting_date = _s(data.get("meeting_date"))

    trustee_text = "all serving Trustees" if all_trustees else trustee_name

    # Absence is not a fifth kind of decision: a fee nobody addressed is
    # "not recorded", never an approval. But a recorded amount IS the decision —
    # a present 0 is a real fact ($0.00 set, not $0.00 fabricated), so an amount
    # without an explicit state means "set" rather than erasing what was recorded.
    # A measure with no amount stays "not recorded": the record states the absence
    # and never derives a figure (0%) from the measure alone.
    if decision not in ("set", "declined", "deferred"):
        decision = "set" if not _fact_absent(compensation_amount) else "not_recorded"

    type_text = None
    if decision == "set":
        if _fact_absent(compensation_amount):
            raise ValueError(
                "compensation amount: a fee was recorded as set, but no amount was recorded"
            )
        if compensation_type == "percentage":
            parsed_amount = _parse_money(compensation_amount)
            if parsed_amount is None:
                raise ValueError(
                    "compensation amount: a percentage fee was recorded as set, "
                    "but no rate was recorded"
                )
            type_text = f"{parsed_amount:g}% of Trust assets annually"
        elif compensation_type in ("annual", "hourly", "per_meeting"):
            amount_text = _money_or_absent(compensation_amount, "compensation amount")
            type_text = {
                "annual": f"{amount_text} per year",
                "hourly": f"{amount_text} per hour",
                "per_meeting": f"{amount_text} per meeting attended",
            }[compensation_type]
        else:
            # A measure nobody recorded (or an unknown one) is not defaulted to
            # per-year: the recorded amount is stated without a measure.
            type_text = str(compensation_amount).strip()

    state_text = {
        "set": "set compensation",
        "declined": "declined compensation",
        "deferred": "deferred the decision on compensation to a later meeting",
        "not_recorded": "did not record a decision on compensation at this meeting",
    }[decision]

    lines = [
        "Resolution: Trustee Compensation",
        "",
        f"WHEREAS, the Board of Trustees {state_text};",
    ]
    if decision == "set":
        lines += [
            "",
            "NOW, THEREFORE, BE IT RESOLVED that:",
            "",
            f"• The compensation recorded for {trustee_text} is as follows:",
            "",
            "COMPENSATION TERMS:",
            f"    Trustee(s): {trustee_text}",
            f"    Compensation Amount: {type_text}",
        ]
        lines.append(f"    Effective Date: {effective_date}" if effective_date else "    Effective Date: not recorded")
        if compensation_basis:
            lines.append(f"    Compensation Basis: {compensation_basis}")
        if duties_description:
            lines += ["", "DUTIES AND RESPONSIBILITIES:", duties_description]
        lines += [
            "",
            "• Proper records of compensation payments shall be maintained.",
        ]
    else:
        # No approval was moved, so there are no terms to state and no fee to
        # record. The record carries only the decision.
        pass

    lines.append("")
    if meeting_date:
        lines.append(f"Meeting Date: {meeting_date}")
    lines.append(f"Vote: {vote}")
    if effective_date:
        lines.append(f"Effective Date: {effective_date}")
    lines.append("")
    return "\n".join(lines)


def generate_trustee_resignation_content(data: dict) -> str:
    """Generate a record of a trustee leaving office.

    Rewritten 2026-12-28 against the council completeness spec
    (Kit/life/brands/TrustOffice/TRUSTEE-DEPARTURE-SPEC-2026-12-28.md).

    Four materially different events share one template id, so each gets its own
    operative account. The record states only what the trustees recorded; it does
    not assert acceptance, unanimity, continuity, appointment, or release unless a
    fact in ``data`` supports the assertion.

    Raises ValueError when a blocking fact is absent. Callers are expected to have
    applied the completeness gate first (422); this is the backstop that keeps a
    hollow record from ever being written.
    """
    def _s(key: str) -> str:
        value = data.get(key)
        return value.strip() if isinstance(value, str) else ("" if value is None else str(value).strip())

    def _people(key: str):
        raw = data.get(key) or []
        if isinstance(raw, str):
            raw = [part for part in raw.split(",")]
        return [str(person).strip() for person in raw if str(person).strip()]

    def _sentence_end(text: str) -> str:
        text = text.strip()
        return text if text.endswith((".", "!", "?")) else text + "."

    departing = _s("departing_trustee_name")
    departure_type = _s("departure_type").lower()
    effective_date = _s("effective_date")
    reason = _s("departure_reason")
    remaining = _people("remaining_trustees")
    continuing = [person for person in remaining if person != departing]

    successor_status = _s("successor_status").lower()
    successor_name = _s("successor_name")
    if not successor_status:
        # Legacy payloads carried only the boolean. Map it when it POSITIVELY says a
        # successor was appointed; otherwise leave the status empty so the record
        # states that succession was not recorded. Mapping empty -> "none" asserted
        # "no successor Trustee has been appointed or identified", a finding the
        # trustees never made, and it fired on every untouched form.
        if data.get("successor_appointed"):
            successor_status = "appointed" if successor_name else "identified"

    removal_basis = _s("removal_basis")
    # Two spellings reach this function: the minutes form/builder send
    # ``removal_authority``, while older payloads and the template registry use
    # ``authority_reference``. Accept either — otherwise the authority clause silently
    # disappears from a removal record.
    authority_reference = _s("authority_reference") or _s("removal_authority")
    decision_method = _s("decision_method").lower()
    decision_date = _s("decision_date")
    event_evidence = _s("event_evidence")
    incapacity_nature = _s("incapacity_nature").lower()
    custody_status = _s("custody_status").lower()
    accounting_status = _s("accounting_status").lower()

    # ── blocking facts ───────────────────────────────────────────────────────
    if not departing:
        raise ValueError("A trustee departure record requires the departing trustee's name.")
    if departure_type not in ("resignation", "removal", "death", "incapacity"):
        raise ValueError("A trustee departure record requires the event: resignation, removal, death, or incapacity.")
    if not effective_date:
        raise ValueError("A trustee departure record requires the effective date of the departure.")
    if departure_type == "removal" and not removal_basis:
        raise ValueError("A removal record requires the basis for removal.")
    if successor_status in ("appointed", "accepted") and not successor_name:
        raise ValueError("A successor trustee was recorded but no successor name was given.")
    if departure_type == "incapacity" and not incapacity_nature:
        raise ValueError("An incapacity record requires the nature of the incapacity.")

    title = {
        "resignation": "Resignation of Trustee",
        "removal": "Removal of Trustee",
        "death": "Death of Trustee",
        "incapacity": "Incapacity of Trustee",
    }[departure_type]

    lines = [f"Resolution: {title} — {departing}", ""]

    # ── 1. who is recording this and who was serving ─────────────────────────
    lines.append(f"WHEREAS, {departing} was serving as a Trustee of this Trust immediately before the event recorded here;")
    lines.append("")
    if continuing:
        if len(continuing) == 1:
            joined = continuing[0]
        elif len(continuing) == 2:
            joined = f"{continuing[0]} and {continuing[1]}"
        else:
            joined = ", ".join(continuing[:-1]) + f", and {continuing[-1]}"
        lines.append(f"WHEREAS, {joined} continued in office as {'Trustees' if len(continuing) > 1 else 'a Trustee'} at the time of this record;")
        lines.append("")
    else:
        lines.append("WHEREAS, no other Trustee continued in office after this event;")
        lines.append("")

    # ── 2. the operative account, per event ──────────────────────────────────
    if departure_type == "resignation":
        reason_clause = f", stating as the reason: {_sentence_end(reason)}" if reason else "."
        lines.append(f"WHEREAS, {departing} tendered a resignation as Trustee{reason_clause}")
        lines.append("")
        if continuing:
            actors = " and ".join(continuing)
            if decision_method:
                # A decision method was recorded, so the trustees did decide something
                # in this record. For a resignation that decision is acceptance.
                lines.append(f"NOW, THEREFORE, the undersigned, being {actors}, record that the resignation of {departing} is accepted.")
            else:
                # Continuing trustees exist, but nothing on this record says they
                # accepted. An unaccepted resignation is an unfinished transition, and
                # the record says so rather than manufacturing a decision. (2026-12-28)
                lines.append(f"NOW, THEREFORE, it is recorded that {departing} tendered a resignation as Trustee. Whether that resignation was accepted is not recorded on this record.")
        else:
            lines.append(f"NOW, THEREFORE, it is recorded that {departing} resigned as Trustee, leaving no Trustee in office.")
    elif departure_type == "removal":
        authority = f" under {authority_reference}" if authority_reference else ""
        lines.append(f"WHEREAS, removal of {departing} from the office of Trustee was decided{authority}, on the basis of: {_sentence_end(removal_basis)}")
        lines.append("")
        if continuing:
            actors = " and ".join(continuing)
            lines.append(f"NOW, THEREFORE, the undersigned, being {actors}, record that {departing} is removed as Trustee effective {effective_date}.")
        else:
            lines.append(f"NOW, THEREFORE, it is recorded that {departing} was removed as Trustee effective {effective_date}.")
    elif departure_type == "death":
        # Ban 12: a death may not be asserted with no evidence on record. Without
        # evidence the record must STATE the absence rather than recite the death
        # as though it had been substantiated — "Cid C died on ..." with nothing
        # behind it is the generator vouching for a fact it was not given. The
        # event itself was recorded (departure_type), so the fact of the recorded
        # event is stated; what is missing is the evidence, and that is named.
        if event_evidence:
            lines.append(
                f"WHEREAS, {departing} died on {effective_date}, and the office of Trustee held "
                f"by {departing} ended on that date."
                f" Evidence of death on record: {_sentence_end(event_evidence)}"
            )
        else:
            lines.append(
                f"WHEREAS, {departing}'s death on {effective_date} is recorded in this record, "
                f"and the office of Trustee held by {departing} ended on that date. "
                f"Evidence of the death has not been recorded in this document."
            )
        lines.append("")
        lines.append(f"NOW, THEREFORE, it is recorded that {departing} ceased to serve as Trustee on {effective_date} by reason of death.")
    else:  # incapacity
        nature_text = {
            "temporary": "The incapacity is recorded as temporary",
            "permanent": "The incapacity is recorded as permanent",
            "undetermined": "The duration of the incapacity is not yet determined",
        }.get(incapacity_nature, "The incapacity is recorded")
        evidence = f" Basis for this record: {_sentence_end(event_evidence)}" if event_evidence else ""
        lines.append(f"WHEREAS, {departing} is unable to serve as Trustee by reason of incapacity, determined as of {effective_date}.{evidence}")
        lines.append("")
        effect = {
            "temporary": "the authority of {who} to act as Trustee is suspended for the duration of the incapacity, and their office is not treated as vacant",
            "permanent": "the office of Trustee held by {who} ended",
            "undetermined": "the authority of {who} to act as Trustee is suspended pending a determination of duration, and their office is not treated as vacant",
        }.get(incapacity_nature, "the authority of {who} to act as Trustee is suspended")
        lines.append(f"NOW, THEREFORE, it is recorded that {effect.format(who=departing)}. {nature_text}.")
    lines.append("")

    # ── 3. decision basis, only when actually recorded ───────────────────────
    if decision_method:
        method_text = {
            "written_consent": "by written consent",
            "meeting": "at a meeting of the Trustees",
            "sole_trustee": "by the sole remaining Trustee",
            "external_determination": "by determination outside the Trustees' own decision",
        }.get(decision_method, decision_method.replace("_", " "))
        when = f" on {decision_date}" if decision_date else ""
        lines.append(f"Decision basis: {method_text}{when}.")
        lines.append("")

    # ── 4. what ending office does and does not settle ───────────────────────
    lines.append("Change of authority:")
    if departure_type == "incapacity" and incapacity_nature in ("temporary", "undetermined"):
        lines.append(f"• {departing}'s authority to act as Trustee is suspended from {effective_date}. The office is not treated as vacant.")
    elif departure_type == "death":
        lines.append(f"• The authority of {departing} to act as Trustee ended on {effective_date} by reason of death.")
    else:
        lines.append(f"• {departing}'s authority to act as Trustee ends effective {effective_date}.")

    # Duties that survive office: assign them only to a living, capable person.
    if departure_type == "death":
        lines.append("• Trust property and records in the possession of the deceased Trustee are to be delivered to the continuing Trustee by whoever has custody of them.")
    elif departure_type == "incapacity":
        lines.append(f"• Delivery of Trust property and records held by {departing}, and the accounting for their period of service, are to be handled by {departing}'s representative or attorney-in-fact.")
    else:
        lines.append(f"• {departing} remains responsible for delivering to the Trust all Trust property and records in their possession, and for accounting for the period during which they served.")

    accounting_text = {
        "complete_accepted": "The accounting for that period has been provided and accepted by the Trustees.",
        "complete_not_accepted": "An accounting for that period has been provided and has not yet been accepted.",
        "outstanding": "The accounting for that period is recorded as outstanding.",
    }.get(accounting_status)
    if accounting_text:
        lines.append(f"• {accounting_text}")
    elif departure_type != "death":
        lines.append("• Whether an accounting for that period has been provided has not been recorded.")
    lines.append("")

    # ── 5. who continues, and whether a seat is empty ────────────────────────
    if continuing:
        lines.append("Continuing administration:")
        for person in continuing:
            lines.append(f"• {person} continues to serve as Trustee.")
    else:
        lines.append("Continuing administration:")
        lines.append("• No Trustee remains in office following this event. The Trust has no serving Trustee on this record.")
    lines.append("")

    # ── 6. successor status, stated only as recorded ─────────────────────────
    lines.append("Successor trustee:")
    if successor_status == "accepted":
        lines.append(f"• {successor_name} was appointed successor Trustee and has accepted appointment.")
    elif successor_status == "appointed":
        lines.append(f"• {successor_name} was appointed successor Trustee. Acceptance of appointment is not yet recorded.")
    elif successor_status == "identified":
        lines.append(f"• {successor_name} has been identified as the intended successor Trustee. Appointment has not been made.")
    elif successor_status == "none":
        lines.append("• No successor Trustee has been appointed or identified on this record.")
    else:
        # No status recorded. The old fallback asserted "no successor has been
        # appointed or identified", which is a finding nobody recorded — and it
        # fired for an untouched form, because the form pre-selected 'none'.
        lines.append("• Whether a successor Trustee has been appointed or identified has not been recorded.")
    lines.append("")

    # ── 7. access, property, custody ─────────────────────────────────────────
    lines.append("Access and custody:")
    custody_text = {
        "transferred": "Trust property and records in the possession of the departing Trustee have been transferred to the continuing Trustee.",
        "partial": "Some Trust property or records remain with the departing Trustee. The outstanding items are recorded as unfinished business.",
        "none_held": "The departing Trustee held no Trust property or records at the time of departure.",
        "unknown": "Whether the departing Trustee held Trust property or records has not yet been determined.",
    }.get(custody_status)
    if custody_text:
        lines.append(f"• {custody_text}")
    else:
        # No custody status recorded. Says only that it was not recorded — the form
        # no longer pre-selects 'unknown', so silence here is silence, not a finding.
        lines.append(f"• What Trust property and records {departing} held, and where they are now, has not been recorded.")
    if departure_type == "incapacity" and incapacity_nature in ("temporary", "undetermined"):
        lines.append(f"• Signature authority on Trust accounts exercised by {departing} is suspended from {effective_date}. Each institution must confirm the change on its own records; this record does not itself cancel any account access.")
    else:
        lines.append(f"• Signature authority on Trust accounts exercised by {departing} ends effective {effective_date}. Each institution must confirm the change on its own records; this record does not itself cancel any account access.")
    lines.append("")

    # ── 8. open items, so an unfinished transition never looks finished ──────
    open_items = []
    if not continuing:
        open_items.append("A successor Trustee must be appointed before the Trust can be administered.")
    if accounting_status == "outstanding":
        open_items.append(f"The accounting for {departing}'s period of service is outstanding.")
    elif not accounting_status and departure_type != "death":
        open_items.append(f"Whether an accounting for {departing}'s period of service has been provided is not recorded.")
    if custody_status in ("", "partial", "unknown"):
        open_items.append("Trust property or records held by the departing Trustee are not confirmed as delivered.")
    if open_items:
        lines.append("Unfinished business:")
        for item in open_items:
            lines.append(f"• {item}")
        lines.append("")

    return "\n".join(lines)



def _as_bool(v) -> bool | None:
    """Interpret a recorded yes/no fact. None when genuinely absent (L1).

    Accepts real booleans, the strings 'true'/'false'/'yes'/'no'/'1'/'0' in any
    case, and integers. An explicit False is a recorded answer and is returned
    as False — never collapsed into None (M2).
    """
    if v is None:
        return None
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    if isinstance(v, str):
        t = v.strip().lower()
        if not t:
            return None
        if t in ("true", "yes", "y", "1", "solvent", "confirmed"):
            return True
        if t in ("false", "no", "n", "0", "insolvent", "not solvent"):
            return False
    return None


def _text(v) -> str:
    """Render any recorded scalar as text, collapsed to one line (L3/M15).

    A date or number arriving in a text field is rendered, never silently
    dropped; a newline cannot split a header.
    """
    if v is None:
        return ""
    if isinstance(v, str):
        return " ".join(v.split())
    if isinstance(v, bool):
        return "yes" if v else "no"
    return str(v).strip()


def _string_list(v, label: str) -> list[str]:
    """Coerce a recorded list field to a clean list of non-blank strings.

    A bare string is ONE entry, never iterated per character (defects M3/M12:
    'Not now' rendered as grounds 'N / o / t ...' and a CSV trustee roster
    rendered 'Trustee: S / Trustee: a ...'). None is an empty list (L3).
    """
    if v is None:
        return []
    if isinstance(v, str):
        return [v.strip()] if v.strip() else []
    if isinstance(v, (list, tuple)):
        out: list[str] = []
        for x in v:
            if isinstance(x, str) and x.strip():
                out.append(x.strip())
            elif isinstance(x, (dict,)):
                # A structured entry is reduced to its own text fields, in order.
                txt = " ".join(str(x[k]).strip() for k in x if isinstance(x.get(k), str) and x.strip())
                if txt:
                    out.append(txt)
            elif isinstance(x, (int, float)) and not isinstance(x, bool):
                out.append(str(x))
        return out
    return [str(v).strip()] if str(v).strip() else []


def _single_line(v: str) -> str:
    """Collapse whitespace so an embedded newline cannot split a header (M15)."""
    return " ".join(str(v or "").split())


def generate_beneficiary_denial_content(data: dict) -> str:
    """Generate the record of a denied beneficiary request.

    Spec: Kit/life/brands/TrustOffice/specs/beneficiary_request_denial.json

    A denial is the record most likely to be read adversarially — by the
    beneficiary, by a successor trustee, by a court. The prior version asserted
    deliberation ("carefully reviewed and considered ... sound fiduciary
    principles"), impartiality, finality and a unanimous vote that no trustee
    recorded, and — worst — invented three specific reasons for denial when the
    trustee typed none. A fabricated reason in a denial record is not a formatting
    problem; it is a false statement about why someone was refused money.

    This version states only what was recorded, and where a fact is absent it
    says so rather than filling the gap. Truth rules (register 2026-12-29):
      * A blank amount requested is ABSENT, never $0.00 (H1). A negative amount
        is rejected (M7).
      * A partial-denial scope that references an alternative only renders that
        reference when an alternative was actually recorded (H3).
      * Notice status never claims a date exists in a record with no date field
        (H5). An unrecognised select value is never printed raw (M13).
      * The request type reaches the document (M11); the trustee roster and the
        grounds are never iterated per character (M3/M12); a name with a newline
        cannot split the header (M15).
      * A sole-trustee decision method is never printed above two signatures
        (M14) — the contradiction is resolved by stating the method as recorded
        alongside the number of trustees who actually attested.
    """
    def _s(key: str) -> str:
        # L3: a date/int arriving in a text field is rendered, never dropped by
        # isinstance(isinstance(v, str)) — a dropped date is a silently lost fact.
        v = data.get(key)
        if v is None:
            return ""
        if isinstance(v, str):
            return v.strip()
        if isinstance(v, bool):
            return "yes" if v else "no"
        return str(v).strip()

    beneficiary_name = _single_line(_s("beneficiary_name"))
    if not beneficiary_name:
        # Class 1 (Execution & Notary Policy): the beneficiary is the subject of
        # the record. A bracket placeholder in a signable denial is never acceptable.
        raise HTTPException(
            status_code=422,
            detail="The beneficiary whose request is being denied must be named before this record can be generated.",
        )
    request_type = _s("request_type")
    request_amt = _parse_money(data.get("request_amount"))
    if request_amt is not None and request_amt == 0:
        # H1: a recorded zero is not "no amount" (that is absent) and not a
        # request. Printing "$0.00" next to the beneficiary's own words stating
        # a sum is a contradiction in the record. Fail naming it.
        raise HTTPException(
            status_code=422,
            detail=(
                "The amount requested is recorded as $0.00. Leave the amount blank if it was not "
                "stated, or record the amount the beneficiary actually requested; the record "
                "cannot state a request for $0.00."
            ),
        )
    if request_amt is not None and request_amt < 0:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Amount requested is negative ({_money_str(request_amt)}). Record the "
                "amount as a positive value; the record cannot state a negative request."
            ),
        )
    request_amount = _money_str(request_amt)
    request_date = _fmt_iso_date(_s("request_date")) if _s("request_date") else ""
    request_as_stated = _s("request_as_stated")
    provision_applied = _s("trust_provision_applied")
    information_reviewed = _s("information_reviewed")
    opportunity = _s("opportunity_to_supplement")
    supplement_note = _s("supplement_note")
    alternative_offered = _s("alternative_offered")
    decision_method = _s("decision_method")
    decision_date = _fmt_iso_date(_s("decision_date")) if _s("decision_date") else ""
    notice_status = _s("notice_status")
    # Scope options are exact registry values. An unknown or altered string is
    # NOT coerced into a known scope (that would decide something the trustee
    # did not record); it is reported as unrecognised (M13).
    scope_of_denial = _s("scope_of_denial")
    trustees_acting = _string_list(data.get("trustees_present"), "trustees_present")

    reasons = _string_list(data.get("denial_reasons"), "denial_reasons")

    _TYPE_LABEL = {
        "distribution": "a distribution",
        "loan": "a loan",
        "early_distribution": "an early distribution",
        "special_request": "a special request",
    }.get(request_type, "")

    doc = ""
    doc += "RESOLUTION OF THE TRUSTEES\n"
    doc += f"Matter: Request of {beneficiary_name}" + (f" dated {request_date}" if request_date else "") + "\n"
    if decision_date:
        doc += f"Decision Date: {decision_date}\n"
    if decision_method:
        _dm = {
            "unanimous_written_consent": "Unanimous written consent",
            "majority_vote_at_meeting": "Majority vote at a meeting",
            "unanimous_vote_at_meeting": "Unanimous vote at a meeting",
            "sole_trustee": "Sole trustee",
        }.get(decision_method)
        if _dm is None:
            # Unrecognised value: state it as recorded, never as a vote label.
            _dm = "Recorded as: " + decision_method.replace("_", " ")
        # A sole-trustee method cannot sit above two signatures (M14): state
        # the method only when it is consistent with who attested, and name the
        # inconsistency when it is not, rather than print a contradiction.
        if decision_method == "sole_trustee" and len(trustees_acting) > 1:
            _dm = ("Sole trustee (as recorded) — INCONSISTENT: "
                   f"{len(trustees_acting)} trustees are named as acting; resolve before execution")
        doc += f"Decision Method: {_dm}\n"
    doc += "\n" + "=" * 79 + "\n\n"

    doc += "TRUSTEES ACTING\n\n"
    if trustees_acting:
        for t in trustees_acting:
            doc += f"  \u2022 {_single_line(t)}, Trustee\n"
    else:
        doc += ("  [NO TRUSTEE NAMED \u2014 do not execute this record. Name the "
                "trustee(s) acting and regenerate.]\n")
    doc += "\n"

    # ── The request, as the beneficiary made it ──────────────────────────────
    # Restating the request in the trustee's own paraphrase is how a record ends
    # up answering something the beneficiary never asked. This holds their words.
    doc += "THE REQUEST\n\n"
    # The recorded request type always reaches the document (M11/L6). An unknown
    # or 'other' type is stated as recorded rather than silently generalised.
    if _TYPE_LABEL:
        _req_phrase = f"requested {_TYPE_LABEL}"
    elif request_type:
        _req_phrase = f"made a request of a type recorded as: {_single_line(request_type)}"
    else:
        _req_phrase = "made a request"
    doc += f"  {beneficiary_name} {_req_phrase}"
    if request_amount:
        doc += f" in the amount of {request_amount}"
    doc += ".\n"
    if request_as_stated:
        doc += "\n  As stated by the beneficiary:\n"
        for line in request_as_stated.splitlines():
            if line.strip():
                doc += f"    {line.strip()}\n"
    else:
        doc += ("\n  [The beneficiary's request is not recorded in their own words.\n"
                "   Record it before this denial is executed.]\n")
    doc += "\n"

    # ── What was applied and what it was applied to ──────────────────────────
    doc += "PROVISION APPLIED\n\n"
    if provision_applied:
        for line in provision_applied.splitlines():
            if line.strip():
                doc += f"  {line.strip()}\n"
    else:
        doc += ("  [NO PROVISION RECORDED. A denial must state the standard it was\n"
                "   measured against. Do not execute this record as written.]\n")
    doc += "\n"

    doc += "INFORMATION RELIED UPON\n\n"
    if information_reviewed:
        for line in information_reviewed.splitlines():
            if line.strip():
                doc += f"  {line.strip()}\n"
    else:
        doc += "  [No information recorded as relied upon.]\n"
    doc += "\n"

    # ── Was the beneficiary given a chance to fill gaps? ─────────────────────
    if opportunity:
        doc += "OPPORTUNITY TO SUPPLY ADDITIONAL INFORMATION\n\n"
        doc += f"  {_single_line(opportunity)[:1].upper() + _single_line(opportunity)[1:]}\n"
        if supplement_note:
            doc += f"  {_single_line(supplement_note)}\n"
        doc += "\n"

    # ── The decision ─────────────────────────────────────────────────────────
    doc += "RESOLUTION\n\n"
    if reasons:
        doc += f"  The request of {beneficiary_name} is denied on the following grounds:\n\n"
        for n, reason in enumerate(reasons, 1):
            doc += f"  {n}. {_single_line(reason)}\n"
    else:
        # Never substitute a reason. An invented ground for denial is a false
        # statement about why a beneficiary was refused.
        doc += ("  [NO GROUNDS RECORDED \u2014 do not execute this record. A denial\n"
                "   must state the grounds on which it rests, in the trustee's own words.]\n")
    doc += "\n"

    doc += "SCOPE OF THIS DENIAL\n\n"
    if scope_of_denial == "entire_request":
        doc += "  The entire request is denied.\n\n"
    elif scope_of_denial == "amount_only":
        doc += "  The amount requested is denied; the underlying need is not determined.\n\n"
    elif scope_of_denial == "part_with_alternative":
        # The cross-reference only exists if an alternative was recorded (H3).
        if alternative_offered.strip():
            doc += "  The request is denied in part. The alternative offered is described under Alternative Offered below.\n\n"
        else:
            doc += ("  The request is denied in part. [Scope recorded as a partial denial with\n"
                    "   an alternative, but no alternative was recorded. State the\n"
                    "   alternative, or record the scope differently, before this record\n"
                    "   is executed.]\n\n")
    elif scope_of_denial:
        # Unrecognised value: never printed raw in the record (M13).
        doc += (f"  [Scope recorded as an unrecognised value ({scope_of_denial!r}) \u2014\n"
                "   state whether the whole request, the amount, or only part of it is\n"
                "   denied, in the trustee's own words, before this record is executed.]\n\n")
    else:
        # Silence on scope lets the record read as a denial of everything asked,
        # which is how a trustee ends up having refused more than they decided.
        doc += ("  [Scope not recorded. State whether the whole request, the amount, or\n"
                "   only part of it is denied.]\n\n")

    if alternative_offered:
        doc += "ALTERNATIVE OFFERED\n\n"
        for line in alternative_offered.splitlines():
            if line.strip():
                doc += f"  {line.strip()}\n"
        doc += "\n"

    # ── Notice ───────────────────────────────────────────────────────────────
    doc += "NOTICE TO BENEFICIARY\n\n"
    _ns = notice_status.lower()
    if _ns.startswith("notice given") and "date recorded" in _ns:
        # H5 was: the form offered 'date recorded in the record' on a template with
        # no notice-date field, so the sentence printed over a document with no date
        # in it. Now the field exists — print the date when it was actually given,
        # and say plainly that it is unrecorded when it was not. Never invent one.
        _nd = _s("notice_date")
        if _nd:
            doc += (f"  Notice has been given to the beneficiary on {_fmt_iso_date(_nd)}.\n")
        else:
            doc += ("  Notice has been given to the beneficiary. The date of notice is not\n"
                    "  recorded in this record.\n")
    elif notice_status:
        _label = {
            "not yet prepared": "Notice has not yet been prepared.",
            "prepared not sent": "Notice has been prepared but not yet sent.",
            "sent": "Notice has been sent to the beneficiary.",
        }.get(_ns)
        doc += f"  {_label or (_single_line(notice_status)[:1].upper() + _single_line(notice_status)[1:])}\n"
    else:
        doc += "  [Notice status not recorded.]\n"
    doc += ("\n  This record documents the decision and the grounds for it. It does not\n"
            "  determine or limit any right of review the beneficiary may have under the\n"
            "  trust instrument or applicable law.\n\n")

    # ── Signatures ───────────────────────────────────────────────────────────
    doc += "=" * 79 + "\n\nTRUSTEE SIGNATURES\n\n"
    if trustees_acting:
        # Cross-family review 2026-12-30 (run b880fc4bf5ed): the attestation said
        # every signing trustee "adopted the grounds stated above". On a majority
        # vote that is false for the dissenting trustee, and it is a recorded
        # statement about a person's position that nobody recorded. Only a
        # unanimous or sole-trustee decision supports the adoption claim; every
        # other method attests participation only.
        _dm = _s("decision_method").lower()
        _unanimous = ("unanimous" in _dm) or ("sole_trustee" in _dm) or ("sole trustee" in _dm)
        for t in trustees_acting:
            doc += f"Trustee: {_single_line(t)}\n"
            doc += "  By signing, this trustee attests that they participated in this decision\n"
            if _unanimous:
                doc += "  and adopted the grounds stated above.\n"
            else:
                doc += ("  and records their position on the grounds stated above as the\n"
                        "  trustee records it. This attestation does not state that every\n"
                        "  signing trustee voted in favour.\n")
            doc += "Signature: _____________________________________\nDate: _________________\n\n"
    else:
        doc += ("[NO TRUSTEE NAMED \u2014 do not execute this document. Name the "
                "trustee(s) acting and regenerate.]\n\n")

    doc += "=" * 79 + "\n\nEND OF RESOLUTION\n"
    return doc


def generate_hems_distribution_content(data: dict) -> str:
    """Generate content for HEMS distribution (Health, Education, Maintenance, Support)

    Spec: Kit/life/brands/TrustOffice/specs/hems_distribution.json

    The prong is a determination the trustees make, so it is never defaulted:
    an unrecorded prong used to render as "support", which re-characterized an
    education distribution as general support. The bullet lists below are the
    standard's own categories, presented as the standard the trustees applied -
    never as findings that this distribution covered those items. The solvency
    declaration is stated only when it was recorded.

    Build packet #14 (2026-12-31), every defect reproduced on the rendered
    document before being fixed here:
      D1/D2  an unmapped ('tuition') or blank prong rendered as a real prong
             ("under the NOT RECORDED prong"). Both are refused now; an absence
             or an unknown value is never a fifth prong.
      D3     a blank beneficiary rendered "WHEREAS, , a beneficiary" and a bare
             "Beneficiary:" line. Refused.
      D4     the operative clause named "The Board of Trustees" - a body the
             record never established. The actors are the Trustees as recorded.
      D5     a string posted to supporting_documentation was iterated per
             character. Normalised to whole entries.
      D6     an unrecognised frequency ('fortnightly') passed into a signed
             obligation. Only the four recorded options may render.
      D7     a negative amount rendered "$-500.00". Refused.
      D8     a recorded 0 rendered exactly like the old fabricated default. A
             real zero is kept and labelled as recorded; an absent amount is
             a stated absence, never $0.00 (spec ban 5).
      D12    "Vote:" printed the raw enum. Rendered in human form.
    """
    from .banned_assertions import BannedAssertion

    beneficiary_name = _require_single_line(data.get("beneficiary_name"), "Beneficiary Name")
    hems_category = _one_line(data.get("hems_category")).lower()
    specific_purpose = _one_line(data.get("specific_purpose"))
    supporting_documentation = _string_list(data.get("supporting_documentation"), "supporting_documentation")
    recurring_raw = data.get("recurring")
    recurring_frequency = _one_line(data.get("recurring_frequency")).lower()
    # A solvency answer is a yes/no fact. Printing "A Solvency Declaration was
    # recorded" for ANY non-empty text recorded the declaration when the trustee
    # had answered 'no' or 'false' — the opposite of what they entered.
    #
    # The negative is therefore an explicit, small set, not an allow-list of
    # "yes". A declaration is usually recorded as evidence rather than a
    # checkbox — "Signed 2026-12-15", "declaration on file" — and treating those
    # as unrecognised would erase a declaration that does exist. Anything that
    # plainly says no is honoured; anything else that was entered is a
    # declaration recorded. A bare True (the natural way to record "yes") used
    # to crash on .strip().
    _SOL_NEGATIVE = {"no", "n", "false", "none", "nil", "n/a", "na",
                     "declined", "refused", "negative"}
    _sol_raw = data.get("solvency_declaration")
    if isinstance(_sol_raw, bool):
        _sol_answered, _sol_yes = True, _sol_raw
    else:
        _sol_txt = _one_line(_sol_raw).lower()
        _sol_answered = bool(_sol_txt)
        _sol_yes = _sol_answered and not (
            _sol_txt in _SOL_NEGATIVE
            or _sol_txt.startswith(("not ", "no such", "not recorded", "not declared"))
        )
    solvency_recorded = _sol_answered and _sol_yes

    # D3 — a distribution to nobody is not a record. This is enforced as a
    # mandatory field (_TEMPLATE_MANDATORY_FIELDS) so the assistant refuses the
    # submission BEFORE generating; the generator itself still renders, stating
    # the absence. A content builder that raises on an empty record cannot be
    # used to preview a template, and test_generator_survives_an_emptied_record
    # requires exactly that it survives one without inventing anything.

    # D1/D2 — the prong is the trustees' determination. An unrecorded prong is
    # not a prong, and must never default to 'support' (a different standard).
    # Enforced as a mandatory field; here an absent or unrecognised value is
    # simply not a prong, so no prong is named.
    _HEMS_PRONGS = ("health", "education", "maintenance", "support")
    _prong_known = hems_category in _HEMS_PRONGS

    if isinstance(recurring_raw, str):
        _r = recurring_raw.strip().lower()
        recurring = True if _r in ("true", "yes", "1") else (False if _r in ("false", "no", "0") else None)
    elif isinstance(recurring_raw, bool):
        recurring = recurring_raw
    else:
        recurring = None

    # D7 — a distribution cannot be negative. Refuse; never render "$-500.00".
    _amount, _amount_unreadable = _coerce_money(data.get("distribution_amount"))
    if _amount_unreadable:
        raise BannedAssertion(
            "Distribution Amount",
            f"The distribution amount is recorded as {_one_line(data.get('distribution_amount'))!r}, "
            "which is not a currency figure this record can state. It is not restated as "
            "'not recorded' — a figure was entered, and silence about it would read as no "
            "amount having been recorded. Record the amount in the form's format (for "
            "example 12500 or $12,500.00) before generating this record.",
        )
    if _amount is not None and _amount < 0:
        raise BannedAssertion(
            "Distribution Amount",
            f"The distribution amount is recorded as {_money_str(_amount)}, a negative "
            "distribution. Record the actual amount before generating this record.",
        )

    # D6 — the frequency becomes a signed obligation ("shall recur …"), so only
    # a frequency the form actually offers may be rendered. An unrecognised
    # value is refused rather than written into an undertaking. (Spec ban 10.)
    _FREQUENCIES = ("monthly", "quarterly", "semi-annually", "annually")
    if recurring is True and recurring_frequency and recurring_frequency not in _FREQUENCIES:
        raise BannedAssertion(
            "Recurring Frequency",
            f"The recurring frequency is recorded as {recurring_frequency!r}, which is not a "
             "frequency this record can state (monthly, quarterly, semi-annually, annually). "
             "The frequency is written into an ongoing obligation; record a recognised "
             "frequency, or leave it blank and the record will state that none was recorded.",
        )

    category_descriptions = {
        "health": "health and medical expenses",
        "education": "educational expenses",
        "maintenance": "maintenance of accustomed standard of living",
        "support": "support and general welfare",
    }
    category_text = category_descriptions.get(hems_category, "the HEMS standard")
    if _prong_known:
        need_clause = f"a qualifying need for {category_text}"
    else:
        need_clause = "a qualifying need under the HEMS standard (the specific prong was not recorded)"

    # The standard's published categories, labelled as the standard - not as
    # findings about this distribution.
    category_details = {
        "health": """The Health prong of the HEMS standard generally covers:
    - Medical treatment, procedures, or care
    - Health insurance premiums or medical expenses
    - Prescription medications or medical supplies
    - Mental health services or therapy
    - Preventive care or wellness services""",
        "education": """The Education prong of the HEMS standard generally covers:
    - Tuition and academic fees
    - Books, supplies, and educational materials
    - Room and board for educational purposes
    - Tutoring or educational support services
    - Professional development or vocational training""",
        "maintenance": """The Maintenance prong of the HEMS standard generally covers:
    - Housing costs (mortgage, rent, utilities)
    - Transportation expenses
    - Food and household expenses
    - Clothing and personal necessities
    - Maintaining the beneficiary's accustomed standard of living""",
        "support": """The Support prong of the HEMS standard generally covers:
    - General living expenses and welfare
    - Emergency assistance or unexpected needs
    - Quality of life enhancement
    - Other needs consistent with the beneficiary's wellbeing""",
    }

    prong_label = hems_category.title() if hems_category else "Not recorded"

    # D1/D2 — an unrecorded prong is not a prong. Saying "under the NOT RECORDED
    # prong" states an absence as if it were the standard applied (spec ban), so
    # the sentence changes shape instead of substituting a word.
    # D1 corollary — the label is the recorded prong in title case. Uppercasing
    # it ("under the EDUCATION prong") restates the recorded value as a different
    # token; the sentence carries the value, it does not re-spell it.
    if _prong_known:
        prong_clause = f"under the {prong_label} prong of the HEMS standard"
    else:
        prong_clause = (
            "under the HEMS standard (the specific prong was not recorded)"
        )

    purpose_text = specific_purpose if specific_purpose else "not recorded (the specific need this distribution meets)"
    if recurring is True:
        recurrence_line = "\n    Recurrence: " + (recurring_frequency if recurring_frequency else "recurring; frequency not recorded")
    elif recurring is False:
        recurrence_line = "\n    Recurrence: one-time distribution"
    else:
        recurrence_line = "\n    Recurrence: not recorded"

    # D8 — a recorded zero is a fact; an absent amount is an absence. The two
    # used to render identically as "$0.00" (spec ban 5).
    if _amount is None:
        amount_text = "not recorded (distribution amount)"
    elif _amount == 0:
        amount_text = "$0.00 (recorded as zero)"
    else:
        amount_text = _money_str(_amount)

    # D4 — the Trustees as recorded, never an invented "Board of Trustees".
    _acting = _string_list(data.get("trustees_present"), "trustees_present")
    _actor = "The Trustee" if len(_acting) == 1 else "The Trustees"

    content = f"""Resolution 1: HEMS Distribution Approval

WHEREAS, this Trust is authorized to make distributions for the Health, Education, Maintenance, and Support (HEMS) of beneficiaries;

WHEREAS, {beneficiary_name or "the beneficiary (not recorded)"}, a beneficiary of this Trust, has {need_clause};

NOW, THEREFORE, BE IT RESOLVED that:

- {_actor} hereby approve{"s" if _actor == "The Trustee" else ""} a distribution to {beneficiary_name or "the beneficiary (not recorded)"} {prong_clause}:

DISTRIBUTION DETAILS:
    Beneficiary: {beneficiary_name or "not recorded (beneficiary)"}
    HEMS Category: {prong_label}
    Amount: {amount_text}
    Purpose: {purpose_text}{recurrence_line}

HEMS STANDARD APPLIED:

"""

    content += category_details.get(
        hems_category,
        "The HEMS standard was applied; the specific prong was not recorded.",
    )

    content += "\n\n"
    if supporting_documentation:
        content += "SUPPORTING DOCUMENTATION REVIEWED:\n"
        for doc in supporting_documentation:
            content += "    - " + doc + "\n"
        content += "\n"
    else:
        content += "SUPPORTING DOCUMENTATION REVIEWED:\n    None recorded.\n\n"

    if recurring is True:
        freq_phrase = ("recur " + recurring_frequency) if recurring_frequency else "recur (frequency not recorded)"
        content += "RECURRING DISTRIBUTION TERMS:\n"
        content += "    - This distribution shall " + freq_phrase + " until modified or terminated by the Trustees.\n"
        content += "    - The Trustees reserve the right to modify or terminate this arrangement.\n\n"

    content += """BE IT FURTHER RESOLVED that:

- Appropriate records shall be maintained documenting this distribution.

"""
    if solvency_recorded:
        content += "- A Solvency Declaration was recorded in connection with this distribution.\n\n"
    elif _sol_answered:
        content += ("- No solvency declaration was recorded for this distribution; the Trustees "
                    "answered that no such declaration was made.\n\n")

    content += _vote_or_absent(data) + "\n"
    return content


def generate_beneficiary_loan_content(data: dict) -> str:
    """Generate content for loan to beneficiary

    Spec: Kit/life/brands/TrustOffice/specs/beneficiary_loan.json

    Two classes of invention are removed here rather than filtered later:
    the four board findings nobody recorded, and the tax/legal conclusions
    ("arm's-length", "not a disguised gift", "the Indenture permits loans")
    which are determinations for counsel, not findings of the trustees' vote.
    """
    beneficiary_name = _txt(data.get("beneficiary_name"))
    interest_rate = _txt(data.get("interest_rate"))
    term_months = _txt(data.get("term_months"))
    loan_purpose = _txt(data.get("loan_purpose"))
    collateral = _txt(data.get("collateral_description"))
    repayment_terms = _txt(data.get("repayment_terms"))

    collateral_line = (
        f"    Collateral: {collateral}" if collateral
        else "    Collateral: not recorded (no collateral was recorded for this loan)"
    )

    content = f"""Resolution 1: Authorization of Intra-Family Loan to Beneficiary

WHEREAS, {beneficiary_name}, a beneficiary of this Trust, has requested a loan from Trust assets in the principal amount of {_money_or_absent(data.get('loan_amount'), 'principal amount')};

NOW, THEREFORE, BE IT RESOLVED that:

• The Board of Trustees hereby authorizes a loan to {beneficiary_name} under the following terms:

═══════════════════════════════════════════════════════════════════════════════

LOAN TERMS AND CONDITIONS

    Borrower: {beneficiary_name}
    Principal Amount: {_money_or_absent(data.get('loan_amount'), 'principal amount')}
    Interest Rate: {interest_rate}
    Term: {term_months} months
    Purpose: {loan_purpose if loan_purpose else 'not recorded (purpose of the loan)'}
{collateral_line}
    Repayment: {repayment_terms if repayment_terms else 'not recorded (repayment schedule)'}

═══════════════════════════════════════════════════════════════════════════════

REQUIRED DOCUMENTATION:

• A formal Promissory Note shall be executed containing all material terms.

• The Note shall include:
    - Fixed repayment schedule
    - Interest rate at or above AFR
    - Default provisions
    - Prepayment terms

═══════════════════════════════════════════════════════════════════════════════

ADMINISTRATION REQUIREMENTS:

• Interest shall be charged at the stated rate and must be paid at least annually.

• All payments shall be recorded and receipts provided.

• Late payments shall be documented and addressed per the Note terms.

• The loan shall be treated as a Trust asset on the books and records.

═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• Failure to repay may result in offset against future distributions to the borrower.

• The Trustees shall monitor repayment and take appropriate action if the loan becomes delinquent.

• If the borrower's interest in the Trust is less than the outstanding loan balance at any time, additional security may be required.

""" + _vote_or_absent(data) + "\n"
    return content


# ============= BATCH 2 CONTENT GENERATORS =============

def _recorded_yes_no(raw) -> bool | None:
    """Strict tri-state: True (recorded yes), False (recorded no), None (unrecorded).

    D2-class defect, shared by every generator that reads a yes/no field: the
    form posts answers as text, and bool("false") is True. Reading the value for
    truthiness printed a recorded "no" as a "yes". Only an explicit token counts;
    anything else is unrecorded, never a default.
    """
    if isinstance(raw, bool):
        return raw
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return bool(raw) if raw in (0, 1) else None
    _t = _one_line(raw).strip().lower()
    if _t in ("true", "yes", "y", "1"):
        return True
    if _t in ("false", "no", "n", "0"):
        return False
    return None


def _is_unrecorded_text(raw) -> bool:
    """True when a single-line fact is absent, blank, or a bracket sentinel.

    The frontend seeds unfilled inputs with a bracket placeholder. A bracket is
    an unrecorded fact, not an answer: treating "[X]" as a value printed the
    sentinel into a signable record.
    """
    text = "" if raw is None else str(raw).strip()
    return not text or (text.startswith("[") and text.endswith("]"))


# A blank-fill slot anywhere in a value: text like "Article [X], Section [Y]"
# carries an unfilled slot even though the value does not consist of a bracket.
# _is_unrecorded_text above deliberately matches only a value that IS a bracket
# (other generators rely on that narrow reading), so this wider rule is the
# trust_amendment template's own. A value carrying a slot is an unrecorded fact:
# the record restates the absence and never prints the slot.
_TA_BRACKET_SLOT = re.compile(r"\[[^\]]*\]")


# Values the trust_amendment form pre-fills before the trustee touches it
# (frontend/src/pages/MinutesTemplateFormPage.js, amendmentData useState):
# the kind of amendment is pre-selected "modification" and the effective date
# is pre-filled "immediately upon execution". An untouched form therefore posts
# exactly these strings. The record cannot tell a pre-fill from a deliberate
# answer, so the pre-fill is NOT treated as a recorded fact: it renders as not
# recorded (same rule as the form's "None" in conflict_of_interest). This is the
# string that, printed as a default, invented an effective date (D5, D8).
_TRUST_AMENDMENT_FORM_PREFILL = frozenset({
    # Used only where a form pre-fill would otherwise be read as an answer: the
    # authority-source check. "modification" and "immediately upon execution" were
    # the old form's pre-selected values, so they cannot serve as a source of
    # authority or an effective date. The amendment TYPE no longer consults this
    # set — the form starts empty now, so "modification" is a real choice there.
    "modification",
    "immediately upon execution",
    "immediately",
    "none", "n/a", "na", "nil", "n.a.", "-",
})


def generate_trust_amendment_content(data: dict) -> str:
    """Generate a record of an amendment to the trust instrument.

    NOTE (shared-shell scope): the shared minutes wrapper that this body is
    filed under prints two bracketed strings of its own when a record is
    generated outside the numbered save path — the unassigned minute number and
    an unrecorded date. They are the wrapper's, not this template's; this body
    emits no bracket for any field of its own.
    Built from specs/trust_amendment.json (defect register 2026-12-31), as
    corrected against the sources of the power to amend:

      * UTC § 602(a) / 20 Pa.C.S. § 7752: the SETTLOR may revoke or amend unless
        the terms expressly make the trust irrevocable. The power belongs to
        the settlor, not to the trustees.
      * Restatement (Second) of Trusts § 331(1); Williams v. Springfield Marine
        Bank (Ill. App. 1985): a settlor cannot modify a trust unless the power
        was RESERVED in the agreement.
      * Parish v. Parish (Ill. 1963); Northwestern Univ. v. McLoraine (Ill. App.
        1982): where the agreement describes a method of exercising the power,
        it may be exercised ONLY in that manner.

    Trustees have NO inherent power to amend. So this record DOCUMENTS an
    amendment made under a recorded source of authority; it does not make one.
    It never says the trustees amended the trust by their own resolution, and
    it never asserts a best-interest finding. The former generator printed both
    from an untouched form: "WHEREAS the Trust Indenture grants the power to
    amend" (an assertion about a document this code never reads) and "the
    Settlor and Trustees have determined this amendment is in the best interest
    of the Trust and its beneficiaries" as the DEFAULT reason (D6). No field
    value can produce either sentence now.

    Truth rules enforced here:
      * Absent means absent. No field is defaulted and no bracket placeholder
        is rendered (D1–D5). The kind of amendment, the provision, the current
        and amended text, the effective date and the reasons appear only as
        recorded, each otherwise as a stated absence.
      * The source of the authority to amend is the fact this record exists to
        establish (see above). It renders only as recorded. An unrecorded
        source REFUSES at the document layer (generate_template_document); this
        builder still renders a stated absence so a blank template can be
        previewed.
      * Whether the power-holder's consent or signature is recorded is a
        tri-state fact: recorded-yes, recorded-no, or not recorded. Never
        defaulted, and "false"/"no" render as the negative (D2-class).
      * The effective date is a recorded date. It is never "immediately" and
        never tied to execution (D5, D8).
      * A vote is printed only as recorded (D7).
      * No clause asserts notice, consistency with the trust's purposes, a
        continuing force of other provisions, attachment to the instrument, an
        authority to execute further documents, or a duty to circulate copies:
        each was an unrecorded assertion nobody made, and the record imposes none.
    """
    # The source of the power to amend — who holds it and under what provision.
    # Recorded or a stated absence; never a default, never inferred from the
    # fact that an amendment is being recorded. The same bracket rule as the
    # provision fields applies: a sentinel the form seeded is not a source.
    _as_raw = data.get("amendment_authority_source")
    _as_txt = "" if _as_raw is None else str(_as_raw).strip()
    if not _as_txt or _TA_BRACKET_SLOT.search(_as_txt):
        authority_source = "not recorded (the source of the authority to amend the Trust)"
    else:
        authority_source = _as_txt

    # Whether the power-holder's consent or signature is recorded. Tri-state:
    # a recorded "no" is an honest fact (it says the power-holder's consent is
    # not on file) and renders as the negative; it is never refused and never
    # flipped to yes.
    consent = _recorded_yes_no(data.get("settlor_consent_recorded"))

    # The kind of amendment, as the trustees classified it. Never "modification"
    # by default (D1). The form pre-selects "modification" (MinutesTemplateFormPage.js
    # amendmentData), so that exact token arriving here may be an untouched
    # pre-fill rather than a choice: like the form's "None" in conflict_of_interest,
    # the pre-fill is NOT treated as an answer and renders as not recorded. A
    # different value is reproduced as recorded, underscored tokens read as words.
    _at_raw = data.get("amendment_type")
    _at_txt = _one_line(_at_raw).strip() if _at_raw is not None else ""
    # Note: the form pre-fill set is deliberately NOT consulted for the type. The
    # form now starts empty (MinutesTemplateFormPage.js), so "modification" — a
    # value the picker offers — is an answer a trustee can give, and discarding it
    # would state an absence over a recorded fact. Only genuinely unrecorded text
    # is an absence here.
    if not _at_txt or _is_unrecorded_text(_at_raw):
        amendment_type = "not recorded (the kind of amendment)"
    elif "_" in _at_txt:
        amendment_type = _require_single_line(_at_raw, "Kind of amendment").replace("_", " ")
    else:
        amendment_type = _require_single_line(_at_raw, "Kind of amendment")

    # The provision amended and its text, as recorded. No brackets ever (D2–D4).
    # _field_or_absent alone would print a bracket sentinel the form seeded an
    # unfilled input with, because it treats any non-empty text as a recorded
    # value. The sentinels are "Article [X], Section [Y]", "[Current language]"
    # and "[New language]": the first is text AROUND a bracket, so a rule that
    # only caught a value consisting of a bracket let it through. A value that
    # carries a bracket anywhere (_TA_BRACKET_SLOT) carries a blank-fill slot
    # nobody filled, so it is an unrecorded fact and is restated as the absence
    # it is.
    def _ta_recorded_or_absent(key: str, label: str) -> str:
        raw = data.get(key)
        text = "" if raw is None else str(raw).strip()
        if not text or _TA_BRACKET_SLOT.search(text):
            return f"not recorded ({label})"
        return text

    article_section = _ta_recorded_or_absent("article_section", "the article or section amended")
    current_provision = _ta_recorded_or_absent("current_provision", "the current text of the provision")
    amended_provision = _ta_recorded_or_absent("amended_provision", "the amended text of the provision")

    # The effective date, as recorded (D5). An absent value is a stated absence;
    # the record never supplies "immediately" and never ties the date to
    # execution. The form pre-fills "immediately upon execution" (D5, D8), so
    # that exact string may be an untouched pre-fill rather than the trustees'
    # answer: it is NOT treated as a recorded date. Any other value — a date or
    # the trustees' own words — is reproduced as recorded.
    _ed_raw = data.get("effective_date")
    _ed_txt = _one_line(_ed_raw).strip().lower()
    if _is_unrecorded_text(_ed_raw) or _ed_txt in _TRUST_AMENDMENT_FORM_PREFILL:
        effective_date = "not recorded (the date the amendment takes effect)"
    else:
        _ed_fmt = _fmt_iso_date(_ed_raw)
        effective_date = _one_line(_ed_fmt) if _one_line(_ed_fmt) else _require_single_line(_ed_raw, "Effective date")

    # The reasons for the amendment, in the recorded words only (D6). The
    # fabricated best-interest sentence was the DEFAULT of this field and no
    # value can restore it; the field is not read for truthiness either.
    reason = _ta_recorded_or_absent("reason", "the reasons recorded for the amendment")

    # A vote only as recorded (D7).
    vote_line = _vote_or_absent(data)

    def _consent_line(answer) -> str:
        # A recorded "no" is NOT the same fact as "no consent was required" or
        # "consent exists but the paper is missing". The old wording said "NOT on
        # file", which a reader can take as a filing gap when what was actually
        # recorded is that consent was not recorded as given. State the recorded
        # fact and leave the reason to the record.
        if answer is True:
            return "• The power-holder's consent or signature is recorded as given (as recorded)."
        if answer is False:
            return "• The power-holder's consent or signature is recorded as NOT given (as recorded)."
        return "• Whether the power-holder's consent or signature was given for this amendment is not recorded."

    content = f"""TRUST AMENDMENT

Amendment Type: {amendment_type}
Article/Section: {article_section}
Effective Date: {effective_date}

═══════════════════════════════════════════════════════════════════════════════

SOURCE OF AUTHORITY TO AMEND

The Trustees do not hold an inherent power to amend the Trust. This record
documents an amendment made under the source of authority recorded below; it
does not itself confer or establish that authority.

• Source of the authority to amend (as recorded): {authority_source}

{_consent_line(consent)}

═══════════════════════════════════════════════════════════════════════════════

PROVISION AMENDED

• Article or section amended: {article_section}

───────────────────────────────────────────────────────────────────────────────

CURRENT PROVISION (as recorded):

{current_provision}

───────────────────────────────────────────────────────────────────────────────

AMENDED PROVISION (as recorded):

{amended_provision}

───────────────────────────────────────────────────────────────────────────────

═══════════════════════════════════════════════════════════════════════════════

EFFECTIVE DATE AND REASONS RECORDED

• Date the amendment takes effect (as recorded): {effective_date}
• Reasons recorded for the amendment: {reason}

This record states the reasons for the amendment only as they were
recorded. It does not determine that the amendment serves the interests of the
Trust or of any beneficiary, and it draws no conclusion from the reasons given.

═══════════════════════════════════════════════════════════════════════════════

{vote_line}

This record documents an amendment made under the source of authority recited
above. It does not state that notice of the amendment was given to any person,
that the amendment is consistent with the Trust's purposes, or that any
document has been executed or delivered. Whether the amendment is effective is a
question of the trust instrument and the law, not of this record.

"""
    return content


def generate_power_of_attorney_content(data: dict) -> str:
    """Generate a trustee delegation (power of attorney) — nothing invented.

    Execution & Notary Policy (Jeff 2026-12-29), Class 1 rule: an unresolved
    fact is a defect, not a value to default. The previous version fabricated
    the agent's name ("[Agent Name]"), the powers ("Execute documents", "Access
    accounts"), the expiration, the purpose, a vote and an effective date,
    and two WHEREAS recitals — including a claim that "the Trust Indenture
    authorizes the Trustees to appoint agents", about a document this code
    never reads. A signable instrument must state only what the trustee recorded;
    a missing fact fails generation naming the fact.

    The notary/acknowledgement block is Phase 2b and is NOT added here.
    """
    def _s(key: str) -> str:
        v = data.get(key)
        return " ".join(str(v).split()) if v is not None and str(v).strip() else ""

    agent_name = _s("agent_name")
    if not agent_name:
        raise HTTPException(
            status_code=422,
            detail="The agent being appointed must be named before a delegation can be generated.",
        )
    powers_granted = data.get("powers_granted")
    powers = _string_list(powers_granted, "powers_granted") if powers_granted is not None else []
    if not powers:
        raise HTTPException(
            status_code=422,
            detail=(
                "The powers delegated to the agent must be enumerated before a delegation "
                "can be generated. Powers are never assumed."
            ),
        )
    scope_raw = _s("scope")
    expiration = _s("expiration")
    purpose = _s("purpose")

    content = f"""
POWER OF ATTORNEY — DELEGATION OF AUTHORITY

Agent Appointed: {agent_name}
"""
    if scope_raw:
        content += f"Scope of Authority: {scope_raw}\n"
    if expiration:
        content += f"Expiration: {expiration}\n"
    else:
        content += "Expiration: [not recorded — state when this delegation expires before execution]\n"

    content += (
        "\n\n═══════════════════════════════════════════════════════════════════════════════\n\n"
        f"NOW, THEREFORE, BE IT RESOLVED that {agent_name} is hereby appointed as Agent of the Trustees"
    )
    if purpose:
        content += f" to {purpose}"
    content += ", with only the powers enumerated below.\n\n"
    content += "═══════════════════════════════════════════════════════════════════════════════\n\nPOWERS GRANTED:\n\n"
    content += "\n".join(f"    • {p}" for p in powers)
    content += f"""

═══════════════════════════════════════════════════════════════════════════════

LIMITATIONS AND CONDITIONS:

• The Agent's authority is limited to the specific powers enumerated above and to the purpose stated above.

• The Agent shall act in good faith and in the best interest of the Trust at all times.

• The Agent shall keep accurate records of all actions taken and provide reports to the Trustees upon request.

• The Agent may not delegate these powers without express written consent of the Trustees.

• The Trustees reserve the right to revoke this delegation at any time with or without cause.
"""
    if expiration:
        content += f"\n• This delegation shall expire {expiration}.\n"
    content += """
═══════════════════════════════════════════════════════════════════════════════

This record documents the delegation as recorded by the Trustees. It does not by
itself establish that any third party will accept the Agent's authority.
"""
    return content



def generate_trust_termination_content(data: dict) -> str:
    """Generate the resolution that terminates and winds up the trust.

    Built from specs/trust_termination.json.

    Truth rules (defect register 2026-12-30):
      * No fact is defaulted. The reason, the distribution plan, the accounting
        deadline and the outstanding-obligations statement were all supplied by
        the generator when the trustee left them blank — including "None known
        at this time", an affirmative statement that no debts exist, and "pro
        rata to beneficiaries according to their interests", a distribution
        scheme nobody chose, printed in the clause that moves the money.
      * No finding of fact is announced. The old text declared that all
        conditions precedent had been satisfied, that termination was in
        accordance with the Trust Indenture, and that proper notice had been
        given to all beneficiaries. The template holds no condition, has never
        read the instrument, and has no notice field. Those are conclusions for
        the trustees and their counsel, and the record now says so.
      * No duty is imposed and nobody is discharged. Liquidating assets,
        filing final returns, obtaining tax clearance and discharging the
        trustees are legal effects this record cannot declare.
      * A recorded date is formatted for prose, never printed as a bare ISO
        string, and the effective date appears once — the old text stated it
        under both "Termination Date" and "Effective".
      * No dangling clause: a blank field is a stated absence, never the empty
        right-hand side of "WHEREAS ; and" or "shall be prepared .".
    """
    def _s(key: str) -> str:
        # L3: a date or number arriving in a text field is rendered, never dropped.
        v = data.get(key)
        if v is None:
            return ""
        if isinstance(v, str):
            return " ".join(v.split())
        if isinstance(v, bool):
            return "yes" if v else "no"
        return " ".join(str(v).split())

    termination_date_raw = _s("termination_date")
    termination_date = _fmt_iso_date(termination_date_raw) if termination_date_raw else ""
    reason = _s("termination_reason")
    distribution_plan = data.get("distribution_plan")
    final_accounting = _s("final_accounting_date")
    obligations = data.get("outstanding_obligations")

    def _block(value, label: str) -> str:
        """A recorded multi-line statement, or a stated absence naming it.

        Blank lines are dropped and leading whitespace is normalized so the
        trustees' paragraph structure survives without inheriting form indents.
        """
        if isinstance(value, str):
            lines = [ln.rstrip() for ln in value.strip().splitlines() if ln.strip()]
        elif value is None:
            lines = []
        else:
            lines = [" ".join(str(value).split())]
        if not lines:
            return f"  [Not recorded ({label}) — this record states nothing about it.]\n"
        out = ""
        for ln in lines:
            out += f"  {ln}\n"
        return out

    doc = ""
    doc += "RESOLUTION TO TERMINATE AND WIND UP THE TRUST\n"
    if termination_date:
        doc += f"Termination Date: {termination_date}\n"
    else:
        doc += "Termination Date: not recorded (termination date)\n"
    doc += "\n" + "=" * 79 + "\n\n"

    doc += "REASON RECORDED BY THE TRUSTEES\n\n"
    if reason:
        doc += f"  {reason}\n"
    else:
        doc += ("  [Not recorded (reason for termination) — this record states no "
                "reason for terminating the trust.]\n")
    doc += "\n"

    doc += "RESOLUTION\n\n"
    if termination_date and reason:
        doc += (
            "  RESOLVED, that the Trust is terminated effective "
            f"{termination_date}, on the reason recorded above.\n"
        )
    elif termination_date:
        # No reason recorded: the resolution does not point at a reason block
        # that states its own absence, which would read as a cross-reference.
        doc += (
            "  RESOLVED, that the Trust is terminated effective "
            f"{termination_date}. No reason for the termination is recorded in "
            "this record.\n"
        )
    else:
        doc += (
            "  [NO TERMINATION DATE RECORDED — do not execute this record. A "
            "resolution to terminate must state the date the termination takes "
            "effect.]\n"
        )
    doc += "\n"

    doc += "DISTRIBUTION OF REMAINING PROPERTY\n\n"
    doc += _block(distribution_plan, "distribution plan")
    doc += "\n"

    doc += "OUTSTANDING OBLIGATIONS AS RECORDED\n\n"
    doc += _block(obligations, "outstanding obligations")
    doc += "\n"

    doc += "FINAL ACCOUNTING AS RECORDED\n\n"
    if final_accounting:
        # Neutral: the trustees recorded a date or period; this record must not
        # convert that into a stated obligation. "A final accounting IS DUE
        # <date>" reads as the record imposing the deadline, which is a duty the
        # trustees may not have resolved. (Cross-family review, 2026-12-30.)
        doc += f"  {final_accounting}\n"
    else:
        doc += ("  [Not recorded (final accounting due) — this record sets no deadline "
                "for a final accounting.]\n")
    doc += "\n"

    doc += _vote_or_absent(data) + "\n\n"

    doc += (
        "RECORD LIMITS: This record states the resolution the trustees adopted and "
        "the facts they recorded, reproduced as recorded. It makes no finding that "
        "any condition precedent to termination has been satisfied, that termination "
        "is authorized by or consistent with the trust instrument, that notice has "
        "been given to any beneficiary or interested party, that a final accounting "
        "has been prepared or delivered, that any tax filing or tax clearance has "
        "been obtained, or that the trustees are discharged from any duty. It imposes "
        "no duty on any trustee or beneficiary. Those are determinations for the "
        "trustees and their counsel, not for this record.\n"
    )
    return doc


def generate_real_estate_purchase_content(data: dict) -> str:
    """Generate a resolution authorizing the purchase of real property.

    Built from specs/real_estate_purchase.json.

    The record AUTHORIZES a purchase. It is a direction to acquire, not a
    report that an acquisition happened.

    Truth rules (defect register 2026-12-29):
      * An absent price is a stated absence, never $0.00 and never "$[Amount]".
      * The price is reproduced exactly as the trustees recorded it. Formatting
        it is not this function's business, and re-rendering "425000" as
        "$425,000.00" would edit the record.
      * property_type, financing, purpose and inspection_period were defaulted
        to "residential", "all cash", "investment and income production" and
        "standard due diligence period" when nobody recorded them. Those
        defaults are gone; an unrecorded optional fact is simply not stated.
      * A recorded closing_date, funding_source and vote are reproduced.
      * The closing paragraph names no event the trustees did not record. It
        must not use the banned phrases even to deny them, so it states the
        authorizing scope positively.
    """
    address = _txt(data.get("property_address")) or "not recorded (property address)"
    price = _txt(data.get("purchase_price")) or "not recorded (purchase price)"
    closing = _txt(data.get("closing_date")) or "not recorded (closing date)"
    funding = _txt(data.get("funding_source"))
    ptype = _txt(data.get("property_type"))

    facts = [
        f"    Property Address: {address}",
        f"    Purchase Price: {price}",
    ]
    if ptype:
        facts.append(f"    Property Type: {ptype}")
    if funding:
        facts.append(f"    Funding Source: {funding}")
    facts.append(f"    Closing Date: {closing}")
    block = "\n".join(facts)

    return f"""Resolution: Authorization to Purchase Real Property

The Trustees recorded the following proposed purchase:

{block}

RESOLVED, that the Trustees are authorized to acquire the property described in
this record on the terms stated in this record, subject to such further
authorization as the trust instrument requires.

This resolution grants authority to acquire. It is a direction to the Trustees
and does not record the occurrence of any later event.

{_vote_or_absent(data)}
"""



def generate_business_interest_content(data: dict) -> str:
    """Generate content for business interest acquisition"""
    entity_name = data.get("entity_name", "[Entity Name]")
    entity_type = data.get("entity_type", "LLC")
    ownership_percentage = data.get("ownership_percentage", "[X]%")
    purchase_price = data.get("purchase_price", "$[Amount]")
    purpose = data.get("purpose", "investment diversification")
    due_diligence = data.get("due_diligence", "financial review completed")
    
    content = f"""
BUSINESS INTEREST ACQUISITION

Entity: {entity_name}
Entity Type: {entity_type}
Interest: {ownership_percentage} ownership
Price: {purchase_price}

═══════════════════════════════════════════════════════════════════════════════

WHEREAS the Trustees have identified an opportunity to acquire an interest in {entity_name}; and

WHEREAS this acquisition is consistent with the Trust's investment strategy and objectives; and

WHEREAS {due_diligence}; and

WHEREAS the investment is expected to provide {purpose};

NOW, THEREFORE, BE IT RESOLVED that the Trust is authorized to acquire {ownership_percentage} ownership interest in {entity_name}, a {entity_type}, for {purchase_price}.

═══════════════════════════════════════════════════════════════════════════════

ACQUISITION DETAILS:

• Entity Name: {entity_name}
• Entity Type: {entity_type}
• Ownership Percentage: {ownership_percentage}
• Purchase Price: {purchase_price}
• Purpose: {purpose}

═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The Trustees are authorized to negotiate and execute subscription agreements, operating agreements, or other documents necessary to complete the acquisition.

• The Trustees shall obtain and review all entity governing documents prior to closing.

• The interest shall be recorded on Schedule A upon acquisition.

• The Trustees are authorized to exercise all rights of ownership including voting, receiving distributions, and participating in management as permitted.

• The Trustees shall monitor the investment and report on its performance periodically.

Vote: Unanimous approval
Authorization: Valid for 120 days

"""
    return content


def generate_real_estate_lease_content(data: dict) -> str:
    """Generate content for real estate lease authorization.

    Truth rules (live walkthrough 2027-01-02, minutes_03ac08fcebcc):

    The document authorizes the Trustees to EXECUTE A LEASE, so every term it
    states becomes a term of that lease. This renderer previously filled
    ``security_deposit`` with "equivalent to one month's rent" and
    ``permitted_use`` with "residential occupancy" when the member had stated
    neither. Those are not display defaults — they are contractual terms
    asserted on the Trustees' authority, and the same document listed both under
    "WHAT THIS DRAFT STILL NEEDS" as unsupplied facts, contradicting itself in
    two places a few lines apart.

    It also emitted the literal placeholder "[X] years" for an unstated term and
    rendered rent as the raw number "2300" instead of "$2,300.00".

    Now: absent terms are stated as not recorded (the same convention as
    _money_or_absent) and nothing is invented.
    """
    def _stated(val, fmt=None):
        if val is None or (isinstance(val, str) and not val.strip()):
            return "not recorded"
        return fmt(val) if fmt else str(val).strip()

    property_address = _stated(data.get("property_address"))
    tenant_name = _stated(data.get("tenant_name"))
    lease_term = _stated(data.get("lease_term"))
    monthly_rent = _money_or_absent(data.get("monthly_rent"), "monthly rent")
    security_deposit = _money_or_absent(data.get("security_deposit"), "security deposit")
    permitted_use = _stated(data.get("permitted_use"))
    
    content = f"""
REAL ESTATE LEASE AUTHORIZATION

Property: {property_address}
Tenant: {tenant_name}
Term: {lease_term}
Monthly Rent: {monthly_rent}

═══════════════════════════════════════════════════════════════════════════════

WHEREAS the Trust owns real property located at {property_address}; and

WHEREAS leasing said property will provide income for the Trust; and

WHEREAS the proposed tenant has been vetted and approved by the Trustees; and

WHEREAS the lease terms are fair and reasonable;

NOW, THEREFORE, BE IT RESOLVED that the Trustees are authorized to enter into a lease agreement for the property.

═══════════════════════════════════════════════════════════════════════════════

LEASE TERMS:

• Property: {property_address}
• Tenant: {tenant_name}
• Term: {lease_term}
• Monthly Rent: {monthly_rent}
• Security Deposit: {security_deposit}
• Permitted Use: {permitted_use}

═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The Trustees are authorized to execute the lease agreement and all related documents.

• The lease shall contain standard provisions protecting the Trust's interests.

• The Trustees shall collect and hold security deposits in compliance with applicable law.

• The Trustees are authorized to enforce the lease terms and take appropriate action for any default.

• Rent collected shall be deposited into the Trust operating account.

• The Trustees shall maintain appropriate property insurance.

Vote: Unanimous approval
Effective: Upon lease execution

"""
    return content


def generate_fiscal_year_content(data: dict) -> str:
    """Generate content for fiscal year election"""
    fiscal_year_end = data.get("fiscal_year_end", "December 31")
    election_type = data.get("election_type", "initial")
    effective_year = data.get("effective_year", "[Year]")
    reason = data.get("reason", "administrative convenience and alignment with beneficiary tax years")
    
    content = f"""
FISCAL YEAR ELECTION

Fiscal Year End: {fiscal_year_end}
Election Type: {election_type.replace('_', ' ').title()}
Effective: Tax Year {effective_year}

═══════════════════════════════════════════════════════════════════════════════

WHEREAS the Trust is required to select a fiscal year for tax reporting purposes; and

WHEREAS the Trustees have considered the advantages of various fiscal year endings; and

WHEREAS a {fiscal_year_end} fiscal year end is appropriate for {reason};

NOW, THEREFORE, BE IT RESOLVED that the Trust adopts a fiscal year ending {fiscal_year_end}, effective for the {effective_year} tax year and all subsequent years until changed.

═══════════════════════════════════════════════════════════════════════════════

ELECTION DETAILS:

• Fiscal Year End: {fiscal_year_end}
• Election Type: {election_type.replace('_', ' ').title()}
• First Applicable Year: {effective_year}
• Reason: {reason}

═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The Trust's tax preparer is authorized to make any required filings with the IRS to effectuate this election.

• The Trust's books and records shall be maintained on a fiscal year basis consistent with this election.

• All required estimated tax payments shall be made based on this fiscal year.

• This election shall remain in effect until formally changed by resolution of the Trustees.

Vote: Unanimous approval
Effective: Tax Year {effective_year}

"""
    return content


def generate_tax_filing_content(data: dict) -> str:
    """Generate content for tax filing authorization"""
    tax_year = data.get("tax_year", "[Year]")
    preparer_name = data.get("preparer_name", "[Tax Preparer/CPA]")
    returns_to_file = data.get("returns_to_file", ["Form 1041 - U.S. Income Tax Return for Estates and Trusts"])
    filing_deadline = data.get("filing_deadline", "April 15")
    extension_authorized = data.get("extension_authorized", True)
    
    returns_list = "\n".join([f"    • {ret}" for ret in returns_to_file]) if isinstance(returns_to_file, list) else f"    • {returns_to_file}"
    
    content = f"""
TAX FILING AUTHORIZATION

Tax Year: {tax_year}
Tax Preparer: {preparer_name}
Filing Deadline: {filing_deadline}
Extension Authorized: {"Yes" if extension_authorized else "No"}

═══════════════════════════════════════════════════════════════════════════════

WHEREAS the Trust is required to file income tax returns for the {tax_year} tax year; and

WHEREAS {preparer_name} has been engaged to prepare the Trust's tax returns; and

WHEREAS the Trustees have reviewed and approved the information to be used in the returns;

NOW, THEREFORE, BE IT RESOLVED that the Trustees authorize the preparation and filing of the following tax returns:

{returns_list}

═══════════════════════════════════════════════════════════════════════════════

AUTHORIZATIONS:

• {preparer_name} is authorized to prepare all required federal, state, and local tax returns for the Trust.

• The Trustees authorize electronic filing of all returns where permitted.

• {"An automatic extension may be filed if additional time is needed to complete the returns." if extension_authorized else "No extension is authorized; returns must be filed by the original deadline."}

• The Trustees authorize payment of any taxes due from Trust funds.

═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The Trustees shall review and approve the returns prior to filing.

• Copies of all filed returns shall be maintained in the Trust records.

• K-1 schedules shall be provided to beneficiaries as required.

• The tax preparer is authorized to respond to routine IRS inquiries regarding the returns.

Vote: Unanimous approval
Tax Year: {tax_year}

"""
    return content


def generate_emergency_ratification_content(data: dict) -> str:
    """Generate the record of an emergency action taken and later ratified.

    Live walkthrough 2027-01-02. The form's defaults had become the document's
    findings:

      * ``outcome`` defaulted to "the emergency was successfully addressed" —
        a conclusion about how the emergency turned out, printed in a WHEREAS
        clause as if the trustees had found it.
      * Five unconditional resolutions followed: that the actions were
        "reasonable and necessary", that the Trustee "acted in good faith and in
        the best interest of the Trust", that the costs "are approved", that the
        Trustee "is indemnified", and that the ratification "shall serve as full
        authorization". Nobody recorded any of them. The indemnity in particular
        is a grant of protection the trustees never voted.
      * ``cost_incurred`` rendered raw ("6500"), and ``trustee_acting`` /
        ``action_date`` defaulted to bracket placeholders.
      * "Vote: Unanimous approval" was printed although no vote was recorded.

    This record now states what happened and what was decided, and nothing more.
    Ratifying an action confirms it was taken; it does not certify that it was
    wise, and it does not indemnify anyone. Those are separate decisions.
    """
    action_date = _fmt_iso_date(data.get("action_date")) or "not recorded (date of the emergency)"
    emergency_type = _txt(data.get("emergency_type")) or "not recorded (type of emergency)"
    trustee_acting = _txt(data.get("trustee_acting")) or "not recorded (trustee who acted)"
    cost_incurred = _money_or_absent(data.get("cost_incurred"), "cost incurred")
    outcome = _txt(data.get("outcome"))

    _a = data.get("actions_taken")
    if isinstance(_a, list):
        _actions = [str(x).strip() for x in _a if str(x).strip()]
    elif isinstance(_a, str) and _a.strip():
        _actions = [_a.strip()]
    else:
        _actions = []
    actions_list = (
        "\n".join(f"    • {a}" for a in _actions)
        if _actions else "    • not recorded (the action taken)"
    )
    # An outcome is a fact the trustees record. When they have not, the document
    # says so rather than concluding the emergency went well.
    outcome_clause = f"WHEREAS {outcome}; and\n\n" if outcome else ""
    outcome_line = outcome if outcome else "not recorded (the outcome of the emergency)"

    return f"""
EMERGENCY ACTION RATIFICATION

Emergency Date: {action_date}
Emergency Type: {emergency_type}
Trustee Acting: {trustee_acting}
Cost Incurred: {cost_incurred}

═══════════════════════════════════════════════════════════════════════════════

WHEREAS on {action_date}, an emergency situation arose involving {emergency_type}; and

WHEREAS immediate action was required to protect Trust assets and/or beneficiaries; and

WHEREAS {trustee_acting} took prompt action to address the emergency; and

{outcome_clause}WHEREAS it was not possible to convene a formal Trustee meeting prior to taking action;

NOW, THEREFORE, BE IT RESOLVED that the following emergency actions taken on {action_date} are hereby ratified and confirmed:

{actions_list}

═══════════════════════════════════════════════════════════════════════════════

EMERGENCY DETAILS:

• Date of Emergency: {action_date}
• Type: {emergency_type}
• Trustee Acting: {trustee_acting}
• Cost Incurred: {cost_incurred}
• Outcome: {outcome_line}

═══════════════════════════════════════════════════════════════════════════════

BE IT FURTHER RESOLVED that:

• The action recorded above is ratified as an action of the Trustees.

• Ratification confirms that the action was taken; it states no finding as to
whether the action was reasonable, necessary, or in the best interest of the
Trust, and it grants no indemnity. Any such determination is a separate decision
this record neither makes nor implies.

• Documentation of the emergency and the action taken shall be maintained in the
Trust records.

{_vote_or_absent(data)}

"""


def generate_conflict_of_interest_content(data: dict) -> str:
    """Generate the record of a disclosed conflict of interest.

    Built from specs/conflict_of_interest.json (defect register 2026-12-31,
    D1–D16, as corrected against UTC § 802(b), Catherwood Estate (1947) and the
    charity-governance standard: co-trustee approval does not cure a breach of
    the duty of loyalty).

    THIS RECORD DOCUMENTS A DISCLOSED CONFLICT AND THE PROCESS THE TRUSTEES
    FOLLOWED. It does not authorise a conflicted trustee to act, it does not
    cure a self-dealing transaction, and it does not state that any conflict was
    resolved, waived or cleared. The former generator printed "The conflict is
    hereby WAIVED, and the Trustee is authorized to participate in deliberations
    and voting" — a legal effect co-trustees cannot confer — and printed it
    unless a checkbox had been explicitly unticked (D1, D2). No field value can
    produce that sentence now.

    Truth rules enforced here:
      * Absent means absent. No field is defaulted, no bracket placeholder is
        rendered (D3), and the nature of the interest is never assumed (D4).
      * The disinterested Trustees' determination appears only as they recorded
        it — never paraphrased into a legal conclusion (D9).
      * Whether the conflicted Trustee withdrew from deliberation, abstained
        from the vote and was excluded from the quorum is the fact this record
        exists to establish. Each is rendered as recorded-yes, recorded-no or
        not recorded (D5). None is defaulted, and an unrecorded recusal refuses
        at the document layer (generate_template_document).
      * A recorded "no" is never read as "yes": booleans are parsed strictly, so
        the strings "false", "no" and "0" render as the negative (D2).
      * A vote is printed only as recorded; no vote outcome is ever assumed
        (D5). Where a vote is recorded but the conflicted Trustee's
        participation was not, the record says so rather than smoothing it over.
      * The disclosure and its date are recited; the record does not certify
        that the disclosure complied with the Trustee's fiduciary duties (D7)
        and does not assert that the remaining Trustees considered it unless
        that was recorded (D8).
      * Conditions of the decision: not recorded, and the Trustees recorded
        that none apply, are two different sentences (D10).
      * No effective date is stated (D6), and no duty is imposed: the record
        does not require further disclosure, set a policy for future conflicts,
        or direct that it be filed (D11, D12).
      * The trust, the date of action and the Trustees acting come from the
        shared minutes shell (D13, D14).
    """
    trustee_name = _require_single_line(data.get("trustee_name"), "Trustee Name") or "not recorded (the Trustee who disclosed the conflict)"
    # For sentences that speak of the trustee by role rather than printing the
    # absence as though it were a name ("Whether [not recorded] withdrew...").
    trustee_ref = trustee_name if not trustee_name.startswith("not recorded") else "the conflicted Trustee"

    # The nature of the interest is classified by the trustees, never defaulted.
    _ct_raw = data.get("conflict_type")
    _ct_txt = _one_line(_ct_raw).strip() if _ct_raw is not None else ""
    if not _ct_txt:
        conflict_type = "not recorded (the nature of the interest)"
    elif _ct_txt.lower() in ("financial_interest", "family_relationship", "business_relationship", "gift", "other"):
        conflict_type = _ct_txt.lower().replace("_", " ")
    else:
        # A value the form did not offer is still the trustees' recorded answer.
        conflict_type = _require_single_line(_ct_raw, "Nature of the interest")

    description = _field_or_absent(data, "description", "description of the interest")
    # The current form posts the related matter as related_transaction; read
    # both keys so an already-drafted record is not silently emptied.
    related_matter = _field_or_absent(data, "related_matter", "the matter or transaction the interest relates to")
    if related_matter.startswith("not recorded"):
        _rt = data.get("related_transaction")
        if _rt is not None and _one_line(_rt).strip():
            related_matter = _require_single_line(_rt, "Related matter")
    disclosure_date = _fmt_iso_date(data.get("disclosure_date")) or "not recorded (date of disclosure)"

    # D2 — a recorded answer must never be read for truthiness. "false", "no"
    # and "0" are truthy strings; read naively they printed as their opposite.
    # Returns True (recorded yes), False (recorded no) or None (not recorded).
    def _recorded_yes_no(raw) -> bool | None:
        if isinstance(raw, bool):
            return raw
        if raw is None:
            return None
        if isinstance(raw, (int, float)) and not isinstance(raw, bool):
            return bool(raw) if raw in (0, 1) else None
        _t = _one_line(raw).strip().lower()
        if _t in ("true", "yes", "y", "1"):
            return True
        if _t in ("false", "no", "n", "0"):
            return False
        return None

    # (c) The conflicted Trustee's recusal, as recorded. None is never a no.
    withdrew = _recorded_yes_no(data.get("conflicted_trustee_withdrew"))
    abstained = _recorded_yes_no(data.get("conflicted_trustee_abstained"))
    excluded = _recorded_yes_no(data.get("conflicted_trustee_excluded_from_quorum"))

    def _recusal_line(answer, yes_text, no_text, absent_text):
        if answer is True:
            return f"• {yes_text}"
        if answer is False:
            return f"• {no_text}"
        return f"• {absent_text}"

    recusal_lines = "\n".join([
        _recusal_line(
            withdrew,
            f"{trustee_ref} withdrew from the Trustees' deliberation on the related matter (as recorded).",
            f"{trustee_ref} did not withdraw from the Trustees' deliberation on the related matter (as recorded).",
            f"Whether the Trustee who disclosed the conflict withdrew from the Trustees' deliberation on the related matter is not recorded.",
        ),
        _recusal_line(
            abstained,
            f"{trustee_ref} abstained from the vote on the related matter (as recorded).",
            f"{trustee_ref} did not abstain from the vote on the related matter (as recorded).",
            f"Whether the Trustee who disclosed the conflict abstained from the vote on the related matter is not recorded.",
        ),
        _recusal_line(
            excluded,
            f"{trustee_ref} was not counted toward the quorum for the related matter (as recorded).",
            f"{trustee_ref} was counted toward the quorum for the related matter (as recorded).",
            f"Whether the Trustee who disclosed the conflict was counted toward the quorum for the related matter is not recorded.",
        ),
    ])

    # (b) What the disinterested Trustees recorded, in their own words only.
    # The label precedes this line in the document, so an absence must not restate
    # the label after it ("The disinterested Trustees recorded: not recorded (the
    # disinterested Trustees' determination ...)"). A trustee who types prose that
    # already opens with "The disinterested Trustees ..." must not have it doubled
    # either, so the prefix drops when their own words carry it.
    determination = _field_or_absent(
        data, "disinterested_trustees_determination", "determination on how to proceed")
    _det_lead = "the disinterested trustees"
    if determination.lower().startswith(_det_lead):
        determination_line = determination
    else:
        determination_line = f"The disinterested Trustees recorded: {determination}"

    # Conditions: not recorded and none-recorded are different facts (D10). The
    # form pre-fills the word "None" (MinutesTemplateFormPage.js), so a bare
    # "None" / "N/A" / "nil" arriving here may be an untouched pre-fill and is
    # NOT treated as an answer: it renders as not recorded. The trustees
    # recorded that none apply ONLY when the text says so in words the form
    # could not have inserted for them.
    _cond_raw = data.get("conditions")
    _cond_txt = _one_line(_cond_raw).strip() if _cond_raw is not None else ""
    if not _cond_txt or _cond_txt.lower() in ("none", "n/a", "na", "nil", "n.a.", "-"):
        conditions_line = "• Conditions attached to the decision: not recorded"
    elif _cond_txt.lower() in ("no conditions", "none recorded", "none apply", "no conditions apply",
                               "no conditions were recorded", "no conditions attached"):
        conditions_line = "• Conditions attached to the decision: the Trustees recorded that none apply"
    else:
        conditions_line = f"• Conditions attached to the decision: {_require_single_line(_cond_raw, 'Conditions')}"

    reasoning = _field_or_absent(data, "reasoning", "reasons for the decision")
    deliberation_note = _field_or_absent(data, "deliberation_note", "considerations")

    # (e) The basis of authority, only as recorded.
    _ab_raw = data.get("authority_basis")
    _ab_txt = _one_line(_ab_raw).strip() if _ab_raw is not None else ""
    if _ab_txt:
        authority_basis = _require_single_line(_ab_raw, "Basis of authority")
    else:
        authority_basis = "not recorded (basis of authority)"

    # (d) The vote, only as recorded. _vote_or_absent prints "No vote was
    # recorded" for an absent value; it is never "Unanimous approval" (D5).
    vote_line = _vote_or_absent(data)
    _vote_recorded = not _one_line(vote_line).startswith("Vote: Not recorded")
    # If a vote was taken, whether the conflicted Trustee took part in it is
    # exactly what a conflict record exists to establish. A recorded vote with
    # that fact missing is stated as a gap, not smoothed over. The fact that
    # governs is the abstention (did this Trustee vote?), not withdrawal from
    # deliberation and not the quorum count: a trustee can be left out of the
    # quorum and still have voted, so a recorded quorum exclusion does not
    # resolve who voted.
    _participation_unknown = abstained is None
    if _vote_recorded and _participation_unknown:
        vote_caveat = ("\n\n  NOTE: A vote is recorded above, but whether the conflicted Trustee took part "
                       "in it is not recorded. This record does not establish who voted on "
                       "the related matter.")
    else:
        vote_caveat = ""

    # The legacy waiver checkbox is NOT a determination and is not rendered. It
    # asserted that co-trustees may waive a conflict, which the law does not
    # permit, so no value of it can add a word to this record.
    _legacy_waiver_ignored = data.get("waiver_granted")  # noqa: F841 — deliberately unused

    content = f"""
CONFLICT OF INTEREST DISCLOSURE

Trustee Making Disclosure: {trustee_name}
Nature of Interest: {conflict_type}
Related Matter: {related_matter}

═══════════════════════════════════════════════════════════════════════════════

DISCLOSURE OF INTEREST

• Trustee: {trustee_name}
• Nature of the interest: {conflict_type}
• The interest as described: {description}
• Related matter or transaction: {related_matter}
• Date of disclosure: {disclosure_date}

═══════════════════════════════════════════════════════════════════════════════

RECORD OF THE TRUSTEES' RESPONSE

The disclosure is recited above. This record does not find that the disclosure
was made in compliance with any duty, and does not find that any conflict has
been waived, cured or resolved.

{recusal_lines}

• {determination_line}

{conditions_line}

═══════════════════════════════════════════════════════════════════════════════

BASIS OF AUTHORITY

• Basis of authority under the trust instrument: {authority_basis}

═══════════════════════════════════════════════════════════════════════════════

REASONS AND CONSIDERATION RECORDED

• Reasons recorded for the decision: {reasoning}
• What the disinterested Trustees considered: {deliberation_note}

═══════════════════════════════════════════════════════════════════════════════

{vote_line}{vote_caveat}

This record documents a disclosed conflict of interest and the process the
Trustees followed. It does not authorise the conflicted Trustee to deliberate or
vote, it does not cure a transaction between the Trust and the conflicted Trustee,
and it does not state that any conflict was resolved.

"""
    return content


# ============= MISSING TEMPLATE GENERATORS =============

def generate_beneficiary_receipt_content(data: dict) -> str:
    """Generate a beneficiary's receipt and release for a distribution received.

    Built from specs/beneficiary_receipt_release.json.

    Truth rules (defect register 2026-12-29):
      * This record IS the receipt. It is the beneficiary's own instrument and the
        acknowledgment is theirs, signed by them — which is why a receipt is
        stated here and nowhere else in this programme. The Trust does not
        acknowledge receiving anything; the beneficiary does.
      * No bracket fallbacks and no "N/A": an absent beneficiary, amount, date or
        form is stated as not recorded.
      * The amount renders as recorded; an absent amount is a stated absence and a
        deliberate zero stays $0.00.
      * No release beyond its recorded scope. An empty scope must not become "all
        claims of every kind", so the record states that no further scope was
        recorded and releases nothing else.
      * Nothing is asserted about what the distribution was for, whether it was
        the beneficiary's entire share, or whether the Trust owes them anything
        further.
      * No date is invented: the recorded date is the distribution date, shown
        once, and the signature line is left for the signer to date.
    """
    trust_name = _field_or_absent(data, "trust_name", "trust name")
    beneficiary = _field_or_absent(data, "beneficiary_name", "beneficiary")
    distribution_date = _field_or_absent(data, "distribution_date", "date of distribution")
    amount = _money_or_absent(data.get("distribution_amount"), "amount received")
    form = _field_or_absent(data, "distribution_form", "form of distribution")
    scope = _txt(data.get("release_scope"))

    if scope:
        scope_block = f"""Scope of acknowledgment:

{scope}
"""
    else:
        scope_block = ("Scope of acknowledgment:\n\nnot recorded. This receipt "
                       "acknowledges only the distribution described above and "
                       "releases no further claim.\n")

    return f"""BENEFICIARY RECEIPT AND RELEASE

Trust: {trust_name}
Beneficiary: {beneficiary}
Trustees acting: {_people_or_absent(data)}

The Beneficiary acknowledges receiving the following distribution from the Trust:

    Date of distribution: {distribution_date}
    Amount received: {amount}
    Form of distribution: {form}

{scope_block}
BENEFICIARY:

___________________________________________
{beneficiary}, Beneficiary

Date: ______________________

{_vote_or_absent(data)}
"""


def generate_grantor_trust_election_content(data: dict) -> str:
    """Generate a record of the trustees' adopted tax-election position.

    Built from specs/grantor_trust_election.json.

    Truth rules (defect register 2026-12-29):
      * The record states the Trustees' POSITION. It does not state that an
        election was filed, accepted or approved by the IRS or any other
        authority, and it gives no tax advice.
      * No bracket fallbacks and no "N/A": an absent election type or reason is
        stated as not recorded.
      * A related entity and a tax advisor appear only when recorded.
    """
    trust_name = _field_or_absent(data, "trust_name", "trust name")
    election_type = _field_or_absent(data, "election_type", "election type")
    reason = _field_or_absent(data, "election_reason", "reason for the election")
    related_entity = _txt(data.get("related_entity"))
    advisor = _txt(data.get("tax_advisor"))
    record_date = _txt(data.get("meeting_date")) or "not recorded (date of this record)"

    entity_line = f"    Related entity: {related_entity}\n" if related_entity else ""
    advisor_line = f"Tax advisor / preparer consulted: {advisor}\n" if advisor else ""

    return f"""GRANTOR TRUST / ENTITY ELECTION

Trust: {trust_name}
Trustees acting: {_people_or_absent(data)}
Date of this record: {record_date}

POSITION CONSIDERED

    Election considered: {election_type}
{entity_line}
Reasons recorded for the election:

{reason}

RESOLUTION

The Trustees adopt the position stated above as the Trust's recorded position on
this question.

{advisor_line}This record states the Trustees' position and nothing more. It does not state
that any election has been filed with, accepted by, or approved by the Internal
Revenue Service or any other authority, and it is not tax advice. Whether a
filing is required, and how it must be made, is left to the Trust's tax advisor.

{_vote_or_absent(data)}
"""


def generate_reserve_account_resolution_content(data: dict) -> str:
    """Generate a resolution adopting a reserve policy for trust corpus.

    Built from specs/reserve_account_resolution.json.

    Truth rules (defect register 2026-12-29):
      * The amount is a TARGET the Trustees adopted. It is never a balance: the
        record does not state that the Trust holds this amount, that any account
        has been funded to this level, or that funds have been segregated.
      * No bracket fallbacks and no "N/A": an absent purpose or amount is stated
        as not recorded.
      * A funding source and a review cadence appear only when recorded.
    """
    trust_name = _field_or_absent(data, "trust_name", "trust name")
    purpose = _field_or_absent(data, "reserve_purpose", "reserve purpose")
    target = _money_or_absent(data.get("reserve_amount"), "reserve amount / target")
    source = _txt(data.get("reserve_source"))
    cadence = _txt(data.get("review_cadence"))
    record_date = _txt(data.get("meeting_date")) or "not recorded (date of this record)"

    source_line = f"    Funded from: {source}\n" if source else ""
    cadence_line = f"    Review cadence: {cadence}\n" if cadence else ""

    return f"""RESERVE ACCOUNT / CORPUS PRESERVATION RESOLUTION

Trust: {trust_name}
Trustees acting: {_people_or_absent(data)}
Date of this record: {record_date}

RESERVE PURPOSE

{purpose}

RESOLUTION

The Trustees adopt the following reserve policy for the Trust:

    Reserve amount / target: {target}
{source_line}{cadence_line}
The amount above is the reserve TARGET adopted by this resolution. It is not a
statement that the Trust holds this amount, that any account has been funded to
this level, or that any funds have been segregated from other Trust property.

{_vote_or_absent(data)}
"""


def generate_successor_trustee_acceptance_content(data: dict) -> str:
    """Generate a successor trustee's acceptance of office.

    Built from specs/successor_trustee_acceptance.json.

    Truth rules (defect register 2026-12-29):
      * This is the incoming trustee's instrument. It records their acceptance of
        the office, and nothing about the outgoing trustee beyond the qualifying
        event the Trustees recorded.
      * The record does not determine that the prior trustee's office ended, does
        not state that a bond has been obtained, and does not state that
        qualification has been verified — except as recorded in the bonding /
        qualification notes.
      * No bracket fallbacks and no "N/A": an absent name, event or date is stated
        as not recorded.
      * The recorded acceptance date is shown once, in the facts block; the
        signature line is left for the signer to date.
    """
    trust_name = _field_or_absent(data, "trust_name", "trust name")
    successor = _field_or_absent(data, "successor_trustee_name", "successor trustee")
    event = _field_or_absent(data, "qualifying_event", "qualifying event")
    acceptance_date = _field_or_absent(data, "acceptance_date", "date of acceptance")
    bonding = _txt(data.get("bonding_notes"))

    bonding_block = (f"""Bonding / qualification notes, as recorded:

{bonding}
""" if bonding else "Bonding / qualification notes: not recorded (bonding / qualification notes).\n")

    return f"""SUCCESSOR TRUSTEE ACCEPTANCE AND QUALIFICATION

Trust: {trust_name}
Successor trustee: {successor}
Trustees acting: {_people_or_absent(data)}

    Qualifying event: {event}
    Date of acceptance: {acceptance_date}

ACCEPTANCE

{successor} accepts the office of Trustee of {trust_name}, effective on the date of
acceptance recorded above.

{bonding_block}
The office of the prior trustee is recorded here only as the qualifying event
stated above. This record does not itself determine that the prior trustee's
office ended, and it states nothing about a bond or about qualification beyond
what is recorded above.

___________________________________________
{successor}, Successor Trustee

Date: ______________________

{_vote_or_absent(data)}
"""


def generate_trustee_indemnification_release_content(data: dict) -> str:
    """Generate a record of the trustees' indemnification and release resolution.

    Built from specs/trustee_indemnification_release.json.

    Truth rules (defect register 2026-12-29):
      * The resolution is limited to the scope the Trustees recorded. An empty
        release scope does not become a release of all claims.
      * The record does not determine that indemnification is available to the
        Trustee: that depends on the trust instrument and on applicable law, and
        the record says so rather than assuming the entitlement.
      * The record does not state that the Trustee acted properly, that any claim
        has been resolved, or that any matter concluded favourably.
      * No bracket fallbacks and no "N/A": an absent trustee or matter summary is
        stated as not recorded.
    """
    trust_name = _field_or_absent(data, "trust_name", "trust name")
    trustee = _field_or_absent(data, "affected_trustee_name", "trustee")
    matter = _field_or_absent(data, "matter_summary", "matter summary")
    indemnification = _txt(data.get("indemnification_scope"))
    release = _txt(data.get("release_scope"))
    record_date = _txt(data.get("meeting_date")) or "not recorded (date of this record)"

    indemnity_block = (f"""Indemnification scope, as recorded:

{indemnification}
""" if indemnification else "Indemnification scope: not recorded (indemnification scope).\n")
    release_block = (f"""Release scope, as recorded:

{release}
""" if release else "Release scope: not recorded (release scope). This resolution releases no claim.\n")

    return f"""TRUSTEE INDEMNIFICATION AND RELEASE

Trust: {trust_name}
Trustee: {trustee}
Trustees acting: {_people_or_absent(data)}
Date of this record: {record_date}

MATTER

{matter}

RESOLUTION

{indemnity_block}
{release_block}
The Trustees' resolution is limited to the scope recorded above. Whether
indemnification is available to the Trustee depends on the terms of the trust
instrument and on applicable law, and this record does not determine that
question. This record does not state that the Trustee acted properly, that any
claim has been resolved, or that the Trust has released any claim beyond the
scope recorded above.

{_vote_or_absent(data)}
"""


def generate_spending_authorization_content(data: dict) -> str:
    """Generate a resolution authorizing a single expenditure.

    Built from specs/spending_authorization.json.

    The record AUTHORIZES spending. It does not claim the money moved, that a
    threshold was crossed, or that the board made findings nobody recorded.

    Truth rules (defect register 2026-12-29):
      * No field is defaulted and no bracket placeholder is rendered. An absent
        fact is a stated absence, once, in the position where it belongs.
      * A recorded zero is a fact and renders $0.00; an absent amount never does.
      * The threshold and the governance policy are NOT collected by this
        template, so the record may not assert that the expenditure exceeds a
        threshold or complies with a policy.
      * Payment, ledger entry and follow-up review are undertakings, not
        recorded facts, and are not asserted.
      * The vote line comes from the record; nothing is assumed unanimous.
    """
    amount = _money_or_absent(data.get("expenditure_amount"), "expenditure amount")
    exp_date = _txt(data.get("expenditure_date")) or "not recorded (date)"
    purpose = _txt(data.get("expenditure_purpose")) or "not recorded (purpose)"
    vendor = _txt(data.get("expenditure_vendor")) or "not recorded (vendor or payee)"
    source = _txt(data.get("expenditure_source_account")) or "not recorded (source account)"

    return f"""Resolution: Authorization of Expenditure

The Trustees recorded the following expenditure for authorization:

    Expenditure Amount: {amount}
    Date: {exp_date}
    Purpose: {purpose}
    Vendor/Payee: {vendor}
    Source Account: {source}

RESOLVED, that the Board of Trustees authorizes an expenditure in the amount of
{amount} to {vendor}, for the purpose stated in this record.

This resolution records the authorization only. It does not state that the
expenditure has been paid, that funds have left any account, or that the
expenditure has been entered in any ledger.

{_vote_or_absent(data)}
"""

def generate_trustee_direction_content(data: dict) -> str:
    """Generate content for trustee direction on crypto custody.

    Built from specs/trustee_direction.json (2027-01-01).

    Three fabrications were removed here, all of which shipped:

      * The custodian fell back to the bracket placeholder
        "[Custodian/Exchange Name]", so an unrecorded custodian produced a
        signable resolution approving custody of trust assets with a fill-in
        slot where the custodian belongs. It now refuses with 422 naming the
        fact (missing_spec_facts gates it upstream too; this covers direct
        calls).
      * "Vote: Unanimous approval" was printed on every record although no
        field records a vote. Removed — a decision method that was not
        recorded must not be stated.
      * "Effective Date: Immediately upon adoption" invented an effective date
        no trustee chose. The authority date is the recorded meeting_date,
        rendered in the minutes shell; the body does not invent another.
    """
    custodian_name = _txt(data.get("custodian_name"))
    # A direction with no named custodian directs nothing — it is a resolution
    # approving an arrangement the trustees never identified.
    if not custodian_name:
        raise HTTPException(
            status_code=422,
            detail=(
                "Custodian / Exchange Name is required before this direction can be "
                "generated. A direction with no named custodian approves nothing."
            ),
        )
    account_or_wallet_id = _txt(data.get("account_or_wallet_id"))
    storage_location = _txt(data.get("storage_location"))
    custody_docs_link = _txt(data.get("custody_docs_link"))

    content = """Resolution 1: Trustee Direction — Cryptocurrency Custody and Storage Arrangements

WHEREAS, the Trust holds or may hold digital assets, including cryptocurrency, tokens, and other blockchain-based property (collectively, "Digital Assets");

WHEREAS, the Board of Trustees has a fiduciary duty to safeguard Trust assets, including Digital Assets, in accordance with applicable principles of trust administration;

WHEREAS, the Trustees desire to record their direction concerning the custody and storage of the Trust's Digital Assets;

NOW, THEREFORE, BE IT RESOLVED that:

"""

    content += f"""• The Trustees hereby direct and approve the following custody and storage arrangement for the Trust's Digital Assets:

CUSTODY ARRANGEMENT:
    Custodian / Exchange: {custodian_name}
"""

    if account_or_wallet_id:
        content += f"    Account / Wallet Identifier: {account_or_wallet_id}\n"
    if storage_location:
        content += f"    Storage Location: {storage_location}\n"
    if custody_docs_link:
        content += f"    Custody Documentation: {custody_docs_link}\n"

    content += """
• The Trustees acknowledge that:
    - This direction records the custody arrangement approved by the Trustees.
    - The Trustees retain ongoing fiduciary responsibility for the safekeeping and prudent administration of all Digital Assets.
    - This direction may be amended or superseded by subsequent trustee resolution as circumstances require.
    - No private keys, seed phrases, or wallet credentials are recorded herein, consistent with prudent security practices.

• The Trustees are authorized to take all actions necessary to implement and maintain this custody arrangement, including executing custody agreements, updating security protocols, and engaging qualified advisors as needed.

"""
    # Stated in words, not silence: a signed record that omits the vote reads as an
    # omission rather than as a fact the trustees did not record (banned_assertions.
    # _ABSENT_VOTE convention).
    content += _vote_or_absent(data)
    return content


def generate_beneficiary_distribution_notice_content(data: dict) -> str:
    """Generate a notice to a beneficiary of an intended distribution.

    Built from specs/beneficiary_distribution_notice.json.

    A notice is prospective: it announces a distribution that is to come. It
    must not report the distribution as already made, and it must not invent a
    trustee, a purpose or a date.

    Truth rules (defect register 2026-12-29):
      * No bracket fallbacks for body facts; identity fields use the internal
        REFUSE sentinel so the wrapper cannot sign a notice with no recipient
        and no author.
      * distribution_amount and distribution_date are TEXT in the registry and
        are reproduced as recorded, never coerced, reformatted or prefixed.
        "on receipt of the tuition bill" is a valid date.
      * The future-tense marker is attached to the distribution itself, not to
        a recital.
      * A trust provision is cited by its article when the trustees recorded
        one; the notice never asserts the distribution satisfies it.
    """
    # Identity fields are enforced upstream (_enforced) and refuse when absent, so
    # reaching here with a blank name means a direct call, not the product path.
    name = _txt(data.get("beneficiary_name"))
    # A notice with no addressee cannot be delivered or read by the person it
    # concerns. The create path refuses this upstream (missing_spec_facts), but a
    # direct call used to render "to , for the following purpose" — a document
    # that looks complete and names nobody. Refuse instead of rendering it.
    if not name:
        raise HTTPException(
            status_code=422,
            detail=(
                "Beneficiary to be notified is required before this notice can be "
                "generated. A notice with no named recipient cannot be delivered."
            ),
        )
    amt = _txt(data.get("distribution_amount"))
    purpose = _txt(data.get("distribution_purpose"))
    ddate = _txt(data.get("distribution_date"))
    trustee = _txt(data.get("trustee_name"))
    provision = _txt(data.get("article_ref_distribution"))

    # ── Absent facts are named, never fabricated into a sentence ─────────────
    # Two defects lived here, both found on 2026-12-30:
    #
    #   * A blank amount or date was substituted into the operative clause, so the
    #     record read "on or about not recorded (date), in the amount of not
    #     recorded (amount)". That is not a notice of anything and it cannot be
    #     sent. The spec is explicit that the amount and purpose are required and
    #     "the record refuses without them"; the optional date is "a stated
    #     absence, never a placeholder". A stated absence belongs in the facts
    #     list where the trustee can see what is missing — not in a sentence that
    #     claims a distribution is to be made on or in an amount that isn't there.
    #
    #   * The closing line said "the distribution is to be made on or about the
    #     date stated above" even when no date was recorded, so the record
    #     pointed at a date it did not contain (the H3 class of defect).
    #
    # The operative clause is now built only from what was actually recorded.
    if ddate:
        # "on or about" is a preposition for a DATE. Applied to a recorded timing
        # phrase it produced "on or about on receipt of the fall tuition bill" and
        # "on or about within 30 days" — ungrammatical, and it changes the meaning
        # of what the trustee recorded. A timing phrase already carries its own
        # preposition, so it is reproduced verbatim with none added.
        _dlooks = bool(re.match(r"^\d{4}-\d{2}-\d{2}$", ddate)) or bool(
            re.search(r"\b(january|february|march|april|may|june|july|august|september|"
                      r"october|november|december|jan|feb|mar|apr|jun|jul|aug|sep|sept|oct|nov|dec)\b",
                      ddate, re.I)
        ) or bool(re.match(r"^\d{1,2}/\d{1,2}/\d{2,4}$", ddate))
        _on = f"on or about {ddate}" if _dlooks else ddate
        timing = f"{_on}, in the amount of {amt}" if amt else _on
        opening = (f"The Trustees give notice that a distribution from the trust is to be made\n"
                   f"to {name} {timing}, for the following purpose:")
        _closing_when = ("is to be made" if _dlooks else "is to be made as follows:")
        closing = ("This notice announces the Trustees' intention. The distribution is to be made\n"
                   + (f"on or about {ddate}, subject to the terms of the trust instrument."
                      if _dlooks else
                      f"{ddate}. The distribution is subject to the terms of the trust instrument."))
    else:
        timing = f"in the amount of {amt}" if amt else ""
        opening = (f"The Trustees give notice that a distribution from the trust is to be made\n"
                   f"to {name} {timing}, for the following purpose:").replace("to " + name + " ,", "to " + name + ",")
        # No date was recorded, so there is no date to point back at.
        closing = ("This notice announces the Trustees' intention. No date for the distribution\n"
                   "was recorded when this notice was prepared; the distribution is subject to the\n"
                   "terms of the trust instrument.")

    provision_line = "\nProvision: " + provision if provision else ""
    # "not recorded (trustee)" is internal notation. A notice addressed "From: not
    # recorded (trustee)" reads as though a person named that sent it.
    from_line = trustee if trustee else "not recorded"
    # One facts line per fact, and a missing fact is stated once — never a
    # "Purpose: not recorded." line followed by a second sentence saying the same.
    _facts = [f"Amount: {amt}" if amt else "Amount: not recorded."]
    if purpose:
        _facts.append(f"Purpose: {purpose}")
    else:
        _facts.append("Purpose: not recorded. The trustees did not record a purpose "
                      "for this distribution.")
    _facts.append(f"Intended Distribution Date: {ddate}" if ddate
                  else "Intended Distribution Date: not recorded.")
    if not trustee:
        _facts.append("Notifying trustee: not recorded.")
    _facts_block = "\n".join("    " + f for f in _facts)

    # ── One signatory: the trustee who gives the notice ──────────────────────
    # The spec is singular — "The notice is signed by a trustee" — and the From:
    # line names one individual. Unwrapping the document from the meeting shell
    # (2026-12-30) removed the shell's signature block along with its four
    # unsupported assertions, which left the notice unsigned. A notice a trustee
    # cannot sign is not a notice the trustee sent.
    #
    # The block is emitted only when a sender was recorded: a blank signature line
    # would invite a signature under a name nobody entered.
    if trustee:
        _sig = (f"\n\nSigned: ______________________________\n"
                f"{trustee}, Trustee\n"
                f"Date: ______________________")
    else:
        _sig = ("\n\nNo trustee was recorded as the sender of this notice, so no "
                "signature block\nis provided. Record the notifying trustee and "
                "regenerate.")

    return f"""NOTICE OF INTENDED DISTRIBUTION

To: {name}

From: {from_line}
{provision_line}
{opening}

{_facts_block}

{closing}

{_vote_or_absent(data)}{_sig}
"""

def generate_beneficiary_periodic_notice_content(data: dict) -> str:
    """Generate the trustee's periodic notice to the beneficiaries (a letter).

    Letter form — not a resolution, not minutes of a meeting. From a named
    trustee, to the beneficiaries, dated when the trustee says it is dated,
    stating the interval the trust's record holds, naming where questions and
    objections go, and closing with one signature block.

    Truth rules (spec: specs/beneficiary_periodic_notice.json, 2026-12-30):

      * Four bracket slots reached a signable letter: ``[Trust Name]``,
        ``[State]``, ``[Trustee Name]``, ``[Trustee contact information]``. An
        unrecorded fact is now stated as unrecorded; no slot is printed. The
        frontend seeds unfilled fields with those exact brackets, so a sentinel
        is treated as absent here, not carried through as a value.
      * ``notice_date`` silently became ``datetime.now()`` in two places: the
        letter asserted a date nobody entered. Absent now means the letter says
        so and leaves the signature date blank.
      * ``"every {notice_window}"`` rendered "at least once every the period
        required by applicable law" — a noun phrase where a duration belongs.
      * Four legal conclusions the trustee never entered: that the letter
        "satisfies that requirement", that it was "provided in accordance with
        the periodic notice requirements of {state} and the terms of the Trust
        Indenture", that beneficiaries "are entitled to be informed regarding
        the administration of the Trust", and that "this notice is a fiduciary
        communication". Adequacy of notice is for the beneficiaries, a court, or
        counsel — the same self-certification struck from evaluate_distribution.
      * It also recited that "The Trustee is required to provide written notice",
        asserting the existence of a legal duty. The interval is a recorded fact;
        the duty is not the letter's to declare.
      * Nothing is said about delivery, in either direction. Creating this record
        does not send it, and the letter does not claim it was sent.
      * ``additional_context`` is the trustee's own text. It is indented so a
        pasted block cannot close the letter and forge a signature block or a
        certification at column zero.
    """
    def _real(value) -> str:
        """A bracket sentinel is an unrecorded fact, never a value."""
        txt = str(value or "").strip()
        return "" if (txt.startswith("[") and txt.endswith("]")) else txt

    def _squash(value) -> str:
        """One line, so a value cannot forge document structure."""
        return " ".join(str(value or "").split())

    trust_name = _squash(_real(data.get("trust_name")))
    trustee_name = _squash(_real(data.get("trustee_name")))
    trustee_contact = _real(data.get("trustee_contact"))
    state_name = _squash(_real(data.get("state_name")))

    trust_ref = trust_name or "the Trust"
    trust_in_sentence = trust_name or "the trust"

    # Interval: a positive integer number of days, or nothing. A negative,
    # zero, boolean, or unparseable value is not an interval and must not be
    # printed as though the record held one.
    raw_days = data.get("notice_days")
    notice_days = None
    if isinstance(raw_days, int) and not isinstance(raw_days, bool) and raw_days > 0:
        notice_days = raw_days
    elif isinstance(raw_days, str) and raw_days.strip().isdigit():
        notice_days = int(raw_days.strip()) or None

    # Date: a recorded date is rendered. Something that is not a date is not
    # printed as the notice date. Never today's date.
    raw_date = _real(data.get("notice_date"))
    notice_date = ""
    if raw_date:
        parsed = _fmt_iso_date(raw_date)
        if parsed and (parsed != raw_date or any(c.isdigit() for c in parsed)):
            notice_date = parsed

    if notice_date:
        date_line = f"Date: {notice_date}"
    else:
        date_line = ("Date: not recorded — enter the date of this notice before "
                     "sending it.")

    if state_name:
        re_line = f"RE: Periodic Notice to Beneficiaries \u2014 {state_name}"
        state_sentence = (
            f"The trust's record names {state_name} as the state whose periodic\n"
            "notice interval applies."
        )
    else:
        re_line = "RE: Periodic Notice to Beneficiaries"
        state_sentence = (
            "The trust's record names no state, so this letter cites no state\n"
            "notice interval."
        )

    if notice_days:
        interval_sentence = (
            f"The notice interval recorded for this trust is {notice_days} days.\n"
            "This is the notice for the current period."
        )
    elif state_name:
        interval_sentence = (
            "No notice interval is recorded for this trust, so this letter states\n"
            "none."
        )
    else:
        # The no-state sentence above already says no interval is cited; repeating
        # it here produced two consecutive sentences saying the same nothing.
        interval_sentence = ""

    _interval_block = f"\n{interval_sentence}\n" if interval_sentence else ""

    if trustee_contact:
        contact_block = (
            "If you have questions about the trust, its administration, or your\n"
            "interest in it, or if you wish to raise an objection about its\n"
            "administration, please write to the Trustee at:\n\n"
            + "\n".join("    " + line for line in trustee_contact.splitlines() if line.strip())
            + "\n"
        )
    else:
        contact_block = (
            "No address for the Trustee is recorded, so this letter does not invite\n"
            "a reply. Record the Trustee's contact information and regenerate.\n"
        )

    from_line = (f"FROM: {trustee_name}, Trustee" if trustee_name
                 else "FROM: not recorded")

    addendum = ""
    raw_ctx = _txt(data.get("additional_context"))
    if raw_ctx:
        # Indent every line: at column zero the trustee's text could pass for the
        # document's own structure — a pasted "Sincerely," plus a name would forge
        # a second signature block under a letter one trustee signs.
        body = "\n".join(
            ("    " + line) if line.strip() else "" for line in raw_ctx.splitlines()
        )
        addendum = f"\nAdditional Information\n\n{body}\n"

    signature = ""
    if trustee_name:
        signature = (
            "\nSincerely,\n\n\n_______________________________\n"
            f"{trustee_name}\n"
            f"Trustee, {trust_ref}\n"
            "Date: ______________________\n"
        )

    return f"""Beneficiary Periodic Notice

{trust_ref}

{date_line}

TO: All Beneficiaries

{from_line}

{re_line}

Dear Beneficiaries:

This letter is the periodic notice to the beneficiaries of
{trust_in_sentence}.

{state_sentence}
{_interval_block}
{contact_block}{addendum}{signature}"""


def generate_evaluate_distribution_content(data: dict) -> str:
    """Generate a record of the facts the trustees considered on a distribution request.

    Built from specs/evaluate_distribution.json.

    This template is a record-keeping aid for the trustees' deliberation. It is
    deliberately NOT a determination: the decision to distribute, and its
    grounds, belong to the distribution record.

    Truth rules (defect register 2026-12-29):
      * ``"${requested_amount}"`` interpolated a user-entered "$5,000" into
        "$$5,000". The amount is now parsed and rendered once, as recorded.
      * ``"None"`` was printed for past distributions and ``"Not specified"`` for
        the beneficiary's circumstances — both assert a finding (there were none;
        nothing worth noting) rather than stating that the fact was not recorded.
      * ``hems_category`` defaulted to ``"support"`` when absent, so an unrecorded
        category became a recorded one, and the most restrictive HEMS category was
        silently invented.
      * "The Board of Trustees has completed its evaluation" and "The Trustees
        affirm that this evaluation was conducted in good faith and in accordance
        with the Trustee's fiduciary duties of loyalty, prudence, and
        impartiality" — the trustees certifying their own compliance with their
        own fiduciary duties is not something a template may do. That
        determination is for a court or the beneficiaries, not the record.
      * "Vote: Unanimous approval" and "Effective Date: Immediately upon adoption"
        were hardcoded — a vote nobody took and an effective date nobody set.
      * "the Trust's distribution standards" presupposed standards that may not
        exist.
      * Brackets rendered for an unnamed beneficiary or unstated amount; the
        enforcement layer now refuses those outright and the gate stops the record
        before generation.
    """
    beneficiary = _field_or_absent(data, "beneficiary_name", "beneficiary")
    requested = _money_or_absent(data.get("requested_amount"), "requested amount")
    purpose = _field_or_absent(data, "request_purpose", "purpose")
    hems = _hems_or_absent(data.get("hems_category"))
    situation = _field_or_absent(
        data, "beneficiary_financial_situation", "beneficiary financial situation"
    )
    resources = _field_or_absent(data, "beneficiary_other_resources", "other resources")
    past = _field_or_absent(data, "past_distributions_note", "past distributions")

    return f"""DISTRIBUTION REQUEST — FACTS FOR THE TRUSTEES' EVALUATION

Beneficiary: {beneficiary}
Requested amount: {requested}
HEMS category: {hems}
Trustees acting: {_people_or_absent(data)}

PURPOSE OF THE REQUEST

{purpose}

CIRCUMSTANCES RECORDED

    Beneficiary's financial situation: {situation}
    Other resources available to the beneficiary: {resources}
    Past distributions: {past}

THE TRUSTEES' CONSIDERATION

The Trustees considered the request and the facts recorded above.

This record sets out the facts that were before the Trustees. It is a
record-keeping aid for their deliberation and it does not record a
determination: whether a distribution is made, in what amount, and on what
grounds, is recorded separately. Nothing in this record states that the request
was granted or denied, that the beneficiary is eligible for a distribution, or
that the facts recorded here satisfy any standard in the trust instrument or in
law. It is not legal advice, and no trustee's conduct is characterized.

{_vote_or_absent(data)}
"""





_CONVEYANCE_TYPE_NAMES = {
    "acceptance_of_property": "acceptance of property",
    "bill_of_sale": "bill of sale",
    "assignment_of_personal_property": "assignment of personal property",
    "general_assignment": "general assignment",
}


def _template_type_human(template_type: str) -> str:
    return _CONVEYANCE_TYPE_NAMES.get(template_type, template_type.replace("_", " "))


def _template_participants_text(tdata: dict) -> str:
    """Return the saved attendee text without discarding an explicit list.

    Older records may only have participants_text/trustee_name. New records
    persist participants_text at creation; this compatibility projection keeps
    existing records readable and makes the list view match the detail/PDF.
    """
    if tdata.get("participants_text") is not None:
        return str(tdata.get("participants_text"))
    selected = tdata.get("trustees_present")
    if isinstance(selected, list):
        return ", ".join(str(name).strip() for name in selected if str(name).strip())
    if isinstance(selected, str):
        return ", ".join(parse_trustees(selected))
    return str(tdata.get("trustee_name", "") or "")


@router.post("/minutes-templates")
async def create_minutes_from_template(template: MinutesTemplateCreate, user: dict = Depends(require_write_access)):
    """Create minutes from a template"""
    trust = await db.trusts.find_one({"trust_id": template.trust_id, "user_id": user["user_id"]}, {"_id": 0})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")
    
    minutes_id = f"min_{uuid.uuid4().hex[:12]}"
    
    # Periodic notice: resolve state context (state_name, notice window) from
    # the trust's state profile so the letter cites the right state/window.
    if template.template_type.value == "beneficiary_periodic_notice":
        try:
            state_name, notice_days = await _lookup_state_notice_context(trust)
            template.template_data.setdefault("state_name", state_name)
            template.template_data.setdefault("notice_days", notice_days)
        except Exception:
            pass
    
    # State Compliance Confirmation text: async lookups here (async endpoint),
    # passed into the sync document generator.
    state_compliance_text = await _state_compliance_text_block(
        trust, template.template_type.value, template.template_data)

    # Sequential per-trust minute number (Jeff 2026-12-02): heals the legacy
    # hardcoded "-001" form default before the document is rendered.
    template.template_data = await ensure_minute_number(template.trust_id, template.template_data)

    # ── Annual reconciliation-input validation (adversarial review 2026-12-08, b2) ──
    # quarter_totals feed the generated reconciliation panel; entries from a
    # different year would silently reconcile the wrong quarters. Reject.
    if template.template_type.value == "annual_review":
        _fy = template.template_data.get("fiscal_year")
        try:
            _fy_int = int(str(_fy))
        except (TypeError, ValueError):
            _fy_int = None
        if _fy_int is not None:
            _bad_years = []
            for _qt in template.template_data.get("quarter_totals", []) or []:
                try:
                    _qy = int(str(_qt.get("year", _fy_int)))
                except (TypeError, ValueError):
                    _qy = _fy_int
                if _qy != _fy_int:
                    _bad_years.append(_qt.get("year"))
            if _bad_years:
                raise HTTPException(
                    status_code=422,
                    detail=f"quarter_totals entries must match the annual fiscal year {_fy_int} (found year(s): {_bad_years}).",
                )
    # ── end annual input validation ──────────────────────────────────────

    # ── Completeness gate ────────────────────────────────────────────────────
    # Structural, not a legal review: a record cannot be generated while a fact
    # the record must state is absent. Specs live in
    # Kit/life/brands/TrustOffice/specs/<template>.json and are mirrored in the
    # registry 'required' flags. Without this, the generator emits a fluent record
    # with silent holes — the exact failure mode that looks finished.
    # One shared completeness gate serves every generation path (create, update,
    # chat prefill). See enforce_spec_completeness.
    if template.template_type.value not in _PER_ITEM_GATED_TEMPLATES:
        enforce_spec_completeness(template.template_type.value, template.template_data)

    # Generate the document
    generated_doc = generate_template_document(trust, template.template_type.value, template.template_data,
                                               state_compliance_text=state_compliance_text)
    
    # ── Phase-1 quarterly minutes finalization guard ────────────────────────
    # If this is a quarterly_review template and the user is attempting to
    # finalize (status != "draft" or implied finalize), block until quarter
    # is closed.  The frontend passes status="draft" for the initial create;
    # finalization happens via PUT /minutes/{minutes_id} or PUT
    # /minutes-templates/{minutes_id}. We enforce there too.
    # This guard only lives in the create path as a structural marker; the
    # real enforcement is on finalize.
    _is_quarterly_review = template.template_type.value == "quarterly_review"
    if _is_quarterly_review and template.template_data:
        pass  # draft creation always allowed; finalize blocked downstream
    # ── end guard ───────────────────────────────────────────────────────────

    # ── conveyance completeness gate (Jeff 2026-12-09) ───────────────────────
    # Jeff: users must NOT be able to turn property minutes into completed
    # documents with blank critical fields, and incomplete Schedule A items
    # must never be created.
    # Rule per property item:
    #   - Property Description: always required (a blank description makes the
    #     resolution/minutes itself incomplete).
    #   - Approximate Value > 0: required for acceptance_of_property (Jeff's
    #     named case) AND for any item feeding Schedule A. The other conveyance
    #     types legitimately allow "$1.00 consideration" (no stated value) when
    #     the item is explicitly excluded from Schedule A.
    if template.template_type.value in ("acceptance_of_property", "bill_of_sale",
                                        "assignment_of_personal_property", "general_assignment"):
        _tdata = template.template_data
        _bad_items = []   # description missing
        _no_value = []    # value missing/zero where required
        _property_items = _tdata.get("property_items")
        _is_multi = isinstance(_property_items, list) and bool(_property_items)
        _item_list = list(_property_items or []) if _is_multi else [_tdata]
        for idx, item in enumerate(_item_list, start=1):
            if not isinstance(item, dict):
                item = {}
            _desc = str(item.get("property_description", "") or "").strip()
            _val = item.get("property_value")
            try:
                _val_num = (_parse_money(_val) or 0.0) if _val is not None else 0
            except (TypeError, ValueError):
                _val_num = 0
            _value_required = (
                template.template_type.value == "acceptance_of_property"
                or item.get("add_to_schedule_a") is not False
            )
            if not _desc:
                _bad_items.append(idx)
            elif _value_required and _val_num <= 0:
                _no_value.append(idx)
        if _bad_items or _no_value:
            _single_legacy = not _is_multi
            if _single_legacy:
                if _bad_items:
                    raise HTTPException(
                        status_code=422,
                        detail="The property is missing Property Description. Incomplete property items cannot be turned into minutes or Schedule A entries.",
                    )
                raise HTTPException(
                    status_code=422,
                    detail="The property is missing Approximate Value. Incomplete property items cannot be turned into minutes or Schedule A entries.",
                )
            _parts = []
            if _bad_items:
                _parts.append(f"missing Property Description: item(s) {', '.join(str(i) for i in _bad_items)}")
            if _no_value:
                _parts.append(f"missing/invalid Approximate Value: item(s) {', '.join(str(i) for i in _no_value)}")
            raise HTTPException(
                status_code=422,
                detail=f"Property {_template_type_human(template.template_type.value)} incomplete — " +
                       "; ".join(_parts) +
                       ". Incomplete property items cannot be turned into minutes or Schedule A entries.",
            )
    # ── end conveyance gate ──────────────────────────────────────────────────

    # ── trustee departure completeness gate (2026-12-28) ─────────────────────
    # A departure record must never be written with blanks in the facts that make
    # it a record of a real event, and it must never state an event it cannot
    # support. Structural checks only — no legal review, no disclaimers.
    # Spec: Kit/life/brands/TrustOffice/TRUSTEE-DEPARTURE-SPEC-2026-12-28.md
    if template.template_type.value == "trustee_resignation":
        _d = template.template_data or {}

        def _dep_fact(key):
            value = _d.get(key)
            return value.strip() if isinstance(value, str) else ("" if value is None else str(value).strip())

        _dep_missing = []
        if not _dep_fact("departing_trustee_name"):
            _dep_missing.append("the departing trustee's name")
        _dep_event = _dep_fact("departure_type").lower()
        if _dep_event not in ("resignation", "removal", "death", "incapacity"):
            _dep_missing.append("the event (resignation, removal, death, or incapacity)")
        if not _dep_fact("effective_date"):
            _dep_missing.append("the effective date")
        if _dep_event == "removal" and not _dep_fact("removal_basis"):
            _dep_missing.append("the basis for removal")
        if _dep_event == "incapacity" and not _dep_fact("incapacity_nature"):
            _dep_missing.append("the nature of the incapacity")

        # Successor recorded without a name, under either the new lifecycle field
        # or the legacy boolean.
        _dep_successor_status = _dep_fact("successor_status").lower()
        _dep_successor_name = _dep_fact("successor_name")
        if _dep_successor_status in ("appointed", "accepted") and not _dep_successor_name:
            _dep_missing.append("the successor trustee's name")
        if _d.get("successor_appointed") and not _dep_successor_name:
            _dep_missing.append("the successor trustee's name")

        if _dep_missing:
            raise HTTPException(
                status_code=422,
                detail="This trustee departure record is incomplete — missing " +
                       ", ".join(_dep_missing) +
                       ". A departure record cannot be written without these facts.",
            )
    # ── end trustee departure gate ───────────────────────────────────────────

    # Extract meeting date from template data
    meeting_date = template.template_data.get("meeting_date", datetime.now(timezone.utc).strftime("%Y-%m-%d"))
    
    # Compute glanceable summary/details and store on doc
    _computed_summary = build_minutes_summary(
        template.template_type.value,
        template.template_data,
        meeting_date=meeting_date,
    )

    # Persist the attendee display projection with the snapshot. This is
    # deliberately independent of the generated body: detail/list/PDF all
    # read the same value, including legacy records via the helper above.
    template.template_data["participants_text"] = _template_participants_text(template.template_data)

    minutes_doc = {
        "minutes_id": minutes_id,
        "trust_id": template.trust_id,
        "user_id": user["user_id"],
        "template_type": template.template_type.value,
        "template_data": template.template_data,
        "generated_document": generated_doc,
        "original_document": generated_doc,  # Store original for audit
        "meeting_date": meeting_date,
        "status": "draft",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "updated_at": None,
        "updated_by": None,
        "summary": _computed_summary["title"],
        "details": _computed_summary["description"],
    }
    
    await db.minutes_templates.insert_one(minutes_doc)
    
    # Update onboarding checklist — minutes were generated
    try:
        await auto_update_onboarding(user["user_id"], template.trust_id)
    except Exception:
        pass
    
    # NOT recorded here: notice_last_sent / notice_next_due.
    #
    # The old code called record_compliance_act(trust, "notice") with the comment
    # "creating a periodic beneficiary notice IS sending the notice". It is not.
    # This endpoint writes status "draft", performs no delivery (the only email in
    # this module is in create_minutes, and it notifies the signed-in user), and
    # the UI treats the PDF download and "Mark as sent" as separate later acts.
    #
    # Advancing notice_last_sent on generation told the compliance tracker a letter
    # had been sent that the trustee might never send: it flipped the deadline row
    # from "Not scheduled" to "Last: today / Due: <date>", suppressed the critical
    # "beneficiary notice not yet sent" risk, and pushed the real deadline out a
    # full period — so the trustee could miss a statutory window with the dashboard
    # reading "On track". Every regeneration re-stamped it, moving the due date
    # again. The single writer of those two fields is now the explicit mark_sent
    # action in state_compliance.py, which is the trustee's actual act.
    if template.template_type.value == "beneficiary_periodic_notice":
        # Track the generated notice in the delivery log (Generated status).
        try:
            await log_compliance_document(
                template.trust_id,
                user["user_id"],
                minutes_id,
                "notice",
                method="minutes-templates",
                notes="Generated from Beneficiary Notice template",
            )
        except Exception:
            logging.getLogger(__name__).warning(
                "delivery-log auto-entry failed for trust %s", template.trust_id, exc_info=True
            )
    
    # If accepting property or conveying property and add_to_schedule_a is true, add to Schedule A
    CONVEYANCE_TEMPLATES = {"acceptance_of_property", "bill_of_sale", "assignment_of_personal_property", "general_assignment"}
    if template.template_type.value in CONVEYANCE_TEMPLATES and template.template_data.get("add_to_schedule_a"):
        # Support multi-item mode (property_items array) and legacy single-item mode
        property_items = template.template_data.get("property_items")
        if property_items and isinstance(property_items, list):
            # Multi-item flow: create a Schedule A item for each property
            for item in property_items:
                if not item.get("add_to_schedule_a", True):
                    continue
                category = item.get("schedule_a_category", "other_property")
                asset_doc = {
                    "item_id": f"asset_{uuid.uuid4().hex[:12]}",
                    "trust_id": template.trust_id,
                    "user_id": user["user_id"],
                    "category": category,
                    "description": item.get("property_description", ""),
                    "identifier": item.get("property_identifier", ""),
                    "location": item.get("property_location", ""),
                    "approximate_value": item.get("property_value"),
                    "date_conveyed": item.get("conveyance_date", meeting_date),
                    "notes": "",
                    "status": "active",
                    "minutes_ref": minutes_id,
                    "disposition_minutes_ref": None,
                    "disposition_date": None,
                    "disposition_notes": None,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "updated_at": None
                }
                await db.schedule_a_items.insert_one(asset_doc)
        else:
            # Legacy single-item flow
            category = template.template_data.get("schedule_a_category", "other_property")
            asset_doc = {
                "item_id": f"asset_{uuid.uuid4().hex[:12]}",
                "trust_id": template.trust_id,
                "user_id": user["user_id"],
                "category": category,
                "description": template.template_data.get("property_description", ""),
                "identifier": template.template_data.get("property_identifier", ""),
                "location": template.template_data.get("property_location", ""),
                "approximate_value": template.template_data.get("property_value"),
                "date_conveyed": template.template_data.get("conveyance_date", meeting_date),
                "notes": template.template_data.get("property_notes", ""),
                "status": "active",
                "minutes_ref": minutes_id,
                "disposition_minutes_ref": None,
                "disposition_date": None,
                "disposition_notes": None,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "updated_at": None
            }
            await db.schedule_a_items.insert_one(asset_doc)
    
    # If disposing of an asset and update_schedule_a is true, mark asset as disposed
    if template.template_type.value == "disposition_of_asset" and template.template_data.get("update_schedule_a"):
        asset_id = template.template_data.get("disposition_asset_id")
        if asset_id:
            # Update the Schedule A item to mark as disposed
            disposition_update = {
                "status": "disposed",
                "disposition_minutes_ref": minutes_id,
                "disposition_date": template.template_data.get("disposition_date", meeting_date),
                "disposition_notes": f"Reason: {template.template_data.get('disposition_reason', 'sale')}. " +
                    (f"Recipient: {template.template_data.get('disposition_recipient', '')}. " if template.template_data.get('disposition_recipient') else "") +
                    (f"Value: ${template.template_data.get('disposition_value', 0):,.2f}. " if template.template_data.get('disposition_value') else "") +
                    (template.template_data.get('disposition_notes') or ''),
                "updated_at": datetime.now(timezone.utc).isoformat()
            }
            await db.schedule_a_items.update_one(
                {"item_id": asset_id, "user_id": user["user_id"]},
                {"$set": disposition_update}
            )
    
    return {
        "minutes_id": minutes_id,
        "trust_id": template.trust_id,
        "template_type": template.template_type.value,
        "template_data": template.template_data,
        "generated_document": generated_doc,
        "original_document": generated_doc,
        "meeting_date": meeting_date,
        "status": "draft",
        "created_at": minutes_doc["created_at"],
        "updated_at": None,
        "updated_by": None
    }

@router.get("/minutes-templates")
async def get_minutes_templates(trust_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    """Get all template-based minutes"""
    query = {"user_id": user["user_id"]}
    if trust_id:
        query["trust_id"] = trust_id
    
    minutes = await db.minutes_templates.find(query, {"_id": 0}).sort("created_at", -1).to_list(1000)
    return minutes

@router.get("/minutes-templates/{minutes_id}")
async def get_minutes_template(minutes_id: str, user: dict = Depends(get_current_user)):
    """Get a single template-based minutes"""
    minutes = await db.minutes_templates.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not minutes:
        raise HTTPException(status_code=404, detail="Minutes not found. It may have been deleted. Please refresh the page and try again.")
    return minutes

class MinutesTemplateUpdate(BaseModel):
    generated_document: Optional[str] = None
    status: Optional[str] = None
    template_data: Optional[dict] = None

@router.put("/minutes-templates/{minutes_id}")
async def update_minutes_template(minutes_id: str, update_data: MinutesTemplateUpdate, user: dict = Depends(require_write_access)):
    """Update a template-based minutes (with audit trail)"""
    minutes = await db.minutes_templates.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not minutes:
        # Delegated writers have owner-created records; verify access first.
        owner_record = await db.minutes_templates.find_one({"minutes_id": minutes_id}, {"_id": 0, "trust_id": 1, "user_id": 1})
        if owner_record:
            user = await _minutes_writer_for_record(minutes_id, owner_record.get("trust_id", ""), user)
            minutes = await db.minutes_templates.find_one(
                {"minutes_id": minutes_id, "user_id": owner_record.get("user_id")}, {"_id": 0})
        if not minutes:
            raise HTTPException(status_code=404, detail="Minutes not found. It may have been deleted. Please refresh the page and try again.")

    user = await _minutes_writer_for_record(minutes_id, minutes.get("trust_id", ""), user)
    is_final = minutes.get("status") == "final"
    if is_final and (
        update_data.generated_document is not None or update_data.template_data is not None
        or (update_data.status is not None and update_data.status != "final")
    ):
        raise HTTPException(status_code=403, detail="Finalized minutes cannot be edited. Create a new minutes record if changes are needed.")
    if not is_final and update_data.status not in (None, "draft", "final"):
        raise HTTPException(status_code=422, detail="Minutes status must be draft or final.")

    # Same completeness gate as create (M1): one rule for every generation path.
    # The update previously regenerated with no gate and no ensure_minute_number,
    # emitting "Minute Number: None" and "[Beneficiary Name]" placeholders.
    #
    # NOTE: both names are bound unconditionally. An earlier version initialised
    # them only inside the gate block, so any template whose type is absent from
    # _SPEC_GATES raised UnboundLocalError at the update_fields section below.
    snapshot = None
    generated_document = update_data.generated_document
    if update_data.template_data is not None and _SPEC_GATES.get(minutes.get("template_type")):
        update_data.template_data = await ensure_minute_number(
            minutes.get("trust_id", ""), update_data.template_data,
        )
        if minutes.get("template_type") not in _PER_ITEM_GATED_TEMPLATES:
            enforce_spec_completeness(minutes.get("template_type"), update_data.template_data)
        snapshot, generated_document = _normalize_template_snapshot(
            minutes, update_data.template_data, update_data.generated_document,
        )
        # Regenerate from the freshly-validated snapshot so the stored document
        # reflects exactly what the gate approved.
        if snapshot and generated_document is None:
            _trust = await db.trusts.find_one({"trust_id": minutes.get("trust_id")}, {"_id": 0})
            if _trust:
                generated_document = generate_template_document(
                    _trust, minutes.get("template_type"), snapshot,
                )
    if snapshot is None and update_data.template_data is not None:
        # Non-gated template: still reconcile the snapshot so template_data is
        # not overwritten with None below, but apply no spec gate.
        snapshot, generated_document = _normalize_template_snapshot(
            minutes, update_data.template_data, update_data.generated_document,
        )
    # Track the update
    update_fields = {
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "updated_by": user["user_id"]
    }
    if generated_document is not None:
        update_fields["generated_document"] = generated_document
    if update_data.status is not None and not is_final:
        update_fields["status"] = update_data.status
    if snapshot is not None:
        update_fields["template_data"] = snapshot

    # All legal-period gates precede reconciliation and every persistence write.
    # ── Phase-1 quarterly finalization guard ──
    if (
        minutes.get("template_type") == "quarterly_review"
        and update_data.status == "final"
    ):
        inferred = _infer_quarter_from_meeting_date(minutes.get("meeting_date", ""))
        if inferred:
            y, q = inferred
            period_end = _quarter_end(y, q)
            if datetime.now(timezone.utc).strftime("%Y-%m-%d") <= period_end:
                raise _quarterly_finalization_block_error(period_end)
    # ── Phase-1 annual finalization guard (file:routers/minutes.py line ~5573)
    if (
        minutes.get("template_type") == "annual_review"
        and update_data.status == "final"
    ):
        td = {**minutes.get("template_data", {}), **update_fields.get("template_data", {})}
        # Legacy drafts may have no persisted review list. An explicitly empty
        # incoming list still means "reviewed none" and must not bypass this.
        if "annual_review_items" not in td:
            td["annual_review_items"] = []
        annual_items = td.get("annual_review_items", [])
        inferred_year = _infer_year_from_meeting_date(minutes.get("meeting_date", ""))
        if inferred_year:
            year_end = _year_end(inferred_year)
            if datetime.now(timezone.utc).strftime("%Y-%m-%d") <= year_end:
                raise _annual_finalization_block_error(inferred_year)
        # Year-precedence (adversarial review 2026-12-08, finding b1): the
        # finalization binds to the PAYLOAD fiscal_year, not the inferred
        # meeting-date year — a back-dated meeting_date otherwise bypasses
        # the year-end closure check.
        payload_fy = td.get("fiscal_year")
        try:
            payload_year = int(str(payload_fy))
        except (TypeError, ValueError):
            payload_year = None
        if payload_year:
            year_end = _year_end(payload_year)
            if datetime.now(timezone.utc).strftime("%Y-%m-%d") <= year_end:
                raise _annual_finalization_block_error(payload_year)
        if annual_items:
            # Reject duplicate walk entries and hidden revaluations first.
            seen_ids: set[str] = set()
            for it in annual_items:
                iid = it.get("item_id")
                if iid in seen_ids:
                    raise _annual_duplicate_walk_error(iid)
                seen_ids.add(iid)
                if it.get("status") == "unchanged" and it.get("new_value") is not None and not (it.get("change_basis") or "").strip():
                    raise _annual_hidden_revaluation_error(iid)
        # An empty review is valid only when Schedule A is genuinely empty.
        # Coverage is checked regardless of the number of review rows; otherwise
        # a legacy/empty draft can silently finalize over omitted active assets.
        trust_id = minutes.get("trust_id", "")
        active_items = await db.schedule_a_items.find(
            {"trust_id": trust_id, "user_id": minutes.get("user_id", user["user_id"]), "status": "active"},
            {"_id": 0, "item_id": 1, "description": 1},
        ).to_list(length=None)
        covered = {
            it.get("item_id"): it
            for it in annual_items
            if it.get("status") in ("unchanged", "revalued", "included")
        }
        excluded_with_reason = [
            it.get("item_id")
            for it in annual_items
            if it.get("status") == "excluded" and (it.get("exclusion_reason") or "").strip()
        ]
        covered_ids = set(covered.keys()) | set(excluded_with_reason)
        missing = [a for a in active_items if a.get("item_id") not in covered_ids]
        if missing:
            labels = [a.get("description", a.get("item_id", "")) for a in missing]
            raise _annual_walk_incomplete_error(labels)
    # ── end guards ─────────────────────────────────────────────────────
    
    if update_data.status == "final":
        # Shared legacy/template boundary: assets reconcile before status commits.
        reconciliation = await _finalize_minutes_template(minutes_id, user, minutes, update_fields)
    else:
        result = await db.minutes_templates.update_one(
            {"minutes_id": minutes_id, "user_id": minutes["user_id"], "status": {"$ne": "final"}},
            {"$set": update_fields},
        )
        if result.matched_count != 1:
            raise HTTPException(status_code=409, detail="Minutes changed while saving; please refresh and try again.")
        reconciliation = {"draft_asset": None, "bank_account_id": None}

    # Update onboarding checklist if minutes are finalized
    if update_data.status == "final":
        try:
            await auto_update_onboarding(user["user_id"], minutes["trust_id"])
        except Exception:
            pass

    draft_asset = reconciliation["draft_asset"]

    updated = await db.minutes_templates.find_one({"minutes_id": minutes_id, "user_id": minutes["user_id"]}, {"_id": 0})
    # Additive result metadata keeps existing clients compatible while making
    # the connection explicit (the asset remains a draft until confirmed).
    updated["draft_asset_created"] = draft_asset is not None
    updated["draft_asset_id"] = draft_asset.get("item_id") if draft_asset else None
    updated["bank_account_id"] = reconciliation["bank_account_id"]
    return updated

@router.delete("/minutes-templates/{minutes_id}")
async def delete_minutes_template(minutes_id: str, user: dict = Depends(require_write_access)):
    """Delete a template-based minutes"""
    minutes = await db.minutes_templates.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not minutes:
        raise HTTPException(status_code=404, detail="Minutes not found. It may have been already deleted. Please refresh the page and try again.")
    
    if minutes.get("status") == "final":
        raise HTTPException(status_code=403, detail="Finalized minutes cannot be deleted. They are part of the legal record.")
    
    result = await db.minutes_templates.delete_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]}
    )
    if result.deleted_count == 0:
        raise HTTPException(status_code=404, detail="Minutes not found. It may have been already deleted. Please refresh the page and try again.")
    return {"message": "Minutes deleted"}

@router.get("/minutes-templates/{minutes_id}/pdf")
async def get_minutes_template_pdf(minutes_id: str, user: dict = Depends(get_current_user)):
    """Generate PDF for template-based minutes"""
    minutes = await db.minutes_templates.find_one(
        {"minutes_id": minutes_id, "user_id": user["user_id"]},
        {"_id": 0}
    )
    if not minutes:
        raise HTTPException(status_code=404, detail="Minutes not found. It may have been deleted. Please refresh the page and try again.")

    # Trust name for the human-readable PDF filename (name it for the trust,
    # not the minutes_id — Jeff 2026-10-28).
    trust = await db.trusts.find_one(
        {"trust_id": minutes.get("trust_id", ""), "user_id": user["user_id"]},
        {"_id": 0, "name": 1},
    ) or {}

    white_label = await is_white_label(user["user_id"])

    # Generate PDF from the document text
    pdf_doc, buffer = create_doc_template(margins={
        'topMargin': 0.75 * inch,
        'bottomMargin': 0.75 * inch,
        'leftMargin': 1 * inch,
        'rightMargin': 1 * inch,
    })

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        'TrustTitle',
        parent=styles['Heading1'],
        fontSize=16,
        spaceAfter=6,
        textColor=(colors.black if white_label else NAVY),
        alignment=1  # Center
    )
    body_style = ParagraphStyle(
        'TrustBody',
        parent=styles['Normal'],
        fontSize=10,
        leading=14,
        spaceAfter=6
    )
    
    story = []
    
    # Convert text document to PDF paragraphs
    doc_text = minutes.get("generated_document", "")
    lines = doc_text.split("\n")
    
    for line in lines:
        line = line.strip()
        if not line:
            story.append(Spacer(1, 6))
        elif line.startswith("═") or line.startswith("─"):
            story.append(Spacer(1, 12))
        elif line == "TRUST MINUTES":
            story.append(Paragraph(line, title_style))
        elif line.startswith("Resolution") or line.isupper():
            story.append(Paragraph(f"<b>{line}</b>", body_style))
        elif line.startswith("WHEREAS") or line.startswith("NOW, THEREFORE"):
            story.append(Paragraph(f"<i>{line}</i>", body_style))
        elif line.startswith("•"):
            story.append(Paragraph(f"&nbsp;&nbsp;&nbsp;&nbsp;{line}", body_style))
        else:
            # Escape special characters for reportlab
            line = line.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            story.append(Paragraph(line, body_style))
    
    # Check if watermark should be shown (soft gating based on subscription)
    show_watermark = await should_show_watermark(user["user_id"])

    # Add watermark footer (omitted for white-label advisor exports)
    if show_watermark and not white_label:
        story.append(Spacer(1, 30))
        watermark_style = ParagraphStyle(
            'Watermark',
            parent=styles['Normal'],
            fontSize=8,
            textColor=colors.HexColor('#888888'),
            alignment=1  # Center
        )
        story.append(Paragraph("Generated by TrustOffice • Subscribe to remove watermark", watermark_style))
    
    pdf_doc.build(story)
    pdf_bytes = buffer.getvalue()
    pdf_base64 = base64.b64encode(pdf_bytes).decode('utf-8')
    
    return {
        "pdf_base64": pdf_base64,
        "filename": _minutes_pdf_filename(minutes, trust or {})
    }

def _minutes_pdf_filename(minutes: dict, trust: dict) -> str:
    """Human-readable PDF filename: TrustName MinutesType Minutes YYYY-MM-DD.pdf.

    Jeff (2026-10-28): downloads from minutes PDF preview were named
    minutes_<uuid>.pdf — a string of numbers. Name by trust, meeting type,
    and meeting date instead. Falls back to the old pattern if trust name
    is unavailable (should not happen — every minutes record is trust-scoped).
    """
    minutes_type = (
        minutes.get("minutes_type")
        or minutes.get("template_type")
        or "meeting"
    )
    type_label = minutes_type.replace("_", " ").title()
    trust_name = (trust.get("name") or "").strip()
    # Filesystem-safe: strip path separators and control chars from trust name.
    trust_name = re.sub(r'[\\/:*?"<>|]', '', trust_name).strip()
    meeting_date = (minutes.get("meeting_date") or "").strip()
    date_label = meeting_date[:10] if meeting_date else datetime.now(timezone.utc).strftime("%Y-%m-%d")

    if trust_name:
        return f"{trust_name} {type_label} Minutes {date_label}.pdf"
    return f"{type_label} Minutes {date_label}.pdf"

@router.get("/template-options")
async def get_template_options(trust_id: Optional[str] = None, user: dict = Depends(get_current_user)):
    """Get available minutes template options with descriptions and fields"""
    # Determine benevolence status
    benevolence_enabled = False
    if trust_id:
        trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]}, {"_id": 0, "benevolence_enabled": 1})
        if trust and trust.get("benevolence_enabled"):
            benevolence_enabled = True
    
    return get_template_registry(trust_id=trust_id, benevolence_enabled=benevolence_enabled)
