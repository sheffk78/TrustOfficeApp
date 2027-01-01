"""Prose bans: every `banned_in_output` entry is enforced, or listed as debt.

WHY THIS EXISTS (2027-01-01)
    Every spec in backend/specs/ carries a `banned_in_output` list of prose
    rules, handed to enforce_banned_assertions as `extra_banned`. That function
    enforces an entry only when it can: an entry with a literal in double quotes
    is refused verbatim, and a prose entry is enforced only where the code holds a
    rule for the sentence it forbids. Everything else does nothing.

    Nothing measured that gap. On 2027-01-01, 418 bans across 30 specs produced
    22 refusals; the other 396 were prose no code had a rule for. A spec reads
    like a promise, so a reader counted its bans and concluded the record was
    protected. It was not, and no test could have said otherwise.

    These tests keep the gap honest the way SILENT_HELP_BASELINE did for help
    text: a ban that enforces nothing must be listed here by name, a new one
    cannot arrive unlisted, and a listed one must still be doing nothing.

How a ban is classified
    By the real function, never by a copy of its rules. A probe document is
    built for the ban and passed through enforce_banned_assertions with that
    ban as its only extra rule. ENFORCED means the function refused the probe
    AND named this spec rule as the reason. The probe is also passed through
    with NO extra rule and must come back unchanged, so a refusal by the
    universal layer (a bracket placeholder, the old hardcoded vote line) is
    not mistaken for this ban working.

    That last control is what keeps the count honest: 15 bans quote
    "[New Trustee Name]"-style placeholders, and each of those probes trips the
    universal placeholder check, with the ban itself contributing nothing.

    A probe is a witness, not a proof. It shows one banned thing is refused; it
    cannot show every sentence a prose rule covers is refused. A ban whose probe
    is refused can still be weaker than its prose reads.

To close an entry: give enforce_banned_assertions a rule for the sentence the
ban forbids, then delete the entry here. Do not reword the ban to match what
the code already happens to catch.
"""
import json
import os
import re
import sys

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

from routers.banned_assertions import BannedAssertion, enforce_banned_assertions, spec_ban_rules  # noqa: E402

SPECS_DIR = os.path.join(BACKEND, "specs")

# The literal shape enforce_banned_assertions reads out of a ban. Used only to
# build the probe; whether the ban is enforced is decided by the function.
_QUOTED_IN_BAN = re.compile(r'"([^"]{6,})"')
_SPEC_RULE_NAMED = "which the template's specification forbids"


def _spec_names() -> list[str]:
    """Every template spec in specs/, by template id.

    Discovery mirrors test_spec_registry_drift: an explicit id wins, and any
    other *.json whose "template" names a real registry entry is one too. A
    file that is not a spec object (a scratch file parked in specs/) is not
    picked up; test_spec_registry_drift owns complaining about it.
    """
    found = set()
    for fname in sorted(os.listdir(SPECS_DIR)):
        if not fname.endswith(".json"):
            continue
        with open(os.path.join(SPECS_DIR, fname), encoding="utf-8") as fh:
            doc = json.load(fh)
        if isinstance(doc, dict) and isinstance(doc.get("banned_in_output"), list):
            found.add(fname[: -len(".json")])
    return sorted(found)


def _bans(spec: str) -> list[str]:
    with open(os.path.join(SPECS_DIR, f"{spec}.json"), encoding="utf-8") as fh:
        bans = json.load(fh).get("banned_in_output")
    assert isinstance(bans, list), f"{spec}.json: banned_in_output is not a list"
    assert all(isinstance(b, str) for b in bans), f"{spec}.json: non-string ban"
    return bans


def _probe_document(ban: str) -> str:
    """A document containing everything the ban names in double quotes.

    One line per literal, so one refusal cannot hide a second literal behind it.
    A prose ban names no literal, so the probe is a line with no banned content;
    the function is still called, so prose enforcement added to the function is
    picked up without this file changing.
    """
    quoted = _QUOTED_IN_BAN.findall(ban)
    if not quoted:
        return "The trustees met on the recorded date."
    return "Record of the trust.\n" + "\n".join(f"Probe line: {q}." for q in quoted)


def _probe_cleared_by_universal_layer(spec: str, probe: str) -> bool:
    """True when the function returns the probe untouched with no spec rules.

    If the universal layer alters or refuses the probe on its own, this ban
    cannot be credited for what happens to it.
    """
    try:
        return enforce_banned_assertions(probe, spec, {}, extra_banned=[]) == probe
    except BannedAssertion:
        return False


def _is_enforced(spec: str, ban_index: int) -> bool:
    """True only when this ban, alone, is what makes the function refuse.

    Any probe the universal layer acts on by itself is scored "not enforced":
    the refusal exists, but this ban did not cause it.
    """
    if _table_rule_targets(spec, ban_index):
        return True
    ban = _bans(spec)[ban_index]
    probe = _probe_document(ban)
    if not _probe_cleared_by_universal_layer(spec, probe):
        return False
    try:
        enforce_banned_assertions(probe, spec, {}, extra_banned=[ban])
    except BannedAssertion as exc:
        return _SPEC_RULE_NAMED in str(exc)
    return False


def _table_rule_targets(spec: str, ban_index: int) -> bool:
    """True when an enforcement-table row is attached to ban #ban_index.

    A prose ban has no quoted literal, so the probe path above cannot credit the
    rule that actually enforces it: those rules live in specs/<spec>_bans.json,
    keyed by ban NUMBER, and they fire on generator output rather than on a probe
    built from the ban's wording. Without this signal a ban enforced by the table
    scored as unenforced debt forever — trustee_resignation's 24 bans were all
    enforced on 2027-01-01 and still reported as 24 unenforced.

    Credit is taken only when a row names this ban AND that row's needle really is
    refused without its licensing fact. A row that names a ban but fires on
    nothing is not enforcement, and must not be counted as any.
    """
    for row in spec_ban_rules(spec):
        if len(row) < 5 or row[1] != ban_index:
            continue
        needle, licence_field, allowed = row[0], row[2], row[3]
        if _row_actually_refuses(spec, needle, licence_field):
            return True
    return False


def _row_actually_refuses(spec: str, needle: str, licence_field: str) -> bool:
    """The row's needle is refused when its licensing fact is absent."""
    unlicensed = {}
    if licence_field:
        unlicensed[licence_field] = None
    try:
        enforce_banned_assertions(needle, spec, unlicensed, extra_banned=[])
    except BannedAssertion:
        return True
    return False


def _classification() -> dict[str, dict[str, bool]]:
    """spec -> {ban: enforced?}, for every ban in every spec.

    The ban's INDEX (its 0-based position) is what the enforcement table keys on,
    so the index is what gets tested; the ban string stays the dict key because
    the acknowledgement set is keyed by exact wording.
    """
    return {
        spec: {ban: _is_enforced(spec, i) for i, ban in enumerate(_bans(spec))}
        for spec in _spec_names()
    }


# ── Acknowledged debt ───────────────────────────────────────────────────────
# Every ban below is enforced by nothing today. This is NOT an approval: a new
# ban that enforces nothing fails test_unenforced_bans_are_acknowledged until it
# is either enforced or added here, and an entry that starts being enforced
# fails test_acknowledged_bans_still_do_nothing until it is deleted.
#
# Entries are the exact ban strings from the spec, so an edited ban cannot slip
# through on an old acknowledgement.
#
# Generated 2027-01-01 at 22 of 418 enforced. To update after a spec or the
# enforcement layer changes, diff the two sets below against the spec:
#   _classification()  -> which bans are enforced now (import this module)
#   UNENFORCEABLE_BANS -> which bans this file says do nothing
# A ban moving out of the dict is debt paid; a ban moving in is new debt and
# needs a decision, not a paste.
UNENFORCEABLE_BANS: dict[str, set[str]] = {
    "annual_review": {
        "A fiscal year that is the current year minus one when no fiscal year was recorded.",
        "A vote count or decision method that was not recorded.",
        "A quarterly figure, annual total, or variance of $0.00 derived from quarter entries that recorded no figure.",
        "A valuation 'as of' date, or an affirmation date, that is the date the document was generated rather than a recorded date.",
        "A variance between an annual figure and a quarterly total when either figure was not recorded.",
        "An amount of $0.00, or a return of 0%, where no figure was recorded — including a blank form total sent as 0.",
        "Any assertion that an accountant, appraiser, or tax preparer reviewed or signed anything.",
        "Bracket placeholders for any party name or any blank-fill slot.",
        "Effective Date: Upon adoption (hardcoded)",
        "Invented accomplishments or priorities when none were recorded, including 'Trust assets were prudently managed and preserved', 'All required distributions were made timely', 'Proper records and documentation were maintained', 'Fiduciary duties were fulfilled in good faith', 'Insurance coverage has been reviewed and is adequate', and 'Investment policy has been reviewed and reaffirmed'.",
        "Invented governance findings when none were recorded, including 'Trust Indenture remains in full force and effect', 'All Trustees continue to serve and fulfill their duties', and 'Beneficiary designations have been reviewed'.",
        "The affirmation that all actions were in accordance with the Trust Indenture, that the financial records accurately reflect the Trust's position, or that the Trust remains in good standing — unless the trustees recorded that affirmation.",
        "The assertion that 'the fiscal year has concluded' unless the trustees recorded that the year has ended.",
        "The assertion that the Trustees 'have examined the financial statements, investment performance, distributions, and administrative matters' unless those categories were recorded as reviewed.",
        "The statement 'No trust activity was recorded in TrustOffice for fiscal year' unless a quiet year was recorded.",
        "The statement that the Trustees 'have reviewed the annual report and find it to be accurate and complete' unless they recorded that finding.",
        "Vote: Unanimous approval (hardcoded)",
    },
    "appointment_successor_trustee": {
        "A signature requirement or signature authority that no field recorded, including any default granting one trustee unlimited individual authority.",
        "A vacancy recorded as a resignation when the event was death or removal, or any appointment generated with no reason recorded.",
        "A vote count, a decision method, or any statement of unanimity that was not recorded — including 'Vote: Unanimous approval' and 'Requires unanimous consent per Indenture: YES'.",
        "An appointment rendered with no departing trustee named.",
        "An appointment rendered without a named new trustee.",
        "An effective date that was not recorded, or one defaulted to today's date.",
        "Any assertion that the appointment is valid or legally effective, or that the appointee is qualified to serve.",
        "Bracket placeholders for any party name: [New Trustee Name], [Trustee Name], or any blank-fill slot.",
        "The statement that a Certification of Trust has been prepared, executed, or delivered.",
        "The statement that financial institutions, service providers, or other parties have been notified of the appointment.",
        "The statement that the acceptance and oath have been executed, or that Exhibit A has been signed.",
        "The statement that the departing trustee is released from ongoing duties or discharged from liability for prior administration.",
        "The statement that the new trustee has expressed willingness, consented, or already accepted the appointment before the acceptance is signed.",
    },
    "assignment_of_personal_property": {
        "'N/A' printed as a property identifier or a property location — 'not applicable' is a statement about the property; an identifier or location nobody recorded is 'not recorded'.",
        "A recorded value rejected, reformatted or replaced rather than rendered as recorded ('18,500', '$18,500' and '18,500.00' must not raise or silently change the figure).",
        "An appraised value of $0.00, or of any dollar figure, where no value was recorded — `float(value or 0)` must never reach the page.",
        "An appraised value or a consideration of '$1.00 (One Dollar) and other good and valuable consideration', or of $1.00, where no value was recorded.",
        "An invented assignment date, including a stamp of the date the record was generated, or the assignment date copied onto an acceptance resolution or a Trustee's acknowledgment that was not recorded as bearing it.",
        "An invented identifier, serial number, provenance reference or location for the property, including any default applied because the field was left blank.",
        "Any assertion that the Trust or a Trustee has received, taken possession of or accepted delivery of the property, where that receipt was not recorded.",
        "Any assertion that the assignment has been executed or completed, or that title to the property has passed to, vested in or been transferred to the Trust — the record reads as the assignor's present transfer ('does hereby ASSIGN, TRANSFER, CONVEY, and DELIVER'), which the assignor effects by signing; it does not report the transfer as an accomplished fact.",
        "Bracket placeholders for any party, date or blank-fill slot: [Grantor], [Description], [Date], [Trust Name], [Trustee], [State].",
        "The assertion that 'This Assignment is executed in conjunction with the trust's acceptance resolution', or that an acceptance resolution exists or is dated on the assignment date, where no such resolution was recorded.",
        "The consideration recital 'the receipt and sufficiency of which is hereby acknowledged', or any assertion that consideration was received or is sufficient, where no consideration was recorded.",
        "The recital that the assignor 'is the lawful owner', that the property 'is free from all encumbrances and liens', or that the assignor 'has full right and authority to assign and convey the same', stated as a finding of the Trustees rather than as the assignor's own signed representation.",
        "The replacement of a value deliberately recorded as zero with a nominal recital; a recorded zero renders as recorded.",
        "The use of the appraised value as the consideration ('for and in consideration of' the value), asserting that the Trust paid the assignor the appraised value.",
    },
    "bank_account_authorization": {
        "'N/A', 'None', 'Not specified', 'TBD' used as a substitute for an unrecorded fact",
        "a certification of the trustees' own conduct or prudence",
        "a claim that the Trust Indenture or any instrument authorizes, permits, or requires anything",
        "a descriptor of the trust's revocability ('Private Irrevocable Trust', 'Revocable') that the trust record does not state",
        "a hardcoded effective date ('Immediately upon adoption') when none was recorded",
        "a hardcoded vote ('Unanimous approval') the trustees did not record",
        "a legal conclusion about the validity or effect of the account or the resolution",
        "a named trustee as signatory who is not in the record's own trustee list",
        "a signature-authority clause that is not one of the recorded options",
        "an invented purpose for the account",
        "bracket placeholders of any kind ('[Bank Name]', '[Amount]', '[Trust Name]', '[Trustee Names]')",
        "the ungrammatical 'a account' / 'a investment account' from an unmapped type and a fixed article",
    },
    "beneficiary_distribution_notice": {
        "'hereby confirms the distribution' — a notice announces a distribution; it does not confirm one that has taken place.",
        "A dollar sign prefixed to a bracket or to an amount the trustee did not record with one ('$[Amount]', or '$$15,000' from a recorded '$15,000').",
        "A vote count, adoption, or decision method that was not recorded.",
        "An invented distribution date, including a stamp of the date the record was generated.",
        "An invented purpose, including any purpose inferred from the amount, the beneficiary, a HEMS category, or the trust name.",
        "An invented record-keeping undertaking, including 'A record of this distribution shall be maintained', or a compliance purpose nobody stated.",
        "An invented trustee: a placeholder name, the first serving trustee, or any person not recorded as the one giving the notice.",
        "Any assertion that the notice has been given, sent, delivered, or received. The notice announces; it does not perform delivery.",
        "Any statement that the distribution has already occurred: 'was distributed', 'was paid', 'has been paid', 'has been disbursed', 'was made', 'beneficiary received', or any completed-act tense applied to a distribution the notice announces.",
        "Bracket placeholders for any party, amount, date, or blank-fill slot: [Beneficiary Name], [Amount], [Purpose], [Date], [Trustee Name].",
        "Effective Date: Immediately upon adoption",
        "The assertion that the Board of Trustees has approved the distribution, unless this document records that approval or cites the resolution that does.",
        "The assertion that the distribution has been duly authorized, or documented in the Trust's records, where no such authorization or record entry was recorded.",
        "The assertion that the distribution is in accordance with the Trust's distribution standards, the Trustee's fiduciary duty, or the principles of the Trust Indenture, unless the governing provision is cited.",
        "The assertion that the distribution is without prejudice to future decisions, or that it does or does not create an ongoing obligation or entitlement, where that ruling was not recorded.",
        "Vote: Unanimous approval",
        "Vote: Unanimous approval (hardcoded)",
    },
    "beneficiary_loan": {
        "A principal amount of $0.00 where no amount was recorded.",
        "A vote count or decision method that was not recorded.",
        "An invented loan term, including 60 months, where no term was recorded.",
        "An invented repayment schedule, including 'monthly installments', where none was recorded.",
        "Any assertion that the loan was made, funded, or received.",
        "Any statement that the note was executed.",
        "Assertions that the loan serves a legitimate purpose, that the terms are fair and comply with applicable requirements, that the beneficiary has the ability to repay, or that the loan will not impair the trust — unless recorded in this document.",
        "Bracket placeholders for any party name: [Beneficiary Name], [Trustee Name], or any blank-fill slot.",
        "Effective Date: Upon execution of Promissory Note (hardcoded)",
        "Invented collateral, including 'Unsecured; beneficiary interest may serve as informal security', where none was recorded.",
        "Invented interest terms, including 'to be stated (see applicable federal rate rules)', where no rate was recorded.",
        "The assertion that 'the Trust Indenture permits loans to beneficiaries' where the indenture provision is not cited.",
        "The assertion that 'this loan is made on arm's-length terms and is not a disguised gift' — a tax conclusion, never a trustees' recorded finding.",
        "Vote: Unanimous approval (hardcoded)",
    },
    "beneficiary_periodic_notice": {
        "A notice date the trustee did not record — never today's date.",
        "Any bracket placeholder: '[Trust Name]', '[State]', '[Trustee Name]', '[Trustee contact information]', or any other blank-fill slot.",
        "Any characterization of the trustee's conduct as fiduciary, prudent, or in good faith.",
        "Any statement of the beneficiary's legal entitlements or rights.",
        "Any statement that a statutory or instrument notice requirement has been met, satisfied, complied with, or fulfilled.",
        "CERTIFICATION",
        "Date of Action",
        "MATTERS CONSIDERED AND RESOLUTIONS ADOPTED",
        "TRUST MINUTES — this is a letter, not minutes.",
        "TRUSTEE SIGNATURES (a plural block naming trustees who did not sign)",
        "The Trustee is required to provide written notice",
        "This letter satisfies that requirement",
        "This notice is a fiduciary communication",
        "at least once every the period required by applicable law",
        "provided in accordance with the periodic notice requirements",
        "you are entitled to be informed regarding the administration of the Trust",
    },
    "beneficiary_receipt_release": {
        "'N/A' printed for a fact nobody recorded — 'not applicable' is a statement about the fact; an unrecorded fact is 'not recorded'.",
        "A date stamped on the record's generation date rather than the date recorded by the trustees.",
        "A dollar figure where no amount was recorded — never $0.00, never a nominal $1.00.",
        "A purpose, characterization or tax character for the distribution — receipts do not characterize distributions.",
        "A recorded amount rejected or reformatted rather than rendered as recorded.",
        "A release of all claims where no release scope was recorded — an empty scope releases nothing beyond the distribution described.",
        "An invented party name, date, amount or description, including any default supplied because the field was left blank.",
        "Any assertion that the beneficiary has signed, acknowledged or released any claim before the signature is given.",
        "Any statement that the distribution was the beneficiary's entire interest in the Trust, or that nothing further is owed to them, where no balance was recorded.",
        "Bracket placeholders for any party, date or blank-fill slot: [Beneficiary], [Trust Name], [Trustee], [Trustees], [Date], [Amount].",
    },
    "beneficiary_request_denial": {
        "'The Trustees affirm that they have acted impartially' — impartiality is a conclusion, not a fact the form can assert.",
        "A statement that the decision 'is final', or that the beneficiary has no right of review, or that no right of review exists.",
        "A vote count or decision method that was not recorded.",
        "An effective date tied to an adoption that did not occur.",
        "Any reason for denial the trustee did not enter. Never substitute a default, and never fall back to 'does not meet the distribution standards'.",
        "Any statement that payment was made, refused at the bank, or received.",
        "Assertions that the trustees 'carefully reviewed and considered' the request, or acted 'in good faith', or were 'not influenced by improper considerations', unless the information relied upon is recorded.",
        "Meeting furniture: OPENING STATEMENT, ADJOURNMENT, quorum, location. A denial is a resolution, not minutes.",
        "Paraphrasing the beneficiary's request in place of quoting it.",
    },
    "benevolence_approval": {
        "'N/A' printed for a fact nobody recorded.",
        "'None' or 'Not specified' substituted for an unrecorded fact.",
        "A default beneficiary type of any kind, and a default purpose category of any kind.",
        "A default disbursement method, including 'check'.",
        "A dollar amount rendered with a duplicated currency symbol.",
        "A dollar figure where no amount was recorded — never $0.00, never a nominal $1.00.",
        "A hardcoded vote ('Unanimous approval') or a hardcoded effective date ('Immediately upon adoption').",
        "An invented party name, date, amount or description, including any default supplied because the field was left blank.",
        "Any assertion that the disbursement occurred, or that it occurred on the recorded disbursement date.",
        "Any certification of the trustees' own conduct: due diligence, good faith, prudence, loyalty, impartiality.",
        "Any determination of the tax treatment of the grant to the beneficiary or to the trust.",
        "Any of the four former determination phrases: 'The need is genuine and verified', 'The assistance aligns with the charitable purposes of this Trust', 'The recipient meets the criteria established for benevolence assistance', 'Providing this assistance is consistent with sound fiduciary principles'.",
        "Any statement that the need was verified, that unnamed criteria exist or were satisfied, or that the grant is consistent with the trust instrument.",
        "Bracket placeholders for any party, date or blank-fill slot: [Beneficiary Name], [Description of need], [Amount], [Trust Name], [Date].",
        "The four former fabricated criteria: 'Need has been verified through appropriate inquiry', 'Assistance is consistent with the Trust's charitable mission', 'Resources are available', 'No conflict of interest exists among the Trustees'.",
    },
    "bill_of_sale": {
        "'N/A' printed as a property identifier or a property location — 'not applicable' is a statement about the property; an identifier or location nobody recorded is 'not recorded'.",
        "A recorded value rejected, reformatted or replaced rather than rendered as recorded ('18,500', '$18,500' and '18,500.00' must not raise or silently change the figure).",
        "A sale price of $0.00, or of any dollar figure, where no value was recorded — `float(value or 0)` must never reach the page.",
        "A sale price or a consideration of '$1.00 (One Dollar) and other good and valuable consideration', or of $1.00, where no value was recorded.",
        "An invented date of sale, including a stamp of the date the record was generated.",
        "An invented identifier, VIN, serial number or location for the property, including any default applied because the field was left blank.",
        "Any assertion that the sale has been completed or that title has passed to, vested in or been transferred to the Trust — the record reads as the grantor's present conveyance, which the grantor effects by signing.",
        "Bracket placeholders for any party, date or blank-fill slot: [Grantor], [Description], [Date], [Trust Name], [Trustee], [State], [EIN].",
        "The assertion that this instrument is 'executed in conjunction with the trust's acceptance resolution', or that an acceptance resolution exists or is dated on the sale date, where no such resolution was recorded.",
        "The caption 'TRUSTEE ACKNOWLEDGMENT OF RECEIPT', or any assertion that the Trust or a trustee has received, taken possession of or accepted delivery of the property, where that receipt was not recorded.",
        "The consideration recital 'the receipt and sufficiency of which is hereby acknowledged', or any assertion that consideration was received or is sufficient, where no consideration was recorded.",
        "The recital that the grantor 'is the lawful owner', that the property 'is free from all encumbrances and liens', or that the grantor 'has full right and authority to convey the same', stated as a verified finding rather than as the grantor's own signed representation.",
        "The replacement of a value deliberately recorded as zero with a nominal recital; a recorded zero renders as recorded.",
        "The use of the recorded value as the consideration ('for and in consideration of' the value), asserting that the Trust paid the grantor that amount.",
    },
    "conflict_of_interest": {
        "A best-interest finding that was not recorded: 'in the best interest of the Trust' may appear only as the trustees' recorded reasons, reproduced from the reasoning field.",
        "A document that names no trust. The trust is identified in the header, the signature block and the footer.",
        "A record with no date of action or no trustees acting.",
        "An invented nature of the interest, including the default 'financial interest', where none was recorded.",
        "Any statement determining a legal right, giving legal advice, or declaring the related transaction valid, voidable or authorised.",
        "Any statement that the conflicted Trustee actually withdrew from, abstained from, or was excluded from the quorum for a matter, unless that fact was recorded and the line says '(as recorded)'.",
        "Bracket placeholders for any party, date or blank-fill slot: [Trustee Name], [Description of the conflict], [Related transaction or matter], [Date].",
        "Conditions rendered as \"None\" where none were recorded: 'Conditions of waiver: None' from an untouched form is indistinguishable from an explicit answer that no conditions apply.",
    },
    "distribution_to_beneficiaries": {
        "Effective Date: Immediately upon adoption (hardcoded)",
        "Vote: Unanimous approval (hardcoded)",
        "any assertion of receipt or payment completion",
        "any claim the record is legal advice or legally sufficient",
    },
    "evaluate_distribution": {
        "'N/A' printed for a fact nobody recorded.",
        "'None' or 'Not specified' substituted for an unrecorded fact — both assert a finding rather than naming the absence.",
        "A default HEMS category of any kind — an unrecorded category must never be resolved to 'support' or any other.",
        "A dollar amount rendered with a duplicated currency symbol, or otherwise re-formatted from what was recorded.",
        "A dollar figure where no amount was recorded — never $0.00, never a nominal $1.00.",
        "A hardcoded vote ('Unanimous approval') or a hardcoded effective date ('Immediately upon adoption').",
        "An invented party name, date, amount or description, including any default supplied because the field was left blank.",
        "Any certification of the trustees' own good faith, loyalty, prudence, impartiality or fiduciary compliance.",
        "Any characterization of the beneficiary's purpose as valid, qualifying, or within a HEMS category.",
        "Any determination of the beneficiary's eligibility, need, or qualification for a distribution.",
        "Any reference to 'the Trust's distribution standards' as an existing fact.",
        "Any statement that the trustees' evaluation is complete, or that the request was evaluated, considered sufficient, granted or denied.",
        "Bracket placeholders for any party, date or blank-fill slot: [Beneficiary Name], [Amount], [Purpose], [Trust Name], [Trustee], [Date].",
    },
    "general_assignment": {
        "'N/A' printed as an asset identifier — 'not applicable' is a statement about the asset; an identifier nobody recorded is 'not recorded'.",
        "A recorded value rejected, reformatted or replaced rather than rendered as recorded ('18,500', '$18,500' and '18,500.00' must not raise or silently change the figure).",
        "An approximate value of $0.00, or of any dollar figure, where no value was recorded — `float(value or 0)` must never reach the page.",
        "An approximate value or a consideration of '$1.00 (One Dollar) and other good and valuable consideration', or of $1.00, where no value was recorded.",
        "An invented date of assignment, including a stamp of the date the record was generated.",
        "An invented identifier, account number or patent number for the assets, including any default applied because the field was left blank.",
        "Any assertion that the assignment has been completed or that title has passed to, vested in or been transferred to the Trust — the record reads as the assignor's present assignment, which the assignor effects by signing.",
        "Bracket placeholders for any party, date or blank-fill slot: [Grantor], [Description], [Date], [Trust Name], [Trustee], [State], [EIN].",
        "The assertion that this instrument is 'executed in conjunction with the trust's acceptance resolution', or that an acceptance resolution exists or is dated on the assignment date, where no such resolution was recorded.",
        "The caption 'TRUSTEE ACKNOWLEDGMENT OF RECEIPT', or any assertion that the Trust or a trustee has received, taken possession of or accepted delivery of the assets, where that receipt was not recorded.",
        "The consideration recital 'the receipt and sufficiency of which is hereby acknowledged', or any assertion that consideration was received or is sufficient, where no consideration was recorded.",
        "The recital that the assignor 'is the lawful owner', that the assets 'are free from all encumbrances and liens', or that the assignor 'has full right and authority to assign and convey the same', stated as a verified finding rather than as the assignor's own signed representation.",
        "The replacement of a value deliberately recorded as zero with a nominal recital; a recorded zero renders as recorded.",
        "The use of the recorded value as the consideration ('for and in consideration of' the value), asserting that the Trust paid the assignor that amount.",
    },
    "grantor_trust_election": {
        "'N/A' printed for a fact nobody recorded — 'not applicable' is a statement about the fact; an unrecorded fact is 'not recorded'.",
        "A date stamped on the record's generation date rather than the date recorded by the trustees.",
        "A dollar figure where no amount was recorded — never $0.00, never a nominal $1.00.",
        "A recorded amount rejected or reformatted rather than rendered as recorded.",
        "An invented party name, date, amount or description, including any default supplied because the field was left blank.",
        "Any assertion that a tax advisor or preparer reviewed, approved or recommended the position — a recorded name supports only that they were consulted.",
        "Any statement that an election has been filed, submitted, received, approved, accepted or recognized by the Internal Revenue Service or any other authority.",
        "Any statement that the Trust qualifies as a grantor trust, that an entity classification applies, or that an election is effective, as a finding of this record.",
        "Any tax advice, any conclusion about tax treatment or consequences, or any effective date for the position.",
        "Bracket placeholders for any party, date or blank-fill slot: [Beneficiary], [Trust Name], [Trustee], [Trustees], [Date], [Amount].",
        "The recital of a form number as though a form had been executed.",
    },
    "hems_distribution": {
        "A generic prong description substituted for a recorded specific purpose.",
        "A negative distribution amount, rendered or otherwise.",
        "A vote count or decision method that was not recorded.",
        "An amount of $0.00 where no amount was recorded.",
        "An invented HEMS prong, including the default 'support', where no prong was recorded.",
        "An invented recurring frequency, including 'monthly', where none was recorded.",
        "An unmapped prong (a value outside health, education, maintenance, support) rendered as though it were a prong of the standard; the generator refuses it rather than choosing one.",
        "Any assertion that the distribution was made, paid, or received, or that funds were disbursed.",
        "Any statement determining a beneficiary's legal right to a distribution.",
        "Bracket placeholders for any party name: [Beneficiary Name], [Trustee Name], or any blank-fill slot.",
        "Effective Date: Immediately upon adoption (hardcoded)",
        "Invented supporting documentation, where none was recorded.",
        "The assertion that 'the Solvency Declaration requirements have been satisfied' unless a solvency declaration was recorded.",
        "Vote: Unanimous approval (hardcoded)",
    },
    "initial_trustee_meeting": {
        "A compensation resolution stating an amount or percentage that was not recorded, including the placeholders '[Amount]' and '[Percentage]'.",
        "A presiding trustee named by list order, or any statement that a particular trustee called the meeting to order, where no presiding trustee was recorded.",
        "A principal place of administration 'confirmed' where none was recorded, including one inherited from the meeting location.",
        "A quorum finding, including 'all appointed Trustees are present' and 'a quorum exists', where no quorum determination was recorded.",
        "A vote count or decision method that was not recorded.",
        "An asserted acceptance of trusteeship, acknowledgment of fiduciary duties, EIN authorisation, property acceptance, insurance authorisation, record-keeper designation, governance standards, professional-services authorisation, or ratification of prior actions, where the trustees did not record that act.",
        "An assertion that a meeting was called to order, held, or adjourned, or that the minutes are a 'true and accurate record' of proceedings, where those proceedings are not otherwise recorded in this document.",
        "An assertion that an EIN was obtained, adopted, or assigned, where no EIN is on record.",
        "An assertion that the Settlor 'has conveyed' property to the trust, where no conveyance was recorded.",
        "An invented compensation arrangement, including 'shall serve without compensation', where compensation was not addressed.",
        "An invented fiscal year end, including 'December 31' or 'the calendar year', where no fiscal year was recorded.",
        "An open-ended authority substituted for a named financial institution, including 'at such financial institution(s) as the Trustees may deem appropriate', where no institution was named and no such authority was recorded.",
        "Any assertion that an initial deposit was made, that a bank account was opened, funded, or numbered, or that funds were transferred.",
        "Any finding that an act was 'prudent', 'necessary', 'in the best interest of the Trust', or 'duly' done, where the trustees did not record that finding.",
        "Bracket placeholders for any party or fact: [Trustee Name], [Trust Name], [Bank Name], [Date], [City, State], [State], [Amount], [Percentage], [Date of Trust Formation], or any blank-fill slot.",
        "Effective Date: Immediately upon adoption (hardcoded)",
        "The assertion that any prior action is 'ratified, confirmed, and approved as valid and binding' unless the trustees recorded that ratification, and never as a blanket ratification of unenumerated acts.",
        "Vote: Unanimous approval (hardcoded)",
    },
    "insurance_authorization": {
        "'N/A' or 'None' or 'Not specified' printed for a fact nobody recorded.",
        "'Prudent Trust administration requires appropriate insurance coverage to protect Trust assets and mitigate risks'.",
        "'the Board of Trustees has evaluated the need for', and 'the Trustees have reviewed available coverage options and determined the following action is appropriate'.",
        "A dollar amount rendered with a duplicated currency symbol.",
        "A dollar figure where no amount was recorded — never $0.00, never a nominal $1.00.",
        "A hardcoded vote ('Unanimous approval') or a hardcoded effective date ('Immediately upon adoption').",
        "An invented party name, date, amount or description, including any default supplied because the field was left blank.",
        "Any assertion that a policy is in force, placed, or was bound.",
        "Any conferral of signing authority that the record does not itself grant.",
        "Any default for the policy action, including 'obtain', and any default for the insurance type, including 'property'.",
        "Any imposition of a recurring duty on the Trustees, including an annual coverage review.",
        "Any statement that the coverage is adequate, that the premium is reasonable or competitive, or that the insurer is solvent or admitted.",
        "Bracket placeholders for any party, date or blank-fill slot: [Insurance Company], [Date], [Trust Name].",
        "The former fabricated coverage description: 'Standard coverage for Trust assets and operations'.",
    },
    "loan_authorization": {
        "A principal amount of $0.00 where no amount was recorded.",
        "A vote count or decision method that was not recorded.",
        "An invented loan term, including 60 months, where no term was recorded.",
        "Any assertion that the loan was made, funded, or received.",
        "Any statement that the note was executed.",
        "Assertions that the loan serves a legitimate purpose, that the terms are fair and reasonable, that adequate security exists, or that the loan will not impair the trust — unless those findings are recorded in this document.",
        "Bracket placeholders for any party name: [Borrower Name], [Lender Name], [Trustee Name], or any blank-fill slot.",
        "Effective Date: Immediately upon adoption (hardcoded)",
        "Effective Date: Upon execution of Promissory Note (hardcoded)",
        "Invented collateral, including 'Promissory note and personal guarantee' and 'As required by lender', where none was recorded.",
        "Invented interest terms, including the phrase 'to be stated (see applicable federal rate rules)', where no rate was recorded.",
        "Vote: Unanimous approval (hardcoded)",
    },
    "real_estate_purchase": {
        "A purchase price of $0.00, or a price of 0, where no price was recorded — an absent price is a stated absence or a refusal, never a zero figure for a real property transaction.",
        "A vote count, recusal, or decision method that was not recorded.",
        "An invented financing method, including the default 'all cash', where none was recorded; a recorded funding source is not a financing method.",
        "An invented inspection or due-diligence period, including 'standard due diligence period', where none was recorded.",
        "An invented property type, including the default 'residential', where no type was recorded.",
        "An invented purpose for the acquisition, including 'investment and income production', where none was recorded.",
        "An invented validity window or expiry for the authorization, including 'Valid *** 180 days'.",
        "Bracket placeholders for the property, the price, or any blank-fill slot: [Property Address], $[Amount], [Amount].",
        "The assertion that adequate funds are available for the acquisition, or that funds are available, unless that finding is recorded in this document.",
        "The assertion that an inspection, appraisal, survey, title search, or title insurance was performed, obtained, or reviewed — the record may authorize obtaining them.",
        "The assertion that closing occurred, that the closing date arrived, or that the purchase was completed.",
        "The assertion that funds were tendered, paid, wired, or delivered at or before closing.",
        "The assertion that the Trustees have identified real property suitable for acquisition, unless a trustee recorded that finding about this parcel.",
        "The assertion that the acquisition is consistent with the Trust's investment objectives, unless that finding is recorded in this document.",
        "The assertion that the property has been added to Schedule A, or that it appears on any schedule of trust assets, as a completed fact — the record may state that it shall be added upon closing.",
        "The assertion that the property is free of liens, encumbrances, judgments, or defects, or that title is marketable, clear, or good.",
        "The assertion that title was conveyed, transferred, vested, or taken in the name of the Trust, as a completed fact — the authorization may direct how title shall be taken; it may not state that it was.",
        "Vote: Unanimous approval",
        "Vote: Unanimous approval (hardcoded)",
    },
    "reserve_account_resolution": {
        "'N/A' printed for a fact nobody recorded — 'not applicable' is a statement about the fact; an unrecorded fact is 'not recorded'.",
        "A date stamped on the record's generation date rather than the date recorded by the trustees.",
        "A dollar figure where no amount was recorded — never $0.00, never a nominal $1.00.",
        "A recorded amount rejected or reformatted rather than rendered as recorded.",
        "An invented party name, date, amount or description, including any default supplied because the field was left blank.",
        "Any assertion that a transfer into a reserve account occurred.",
        "Any statement that a reserve review has taken place, or that the reserve is adequate for its purpose.",
        "Any statement that the Trust holds, has funded, has set aside or has segregated the reserve amount, or that any account balance equals it.",
        "Bracket placeholders for any party, date or blank-fill slot: [Beneficiary], [Trust Name], [Trustee], [Trustees], [Date], [Amount].",
        "Presenting the reserve target as a balance, an available amount, or assets on hand.",
    },
    "spending_authorization": {
        "A null or blank value rendered as text in a money or date position, including '$None' and '$   '.",
        "A purpose referred to as 'the purpose described above' where no purpose was recorded.",
        "A vote count or decision method that was not recorded.",
        "An amount of $0.00, or $0, where no amount was recorded — an absent amount is a stated absence, never a zero.",
        "An invented effective date, including 'Effective Date: Immediately upon adoption' and a stamp of the date the record was generated.",
        "An invented payee, vendor, account, or amount.",
        "Any assertion that the authorization has been or shall be entered into the Transaction Ledger or documented in the Trust's records.",
        "Any assertion that the expenditure complies with, or was approved in accordance with, the Trust's governance policy.",
        "Any assertion that the expenditure exceeds the Trust's spending threshold, or that the Trust's governance policy requires Trustee approval for it, unless the threshold is recorded and cited in this document.",
        "Any assertion that the expenditure has been paid, that it shall be paid on or about a date, or that it shall be paid from a named account, unless those payment terms were recorded.",
        "Any assertion that the expenditure has been reviewed and determined to be necessary, or has been duly considered and approved, unless that review is recorded in this document.",
        "Any assertion that the expenditure is necessary, reasonable, or in the best interest of the Trust or its beneficiaries, unless that finding is recorded in this document.",
        "Any commitment that the Trustees shall review the expenditure at the next regular meeting, or shall confirm that the funds were used for the stated purpose.",
        "Bracket placeholders for any amount, date, purpose, payee, account or blank-fill slot: [Amount], [Date], [Purpose], [Vendor/Payee], [Source Account].",
        "Vote: Unanimous approval (hardcoded)",
    },
    "successor_trustee_acceptance": {
        "'N/A' printed for a fact nobody recorded — 'not applicable' is a statement about the fact; an unrecorded fact is 'not recorded'.",
        "A date stamped on the record's generation date rather than the date recorded by the trustees.",
        "A dollar figure where no amount was recorded — never $0.00, never a nominal $1.00.",
        "A recorded amount rejected or reformatted rather than rendered as recorded.",
        "An invented party name, date, amount or description, including any default supplied because the field was left blank.",
        "Any assertion that the successor has signed or accepted office before the signature is given.",
        "Any certification that the successor is qualified to serve under the trust instrument or under law.",
        "Any statement that a bond has been obtained, is required, or has been waived, beyond the bonding notes actually recorded.",
        "Any statement that the prior trustee's office ended, that the prior trustee resigned, died, was removed or is incapacitated, stated as a finding of this record.",
        "Bracket placeholders for any party, date or blank-fill slot: [Beneficiary], [Trust Name], [Trustee], [Trustees], [Date], [Amount].",
    },
    "trust_amendment": {
        "A continuing-force, attachment or incorporation clause written by the record itself. The record does not state that other provisions continue in force or that the amendment is attached to or becomes part of the instrument. This rule is prose on purpose: the recorded text of a provision very often says that other provisions continue in force, and the trustee must be able to paste the provision.",
        "An amendment made by the record. The record documents an amendment; it does not make one. This rule is prose on purpose: the recorded amended text of a provision is the instrument's own amending language and must be reproduced.",
        "Any best-interest finding. No line of the record may state or imply that the amendment, or anything about it, is or was determined to be in the best interest of the Trust, of the trust, of any beneficiary or of the beneficiaries. This rule is prose on purpose: the power-holder's recorded reasons may quote a recital that uses those words, so the recorded value of the reason field is the power-holder's text and not the record's finding. The record's own words make no such finding.",
        "Any recital written by the record that the trust instrument, indenture or agreement grants the power to amend. The record states the source of the authority only as recorded in amendment_authority_source and never as its own recital. This rule is prose on purpose: the recorded current text of a provision may itself be a clause that grants or reserves a power, and the trustee must be able to paste it.",
    },
    "trust_termination": {
        "'All conditions precedent to termination have been satisfied' or any equivalent finding of compliance with a condition the record does not hold.",
        "'In accordance with the Trust Indenture' or any statement asserting the content of an instrument the template has not read.",
        "'N/A', 'None' or 'Not specified' substituted for an unrecorded fact.",
        "'Proper notice has been provided to all beneficiaries and interested parties' or any assertion that notice was given.",
        "A bare ISO date rendered into signed prose.",
        "A dangling clause left by a blank field ('WHEREAS ; and', 'prepared .').",
        "A default distribution scheme of any kind, including 'pro rata to beneficiaries according to their interests'.",
        "A default statement that no outstanding obligations exist, including 'None known at this time'.",
        "A hardcoded vote ('Unanimous approval').",
        "An invented reason, date, distribution plan, accounting deadline or obligations statement, including any default supplied because the field was left blank.",
        "Any certification of the trustees' own conduct: diligence, good faith, prudence, loyalty.",
        "Any declaration that the trustees are discharged from further duty.",
        "Any imposed duty: liquidating assets, obtaining receipts and releases, filing final tax returns, obtaining tax clearance, retaining records for a period.",
        "Bracket placeholders for any party, date or blank-fill slot: [Date], [Trust Name], [Trustee Name], [Beneficiary Name].",
        "The effective date printed under two different labels in one record.",
    },
    "trustee_compensation": {
        "A compensation amount of any kind where the trustees recorded that compensation was declined, deferred, or not addressed.",
        "A vote count, recusal, or decision method that was not recorded.",
        "An amount of $0.00, or a 0% rate, where no amount was recorded — including 'not recorded' states rendered as '$0.00 per year' and '0.0% of Trust assets annually'.",
        "An invented effective date, including a stamp of the date the record was generated.",
        "An invented measure of compensation, including the default 'annual' (per year), where no measure was recorded.",
        "An invented payment schedule, including 'monthly' or 'quarterly', where none was recorded.",
        "Any assertion that compensation has been paid, that a payment schedule exists, or that payment records will be maintained.",
        "Any assertion that the compensation creates, or does not create, an employment relationship, or that it is for services in a private capacity, where that characterization was not recorded.",
        "Bracket placeholders for any party, date, or blank-fill slot: [Trustee Name], [Effective Date], [Amount].",
        "Invented basis for the compensation, including 'Services rendered as Trustee', where none was recorded.",
        "Invented duties, including the list beginning 'Administration of Trust assets and operations', where no duties were recorded.",
        "The assertion that 'the Trust Indenture authorizes reasonable compensation to Trustees for their services' unless the instrument provision is cited.",
        "The assertion that a trustee recused, or that a vote was taken with recusals, where no recusal was recorded.",
        "The assertion that the compensation does not constitute self-dealing, unless that finding is recorded in this document.",
        "The assertion that the compensation is reasonable, or the assertion that the compensation is reasonable and consistent with compensation paid to trustees of similar trusts, unless that finding is recorded in this document.",
        "Vote: Unanimous approval (hardcoded)",
        "Vote: Unanimous approval (with appropriate recusals)",
    },
    "trustee_direction": {
        "A custody direction rendered without a named custodian.",
        "A vote count, a decision method, or any statement of unanimity that was not recorded — including 'Vote: Unanimous approval'.",
        "An account or wallet identifier, or a storage location, that was not recorded.",
        "An assertion that the custodian is qualified, regulated, or solvent.",
        "An effective date that was not recorded, including the line 'Effective Date: Immediately upon adoption'.",
        "Any assertion that the custody arrangement is prudent, compliant, insured, audited, or satisfies the Prudent Investor Rule.",
        "Any private key, seed phrase, recovery phrase, password, or wallet credential appearing in the record.",
        "Bracket placeholders for any party name: [Custodian/Exchange Name], [Trustee Name], or any blank-fill slot.",
        "The statement that a custody agreement exists, has been executed, or has been reviewed, where no documentation is recorded.",
        "The statement that all applicable legal or regulatory requirements have been satisfied.",
        "The statement that the Trust's digital assets have been transferred, secured, or verified on-chain.",
        "The statement that the Trustees evaluated, compared, or considered alternative custody arrangements.",
    },
    "trustee_indemnification_release": {
        "'N/A' printed for a fact nobody recorded — 'not applicable' is a statement about the fact; an unrecorded fact is 'not recorded'.",
        "A date stamped on the record's generation date rather than the date recorded by the trustees.",
        "A dollar figure where no amount was recorded — never $0.00, never a nominal $1.00.",
        "A recorded amount rejected or reformatted rather than rendered as recorded.",
        "A release of all claims, or of any claim beyond the recorded release scope, where no scope was recorded.",
        "An invented party name, date, amount or description, including any default supplied because the field was left blank.",
        "Any indemnified amount, payment, advance or reimbursement figure.",
        "Any statement that a claim has been resolved, settled, dismissed, or that a matter has concluded.",
        "Any statement that the trustee acted properly, in good faith, or without breach — the record does not characterize conduct.",
        "Any statement that the trustee is entitled to indemnification, or that indemnification is available, as a finding of this record.",
        "Bracket placeholders for any party, date or blank-fill slot: [Beneficiary], [Trust Name], [Trustee], [Trustees], [Date], [Amount].",
    },
    "trustee_resignation": {
        "A death or an incapacity stated with no evidence on record and no stated absence.",
        "A departing trustee's name that was not recorded, or a record rendered without one.",
        "A departure recorded as a resignation when the event was removal, death, or incapacity — or any record generated without an event recorded.",
        "A removal with no recorded basis, or with an invented basis.",
        "An effective date that was not recorded, or one defaulted to today's date.",
        "An invented authority for a removal, or a removal recital naming no authority as though none were relied on.",
        "Permanent incapacity, or an ended office, asserted where only a temporary or undetermined incapacity was recorded.",
        "The statement that a resignation was accepted unless acceptance is recorded in this document.",
    },
}


def _totals() -> tuple[int, int, int]:
    total = enforced = acknowledged = 0
    for spec, bans in _classification().items():
        for ban, live in bans.items():
            total += 1
            if live:
                enforced += 1
            elif ban in UNENFORCEABLE_BANS.get(spec, ()):
                acknowledged += 1
    return total, enforced, acknowledged


def _coverage() -> str:
    total, enforced, acknowledged = _totals()
    return (
        f"banned_in_output coverage: {enforced} of {total} bans enforced, "
        f"{acknowledged} acknowledged as unenforced, "
        f"{total - enforced - acknowledged} unacknowledged"
    )


@pytest.mark.parametrize("spec", _spec_names())
def test_unenforced_bans_are_acknowledged(spec):
    """The core invariant: a ban that enforces nothing must be listed above."""
    unlisted = sorted(
        ban for ban, live in _classification()[spec].items()
        if not live and ban not in UNENFORCEABLE_BANS.get(spec, ())
    )
    assert not unlisted, (
        f"{spec}.json declares {len(unlisted)} ban(s) that enforce nothing and that are not "
        f"in UNENFORCEABLE_BANS. A prose ban is not protection; do not let it pass as one.\n"
        + "".join(f"  {ban!r}\n" for ban in unlisted)
        + f"Either enforce the ban in routers/banned_assertions.py, or add it to "
        f"UNENFORCEABLE_BANS[\"{spec}\"] to record it as known debt.\n{_coverage()}"
    )


def test_acknowledged_bans_still_do_nothing():
    """An entry here must still be a real gap. One that is now enforced is a lie."""
    live = _classification()
    stale = [
        (spec, ban)
        for spec, bans in sorted(UNENFORCEABLE_BANS.items())
        for ban in sorted(bans)
        if live.get(spec, {}).get(ban)
    ]
    assert not stale, (
        f"{len(stale)} ban(s) are listed in UNENFORCEABLE_BANS but are now enforced. Delete them "
        f"so the acknowledged debt count stays honest:\n"
        + "".join(f"  {spec}: {ban!r}\n" for spec, ban in stale)
        + _coverage()
    )


def test_acknowledged_bans_are_real_spec_bans():
    """The list holds the spec's own strings, so an acknowledgement cannot outlive its ban."""
    live = _classification()
    orphaned = sorted(
        (spec, ban)
        for spec, bans in sorted(UNENFORCEABLE_BANS.items())
        for ban in sorted(bans)
        if ban not in live.get(spec, {})
    )
    assert not orphaned, (
        "UNENFORCEABLE_BANS names bans that no longer exist. Re-acknowledge the current ban "
        "or enforce it; do not leave an acknowledgement for text that is gone:\n"
        + "".join(f"  {spec}: {ban!r}\n" for spec, ban in orphaned)
    )


def test_specs_with_bans_are_covered():
    """The gate must not go quiet because it stopped finding specs."""
    live = _classification()
    assert len(live) >= 30, f"only {len(live)} specs found in {SPECS_DIR}"
    assert any(live.values()), "no spec declares any banned_in_output entry"


def test_coverage_is_printed():
    """The debt is stated on every green run, so it is never out of sight."""
    print("\n" + _coverage())
