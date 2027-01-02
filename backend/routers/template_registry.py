"""
Template Registry - Centralized definition of all minutes templates,
their display metadata, form fields, and AI prompt templates.

This module is the single source of truth for what templates exist,
how they're organized, and what fields each template requires.
"""
from typing import List, Optional, Dict, Any


# ==================== CATEGORY DISPLAY ORDER ====================

CATEGORY_DISPLAY_ORDER = [
    "first_meeting",
    "quick_minutes",
    "trustee_changes",
    "property_assets",
    "financial",
    "distributions",
    "legal_governance",
    "admin",
    "benevolence",
]


# ==================== TEMPLATE REGISTRY ====================

TEMPLATE_REGISTRY: Dict[str, Dict[str, Any]] = {
    # ─── First Meeting ───────────────────────────────────────
    "initial_trustee_meeting": {
        "display_name": "Initial Trustee Meeting",
        "description": "Your trust's first organizational meeting — accept trusteeship, open bank accounts, confirm EIN, set fiscal year, adopt governance standards, and more",
        "icon": "gavel",
        "category": "first_meeting",
        "priority": True,
        "special_form": True,  # Has its own dedicated form, not generic fields
        "fields": [
            # Spec: Kit/life/brands/TrustOffice/specs/initial_trustee_meeting.json
            # Declared even though this template also has a dedicated form: the drift
            # gate compares the spec against this list, and an empty list let the
            # generator default every organisational act to True. A boolean here is the
            # trustees' recorded decision — false is an answer, absence is a gap.
            {"name": "accept_trusteeship", "label": "Whether the trustees accepted trusteeship and adopted the Declaration of Trust", "type": "boolean", "required": True,
            "help": "Record only what the trustees actually did at this meeting. Leaving a step unanswered does not mean it happened."},
            {"name": "acknowledge_fiduciary_duties", "label": "Whether the trustees acknowledged their fiduciary duties", "type": "boolean", "required": True,
            "help": "Whether the trustees acknowledged their duties on the record at this meeting. If the acknowledgment was not made, do not record it as made."},
            {"name": "authorize_ein", "label": "Whether the trustees addressed the EIN", "type": "boolean", "required": True,
            "help": "Whether the trustees addressed the EIN at this meeting \u2014 obtained, confirmed, or deferred. The record states what was decided."},
            {"name": "accept_initial_property", "label": "Whether the trustees accepted initial trust property", "type": "boolean", "required": True,
            "help": "Whether the trustees formally accepted the initial trust property at this meeting."},
            {"name": "authorize_insurance", "label": "Whether the trustees authorised insurance", "type": "boolean", "required": True,
            "help": "Whether the trustees authorised obtaining insurance. Note the authorisation, not a policy that may not yet be in force."},
            {"name": "designate_record_keeper", "label": "Whether a record keeper was designated", "type": "boolean", "required": True,
            "help": "Whether a record keeper was designated, and that one was. Books and records are a fiduciary obligation, so this is worth recording deliberately."},
            {"name": "adopt_governance_standards", "label": "Whether the trustees adopted governance standards", "type": "boolean", "required": True,
            "help": "Whether the trustees adopted governance standards at this meeting. If they deferred, record the deferral rather than the adoption."},
            {"name": "authorize_professional_services", "label": "Whether the trustees authorised retaining professionals", "type": "boolean", "required": True,
            "help": "Whether the trustees authorised retaining professionals \u2014 attorney, accountant, adviser. The authorisation is recorded; an engagement is a separate act."},
            {"name": "ratify_prior_actions", "label": "Whether prior formation actions were ratified", "type": "boolean", "required": True,
            "help": "Whether the trustees ratified actions taken before this meeting. Ratification is a decision, so only record it if it was made."},
            {"name": "fiscal_year_end", "label": "Fiscal year end adopted", "type": "select", "required": True,
             "options": ["December 31", "March 31", "June 30", "September 30"],
             "help": "The fiscal year end the trustees adopted. This governs the accounting period and the annual review, so it is a decision \u2014 not a formality."},
            {"name": "compensation_type", "label": "Trustee compensation arrangement recorded", "type": "select", "required": True,
             "options": ["none", "fixed", "percentage"],
             "help": "The compensation arrangement the trustees recorded. Choose 'none' only if they decided no compensation \u2014 that is a decision, distinct from never having addressed it."},
            {"name": "compensation_amount", "label": "Compensation amount or percentage", "type": "text", "required": False},
            {"name": "bank_name", "label": "Financial institution named, if any", "type": "text", "required": False},
            {"name": "initial_deposit", "label": "Initial deposit recorded", "type": "currency", "required": False},
            {"name": "meeting_location", "label": "Where the meeting was held", "type": "text", "required": False},
            {"name": "principal_place", "label": "Principal place of administration confirmed", "type": "text", "required": False},
        ],
        "ai_prompt_template": (
            "Generate first organizational meeting minutes for {trust_name}. "
            "The meeting was held on {meeting_date}. Trustees present: {participants}. "
            "This is the trust's first meeting after formation. Include: acceptance of trusteeship, "
            "adoption of declaration of trust, acknowledgment of fiduciary duties, "
            "authorization of bank accounts, fiscal year election, EIN confirmation, "
            "adoption of governance standards, and ratification of prior actions. "
            "Use formal WHEREAS/RESOLVED structure for each action. "
            "Additional context: {additional_context}"
        ),
    },

    # ─── Quick Minutes (AI-assisted, bullet-point input) ─────
    "annual_review": {
        "display_name": "Annual Review Meeting",
        "description": "Year-end review of the trustees' actions and the trust's full asset picture — run it once most assets are on Schedule A",
        "icon": "calendar-check",
        "category": "quick_minutes",
        "fields": [
            # Spec: Kit/life/brands/TrustOffice/specs/annual_review.json
            # Three facts are mandatory because each was previously defaulted: the fiscal
            # year (to last year), the conclusion that the year had ended, and a recited
            # four-category review scope nobody recorded. The money facts are optional on
            # purpose — gating them would force a trustee to type a figure, which is
            # exactly how a fabricated $0.00 gets entered.
            {"name": "fiscal_year", "label": "Fiscal year under review", "type": "text", "required": True,
             "placeholder": "2025",
             "help": "The year being reviewed, as the trust's own records number it. Enter the year the period covers."},
            {"name": "fiscal_year_concluded", "label": "Has the fiscal year ended?", "type": "select", "required": True,
             "options": ["yes", "no"],
             "help": "A review written before the year closes reviews a period that has not finished. If the year is still running, say so \u2014 the record will not claim the year ended."},
            {"name": "review_scope", "label": "What the trustees reviewed", "type": "textarea", "required": True,
             "placeholder": "Financial statements, Schedule A asset walk, distributions…",
             "help": "What the trustees actually reviewed, in their words. Not a checklist of categories \u2014 if they did not look at something, it should not appear here."},
            {"name": "total_assets", "label": "Total Trust Assets (Year End)", "type": "currency", "required": False},
            {"name": "total_income", "label": "Total Income", "type": "currency", "required": False},
            {"name": "total_expenses", "label": "Total Expenses", "type": "currency", "required": False},
            {"name": "total_distributions", "label": "Total Distributions", "type": "currency", "required": False},
            {"name": "investment_return", "label": "Investment Return", "type": "text", "required": False},
            {"name": "quarter_totals", "label": "Quarterly figures", "type": "list", "required": False},
            {"name": "annual_review_items", "label": "Asset walk", "type": "list", "required": False},
            {"name": "quiet_year", "label": "No recorded activity this year?", "type": "boolean", "required": False},
            {"name": "valuation_as_of_date", "label": "Valuations stated as of", "type": "date", "required": False},
            {"name": "trustees_affirm_compliance", "label": "Trustees affirm the year's actions complied with the trust instrument?", "type": "boolean", "required": False},
        ],
        "ai_prompt_template": (
            "Generate annual review meeting minutes for {trust_name} held on {meeting_date}. "
            "Trustees present: {participants}. "
            "Agenda items: {agenda_items}. "
            "Key decisions: {key_decisions}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED structure with comprehensive annual review language."
        ),
    },

    "quarterly_review": {
        "display_name": "Quarterly Review Meeting",
        "description": "Record the trustees' decisions for the quarter — TrustOffice compiles the draft from your records",
        "icon": "calendar-days",
        "category": "quick_minutes",
"fields": [
            {"name": "quarter", "label": "Quarter", "type": "select", "required": True, "options": ["Q1", "Q2", "Q3", "Q4"], "help": "The quarter this review covers; without it the document reports on Q1 regardless of the period reviewed."},
            {"name": "year", "label": "Year", "type": "text", "required": True, "help": "The calendar year of the quarter reviewed; without it the document uses the current year."},
        ],
        "ai_prompt_template": (
            "Generate quarterly review meeting minutes for {trust_name} held on {meeting_date}. "
            "Trustees present: {participants}. "
            "Agenda items: {agenda_items}. "
            "Key decisions: {key_decisions}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED structure with professional quarterly review language."
        ),
    },

    "general_meeting": {
        "display_name": "General Meeting",
        "description": "Record a general trustee meeting with multiple resolutions",
        "icon": "users",
        "category": "quick_minutes",
"fields": [
            {"name": "agenda_items", "label": "Agenda Items", "type": "textarea", "required": False, "help": "Optional: the topics before the meeting; the resolutions themselves are entered one at a time below."},
            {"name": "key_decisions", "label": "Key Decisions", "type": "list", "required": False, "help": "The resolutions the trustees actually adopted at this meeting. Leave empty only if none were adopted \u2014 the record will then say so rather than invent business."},
            {"name": "additional_notes", "label": "Additional Notes", "type": "textarea", "required": False, "help": "Optional: anything else worth keeping with the draft; it is not written into the minutes."},
        ],
        "ai_prompt_template": (
            "Generate general meeting minutes for {trust_name} held on {meeting_date}. "
            "Trustees present: {participants}. "
            "Agenda items: {agenda_items}. "
            "Key decisions: {key_decisions}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED structure with professional meeting minutes language."
        ),
    },

    # ─── Trustee Changes ──────────────────────────────────────
    "appointment_additional_trustee": {
        "display_name": "Appoint Additional Trustee",
        "description": "Appoint a new trustee to serve alongside existing trustees",
        "icon": "user-plus",
        "category": "trustee_changes",
"fields": [
            {"name": "new_trustee_name", "label": "New Trustee Name", "type": "text", "required": True, "help": "The full legal name of the person being appointed as an additional Trustee; the record cannot be generated without it."},
            {"name": "new_trustee_address", "label": "New Trustee Address", "type": "text", "required": False, "help": "Optional: the new Trustee's mailing address; it is kept with the draft but is not written into the appointment record."},
            {"name": "effective_date", "label": "Effective Date", "type": "date", "required": True, "help": "The date the appointment takes effect, as the trustees decided; it is stated in the resolution and in the acceptance exhibit."},
        ],
        "ai_prompt_template": (
            "Generate minutes for appointing an additional trustee to {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "New trustee: {new_trustee_name}. Address: {new_trustee_address}. "
            "Effective date: {effective_date}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS clauses about trust authority and RESOLVED clauses for appointment."
        ),
    },

    "appointment_successor_trustee": {
        "display_name": "Appoint Successor Trustee",
        "description": "Appoint a replacement trustee due to resignation, death, or removal",
        "icon": "user-check",
        "category": "trustee_changes",
        "fields": [
            {"name": "departing_trustee_name", "label": "Departing Trustee Name", "type": "text", "required": True,
             "help": "The trustee whose office is being filled. This is the person the vacancy is about — name them as the trust records do."},
            # Was declared as "reason" — a field no UI renders. The form collects
            # departing_reason (FormSections1.TrusteeAppointmentFields) and the
            # generator reads departing_reason, so the registry advertised a field
            # the product could never populate while the real one went undocumented
            # (drift found 2027-01-01). Options now match the form's select exactly.
            {"name": "departing_reason", "label": "Reason for Departure", "type": "select", "required": True,
             "options": ["resigned", "died", "removed", "incapacitated"],
             "option_labels": {
                 "resigned": "Resigned",
                 "died": "Died",
                 "removed": "Been Removed",
                 "incapacitated": "Became Incapacitated",
             },
             "help": (
                 "These are different events, recorded differently: a resignation is "
                 "the departing trustee's own act, a death is a fact nobody decided, and "
                 "a removal is a power exercised against a trustee. Pick the one that "
                 "actually happened — this field must start empty."
             )},
            {"name": "new_trustee_name", "label": "New Trustee Name", "type": "text", "required": True,
             "help": "The person being appointed. Legal title to trust property vests in them on appointment, so this must be their full legal name, not a placeholder."},
            {"name": "effective_date", "label": "Effective Date", "type": "date", "required": True,
             "help": "The date the appointment takes effect as the trustees decided it. This is stated in the resolution and in the acceptance exhibit."},
        ],
        "ai_prompt_template": (
            "Generate minutes for appointing a successor trustee to {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Departing trustee: {departing_trustee_name}. Reason: {reason}. "
            "New trustee: {new_trustee_name}. Effective date: {effective_date}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS clauses about trust authority and vacancy, RESOLVED clauses for appointment."
        ),
    },

    "trustee_resignation": {
        "display_name": "Trustee Departure",
        "description": (
            "Record a trustee leaving office — resignation, removal, death, or incapacity — "
            "with the basis and effective date the record needs"
        ),
        "icon": "user-minus",
        "category": "trustee_changes",
        # One entry point, four event shapes. The departure_type selection drives which
        # of these fields matter; the generator (routers/minutes.py) branches on the same
        # four values and refuses to write a record that is missing a required fact.
        "fields": [
            {
                "name": "departure_type",
                "label": "What happened",
                "type": "select",
                "required": True,
                "options": ["resignation", "removal", "death", "incapacity"],
                "option_labels": {
                    "resignation": "The trustee resigned",
                    "removal": "The trustee was removed",
                    "death": "The trustee died",
                    "incapacity": "The trustee became incapacitated",
                },
                "help": (
                    "These are recorded differently because they are different events. "
                    "A resignation is the trustee's own act; a removal is someone else "
                    "exercising a power; a death is a fact; an incapacity is a "
                    "determination. Pick the one that actually happened."
                ),
            },
            {
                "name": "departing_trustee_name",
                "label": "Trustee leaving office",
                "type": "text",
                "required": True,
                "help": "The trustee leaving office, named as the trust records do. This record is about the vacancy, so name the person it concerns.",
            },
            {
                "name": "effective_date",
                "label": "Date the change took effect",
                "type": "date",
                "required": True,
                "help": "When authority actually ended — not necessarily the day it was signed.",
            },
            {
                "name": "departure_reason",
                "label": "Stated reason",
                "type": "text",
                "required": False,
                "show_if": {"departure_type": ["resignation"]},
                "help": "The reason given by the trustee, if any. Optional — a resignation needs no reason.",
            },
            {
                "name": "removal_basis",
                "label": "Basis for removal",
                "type": "text",
                "required": False,
                "show_if": {"departure_type": ["removal"]},
                "help": "Required when recording a removal — what the departure was for.",
            },
            {
                "name": "removal_authority",
                "label": "Authority relied on",
                "type": "text",
                "required": False,
                "show_if": {"departure_type": ["removal"]},
                "help": "The trust provision or statute that permitted the removal.",
            },
            {
                "name": "decision_method",
                "label": "How the removal was decided",
                "type": "select",
                "required": False,
                "show_if": {"departure_type": ["removal"]},
                # The values the form offers (FormSections2.TrusteeResignationFields,
                # under resign-decision-method) and the generator renders
                # (generate_trustee_resignation_content, "Decision basis"). Until
                # 2027-01-01 this list named values neither one knows — a trustee
                # could not choose "at a meeting of the Trustees", and a stored
                # value such as "unanimous" would print its raw token.
                "options": ["written_consent", "meeting", "sole_trustee", "external_determination"],
                "option_labels": {
                    "written_consent": "Unanimous written consent",
                    "meeting": "At a meeting of the Trustees",
                    "sole_trustee": "By the sole remaining Trustee",
                    "external_determination": "Determined outside the Trustees (e.g. death, incapacity)",
                },
                "help": (
                    "Record how it was actually decided. Do not default it — an unrecorded "
                    "method is not the same as a unanimous one."
                ),
            },
            {
                "name": "decision_date",
                "label": "Date the decision was made",
                "type": "date",
                "required": False,
                "show_if": {"departure_type": ["removal"]},
            },
            {
                "name": "event_evidence",
                "label": "Evidence of the event",
                "type": "text",
                "required": False,
                "show_if": {"departure_type": ["death", "incapacity"]},
                "help": "Certificate of death, physician's determination, court finding — what establishes it.",
            },
            {
                "name": "incapacity_nature",
                "label": "Nature of the incapacity",
                "type": "select",
                "required": False,
                "show_if": {"departure_type": ["incapacity"]},
                "options": ["temporary", "permanent", "undetermined"],
                "help": "Determines whether the trustee's authority is suspended or ended.",
            },
            {
                "name": "remaining_trustees",
                "label": "Trustees continuing in office",
                "type": "list",
                "required": False,
                "help": "Who can act afterward. Leave empty if no trustee remains.",
            },
            {
                "name": "successor_status",
                "label": "Successor trustee",
                "type": "select",
                "required": False,
                "options": ["none", "identified", "appointed", "accepted"],
                "option_labels": {
                    "none": "No successor yet",
                    "identified": "Identified, not yet appointed",
                    "appointed": "Appointed",
                    "accepted": "Appointed and has accepted",
                },
                "help": (
                    "Where the succession stands right now. Appointing and accepting are "
                    "separate steps — record only the one that has happened."
                ),
            },
            {
                "name": "successor_name",
                "label": "Successor trustee name",
                "type": "text",
                "required": False,
                "show_if": {"successor_status": ["identified", "appointed", "accepted"]},
            },
            {
                "name": "custody_status",
                "label": "Trust property / records custody",
                "type": "select",
                "required": False,
                # The four values the form offers (resign-custody-status) and the
                # generator renders (generate_trustee_resignation_content,
                # "Access and custody"). "pending" and "not_applicable" were
                # offered here only: the form cannot send them and the generator
                # has no sentence for them.
                "options": ["transferred", "partial", "none_held", "unknown"],
                "option_labels": {
                    "transferred": "Handed over to the continuing trustee",
                    "partial": "Some items still with the departing trustee",
                    "none_held": "The departing trustee held none",
                    "unknown": "Not determined yet",
                },
                "help": (
                    "What the departing trustee held, and where it is now. Leaving it "
                    "unanswered is an honest answer — the record will say custody has not "
                    "been recorded. Choose \"Not determined yet\" only when someone has "
                    "actually looked and could not establish it."
                ),
            },
            {
                "name": "accounting_status",
                "label": "Final accounting",
                "type": "select",
                "required": False,
                # The three values the form offers (resign-accounting-status) and
                # the generator renders (generate_trustee_resignation_content,
                # "accounting_text"). "waived" and "not_required" were offered
                # here only: neither the form nor the generator knows them.
                "options": ["complete_accepted", "complete_not_accepted", "outstanding"],
                "option_labels": {
                    "complete_accepted": "Provided and accepted",
                    "complete_not_accepted": "Provided, not yet accepted",
                    "outstanding": "Still outstanding",
                },
                "help": (
                    "Leaving office does not settle this. Record only what has happened: "
                    "an accounting provided is not yet an accounting accepted. Leaving it "
                    "unanswered is an honest answer — the record will say the accounting "
                    "has not been recorded."
                ),
            },
        ],
        "ai_prompt_template": (
            "Generate minutes documenting a trustee departure from {trust_name}. "
            "Event: {departure_type}. Trustee: {departing_trustee_name}. "
            "Effective date: {effective_date}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Record only what has happened: do not assert a vote, an acceptance, or a "
            "unanimous decision unless it is stated in the record."
        ),
    },

    "trustee_compensation": {
        "display_name": "Trustee Compensation",
        "description": "Approve trustee fee arrangements and compensation",
        "icon": "wallet",
        "category": "trustee_changes",
        "fields": [
            # Spec: Kit/life/brands/TrustOffice/specs/trustee_compensation.json
            # The four states are not interchangeable. "We decided zero" and "we never
            # decided" are different facts, and a trust record may later be read as
            # evidence of the former — so the decision is its own recorded field and is
            # never inferred from an amount. The amount is text on purpose: numeric
            # coercion to 0 is the defect this spec exists to close.
            {"name": "compensation_decision", "label": "What the trustees decided about compensation", "type": "select", "required": True,
             "options": ["set", "declined", "deferred", "not_recorded"],
             "help": "What the trustees actually decided. 'Not recorded' is an honest answer; 'declined' is a decision they made. Do not let one stand in for the other."},
            {"name": "compensation_amount", "label": "Amount of compensation", "type": "text", "required": False,
             "placeholder": "Required only when the decision is set — as recorded, e.g. $5,000 or 1%"},
            {"name": "compensation_type", "label": "How the fee is measured", "type": "select", "required": False,
             "options": ["annual", "hourly", "per_meeting", "percentage"]},
            {"name": "trustee_name", "label": "Trustee whose compensation is addressed", "type": "text", "required": False},
            {"name": "all_trustees", "label": "Whether the decision applies to every serving trustee", "type": "boolean", "required": False},
            {"name": "effective_date", "label": "Date the compensation takes effect", "type": "text", "required": False},
            {"name": "compensation_basis", "label": "Basis the trustees recorded for the compensation", "type": "textarea", "required": False},
            {"name": "duties_description", "label": "Duties the compensation pays for", "type": "textarea", "required": False},
        ],
        "ai_prompt_template": (
            "Generate minutes for trustee compensation approval for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for compensation approval with proper recusal acknowledgment."
        ),
    },

    "successor_trustee_acceptance": {
        "display_name": "Successor Trustee Acceptance & Qualification",
        "description": "Record a successor trustee's formal acceptance of trusteeship and qualification to serve",
        "icon": "user-check-circle",
        "category": "trustee_changes",
        "fields": [
            {"name": "successor_trustee_name", "label": "Successor Trustee Name", "type": "text", "required": True,
            "help": "The successor being installed, named as the trust records do. Legal title vests in them on acceptance, so this must be their full legal name."},
            {"name": "qualifying_event", "label": "Qualifying Event", "type": "select", "required": True,
             "options": ["prior trustee resignation", "prior trustee death", "prior trustee removal", "incapacity of prior trustee"],
             "help": "What vacated the prior trustee's office. These are different events with different proof \u2014 pick the one that actually happened."},
            {"name": "acceptance_date", "label": "Date of Acceptance", "type": "date", "required": True,
            "help": "The date the successor accepted. Authority runs from acceptance, not from the date the vacancy opened."},
            {"name": "bonding_notes", "label": "Bonding / Qualification Notes", "type": "textarea", "required": False,
             "placeholder": "e.g., bond requirement waived per trust instrument; letters of acceptance filed"},
        ],
        "ai_prompt_template": (
            "Generate minutes recording the acceptance of trusteeship by {successor_trustee_name} for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Qualifying event: {qualifying_event}. Acceptance date: {acceptance_date}. "
            "Bonding/qualification notes: {bonding_notes}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language: WHEREAS clauses recite the succession event under the trust "
            "instrument and that {successor_trustee_name} accepts the office and qualifies to serve (including any "
            "bonding notes as recorded); RESOLVED clauses record the acceptance, the commencement of authority "
            "as of the acceptance date, and ratification of prior-trustee acts properly taken. "
            "The minutes record the process and facts of succession; they do not determine any legal right."
        ),
    },

    # ─── Property & Assets ───────────────────────────────────
    "real_estate_purchase": {
        "display_name": "Real Estate Purchase",
        "description": "Authorize acquisition of real property for the trust",
        "icon": "home",
        "category": "property_assets",
        "fields": [
            {"name": "property_address", "label": "Property Address", "type": "text", "required": True,
            "help": "The full street address of the property being acquired, as it will appear in the deed."},
            {"name": "purchase_price", "label": "Purchase Price", "type": "currency", "required": True,
            "help": "The price the trustees authorised. Record the agreed figure, not a range or an approximation."},
            {"name": "funding_source", "label": "Funding Source", "type": "text", "required": False,
             "placeholder": "e.g., Trust checking account at XYZ Bank"},
            {"name": "closing_date", "label": "Closing Date", "type": "date", "required": True,
            "help": "The scheduled closing date. If it later moves, the record still shows what was authorised at this meeting."},
        ],
        "ai_prompt_template": (
            "Generate minutes authorizing real estate purchase for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Property address: {property_address}. Purchase price: {purchase_price}. "
            "Funding source: {funding_source}. Closing date: {closing_date}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS clauses about investment prudence and RESOLVED for purchase authorization."
        ),
    },

    # Per-asset printable resolution (owner override 2026-12-08): standalone
    # one-page instrument per Schedule A asset — NOT minutes, no meeting
    # machinery. Rendered by routers/asset_resolution.py from the asset row +
    # trust record; closing language locked to RESOLUTION-TEXT-v3.md §A.
    "asset_resolution": {
        "display_name": "Per-Asset Trustee Resolution",
        "description": "One-page printable resolution documenting a single asset's acceptance into the trust and evidencing trust ownership (print → wet-ink sign)",
        "icon": "gavel",
        "category": "property_assets",
        "fields": [],
        "standalone_document": True,  # not a minutes template — no AI prompt
    },

    "acceptance_of_property": {
        "display_name": "Accept Property into Trust",
        "description": "Accept additional property into the trust corpus and update Schedule A",
        "icon": "plus-circle",
        "category": "property_assets",
"fields": [
            {"name": "grantor_name", "label": "Grantor / Creator", "type": "text", "required": True, "help": "Who offered or conveyed the property to the trust \u2014 the record states that this person 'has offered to convey' it, so it must name them rather than print a placeholder."},
            {"name": "property_description", "label": "Property Description", "type": "textarea", "required": True, "help": "What the property is (make, model, VIN, serial, account or parcel details) \u2014 the resolution and the Schedule A entry are built from this description, so it must identify the item."},
            {"name": "property_value", "label": "Approximate Value", "type": "currency", "required": True, "help": "The trust's approximate value for the property \u2014 the record must not accept property for no stated value, and the save is refused without it."},
            {"name": "conveyance_date", "label": "Date of Conveyance", "type": "date", "required": True, "help": "The date title to the property passed to the trust \u2014 this is the effective date of the Schedule A amendment, so give the recorded date, not today's."},
            {"name": "property_identifier", "label": "Identifier", "type": "text", "required": False, "help": "The VIN, serial number or account number that distinguishes this item from similar property, if one exists."},
            {"name": "property_location", "label": "Location / Institution", "type": "text", "required": False, "help": "Where the property is kept or which institution holds it, if that is known and relevant to identifying it."},
            {"name": "schedule_a_category", "label": "Schedule A Category", "type": "select", "required": False, "options": ["real_property", "tangible_personal_property", "intangible_personal_property"], "help": "Which part of Schedule A the property belongs under \u2014 confirm it rather than accept the form's default, because property filed under the wrong category is hard to find later."},
            {"name": "add_to_schedule_a", "label": "Add to Schedule A", "type": "boolean", "required": False, "help": "Whether the trustees are adding this property to Schedule A now \u2014 the record should only say Schedule A is amended if this is chosen."},
            {"name": "appraiser_name", "label": "Appraiser", "type": "text", "required": False, "help": "Who appraised the property, if a professional appraisal was obtained \u2014 the record only names an appraiser when one actually appraised it."},
        ],
        "ai_prompt_template": (
            "Generate minutes for acceptance of property into {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for property acceptance and Schedule A update."
        ),
    },

    "disposition_of_asset": {
        "display_name": "Dispose / Sell Asset",
        "description": "Record the sale, transfer, or removal of an asset from Schedule A",
        "icon": "minus-circle",
        "category": "property_assets",
"fields": [
            {"name": "disposition_asset_description", "label": "Asset Being Disposed Of", "type": "textarea", "required": True, "help": "A description of the specific trust asset being disposed of, as recorded on Schedule A \u2014 the resolution approves disposing of this identified property, so it must name the asset."},
            {"name": "disposition_reason", "label": "Type of Disposition", "type": "select", "required": True, "options": ["sale", "transfer", "donation", "destruction", "other"], "help": "What kind of disposition this is \u2014 the resolution's clauses differ by type (a sale states a negotiated price; a destruction states a loss), so it must be the trustees' actual decision and not a default of 'sale'."},
            {"name": "disposition_date", "label": "Date of Disposition", "type": "date", "required": True, "help": "The date the disposition takes effect \u2014 the record amends Schedule A to remove the property effective this date, so give the recorded date."},
            {"name": "disposition_value", "label": "Sale Price / Value", "type": "currency", "required": False, "help": "The price or value agreed for the disposition, if one applies \u2014 a sale states a negotiated price and a donation a fair market value; a genuine blank is recorded as not recorded rather than as zero."},
            {"name": "disposition_recipient", "label": "Recipient / Purchaser", "type": "text", "required": False, "help": "Who is receiving or buying the asset, when there is one \u2014 the record states to whom the property is being transferred or sold, so name the party if a transfer or sale is being made."},
            {"name": "disposition_notes", "label": "Additional Notes", "type": "textarea", "required": False, "help": "Any further details the trustees want recorded about this disposition \u2014 they are quoted as the trustees' own notes, so include only what the trustees actually said."},
            {"name": "article_ref_asset_disposition", "label": "Indenture Article Granting Disposition Authority", "type": "text", "required": False, "help": "The article of the trust instrument that gives the trustees power to dispose of trust property, if the trustees want it cited \u2014 the record should name an article only when someone confirmed it in the instrument."},
        ],
        "ai_prompt_template": (
            "Generate minutes for asset disposition from {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for disposition and Schedule A update."
        ),
    },

    "business_interest_acquisition": {
        "display_name": "Business Interest Acquisition",
        "description": "Authorize purchase of LLC, partnership, or corporate interest",
        "icon": "building-2",
        "category": "property_assets",
"fields": [
            {"name": "entity_name", "label": "Entity Name", "type": "text", "required": True, "help": "The exact legal name of the entity whose interest the trust is acquiring \u2014 the resolution authorises buying into this named entity, so a placeholder authorises buying into nothing."},
            {"name": "entity_type", "label": "Entity Type", "type": "text", "required": True, "help": "The legal form of the entity (LLC, limited partnership, corporation, etc.) \u2014 it identifies what kind of interest is being bought, so state what the entity actually is."},
            {"name": "ownership_percentage", "label": "Ownership Percentage", "type": "text", "required": True, "help": "How large an ownership interest the trust is acquiring, as a percentage \u2014 the resolution authorises acquiring this specific interest, so it must be stated."},
            {"name": "purchase_price", "label": "Purchase Price", "type": "currency", "required": True, "help": "The price the trust will pay for the interest \u2014 the resolution authorises paying this amount, so it must be the agreed figure."},
            {"name": "purpose", "label": "Purpose of the Investment", "type": "textarea", "required": True, "help": "Why the trustees are making this investment, in their own words \u2014 the record states what the investment is expected to provide, so this must be the trustees' actual reason."},
            {"name": "due_diligence", "label": "Due Diligence Performed", "type": "textarea", "required": True, "help": "What review of the entity the trustees actually completed (financial, legal, governing documents) \u2014 the record states this as a completed fact, so describe only what was truly done."},
        ],
        "ai_prompt_template": (
            "Generate minutes for business interest acquisition by {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for acquisition authorization."
        ),
    },

    "real_estate_lease": {
        "display_name": "Real Estate Lease",
        "description": "Authorize leasing of trust real property to third parties",
        "icon": "key",
        "category": "property_assets",
"fields": [
            {"name": "property_address", "label": "Property Address", "type": "text", "required": True, "help": "The address of the trust property being leased, as it identifies the property on the lease."},
            {"name": "tenant_name", "label": "Tenant Name", "type": "text", "required": True, "help": "The person or entity the trustees are authorizing the trust to lease the property to."},
            {"name": "lease_term", "label": "Lease Term", "type": "text", "required": True, "help": "How long the lease runs, as agreed (for example '2 years'); the authorization is for this term only."},
            {"name": "monthly_rent", "label": "Monthly Rent", "type": "text", "required": True, "help": "The rent the tenant is to pay each month, as agreed in the lease terms."},
            {"name": "security_deposit", "label": "Security Deposit", "type": "text", "required": True, "help": "The security deposit required under the lease as agreed; write 'none' if the lease requires no deposit."},
            {"name": "permitted_use", "label": "Permitted Use", "type": "text", "required": True, "help": "The use of the property the lease permits, as agreed with the tenant."},
        ],
        "ai_prompt_template": (
            "Generate minutes authorizing real estate lease for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for lease authorization."
        ),
    },

    # ─── Conveyance Documents ────────────────────────────────
    "bill_of_sale": {
        "display_name": "Bill of Sale (Vehicle/Equipment)",
        "description": "Generate a bill of sale transferring tangible personal property to the trust",
        "icon": "file-text",
        "category": "property_assets",
        "fields": [
            {"name": "grantor_name", "label": "Grantor/Seller Name", "type": "text", "required": True,
            "help": "The person selling or transferring the property to the trust, named as the trust records do."},
            {"name": "property_description", "label": "Property Description", "type": "textarea", "required": True,
            "help": "Identify the property specifically enough to be enforceable \u2014 make, model, serial number, or equivalent. A bill of sale for 'furniture' conveys very little."},
            {"name": "property_identifier", "label": "Identifier (VIN, Serial #, etc.)", "type": "text", "required": False},
            {"name": "property_location", "label": "Property Location", "type": "text", "required": False},
            {"name": "property_value", "label": "Sale Price / Approximate Value", "type": "currency", "required": False},
            {"name": "conveyance_date", "label": "Date of Sale/Transfer", "type": "date", "required": True,
            "help": "The date of sale or transfer \u2014 when title passes, not when the paper was signed."},
            {"name": "add_to_schedule_a", "label": "Auto-add to Schedule A", "type": "boolean", "required": False},
            {"name": "schedule_a_category", "label": "Schedule A Category", "type": "select", "required": False,
             "options": ["personal_property", "real_property", "other_property"]},
        ],
        "ai_prompt_template": (
            "Generate a bill of sale for transfer of tangible personal property to {trust_name}. "
            "The meeting was held on {meeting_date}. Trustees present: {participants}. "
            "Grantor: {grantor_name}. Property: {property_description}. Identifier: {property_identifier}. "
            "Value: {property_value}. Date: {conveyance_date}. Trustee: {trustee_name}. EIN: {ein}. "
            "Include conveyance language, consideration statement, 'as-is' clause, and notary acknowledgment block "
            "for {state_code}. Output formal bill of sale document text."
        ),
    },
    "assignment_of_personal_property": {
        "display_name": "Assignment of Personal Property (Art/Jewelry/Collectibles)",
        "description": "Assign artwork, antiques, jewelry, or collectibles to the trust",
        "icon": "gem",
        "category": "property_assets",
        "fields": [
            {"name": "grantor_name", "label": "Grantor/Assignor Name", "type": "text", "required": True,
            "help": "The person assigning the property, named as the trust records do. Legal title moves from them to the trust, so this must be their full legal name."},
            {"name": "property_description", "label": "Property Description", "type": "textarea", "required": True,
            "help": "Identify the item specifically enough for a third party to know what was assigned \u2014 'one 1998 Rolex Submariner, serial X' rather than 'watch'. Vague descriptions defeat the assignment."},
            {"name": "property_identifier", "label": "Identifier (Serial #, Provenance Ref, etc.)", "type": "text", "required": False},
            {"name": "property_location", "label": "Property Location", "type": "text", "required": False},
            {"name": "property_value", "label": "Appraised Value", "type": "currency", "required": False},
            {"name": "appraiser_name", "label": "Appraiser Name (if appraised)", "type": "text", "required": False},
            {"name": "conveyance_date", "label": "Date of Assignment", "type": "date", "required": True,
            "help": "The date the assignment takes effect. This is the date title passes, not necessarily the date it was signed."},
            {"name": "add_to_schedule_a", "label": "Auto-add to Schedule A", "type": "boolean", "required": False},
            {"name": "schedule_a_category", "label": "Schedule A Category", "type": "select", "required": False,
             "options": ["personal_property", "real_property", "other_property"]},
        ],
        "ai_prompt_template": (
            "Generate an assignment of personal property for transfer of artwork, jewelry, or collectibles to {trust_name}. "
            "The meeting was held on {meeting_date}. Trustees present: {participants}. "
            "Grantor: {grantor_name}. Property: {property_description}. Appraised value: {property_value}. "
            "Appraiser: {appraiser_name}. Date: {conveyance_date}. Trustee: {trustee_name}. EIN: {ein}. "
            "Include assignment and conveyance language, consideration statement, warranty of title, "
            "and notary acknowledgment block for {state_code}. Output formal assignment document text."
        ),
    },
    "general_assignment": {
        "display_name": "General Assignment (Intangible Assets)",
        "description": "Assign intangible assets (notes, IP, business interests, digital assets) to the trust",
        "icon": "briefcase",
        "category": "property_assets",
        "fields": [
            {"name": "grantor_name", "label": "Grantor/Assignor Name", "type": "text", "required": True,
            "help": "The person assigning the asset, named as the trust records do. Legal title moves from them to the trust."},
            {"name": "property_description", "label": "Asset Description", "type": "textarea", "required": True,
            "help": "Identify the asset specifically \u2014 note or contract number, IP registration, entity name and interest held, or the wallet/account for digital assets. Intangible assets are only assigned if they are identifiable."},
            {"name": "property_identifier", "label": "Identifier (Account #, Patent #, etc.)", "type": "text", "required": False},
            {"name": "property_value", "label": "Approximate Value", "type": "currency", "required": False},
            {"name": "conveyance_date", "label": "Date of Assignment", "type": "date", "required": True,
            "help": "The date the assignment takes effect \u2014 when title passes, not when it was signed."},
            {"name": "add_to_schedule_a", "label": "Auto-add to Schedule A", "type": "boolean", "required": False},
            {"name": "schedule_a_category", "label": "Schedule A Category", "type": "select", "required": False,
             "options": ["personal_property", "real_property", "other_property"]},
        ],
        "ai_prompt_template": (
            "Generate a general assignment of intangible assets to {trust_name}. "
            "The meeting was held on {meeting_date}. Trustees present: {participants}. "
            "Grantor: {grantor_name}. Asset: {property_description}. Identifier: {property_identifier}. "
            "Value: {property_value}. Date: {conveyance_date}. Trustee: {trustee_name}. EIN: {ein}. "
            "Include general assignment language, consideration statement, warranty of title, "
            "and notary acknowledgment block for {state_code}. Output formal general assignment document text."
        ),
    },

    # ─── Financial ────────────────────────────────────────────
    "bank_account_authorization": {
        "display_name": "Open Bank Account",
        "description": "Authorize opening a bank or investment account for the trust",
        "icon": "landmark",
        "category": "financial",
        "fields": [
            {"name": "bank_name", "label": "Bank Name", "type": "text", "required": True,
             "help": "The institution where the account will be opened. It is printed in the "
                     "resolution and is the line the bank acts on, so it must be the name as the "
                     "institution holds it, not a nickname."},
            {"name": "account_type", "label": "Account Type", "type": "select", "required": True,
             "options": ["checking", "savings", "investment"],
             "help": "The kind of account. This appears in the resolution and in the account's "
                     "description; choose the type the bank will actually open."},
            {"name": "initial_deposit", "label": "Initial Deposit", "type": "currency", "required": False,
             "help": "Optional. The amount funding the account when it opens. If you leave it "
                     "blank the resolution states that no initial deposit is recorded, rather "
                     "than showing a placeholder."},
            {"name": "authorized_signers", "label": "Authorized Signers", "type": "trusteelist", "required": True,
             "help": "The trustees who may sign on this account. This is taken as a snapshot: a "
                     "trustee you remove here is not re-added from the trust's current trustee "
                     "list, so check the list before generating."},
            {"name": "purpose", "label": "Purpose of the Account", "type": "text", "required": False,
             "help": "Optional. Why the trust needs this account, in your own words. It is "
                     "recorded in the resolution. Leave it blank and the resolution says no purpose "
                     "was recorded rather than inventing one."},
            {"name": "signature_requirement", "label": "Signature Requirement", "type": "select",
             "required": False, "options": ["any_one", "any_two", "threshold"],
             "help": "How many trustees must sign on this account. Leave it blank if the bank will "
                     "set this separately; the resolution will say the authority is not recorded."},
            {"name": "signature_threshold", "label": "Threshold Amount", "type": "currency", "required": False,
             "help": "Only used when the requirement above is 'threshold'. The amount one trustee "
                     "may sign for before a second signature is needed. Defaults to $10,000.00 if "
                     "you choose 'threshold' and leave this blank."},
            {"name": "decision_method", "label": "How Adopted", "type": "select", "required": False,
             "options": ["unanimous", "majority", "unanimous_written_consent"],
             "help": "How the trustees adopted this resolution. It is recorded as the vote. If you "
                     "leave it blank the resolution states it does not record how it was adopted."},
            {"name": "effective_date", "label": "Effective Date", "type": "date", "required": False,
             "help": "Optional. When the authorization takes effect. Leave it blank and the "
                     "resolution states no effective date was recorded."},
        ],
        "ai_prompt_template": (
            "Generate minutes authorizing a bank account for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Bank name: {bank_name}. Account type: {account_type}. "
            "Initial deposit: {initial_deposit}. Authorized signers: {authorized_signers}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for banking authorization with signature powers."
        ),
    },

    "investment_policy": {
        "display_name": "Investment Policy",
        "description": "Adopt, amend, or review the trust's investment policy statement",
        "icon": "trending-up",
        "category": "financial",
"fields": [
            {"name": "policy_type", "label": "Action", "type": "select", "required": True, "options": ["adopt", "amend", "review"], "help": "Whether the trustees are adopting a new investment policy, amending the existing one, or reviewing and reaffirming it."},
            {"name": "risk_tolerance", "label": "Risk tolerance", "type": "select", "required": True, "options": ["conservative", "moderate", "moderately_aggressive", "aggressive"], "help": "The level of investment risk the trustees are willing to accept for this trust."},
            {"name": "asset_allocation", "label": "Target asset allocation", "type": "list", "required": False, "item_fields": [
                {"name": "asset_class", "label": "Asset class", "type": "text", "required": True},
                {"name": "percentage", "label": "Target percentage", "type": "number", "required": True},
            ], "help": "The target mix by asset class; the generator prints one line per row."},
            {"name": "investment_restrictions", "label": "Investment restrictions", "type": "list", "required": False, "item_fields": [
                {"name": "restriction", "label": "Restriction", "type": "text", "required": True},
            ], "help": "Any investments the trustees have decided to exclude or limit."},
            {"name": "review_frequency", "label": "Review frequency", "type": "select", "required": False, "options": ["annually", "semi-annually", "quarterly"], "help": "How often the trustees will revisit this policy."},
        ],
        "ai_prompt_template": (
            "Generate minutes for investment policy adoption/amendment for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for investment policy with prudence standards."
        ),
    },

    "loan_authorization": {
        "display_name": "Loan Authorization",
        "description": "Authorize the trust to make or receive a loan",
        "icon": "banknote",
        "category": "financial",
        # Spec: Kit/life/brands/TrustOffice/specs/loan_authorization.json
        # Every field here is gated by minutes._SPEC_GATES. loan_direction is not
        # cosmetic: it decides which counterparty is named and which resolution
        # renders. term_months and interest_rate are text on purpose — a numeric
        # field with a default is exactly how the 60-month fabrication entered.
        "fields": [
            {"name": "loan_direction", "label": "Loan Direction", "type": "select", "required": True,
             "options": ["making", "receiving"],
             "help": "Whether the trust is lending its own funds or borrowing."},
            {"name": "borrower_name", "label": "Borrower Name", "type": "text", "required": False,
             "conditional_on": "loan_direction == 'making'"},
            {"name": "lender_name", "label": "Lender Name", "type": "text", "required": False,
             "conditional_on": "loan_direction == 'receiving'"},
            {"name": "loan_amount", "label": "Principal Amount", "type": "currency", "required": True,
            "help": "The principal the trustees authorised \u2014 the figure approved, not an estimate of what may be drawn."},
            {"name": "interest_rate", "label": "Interest Rate", "type": "text", "required": True,
             "placeholder": "e.g., AFR, 4.5% fixed, prime + 1",
             "help": "The rate authorised and the basis for it. Below-market lending carries tax consequences, so the recorded rate shows the terms were set deliberately."},
            {"name": "term_months", "label": "Term (Months)", "type": "text", "required": True,
             "placeholder": "e.g., 24",
             "help": "How long the loan is authorised to run, stated in months."},
            {"name": "loan_purpose", "label": "Purpose Of The Loan", "type": "textarea", "required": True,
            "help": "What the loan is for, in the trustees' words. This is the recorded basis for the authorisation."},
            {"name": "collateral_description", "label": "Collateral Securing The Loan", "type": "textarea", "required": False,
             "help": "Leave blank if the loan is unsecured. The record will state that no collateral was recorded rather than inventing terms."},
        ],
        "ai_prompt_template": (
            "Generate the record of a loan authorization by {trust_name}. "
            "Meeting date: {meeting_date}. Trustees acting: {participants}. "
            "Loan direction: {loan_direction}. Borrower: {borrower_name}. Lender: {lender_name}. "
            "Principal amount: {loan_amount}. Interest rate: {interest_rate}. "
            "Term: {term_months} months. Purpose: {loan_purpose}. "
            "Collateral recorded: {collateral_description}. "
            "Additional context: {additional_context}. "
            "Record the facts given. Do not state a vote or an effective date that was not recorded. "
            "Name only the counterparty the recorded direction requires. Do not assert that the loan "
            "serves a legitimate purpose, that the terms are fair, that adequate security exists, or "
            "that the loan will not impair the trust unless those findings are in the facts above. "
            "Do not assert that funds moved or that a note was executed."
        ),
    },

    "insurance_authorization": {
        "display_name": "Insurance Authorization",
        "description": "Approve trust insurance policies and coverage",
        "icon": "shield-check",
        "category": "financial",
        "fields": [
            # This template declared no fields either, so nothing described what
            # the generator requires and the drift gate had nothing to check.
            # The form in FormSections2.js (InsuranceFields) collects these.
            {"name": "policy_action", "label": "Policy Action", "type": "select", "required": True,
             "options": ["obtain", "renew", "modify", "cancel"],
             "help": "What the trustees resolved to do. Never defaulted — an untouched "
                     "dropdown was silently read as 'obtain new policy'."},
            {"name": "insurance_type", "label": "Insurance Type", "type": "select", "required": True,
             "options": ["property", "liability", "life", "health", "umbrella", "professional", "other"],
             "help": "What coverage the resolution concerns. Never defaulted — an untouched "
                     "dropdown was silently read as 'property and casualty'."},
            {"name": "insurer_name", "label": "Insurance Company", "type": "text", "required": False,
             "help": "The insurer named in the resolution; absent is stated, never bracketed."},
            {"name": "coverage_amount", "label": "Coverage Amount", "type": "currency", "required": False,
             "help": "Parsed once from whatever the trustee types. An absent figure is stated, never $0.00."},
            {"name": "premium_amount", "label": "Annual Premium", "type": "currency", "required": False,
             "help": "The premium the resolution authorizes. Absent means the record authorizes no payment."},
            {"name": "policy_number", "label": "Policy Number", "type": "text", "required": False,
             "help": "Existing policy reference; printed only when recorded."},
            {"name": "coverage_description", "label": "Coverage Description", "type": "textarea", "required": False,
             "help": "What the trustees recorded as covered. Previously replaced by an invented "
                     "'Standard coverage for Trust assets and operations' when blank."},
        ],
        "ai_prompt_template": (
            "Generate minutes for insurance authorization for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for insurance coverage authorization."
        ),
    },

    # ─── Distributions ───────────────────────────────────────
    "distribution_to_beneficiaries": {
        "display_name": "Distribution to Beneficiaries",
        "description": "Authorize a distribution of trust funds to beneficiaries",
        "icon": "dollar-sign",
        "category": "distributions",
        # Spec: Kit/life/brands/TrustOffice/specs/distribution_to_beneficiaries.json
        "fields": [
            {"name": "distribution_total", "label": "Total Distribution Amount", "type": "currency", "required": True,
             "help": "The total you are authorizing. It must reconcile to the allocation schedule below; if the two "
                     "do not match, the record states the difference rather than averaging them."},
            {"name": "distribution_items", "label": "Allocation Schedule", "type": "allocation_list", "required": True,
             "help": "Who receives what. Name every recipient — the record cannot be generated from unnamed "
                     "amounts, because a distribution record that does not say who was paid proves nothing."},
            {"name": "distribution_date", "label": "Payment Due By", "type": "date", "required": True,
             "help": "The date by which payment is authorized. The record authorizes the payment; it does not "
                     "state that money has moved, and this date is not proof that it did."},
            {"name": "distribution_purpose", "label": "Why This Distribution, In This Amount", "type": "textarea", "required": True,
             "help": "Reciting the trust's distribution standard shows the standard exists. This records that you applied it."},
            {"name": "funding_source", "label": "Source of Funds", "type": "text", "required": True,
             "placeholder": "e.g., Trust checking account at First National Bank",
             "help": "Which account or asset the money comes from. Naming it is what lets a successor trustee or "
                     "a court trace the distribution later."},
            {"name": "available_balance_at", "label": "Available Balance Confirmed On", "type": "date", "required": True,
             "help": "The date you last confirmed the trust actually holds this money. Recorded because a balance "
                     "that was never checked is the most common way a trust over-distributes."},
            {"name": "post_distribution_solvent", "label": "Trust Can Meet Remaining Obligations After This Distribution", "type": "boolean", "required": True,
             "help": "Answer honestly. If you record that the trust cannot meet its remaining obligations, the "
                     "record states that finding prominently — it is never hidden or softened. Answering 'no' "
                     "does not block the distribution; it documents your determination."},
            {"name": "recipient_is_payee", "label": "Is The Beneficiary Receiving The Funds Directly", "type": "select", "required": True,
             "options": ["yes — paid directly to the beneficiary", "no — paid to an authorized representative"],
             "help": "Whether the money goes to the beneficiary or to someone acting for them. If you choose an "
                     "authorized representative, name them and the basis of their authority below."},
            {"name": "payee_name", "label": "Who Receives The Funds", "type": "text", "required": False,
             "conditional_on": "recipient_is_payee == 'no — paid to an authorized representative'",
             "help": "Required when the beneficiary is not paid directly. Without a name the record will not "
                     "generate — it will not print a placeholder in a document you might sign."},
            {"name": "payee_authority", "label": "Basis Of That Authority", "type": "text", "required": False,
             "conditional_on": "recipient_is_payee == 'no — paid to an authorized representative'",
             "help": "For example a power of attorney, guardianship, or court order. The record will not assert "
                     "that someone is authorized to receive funds unless you record the basis here."},
            {"name": "distribution_characterization", "label": "Charged To (Fiduciary Accounting)", "type": "select", "required": True,
             "options": ["income", "principal", "both", "return_of_corpus"],
             "help": "Whether the distribution is charged to trust income or principal. This is a fiduciary "
                     "accounting question and is separate from how it is taxed — the record keeps the two apart."},
            {"name": "tax_status", "label": "Tax Treatment Status", "type": "select", "required": True,
             "options": ["provisional — to be determined at tax closeout", "final — determined for the tax year"],
             "help": "Whether the tax character is settled yet. 'Provisional' is a legitimate answer and the "
                     "record will say so — it will not imply the tax treatment was finalized."},
            {"name": "conflict_determination", "label": "Any Trustee With A Personal Interest", "type": "select", "required": True,
             "options": ["none declared", "declared — see notes"],
             "help": "Whether any trustee has a personal interest in this distribution. If you record a declared "
                     "interest, note the details in the additional notes — the record will not point to notes "
                     "that do not exist."},
            # Spec distribution_to_beneficiaries.json marks decision_method mandatory (tier A,
            # 'Must render truthfully or not at all. Never default'). Collected here so the
            # completeness gate can require it; a value is never assumed (defect H10).
            {"name": "decision_method", "label": "How The Decision Was Made", "type": "select", "required": True,
             "options": ["unanimous_written_consent", "majority_vote_at_meeting", "unanimous_vote_at_meeting", "sole_trustee"],
             "help": "How this decision was actually reached. The record states exactly what you select — it never "
                     "assumes a unanimous written consent that no trustee gave."},
        ],
        "ai_prompt_template": (
            "Generate the record of a distribution of trust funds to beneficiaries of {trust_name}. "
            "Decision date: {meeting_date}. Decision method: {decision_method}. Trustees acting: {participants}. "
            "Total amount: {distribution_total}. Allocation schedule: {distribution_items}. "
            "Payment due by: {distribution_date}. "
            "Findings supporting this distribution: {distribution_purpose}. "
            "Source of funds: {funding_source}. Available balance confirmed as of: {available_balance_at}. "
            "Trustee confirms the trust can meet remaining obligations: {post_distribution_solvent}. "
            "Paid directly to beneficiary: {recipient_is_payee}. Authorized payee: {payee_name}, authority: {payee_authority}. "
            "Fiduciary accounting charge: {distribution_characterization}. Tax treatment: {tax_status}. "
            "Conflict declaration: {conflict_determination}. Additional context: {additional_context}. "
            "Record the facts given. Do not state a vote or an effective date that was not recorded. "
            "Do not assert that payment was made or received. Keep fiduciary accounting treatment separate "
            "from tax treatment and state that the accounting character does not by itself establish tax treatment. "
            "Reconcile the allocation amounts to the authorized total and state any difference explicitly."
        ),
    },

    "hems_distribution": {
        "display_name": "HEMS Distribution",
        "description": "Health, Education, Maintenance, Support distribution with standard compliance",
        "icon": "heart-pulse",
        "category": "distributions",
        # Spec: Kit/life/brands/TrustOffice/specs/hems_distribution.json
        # hems_category is gated, not defaulted: the prong is the trustees'
        # determination and the HEMS standard turns on which one they applied.
        "fields": [
            {"name": "beneficiary_name", "label": "Beneficiary Name", "type": "text", "required": True,
             "help": "The beneficiary receiving this distribution, by name. The record names them in every "
                     "recital and in the resolution itself, so this cannot be left blank."},
            {"name": "hems_category", "label": "HEMS Category", "type": "select", "required": True,
             "options": ["health", "education", "maintenance", "support"],
             "help": "The prong the trustees applied. This is a determination, not a default."},
            {"name": "distribution_amount", "label": "Distribution Amount", "type": "currency", "required": True,
             "help": "The amount the trustees approved, as a positive number. Enter 0 only if they "
                     "actually approved a zero amount; the record distinguishes a recorded zero from "
                     "a blank. A negative amount is refused."},
            {"name": "specific_purpose", "label": "The Specific Need This Meets", "type": "textarea", "required": True,
             "help": "Ties the amount to an identified need. Reciting the HEMS standard is not a purpose."},
            {"name": "supporting_documentation", "label": "Documentation Reviewed", "type": "list", "required": False,
             "help": "Leave blank if none was reviewed. The record will say so rather than invent a list."},
            {"name": "recurring", "label": "Recurring Distribution", "type": "boolean", "required": True,
             "help": "Answer explicitly: no means one-time. An unanswered recurrence leaves the record ambiguous."},
            {"name": "recurring_frequency", "label": "Frequency", "type": "select", "required": False,
             "options": ["monthly", "quarterly", "semi-annually", "annually"],
             "conditional_on": "recurring == true"},
        ],
        "ai_prompt_template": (
            "Generate the record of a HEMS distribution from {trust_name}. "
            "Meeting date: {meeting_date}. Trustees acting: {participants}. "
            "Beneficiary: {beneficiary_name}. HEMS category applied: {hems_category}. "
            "Amount: {distribution_amount}. Specific need: {specific_purpose}. "
            "Documentation reviewed: {supporting_documentation}. "
            "Recurring: {recurring}. Frequency: {recurring_frequency}. "
            "Additional context: {additional_context}. "
            "Record the facts given. State which HEMS prong the trustees applied and why the recorded "
            "need falls within it; do not default the prong. Do not state a vote or an effective date "
            "that was not recorded. Do not assert that a solvency declaration was satisfied unless one "
            "was recorded. Do not assert that the distribution was paid or received. Reference the HEMS "
            "standard as the standard the trustees applied \u2014 the minutes record the trustees' process "
            "and do not determine a beneficiary's legal rights."
        ),
    },

    "beneficiary_loan": {
        "display_name": "Loan to Beneficiary",
        "description": "Authorize an intra-family loan to a beneficiary",
        "icon": "hand-coins",
        "category": "distributions",
        # Spec: Kit/life/brands/TrustOffice/specs/beneficiary_loan.json
        "fields": [
            {"name": "beneficiary_name", "label": "Beneficiary Name", "type": "text", "required": True,
            "help": "The beneficiary receiving the loan, named as the trust records do. A loan to a beneficiary is a related-party transaction, so identity matters."},
            {"name": "loan_amount", "label": "Loan Amount", "type": "currency", "required": True,
            "help": "The principal actually advanced. Enter the figure agreed \u2014 not an estimate."},
            {"name": "interest_rate", "label": "Interest Rate", "type": "text", "required": True,
             "placeholder": "e.g., AFR, 4.5% fixed",
             "help": "The rate the trustees set, and the basis for it. A below-market rate to a beneficiary can carry imputed-income consequences; recording the rate shows the decision was considered."},
            {"name": "term_months", "label": "Term (Months)", "type": "text", "required": True,
             "placeholder": "e.g., 24",
             "help": "How long the loan runs before it is due. State it in months."},
            {"name": "repayment_terms", "label": "Repayment Terms", "type": "select", "required": True,
             "options": ["monthly installments", "quarterly installments", "annual installments",
                         "balloon payment", "interest only"],
             "help": "A schedule is a term the trustees set. No option is pre-selected."},
            {"name": "loan_purpose", "label": "Purpose Of The Loan", "type": "textarea", "required": True,
            "help": "What the money is for, in the trustees' words. This is what the record will rely on if the loan is later questioned."},
            {"name": "collateral_description", "label": "Collateral Securing The Loan", "type": "textarea", "required": False,
             "help": "Leave blank if unsecured. The record will state that no collateral was recorded rather than characterizing the security position."},
        ],
        "ai_prompt_template": (
            "Generate the record of an intra-family loan to a beneficiary of {trust_name}. "
            "Meeting date: {meeting_date}. Trustees acting: {participants}. "
            "Beneficiary: {beneficiary_name}. Principal: {loan_amount}. "
            "Interest rate: {interest_rate}. Term: {term_months} months. "
            "Repayment terms: {repayment_terms}. Purpose: {loan_purpose}. "
            "Collateral recorded: {collateral_description}. "
            "Additional context: {additional_context}. "
            "Record the facts given. Do not state a vote or an effective date that was not recorded. "
            "Do not assert that the loan serves a legitimate purpose, that the terms are fair, that the "
            "beneficiary can repay, or that the loan will not impair the trust unless recorded. Do not "
            "assert that the loan is arm's-length or is not a disguised gift \u2014 that is a tax conclusion, "
            "not a trustees' finding \u2014 and do not assert that the indenture permits loans unless the "
            "provision is cited. Do not assert that funds moved or that a note was executed."
        ),
    },

    "beneficiary_receipt_release": {
        "display_name": "Beneficiary Receipt & Release",
        "description": "Record a beneficiary's written acknowledgment of a distribution received",
        "icon": "file-check",
        "category": "distributions",
        "fields": [
            {"name": "beneficiary_name", "label": "Beneficiary Name", "type": "text", "required": True,
            "help": "The beneficiary who received the distribution. This is their acknowledgment, so it must be their name."},
            {"name": "distribution_amount", "label": "Amount Received", "type": "currency", "required": True,
            "help": "The amount actually received, as it appears on the payment record or valuation."},
            {"name": "distribution_date", "label": "Date of Distribution", "type": "date", "required": True,
            "help": "The date the beneficiary received it \u2014 not the date this acknowledgment was signed."},
            {"name": "distribution_form", "label": "Form of Distribution", "type": "select", "required": True,
             "options": ["check", "ACH transfer", "wire", "in-kind asset"],
             "help": "How it was delivered. Cash and in-kind are valued differently, so pick the one that actually happened."},
            {"name": "release_scope", "label": "Scope of Acknowledgment", "type": "textarea", "required": False,
             "placeholder": "e.g., acknowledges receipt of the distribution described; no general release of trustee claims"},
        ],
        "ai_prompt_template": (
            "Generate minutes recording the beneficiary receipt acknowledgment for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Beneficiary: {beneficiary_name}. Amount: {distribution_amount}. "
            "Distribution date: {distribution_date}. Form: {distribution_form}. "
            "Scope acknowledged: {release_scope}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language: WHEREAS clauses recite the distribution made under the trust's "
            "distribution process and that the beneficiary acknowledges receipt of the stated property; RESOLVED "
            "clauses record the acknowledgment for the trust's permanent records and direct its filing with the "
            "trust's books. Keep the scope exactly as entered — the acknowledgment records receipt, and the "
            "minutes do not determine any legal right or release beyond the scope stated."
        ),
    },

    # ─── Legal & Governance ──────────────────────────────────
    "trust_amendment": {
        "display_name": "Trust Amendment",
        "description": "Record an amendment to the trust instrument and where the authority to make it comes from",
        "icon": "file-edit",
        "category": "legal_governance",
        # Spec: Kit/life/brands/TrustOffice/specs/trust_amendment.json
        # This record documents an amendment made under a recorded source of
        # authority. Trustees hold no inherent power to amend a trust (UTC § 602(a);
        # 20 Pa.C.S. § 7752; Restatement (Second) of Trusts § 331(1)), so the
        # source of the authority to amend is the fact the record exists to
        # establish and it is never defaulted: a record without it refuses to
        # generate. Until 2026-12-31 this entry declared no fields, and the
        # generator printed a best-interest finding, a unanimous vote, an
        # effective date of "immediately upon execution", bracket placeholders and
        # a recital that the trust instrument "grants the power to amend" — none of
        # which any field recorded. The record never states that the trustees
        # resolved to amend the trust.
        "fields": [
            {"name": "amendment_authority_source", "label": "Where the Power to Make This Change Comes From", "type": "textarea", "required": True,
             "help": "Trustees cannot change a trust on their own. Write who holds the power to make this change and where that power is written down, for example: 'The settlor kept the right to amend — Article 7 of the trust agreement dated March 4, 2019', 'Court order dated June 2, 2026', or the law that allows it. Name the document and the section. This cannot be left blank: a record that does not say where the power comes from will not be generated."},
            {"name": "amendment_type", "label": "Kind of Change", "type": "select", "options": ["addition", "deletion", "modification", "restatement", "revocation_of_provision", "other"], "required": True,
             "help": "What sort of change this is: adding something new, taking something away, changing the wording, rewriting a whole section, or cancelling a provision. Choose what the document that makes the change says it is."},
            {"name": "article_section", "label": "Article or Section Being Changed", "type": "text", "required": True,
             "help": "Which part of the trust document is changing, for example 'Article IV, Section 4.2'. Copy the reference exactly as it appears in the document."},
            {"name": "current_provision", "label": "What the Section Says Now", "type": "textarea", "required": True,
             "help": "Paste the exact words of the section as they read today, before the change."},
            {"name": "amended_provision", "label": "What the Section Will Say After the Change", "type": "textarea", "required": True,
             "help": "Paste the exact words of the section as they will read after the change, from the signed or proposed amendment."},
            {"name": "effective_date", "label": "When the Change Takes Effect", "type": "date", "required": True,
             "help": "The date the change takes effect, as written in the amendment. If the amendment says it takes effect on an event instead of a date, write what it says, for example 'on the settlor's signature'. If the document does not say, leave this blank: the record will state that the date was not recorded. It will never assume 'immediately'."},
            {"name": "reason", "label": "Reasons Written Down for the Change", "type": "textarea", "required": True,
             "help": "Why the change is being made, in the words of whoever made it, for example from the amendment's own opening statements or the settlor's signed note. If nothing was written down, leave this blank and the record will say so. Do not write that the change is in anyone's 'best interest': this record does not make that finding."},
            {"name": "settlor_consent_recorded", "label": "Is the Written Consent or Signature of the Person With the Power on File", "type": "boolean", "required": False,
             "help": "Is the signed consent of the person who holds the power to make this change (usually the settlor) on file for this amendment? Answer yes if it is and no if it is not. If you do not know, leave it and the record will say this was not recorded. It will never assume consent."},
            {"name": "vote", "label": "Vote on Recording This Amendment", "type": "text", "required": False,
             "help": "How the trustees voted to record this amendment, if a vote was taken, for example 'approved 2-0'. Leave blank if no vote was recorded; the record will say so rather than assume everyone agreed."},
        ],
        "ai_prompt_template": (
            "Record an amendment to the trust instrument for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees acting: {participants}. "
            "Additional context: {additional_context}. "
            "State where the authority to make this amendment comes from, exactly as it is "
            "written down (the settlor's reserved power, a trust provision, a court order or a "
            "statute). Record the kind of amendment, the article or section, the current text, the "
            "amended text and the effective date, each only as recorded. Do not write that the "
            "trustees resolved or agreed to amend the trust, do not write that the amendment is in "
            "anyone's best interest, do not state a unanimous vote, do not set an effective date of "
            "'immediately', and do not use square-bracket placeholders."
        ),
    },

    "conflict_of_interest": {
        "display_name": "Conflict of Interest Disclosure",
        "description": "Record a trustee's disclosed conflict of interest and what the trustees decided about it",
        "icon": "scale",
        "category": "legal_governance",
        # Spec: Kit/life/brands/TrustOffice/specs/conflict_of_interest.json
        # This record documents a disclosed conflict and the process the trustees
        # followed. It does not waive a conflict, authorise a conflicted trustee to
        # vote, or cure a self-dealing transaction; co-trustee approval does not
        # cure a breach of the duty of loyalty. Until 2026-12-31 this entry declared
        # no fields and the generator printed "The conflict is hereby WAIVED, and
        # the Trustee is authorized to participate in deliberations and voting"
        # unless a checkbox had been explicitly unticked.
        "fields": [
            {"name": "trustee_name", "label": "Trustee With the Conflict", "type": "text", "required": True,
             "help": "The name of the trustee who has the personal interest and made the disclosure. The record names this trustee as the one whose interest and participation are recorded, so it cannot be left blank."},
            {"name": "conflict_type", "label": "Nature of the Interest", "type": "select", "options": ["financial_interest", "family_relationship", "business_relationship", "gift", "other"], "required": True,
             "help": "What kind of interest the trustee has: a money or ownership interest, a family relationship, a business relationship, a gift, or something else. The record does not guess this for you; choose the one the trustees discussed."},
            {"name": "description", "label": "Description of the Interest", "type": "textarea", "required": True,
             "help": "In plain words, what the trustee's interest actually is. For example: the trustee owns the company that would be hired. Write what was disclosed, not a conclusion about whether it is allowed."},
            {"name": "related_matter", "label": "Matter or Transaction the Interest Relates To", "type": "textarea", "required": True,
             "help": "The specific decision or transaction the interest touches, such as the purchase being considered or the contract being approved. This tells everyone which matter the disclosure is about."},
            {"name": "disclosure_date", "label": "Date of Disclosure", "type": "date", "required": True,
             "help": "The date the trustee told the other trustees about the interest. The record only states this date; it does not say the disclosure was or was not proper."},
            {"name": "disinterested_trustees_determination", "label": "What the Trustees Without the Interest Decided", "type": "textarea", "required": True,
             "help": "What the trustees who do not have the interest decided about how to proceed, in their own words, for example 'defer the decision to January and obtain two competing quotes'. Write what they decided. Do not write a conclusion such as 'waived', 'approved' or 'in the best interests of the trust': this record does not make legal conclusions."},
            {"name": "conflicted_trustee_withdrew", "label": "Did the Trustee With the Conflict Withdraw From the Discussion", "type": "boolean", "required": True,
             "help": "Did the trustee with the conflict leave the room, or stay out of the discussion, while the other trustees talked it over? Answer yes if they withdrew and no if they stayed for the discussion. Do not guess: if you are not sure, find out before writing this record."},
            {"name": "conflicted_trustee_abstained", "label": "Did the Trustee With the Conflict Abstain From the Vote", "type": "boolean", "required": True,
             "help": "Did the trustee with the conflict stay out of the vote on this matter? Answer yes if they did not vote, and no if they voted. This must be answered either way: a record that does not say whether the conflicted trustee voted cannot be signed."},
            {"name": "conflicted_trustee_excluded_from_quorum", "label": "Was the Trustee With the Conflict Left Out of the Quorum Count", "type": "boolean", "required": False,
             "help": "Was the trustee with the conflict left out of the count of trustees needed to make the decision valid? Answer yes or no. If nobody noted this down, leave it blank and the record will say it was not recorded."},
            {"name": "conditions", "label": "Conditions Attached to the Decision", "type": "textarea", "required": False,
             "help": "Any limits the trustees attached to their decision, such as allowing the trustee with the conflict to answer questions but not vote. If the trustees did not record any conditions, leave this blank and the record will say none were recorded. If they agreed there are no conditions, type 'no conditions' and the record will say that they said so."},
            {"name": "reasoning", "label": "Reasons the Trustees Gave", "type": "textarea", "required": False,
             "help": "Why the trustees reached their decision, in their own words. The record will not say the decision was in the trust's best interests unless the trustees actually said so and it is written here."},
            {"name": "deliberation_note", "label": "What the Other Trustees Considered", "type": "textarea", "required": False,
             "help": "What the trustees without the conflict looked at or discussed before deciding, if that was noted. Leave blank if it was not; the record will not claim a discussion took place."},
            {"name": "vote", "label": "Vote on This Matter", "type": "text", "required": False,
             "help": "How the trustees voted on this matter, if a vote was taken, for example 'approved 2-0'. Leave blank if no vote was recorded; the record will say so rather than assume everyone agreed."},
            {"name": "authority_basis", "label": "Trust Provision Relied On, if Any", "type": "textarea", "required": False,
             "help": "If the trust document itself allows this kind of arrangement, write the provision that does, for example 'Article 7.3'. Leave blank if you are not relying on one; the record will say none was recorded and will not assume a provision exists."},
        ],
        "ai_prompt_template": (
            "Record a trustee's disclosed conflict of interest for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees acting: {participants}. "
            "Additional context: {additional_context}. "
            "Recite the disclosure and the date it was made. Record the disinterested trustees' "
            "determination in their own words, and whether the conflicted trustee withdrew from "
            "deliberation, abstained from the vote and was excluded from the quorum, each only as "
            "recorded. Do not state that the conflict is waived, cleared, cured or resolved, do not "
            "authorise the conflicted trustee to deliberate or vote, do not state a vote or a "
            "best-interest finding unless recorded, and do not certify compliance with any duty."
        ),
    },

    "emergency_ratification": {
        "display_name": "Emergency Action Ratification",
        "description": "Ratify trustee actions taken during an emergency",
        "icon": "alert-triangle",
        "category": "legal_governance",
"fields": [
            {"name": "action_date", "label": "Date of Emergency Action", "type": "date", "required": True, "help": "The date the trustee took the action without a meeting; the trustees are ratifying what was done on that date."},
            {"name": "emergency_type", "label": "Type of Emergency", "type": "text", "required": True, "help": "What kind of emergency arose, as the trustees described it."},
            {"name": "trustee_acting", "label": "Trustee Acting", "type": "text", "required": True, "help": "The trustee who took the action being ratified, by name."},
            {"name": "actions_taken", "label": "Actions Taken", "type": "textarea", "required": True, "help": "What the trustee actually did, one action per line; only the actions listed here are ratified."},
            {"name": "cost_incurred", "label": "Cost Incurred", "type": "text", "required": True, "help": "What the actions cost as it was recorded; write 'none' if the trustees recorded that nothing was spent."},
            {"name": "outcome", "label": "Outcome", "type": "textarea", "required": True, "help": "What resulted from the actions, as the trustees recorded it \u2014 not an assessment of whether it went well."},
        ],
        "ai_prompt_template": (
            "Generate minutes for emergency action ratification for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language describing the emergency, actions taken, and ratification."
        ),
    },

    "trustee_indemnification_release": {
        "display_name": "Trustee Indemnification & Release",
        "description": "Document the trust's indemnification of a trustee and the scope of any release after a matter closes",
        "icon": "shield",
        "category": "legal_governance",
        "fields": [
            {"name": "affected_trustee_name", "label": "Trustee Name", "type": "text", "required": True,
            "help": "The trustee being indemnified or released, named as the trust records do."},
            {"name": "matter_summary", "label": "Matter Summary", "type": "textarea", "required": True,
             "placeholder": "e.g., third-party claim regarding property repairs; matter concluded without finding of breach",
             "help": "The matter the indemnification or release covers, stated plainly. Scope is everything here \u2014 an indemnity for an unspecified matter indemnifies almost anything."},
            {"name": "indemnification_scope", "label": "Indemnification Scope", "type": "textarea", "required": False,
             "placeholder": "e.g., reasonable costs and expenses actually incurred, per the trust instrument's indemnification provision"},
            {"name": "release_scope", "label": "Release Scope", "type": "textarea", "required": False,
             "placeholder": "e.g., release limited to the matters described above; no release regarding future acts"},
        ],
        "ai_prompt_template": (
            "Generate minutes recording trustee indemnification and release for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Trustee: {affected_trustee_name}. Matter: {matter_summary}. "
            "Indemnification scope: {indemnification_scope}. Release scope: {release_scope}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language: WHEREAS clauses recite the matter, its conclusion, and the trust "
            "instrument's indemnification provision; RESOLVED clauses record indemnification limited to the scope "
            "as entered and any release limited to the matters described, and direct the resolution be filed with "
            "the trust's books. Keep both scopes exactly as entered; the trustee's own interest requires recusal "
            "acknowledgment, and the minutes record the trustees' process — they do not determine any legal right."
        ),
    },

    "power_of_attorney": {
        "display_name": "Power of Attorney",
        "description": "Grant limited power of attorney to a trustee or agent",
        "icon": "stamp",
        "category": "legal_governance",
"fields": [
            {"name": "agent_name", "label": "Agent Name", "type": "text", "required": True, "help": "The person or entity the trustees are appointing as their agent; the delegation names no one until this is entered."},
            {"name": "powers_granted", "label": "Powers Granted", "type": "textarea", "required": True, "help": "Each power being delegated, one per line; only the powers listed here are granted, and the delegation cannot be written without at least one."},
            {"name": "scope", "label": "Scope of Authority", "type": "select", "required": False, "options": ["limited", "special", "general"], "help": "How the trustees characterize the breadth of the authority, if they characterized it; the powers listed above are what is actually granted."},
            {"name": "expiration", "label": "Expiration", "type": "text", "required": False, "help": "When the delegation ends, if the trustees set an end; leave blank if they did not, and the record will say so instead of inventing a term."},
            {"name": "purpose", "label": "Purpose", "type": "text", "required": False, "help": "The purpose of the delegation, if the trustees stated one; it limits what the agent may do under it."},
        ],
        "ai_prompt_template": (
            "Generate minutes for power of attorney authorization for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for POA scope, limitations, and duration."
        ),
    },

    "trust_termination": {
        "display_name": "Trust Termination",
        "description": "Document trust dissolution and final distribution",
        "icon": "file-x",
        "category": "legal_governance",
        "fields": [
            # This template declared NO fields, so nothing described what the
            # generator required and the drift gate had nothing to check while
            # the generator defaulted four facts — including a distribution
            # scheme and a statement that no outstanding obligations existed.
            # The form in MinutesTemplateFormPage.js collects these.
            {"name": "termination_date", "label": "Termination Date", "type": "date", "required": True,
             "help": "The date the resolution terminates the trust. Never defaulted — the old "
                     "generator rendered '[Date]' into the effective-date clause."},
            {"name": "termination_reason", "label": "Reason for Termination", "type": "textarea", "required": True,
             "help": "The reason as the trustees record it. Never defaulted — the old generator "
                     "asserted 'the Trust has accomplished its purposes' when the field was blank."},
            {"name": "distribution_plan", "label": "Distribution Plan", "type": "textarea", "required": True,
             "help": "How the remaining property is distributed. Never defaulted — the old "
                     "generator supplied a pro rata scheme the trustees never chose."},
            {"name": "outstanding_obligations", "label": "Outstanding Obligations", "type": "textarea", "required": True,
             "help": "Required so the record carries a recorded answer. The old generator "
                     "defaulted to 'None known at this time' — an affirmative claim that no debts exist."},
            {"name": "final_accounting_date", "label": "Final Accounting Due", "type": "text", "required": False,
             "help": "Date, period or condition as recorded. Never defaulted — the old generator "
                     "imposed 'within 60 days'."},
        ],
        "ai_prompt_template": (
            "Generate minutes for trust termination of {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for termination, final distribution, and winding down."
        ),
    },

    "change_of_situs": {
        "display_name": "Change Trust Situs",
        "description": "Change the jurisdiction and principal place of administration",
        "icon": "map-pin",
        "category": "legal_governance",
"fields": [
            {"name": "current_situs", "label": "Current Situs", "type": "text", "required": True, "help": "The state or jurisdiction where the trust currently has its principal place of administration \u2014 the record states the situs is being changed from this place, so it must be the trust's actual current situs."},
            {"name": "new_situs", "label": "New Situs", "type": "text", "required": True, "help": "The state or jurisdiction the trust's situs is being moved to \u2014 every operative clause of the record names this jurisdiction, so it must be stated."},
            {"name": "effective_date", "label": "Effective Date", "type": "date", "required": True, "help": "The date the change of situs takes effect \u2014 the resolution states the trust is administered under the new jurisdiction's laws from this date, so give the recorded date."},
            {"name": "reasons", "label": "Reasons for the Change", "type": "list", "required": True, "help": "Each reason the trustees are changing the situs, in their own words \u2014 the record lists them one by one, so they must be the trustees' actual reasons and not generic examples."},
        ],
        "ai_prompt_template": (
            "Generate minutes for change of situs for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for jurisdiction change with governing law update."
        ),
    },

    # ─── Admin ───────────────────────────────────────────────
    "fiscal_year_election": {
        "display_name": "Fiscal Year Election",
        "description": "Document the trust's fiscal year choice for tax purposes",
        "icon": "calendar-range",
        "category": "admin",
"fields": [
            {"name": "fiscal_year_end", "label": "Fiscal Year End", "type": "text", "required": True, "help": "The fiscal year ending the trustees actually chose (for example December 31); the resolution adopts this date, so it cannot be left to a default."},
            {"name": "election_type", "label": "Election Type", "type": "select", "required": True, "options": ["initial", "change", "reaffirmation"], "help": "Whether this is the trust's first fiscal-year choice, a change to the year already chosen, or a reaffirmation of the existing one."},
            {"name": "effective_year", "label": "First Tax Year", "type": "text", "required": True, "help": "The first tax year the chosen fiscal year end applies to."},
            {"name": "reason", "label": "Reason for Election", "type": "textarea", "required": True, "help": "The trustees' own stated reason for choosing this fiscal year, reproduced as they recorded it."},
        ],
        "ai_prompt_template": (
            "Generate minutes for fiscal year election for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for fiscal year election with tax purpose reference."
        ),
    },

    "tax_filing_authorization": {
        "display_name": "Tax Filing Authorization",
        "description": "Authorize preparation and filing of trust tax returns",
        "icon": "receipt",
        "category": "admin",
"fields": [
            {"name": "tax_year", "label": "Tax Year", "type": "text", "required": True, "help": "The tax year the returns cover; without it the document prints the placeholder [Year] as the year being filed."},
            {"name": "preparer_name", "label": "Tax Preparer/CPA", "type": "text", "required": True, "help": "The person or firm the trustees authorize to prepare the returns; without it the document names [Tax Preparer/CPA] as the preparer."},
            {"name": "returns_to_file", "label": "Returns to File", "type": "textarea", "required": False, "help": "Each return to be filed, one per line; leave blank only if the trustees are authorizing Form 1041 alone."},
            {"name": "filing_deadline", "label": "Filing Deadline", "type": "text", "required": False, "help": "The date the returns are due; leave blank only if the deadline is April 15."},
            {"name": "extension_authorized", "label": "Extension Authorized if Needed", "type": "boolean", "required": False, "help": "Whether the trustees authorized filing an extension if more time is needed; leave unticked if they did not."},
        ],
        "ai_prompt_template": (
            "Generate minutes for tax filing authorization for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for authorization of tax preparer and filing."
        ),
    },

    "designation_of_beneficiaries": {
        "display_name": "Designate Beneficiaries",
        "description": "Establish or amend beneficiary designations and units of beneficial interest",
        "icon": "users-round",
        "category": "admin",
"fields": [
            {"name": "beneficiaries", "label": "Beneficiaries", "type": "list", "required": True, "item_fields": [
                {"name": "name", "label": "Beneficiary name", "type": "text", "required": True},
                {"name": "relationship", "label": "Relationship to the grantor", "type": "text", "required": False},
                {"name": "units", "label": "Units of beneficial interest", "type": "number", "required": False},
                {"name": "percentage", "label": "Beneficial interest (%)", "type": "number", "required": False},
            ], "help": "Each person or entity who receives a beneficial interest, with their units or percentage. The generator reads this list row by row and refuses a designation that names nobody."},
            {"name": "designation_type", "label": "Designation type", "type": "select", "required": False, "options": ["initial", "amendment", "restatement"], "help": "Whether this establishes the first designation, amends the current one, or restates it in full."},
            {"name": "total_units", "label": "Total units outstanding", "type": "number", "required": False, "help": "The total units of beneficial interest the trust is divided into; leave blank to use 100."},
        ],
        "ai_prompt_template": (
            "Generate minutes for beneficiary designation for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for designation with units of beneficial interest."
        ),
    },

    "grantor_trust_election": {
        "display_name": "Grantor Trust / Entity Election",
        "description": "Record the trustees' adoption of a tax-election position for the trust (e.g., check-the-box or an S-corp election for a held entity)",
        "icon": "file-signature",
        "category": "admin",
        "fields": [
            {"name": "election_type", "label": "Election Type", "type": "select", "required": True,
             "options": ["grantor trust position (Rev. Rul. 85-13 framework)", "check-the-box entity classification (Form 8832)", "S-corporation election for a held entity (Form 2553)"],
             "help": "Which position the trustees adopted. These carry different filing obligations and are not interchangeable \u2014 pick the one actually adopted, with its authority."},
            {"name": "related_entity", "label": "Related Entity (if any)", "type": "text", "required": False,
             "placeholder": "e.g., ABC Holdings LLC, wholly owned by the trust"},
            {"name": "election_reason", "label": "Reason for Election", "type": "textarea", "required": True,
            "help": "Why the trustees adopted this position, in their words. This is the record that shows the election was considered rather than defaulted."},
            {"name": "tax_advisor", "label": "Tax Advisor / Preparer", "type": "text", "required": False},
        ],
        "ai_prompt_template": (
            "Generate minutes recording the trustees' adoption of a tax election for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Election type: {election_type}. Related entity: {related_entity}. "
            "Reason: {election_reason}. Tax advisor: {tax_advisor}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language: WHEREAS clauses recite the trustees' duty to administer the "
            "trust's tax affairs and that the election was reviewed with the trust's tax advisor ({tax_advisor}); "
            "RESOLVED clauses record the trustees' adoption of the stated election position, authorize signature "
            "and filing of the associated form by the designated officer or preparer, and direct retention of the "
            "election records with the trust's tax files. Frame everything as the trustees' recorded "
            "administrative adoption of a tax position developed with their tax advisor — the minutes record the "
            "process; they do not determine the trust's tax treatment, and no tax advice is given in the minutes."
        ),
    },

    "beneficiary_request_denial": {
        "display_name": "Beneficiary Request Denial",
        "description": "Record a trustee decision denying a beneficiary's request, with the provision applied and grounds stated",
        "icon": "x-circle",
        "category": "distributions",
        # Spec: Kit/life/brands/TrustOffice/specs/beneficiary_request_denial.json
        # A denial is a resolution, not minutes — it is generated standalone and
        # never wrapped in the meeting shell.
        "fields": [
            {"name": "beneficiary_name", "label": "Who Made The Request", "type": "text", "required": True,
             "help": "The beneficiary who asked. A denial that does not name them cannot be tied to the request "
                     "it answers."},
            {"name": "request_type", "label": "Request Type", "type": "select", "required": False,
             "options": ["distribution", "loan", "early_distribution", "special_request", "other"],
             "help": "A label for your own filing. It does not replace their own words below — the record answers "
                     "what they actually asked, not the category you put it in."},
            {"name": "request_amount", "label": "Amount Requested", "type": "currency", "required": False,
             "help": "Leave blank if no specific figure was asked for. A blank stays blank — the record will never "
                     "say they requested $0.00."},
            {"name": "request_date", "label": "Date The Request Was Received", "type": "date", "required": False,
             "help": "When the request reached you. Useful because a denial should show it was decided after the "
                     "request, not before it."},
            {"name": "request_as_stated", "label": "What They Asked For, In Their Own Words", "type": "textarea", "required": True,
             "help": "Quote the beneficiary. A paraphrase is how a record ends up answering something they never asked."},
            {"name": "trust_provision_applied", "label": "The Trust Provision Applied, And How It Applies", "type": "textarea", "required": True,
             "help": "Name the section and say why it governs this request. A denial that names no standard is an assertion of authority with nothing behind it."},
            {"name": "information_reviewed", "label": "What Information Was Relied On", "type": "textarea", "required": True,
             "help": "Replaces the assertion that the trustees 'carefully reviewed' the request with the substance of the review."},
            {"name": "opportunity_to_supplement", "label": "Was The Beneficiary Given A Chance To Supply More Information", "type": "select", "required": False,
             "options": ["yes — the beneficiary was asked and given an opportunity to respond", "no — the record does not show the beneficiary was asked"],
             "help": "Denying for lack of information you never asked for is a recognised failure of the duty to "
                     "inquire. Recording this is what separates an informed denial from one decided on an "
                     "incomplete file."},
            {"name": "supplement_note", "label": "What Was Asked For, And What Came Back", "type": "textarea", "required": False,
             "help": "What you asked the beneficiary for and how they responded. This is the evidence that you "
                     "inquired before refusing."},
            {"name": "denial_reasons", "label": "Grounds For Denial", "type": "list", "required": True,
             "help": "In your own words. The record will not generate without grounds, and will never invent one."},
            {"name": "scope_of_denial", "label": "What Exactly Is Being Denied", "type": "select", "required": False,
             "options": ["entire_request", "amount_only", "part_with_alternative"],
             "help": "Without this the record reads as a refusal of everything asked, which is how a trustee denies more than they decided to."},
            {"name": "alternative_offered", "label": "Any Alternative Offered", "type": "textarea", "required": False,
             "help": "Something you offered instead — a smaller amount, a later date, a different asset. If you "
                     "record the scope as a partial denial with an alternative, this must be filled in or the "
                     "record will flag the gap."},
            {"name": "decision_date", "label": "Date Of The Decision", "type": "date", "required": True,
             "help": "The date the trustees actually decided. The record states this date; it no longer invents an "
                     "'effective immediately upon adoption'."},
            {"name": "decision_method", "label": "How The Decision Was Made", "type": "select", "required": False,
             "options": ["unanimous_written_consent", "majority_vote_at_meeting", "unanimous_vote_at_meeting", "sole_trustee"],
             "help": "How the decision was actually reached. The record states only what you select — it never "
                     "prints 'Vote: Unanimous approval' on a denial a single trustee decided."},
            {"name": "notice_status", "label": "Notice To The Beneficiary", "type": "select", "required": True,
             "options": ["notice given — date recorded in the record", "notice prepared, not yet given", "not yet prepared"],
             "help": "Whether the beneficiary has been told. A decision they were never told about is not an "
                     "operative denial. If you select 'notice given', record the date below and it will print; "
                     "leave it blank and the record says the date is not recorded."},
            {"name": "notice_date", "label": "Date Notice Was Given", "type": "date", "required": False,
             "help": "Fill this in only if notice has actually gone to the beneficiary. It is what makes the "
                     "'notice given — date recorded in the record' option true."},
        ],
        "ai_prompt_template": (
            "Record a trustee decision denying a request made by a beneficiary of {trust_name}. "
            "Beneficiary: {beneficiary_name}. Request received: {request_date}. "
            "The request, in the beneficiary's own words: {request_as_stated}. "
            "The trust provision applied and how it applies: {trust_provision_applied}. "
            "Information relied upon: {information_reviewed}. "
            "Whether the beneficiary was given an opportunity to supply more information: {opportunity_to_supplement}. {supplement_note} "
            "Grounds for denial, as stated by the trustees: {denial_reasons}. "
            "Scope of the denial (whole request, amount only, or part): {scope_of_denial}. "
            "Alternative offered, if any: {alternative_offered}. "
            "Decision date: {decision_date}. Decision method: {decision_method}. "
            "Trustees deciding: {participants}. Notice status: {notice_status}. "
            "Additional context: {additional_context}. "
            "State only what is recorded here. Do NOT state a vote, an effective date, or a decision method that was not recorded. "
            "Do NOT invent, default, or generalise a reason for denial — if no grounds are given, name the gap and stop. "
            "Do NOT assert that the trustees reviewed carefully, acted in good faith, or were impartial; record what they relied on instead. "
            "Do NOT state that the decision is final or that the beneficiary has no right of review. "
            "Do NOT include meeting furniture — no opening statement, adjournment, quorum or location. "
            "This record documents the decision and its grounds; it does not determine what review the beneficiary may seek."
        ),
    },

    "beneficiary_distribution_notice": {
        "display_name": "Beneficiary Distribution Notice",
        "description": "Notify a beneficiary of an approved distribution with formal documentation",
        "icon": "mail",
        "category": "distributions",
        "fields": [
            {"name": "beneficiary_name", "label": "Beneficiary Name", "type": "text", "required": True,
             "placeholder": "Jane Smith",
             "help": "The person who will receive the money. Use their full name as the trust records it — "
                     "this document is addressed to them and may be the only notice they get."},
            {"name": "distribution_amount", "label": "Distribution Amount", "type": "text", "required": True,
             "placeholder": "$15,000",
             "help": "The exact amount to be paid, as recorded. It is reproduced character for character, so "
                     "an instalment ('$500 per month') or a formula ('one-half of the January dividend') is "
                     "recorded as you typed it rather than converted to a single figure."},
            {"name": "distribution_purpose", "label": "Purpose", "type": "textarea", "required": True,
             "placeholder": "Education expenses for fall semester tuition",
             "help": "What the distribution is for. This is the beneficiary's clearest evidence of what the "
                     "trustees approved, and it is the fact a later review will test the payment against."},
            {"name": "distribution_date", "label": "Distribution Date", "type": "text", "required": False,
             "placeholder": "YYYY-MM-DD",
             "help": "When you expect to pay, if that is settled. A date, or words like 'within 30 days' — it "
                     "is reproduced as recorded. Leave blank if no timing is set: the notice will say no date "
                     "was recorded rather than assert one."},
            {"name": "trustee_name", "label": "Trustee Name", "type": "text", "required": False,
             "placeholder": "Your name",
             "help": "The trustee giving this notice. It appears as the sender on a document the beneficiary "
                     "may rely on, so name the individual rather than leaving it to the trustees at large."},
        ],
        "ai_prompt_template": (
            "Generate a formal beneficiary distribution notice for {trust_name}. "
            "Trustees present: {participants}. "
            "Beneficiary: {beneficiary_name}. Amount: {distribution_amount}. "
            "Purpose: {distribution_purpose}. Date: {distribution_date}. "
            "Trustee: {trustee_name}. Meeting date: {meeting_date}. "
            "Additional context: {additional_context}. "
            "This is a formal NOTICE OF INTENDED DISTRIBUTION to the beneficiary. Write in the "
            "prospective tense: the distribution has not yet been made. Include the trust name, the "
            "amount, and the purpose as recorded. Do NOT state that the distribution has been made or "
            "paid, that it was approved or authorised, or that it satisfies the trust's distribution "
            "standards or the trustees' fiduciary duty — the notice records an intention, and the "
            "record does not contain those findings. Do not state that the notice has been sent, "
            "delivered or received. If a fact is marked not recorded, say it is not recorded rather "
            "than supplying one. Format as a formal letter."
        ),
    },

    "beneficiary_periodic_notice": {
        "display_name": "Beneficiary Periodic Notice",
        "description": "Write the periodic notice to your beneficiaries as a letter, and record it against the compliance deadline",
        "icon": "mail-check",
        "category": "distributions",
        "fields": [
            {"name": "notice_date", "label": "Notice Date", "type": "date", "required": False,
             "placeholder": "YYYY-MM-DD",
             "help": "The date the trustee signs and sends it. Left blank, the letter says no "
                     "date was recorded rather than stamping today's date."},
            {"name": "trustee_name", "label": "Trustee Signing", "type": "text", "required": True,
             "placeholder": "Defaults to the trustees on the trust",
             "help": "The trustee who gives this notice. The letter carries one signature block, "
                     "for this name only — not every trustee on the trust."},
            {"name": "trustee_contact", "label": "Where Questions and Objections Go", "type": "text", "required": True,
             "placeholder": "Email, phone, or mailing address",
             "help": "The letter invites beneficiaries to write with questions or objections. "
                     "Without an address there is nowhere to write, so the record refuses."},
            {"name": "additional_context", "label": "Additional Information", "type": "textarea", "required": False,
             "placeholder": "Anything else the trustee wants the beneficiaries to receive",
             "help": "Printed as the trustee's own paragraph, under 'Additional Information'."},
        ],
        # The interval is not a form field: the trustee does not type their own
        # compliance deadline, and an unrecorded state is stated as unrecorded.
        "ai_prompt_template": (
            "Write a letter from the trustee to the beneficiaries of {trust_name}, giving the "
            "periodic notice. Notice date: {notice_date}. Trustee signing: {trustee_name}. "
            "Where questions go: {trustee_contact}. Additional information: {additional_context}. "
            "State the interval the trust's record holds. Do not say the notice satisfies any "
            "legal requirement, do not say it was provided in accordance with any law or "
            "instrument, do not say the Trustee is required to give notice, do not state what a "
            "beneficiary is entitled to, and do not call the letter fiduciary — those are "
            "conclusions for someone other than the template. Do not say it has been sent. "
            "Format as a formal letter."
        ),
    },
    "evaluate_distribution": {
        "display_name": "Evaluate Distribution Request",
        "description": "Structure the facts the trustees should consider when evaluating a distribution request — a record-keeping aid, not legal advice",
        "icon": "scale",
        "category": "distributions",
        "fields": [
            {"name": "beneficiary_name", "label": "Beneficiary Name", "type": "text", "required": True,
             "placeholder": "John Smith Jr.",
             "help": "The beneficiary who made the request, named as the trust records do."},
            {"name": "requested_amount", "label": "Requested Amount", "type": "text", "required": True,
             "placeholder": "$50,000",
             "help": "The amount requested, as the beneficiary stated it. Enter what they asked for, not what the trustees decided to give."},
            {"name": "request_purpose", "label": "Purpose", "type": "textarea", "required": False,
             "placeholder": "Fall semester tuition"},
            {"name": "hems_category", "label": "HEMS Category", "type": "select", "required": True,
             "options": ["health", "education", "maintenance", "support", "other"],
             "placeholder": "education",
             "help": "The prong this request is measured against. Gated, not defaulted: "
                     "an unrecorded category is never resolved to one."},
            {"name": "beneficiary_financial_situation", "label": "Beneficiary Financial Situation", "type": "textarea", "required": False,
             "placeholder": "Annual income, savings, other assets"},
            {"name": "beneficiary_other_resources", "label": "Other Resources", "type": "text", "required": False,
             "placeholder": "Scholarships, parental support"},
            {"name": "past_distributions_note", "label": "Past Distributions Notes", "type": "textarea", "required": False,
             "placeholder": "Previous distributions for equity reference"},
        ],
        "ai_prompt_template": (
            "Summarize for the trustees' evaluation record a distribution request before {trust_name}. "
            "The meeting was held on {meeting_date}. Trustees present: {participants}. "
            "Beneficiary: {beneficiary_name}. Requested amount: {requested_amount}. "
            "Purpose: {request_purpose}. HEMS category: {hems_category}. "
            "Beneficiary financial situation: {beneficiary_financial_situation}. "
            "Other resources: {beneficiary_other_resources}. "
            "Past distributions: {past_distributions_note}. "
            "Additional context: {additional_context}."
        ),
    },

    # ─── Benevolence ─────────────────────────────────────────
    "benevolence_approval": {
        "display_name": "Benevolence Assistance",
        "description": "Approve and document a benevolence grant for charitable assistance",
        "icon": "heart-handshake",
        "category": "benevolence",
        "requires_benevolence": True,
        "fields": [
            # This template declared no fields at all, so the registry could not
            # describe what the generator requires and the drift gate could not
            # check it. The form in MinutesTemplateFormPage.js collects these;
            # this is the same set, declared where the contract can see it.
            {"name": "beneficiary_name", "label": "Beneficiary Name", "type": "text", "required": True,
             "help": "Who receives the assistance. Required: a grant to nobody is not a grant."},
            {"name": "beneficiary_type", "label": "Beneficiary Type", "type": "select", "required": False,
             "options": ["individual", "family", "organization"],
             "help": "Never defaulted — an unrecorded type is not an individual."},
            {"name": "benevolence_purpose", "label": "Purpose Category", "type": "select", "required": False,
             "options": ["medical", "housing", "education", "food_necessities", "utilities",
                         "transportation", "emergency", "spiritual", "assistance"],
             "help": "Never defaulted. The category is reproduced as recorded, not mapped to a conclusion."},
            {"name": "purpose_description", "label": "Purpose Description", "type": "textarea", "required": True,
             "help": "The need as recorded by the trustees, reproduced verbatim. Required."},
            {"name": "amount", "label": "Grant Amount", "type": "currency", "required": True,
             "help": "Parsed once from whatever the trustee types ('$5,000' and '12,500' both "
                     "crashed the old generator). An absent figure is stated, never $0.00."},
            {"name": "disbursement_date", "label": "Disbursement Date", "type": "text", "required": False,
             "help": "Collected by the form and previously dropped by the generator."},
            {"name": "add_to_benevolence_log", "label": "Add to Benevolence Log", "type": "checkbox", "required": False,
             "help": "Logging preference; not a fact the resolution asserts."},
        ],
        "ai_prompt_template": (
            "Generate minutes for benevolence approval for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for benevolence with purpose and amount."
        ),
    },

    # ─── Financial: Spending Authorization ──────────────────
    "spending_authorization": {
        "display_name": "Spending Authorization",
        "description": "Document trustee approval of an expenditure that exceeds the spending threshold",
        "icon": "shield-check",
        "category": "financial",
        "fields": [
            {"name": "expenditure_amount", "label": "Expenditure Amount", "type": "currency", "required": True,
            "help": "The amount authorised. If the authorisation has a ceiling, record the ceiling."},
            {"name": "expenditure_date", "label": "Expenditure Date", "type": "date", "required": True,
            "help": "The date the expenditure was authorised or made \u2014 be consistent, and say which in the purpose if it matters."},
            {"name": "expenditure_purpose", "label": "Purpose of Expenditure", "type": "textarea", "required": True,
            "help": "What the money is for, in the trustees' words. An authorisation with no stated purpose is not reviewable."},
            {"name": "expenditure_vendor", "label": "Vendor/Payee", "type": "text", "required": False},
            {"name": "expenditure_source_account", "label": "Source Account", "type": "text", "required": False},
        ],
        "ai_prompt_template": (
            "Generate minutes documenting trustee approval of an expenditure for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Expenditure amount: {expenditure_amount}. Date: {expenditure_date}. "
            "Purpose: {expenditure_purpose}. Vendor/Payee: {expenditure_vendor}. "
            "Source account: {expenditure_source_account}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language. The WHEREAS clause should reference that "
            "this expenditure exceeds the trust's spending threshold and requires documented "
            "trustee approval per the trust's governance policy. The RESOLVED clause should "
            "authorize the expenditure and confirm it is in the best interest of the trust "
            "and its beneficiaries."
        ),
    },

    "reserve_account_resolution": {
        "display_name": "Reserve Account / Corpus Preservation",
        "description": "Establish or adjust a reserve policy preserving trust corpus against anticipated obligations",
        "icon": "piggy-bank",
        "category": "financial",
        "fields": [
            {"name": "reserve_purpose", "label": "Reserve Purpose", "type": "textarea", "required": True,
             "placeholder": "e.g., property tax and insurance obligations on the Elm Street parcel; anticipated capital repairs",
             "help": "What the reserve is held against \u2014 anticipated liabilities, maintenance, taxes. A reserve with no stated purpose cannot be tested against anything later."},
            {"name": "reserve_amount", "label": "Reserve Amount / Target", "type": "currency", "required": True,
            "help": "The target balance the trustees set. This is a decision, so enter the figure adopted."},
            {"name": "reserve_source", "label": "Funded From", "type": "text", "required": False,
             "placeholder": "e.g., trust checking account; monthly allocation from rental income"},
            {"name": "review_cadence", "label": "Review Cadence", "type": "select", "required": False,
             "options": ["quarterly", "semi-annual", "annual", "at each regular meeting"]},
        ],
        "ai_prompt_template": (
            "Generate minutes establishing or adjusting the reserve policy for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Reserve purpose: {reserve_purpose}. Amount/target: {reserve_amount}. "
            "Funded from: {reserve_source}. Review cadence: {review_cadence}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language: WHEREAS clauses recite the trustees' duty to preserve trust "
            "corpus and administer the trust for the benefit of its beneficiaries, and the identified "
            "obligations the reserve addresses; RESOLVED clauses record the reserve amount and funding source, "
            "set the review cadence, and direct the reserve's accounting treatment be recorded in the trust's "
            "books. The minutes record the trustees' preservation policy — corpus preservation serves the "
            "beneficiaries; the minutes do not determine any legal right."
        ),
    },

    # ─── Crypto Custody ────────────────────────────────────────
    "trustee_direction": {
        "display_name": "Trustee Direction — Crypto Custody",
        "description": "Document trustee direction regarding cryptocurrency custody and storage arrangements",
        "icon": "shield",
        "category": "financial",
        "fields": [
            {"name": "custodian_name", "label": "Custodian / Exchange Name", "type": "text", "required": True,
             "help": "The institution or arrangement holding the trust's digital assets — a qualified custodian, an exchange custody account, or self-custody. The direction names exactly this party."},
            {"name": "account_or_wallet_id", "label": "Account or Wallet Identifier", "type": "text", "required": False,
             "helper_text": "Never paste private keys or seed phrases"},
            {"name": "storage_location", "label": "Storage Location", "type": "text", "required": False,
             "placeholder": "e.g., cold wallet, exchange custody, hardware device"},
            {"name": "custody_docs_link", "label": "Link to Custody Documentation", "type": "text", "required": False,
             "placeholder": "URL to custody agreement or storage documentation"},
        ],
        "ai_prompt_template": (
            "Generate minutes documenting trustee direction regarding crypto custody for {trust_name}. "
            "Meeting date: {meeting_date}. Trustees present: {participants}. "
            "Custodian/exchange: {custodian_name}. Account or wallet identifier: {account_or_wallet_id}. "
            "Storage location: {storage_location}. Custody documentation: {custody_docs_link}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED language for the trustees' direction on digital asset custody, "
            "acknowledging the fiduciary duty to safeguard trust assets."
        ),
    },
}


def get_template_registry(trust_id: Optional[str] = None, benevolence_enabled: bool = False) -> List[Dict[str, Any]]:
    """
    Get the list of available templates in display order.

    Returns templates grouped by category in CATEGORY_DISPLAY_ORDER,
    with fields included for each template.

    If the trust does not have benevolence_enabled, the benevolence template is filtered out.
    """
    templates = []

    for template_type, definition in TEMPLATE_REGISTRY.items():
        # Filter out benevolence if not enabled
        if definition.get("requires_benevolence") and not benevolence_enabled:
            continue

        entry = {
            "type": template_type,
            "name": definition["display_name"],
            "description": definition["description"],
            "icon": definition["icon"],
            "category": definition["category"],
            "fields": definition.get("fields", []),
        }

        # Include special flags
        if definition.get("priority"):
            entry["priority"] = True
        if definition.get("requires_benevolence"):
            entry["requires_benevolence"] = True
        if definition.get("special_form"):
            entry["special_form"] = True

        templates.append(entry)

    # Sort by category display order
    category_rank = {cat: i for i, cat in enumerate(CATEGORY_DISPLAY_ORDER)}
    templates.sort(key=lambda t: category_rank.get(t["category"], 99))

    return templates


def get_template_definition(template_type: str) -> Optional[Dict[str, Any]]:
    """Get a single template definition by type, or None if not found."""
    return TEMPLATE_REGISTRY.get(template_type)


def build_ai_prompt(template_type: str, context: Dict[str, str]) -> str:
    """
    Build an AI prompt string from a template type and a context dict.

    Context dict keys map to the {placeholder} names in ai_prompt_template.
    Missing keys are replaced with "Not specified".
    """
    definition = TEMPLATE_REGISTRY.get(template_type)
    if not definition:
        # Fallback for unknown template types
        return (
            "Generate meeting minutes for {trust_name} held on {meeting_date}. "
            "Trustees present: {participants}. "
            "Additional context: {additional_context}. "
            "Include WHEREAS/RESOLVED structure with professional trust minutes language."
        ).format(**{k: context.get(k, "Not specified") for k in ["trust_name", "meeting_date", "participants", "additional_context"]})

    template_str = definition["ai_prompt_template"]

    # Get all placeholders from the template
    import re
    placeholders = re.findall(r'\{(\w+)\}', template_str)

    # Build a filled context with defaults for missing keys
    filled = {}
    for key in placeholders:
        filled[key] = context.get(key, "Not specified")

    try:
        return template_str.format(**filled)
    except KeyError:
        # If formatting fails, return a basic prompt
        return (
            f"Generate {definition['display_name']} minutes for {context.get('trust_name', 'the trust')} "
            f"held on {context.get('meeting_date', 'the meeting date')}. "
            f"Trustees present: {context.get('participants', 'Not specified')}. "
            f"Additional context: {context.get('additional_context', 'None')}. "
            f"Include WHEREAS/RESOLVED structure with professional trust minutes language."
        )