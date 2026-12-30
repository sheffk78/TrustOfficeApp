"""Regression tests for beneficiary_distribution_notice.

WHY THIS FILE EXISTS
    This template was never in DEFECT-REGISTER-2026-12-29 — zero mentions. So
    unlike the distribution and denial documents, nothing had ever adversarially
    tested it. An independent review on 2026-12-30 found the defects below in the
    first ten minutes of looking.

    The spec (specs/beneficiary_distribution_notice.json) is unusually strict:
    14 banned patterns, 6 deferred facts. These tests hold the generator to it.

THE DEFECTS THESE TESTS PIN DOWN
    D1  Absent amount/date were substituted into the operative clause, producing
        "a distribution ... is to be made to X on or about not recorded (date),
        in the amount of not recorded (amount)". Not a notice of anything, and it
        cannot be sent. The spec requires a refusal without amount/purpose.
    D2  The closing line pointed at a date that was not in the record ("the
        distribution is to be made on or about the date stated above" with no
        date anywhere) — the same H3 class of dangling cross-reference fixed in
        the denial document.
    D3  The registry ai_prompt_template told Trust Assistant to state the
        distribution "was made in accordance with the trust's distribution
        standards and the trustee's fiduciary duty" — past tense, approved, and
        standards-compliant. All three are on the spec's banned list.
"""
import os
import sys

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

from routers.minutes import (  # noqa: E402
    generate_beneficiary_distribution_notice_content as gen_notice,
)
from routers.template_registry import TEMPLATE_REGISTRY  # noqa: E402


FULL = {
    "beneficiary_name": "Sarah Chen",
    "distribution_amount": "$15,000",
    "distribution_purpose": "Fall semester tuition at Brigham Young University.",
    "distribution_date": "2026-09-01",
    "trustee_name": "Jeffrey Kohler",
    "article_ref_distribution": "Article IV, Section 4.2",
}


def gen(**overrides):
    data = dict(FULL)
    data.update(overrides)
    return gen_notice(data)


# ── D1: an absent fact is never substituted into the operative clause ────────
def test_d1_blank_amount_never_reads_as_not_recorded_in_the_sentence():
    """'in the amount of not recorded (amount)' is not a notice of anything."""
    doc = gen(distribution_amount="")
    assert "amount of not recorded" not in doc.lower()
    # The absence must still be visible, just not inside the operative clause.
    assert "Amount: not recorded." in doc


def test_d1_blank_date_never_reads_as_not_recorded_in_the_sentence():
    doc = gen(distribution_date="")
    assert "on or about not recorded" not in doc.lower()


def test_d1_no_internal_placeholder_vocabulary_leaks():
    """'(date)' / '(amount)' / '(trustee)' are internal notation, not prose."""
    for blank in ("distribution_date", "distribution_amount", "trustee_name", "distribution_purpose"):
        doc = gen(**{blank: ""})
        for token in ("not recorded (date)", "not recorded (amount)",
                      "not recorded (trustee)", "not recorded (purpose)",
                      "not recorded (beneficiary)"):
            assert token not in doc, f"internal placeholder leaked: {token!r}"


def test_d1_blank_purpose_states_the_absence_once():
    doc = gen(distribution_purpose="")
    assert doc.count("not recorded") >= 1
    # No duplicated Purpose line, and no double sentence about the same fact.
    assert doc.count("Purpose:") == 1


# ── D2: no reference to a fact the record does not contain ──────────────────
def test_d2_no_date_means_no_pointer_to_a_date_stated_above():
    doc = gen(distribution_date="")
    assert "the date stated above" not in doc.lower()
    assert "no date for the distribution" in doc.lower()


def test_d2_recorded_date_is_pointed_at():
    doc = gen(distribution_date="2026-09-01")
    assert "on or about 2026-09-01" in doc
    assert "subject to the terms of the trust instrument" in doc


# ── amount is reproduced, never coerced ────────────────────────────────────
@pytest.mark.parametrize("amount", ["$15,000", "15,000.00", "$500 per month",
                                    "one-half of the January dividend", "15,000"])
def test_amount_reproduced_verbatim(amount):
    doc = gen(distribution_amount=amount)
    assert amount in doc, "the recorded amount was reformatted"


def test_amount_is_never_double_prefixed():
    doc = gen(distribution_amount="$15,000")
    assert "$$" not in doc


# ── tense: a notice announces, it never reports a completed act ────────────
@pytest.mark.parametrize("phrase", [
    "has been distributed",
    "was distributed",
    "has been paid",
    "was paid",
    "distribution has been made",
    "approved by the trustees",
    "in accordance with the trust's distribution standards",
    "distribution was made",
])
def test_never_reads_as_a_completed_distribution(phrase):
    doc = gen().lower()
    assert phrase not in doc, f"notice read as a completed act: {phrase!r}"


@pytest.mark.parametrize("phrase", [
    "has been sent",
    "has been delivered",
    "has been received",
    "notice was given",
])
def test_never_claims_the_notice_was_delivered(phrase):
    """The generator cannot know delivery happened; asserting it is a false record."""
    assert phrase not in gen().lower()


def test_notice_states_intention_not_decision():
    doc = gen()
    assert "announces the Trustees' intention" in doc
    # And it says so about a future act.
    assert "is to be made" in doc


# ── D3: the assistant prompt must not instruct the banned claims ───────────
def test_d3_ai_prompt_does_not_instruct_banned_claims():
    """The prompt is what Trust Assistant is told to write. If it asks for a
    standards-compliance claim, the assistant will produce one."""
    prompt = TEMPLATE_REGISTRY["beneficiary_distribution_notice"]["ai_prompt_template"].lower()
    banned = [
        "was made in accordance with the trust's distribution standards",
        "in accordance with the trust's distribution",
        "documenting the approved distribution",
    ]
    for phrase in banned:
        assert phrase not in prompt, f"ai_prompt_template instructs a banned claim: {phrase!r}"

    # "fiduciary duty" appears only as something the assistant is told NOT to
    # claim. Check the sentence it sits in, not the bare phrase.
    if "fiduciary duty" in prompt:
        idx = prompt.find("fiduciary duty")
        sentence = prompt[max(0, idx - 200):idx]
        assert "do not state" in sentence, (
            "ai_prompt_template mentions fiduciary duty outside a prohibition"
        )


def test_d3_ai_prompt_states_prospective_tense():
    prompt = TEMPLATE_REGISTRY["beneficiary_distribution_notice"]["ai_prompt_template"].lower()
    assert "prospective" in prompt
    assert "has not yet been made" in prompt


# ── walkability: the assistant must be able to explain every question ──────
def test_every_field_has_help_text():
    """Required and optional alike — the assistant asks the optional ones too."""
    fields = TEMPLATE_REGISTRY["beneficiary_distribution_notice"]["fields"]
    missing = [f["name"] for f in fields if not f.get("help")]
    assert not missing, f"fields the assistant cannot explain: {missing}"


def test_help_text_is_not_a_restatement_of_the_label():
    for f in TEMPLATE_REGISTRY["beneficiary_distribution_notice"]["fields"]:
        help_text = f.get("help", "")
        label = f["label"].rstrip(":").lower()
        assert len(help_text) > 60, f"{f['name']} help is too thin to explain anything"
        assert help_text.lower() != label

# ── "on or about" is a preposition for a date, not for a timing phrase ──────
@pytest.mark.parametrize("timing", [
    "on receipt of the fall tuition bill",
    "within 30 days",
    "as soon as reasonably practicable",
    "when the property is sold",
])
def test_timing_phrase_never_gets_a_date_preposition(timing):
    """Independent review 2026-12-30 found: 'on or about on receipt of the fall
    tuition bill' and 'on or about within 30 days'. Ungrammatical, and it changes
    what the trustee recorded — a timing phrase carries its own preposition."""
    doc = gen(distribution_date=timing)
    assert "on or about on " not in doc
    assert "on or about within" not in doc
    assert "on or about as soon" not in doc
    assert "on or about when" not in doc
    # And the recorded phrase is reproduced verbatim.
    assert timing in doc


@pytest.mark.parametrize("date", ["2026-09-01", "September 2026", "09/01/2026"])
def test_a_real_date_still_reads_on_or_about(date):
    doc = gen(distribution_date=date)
    assert f"on or about {date}" in doc


# ── a nameless notice is refused, not rendered ─────────────────────────────
def test_blank_beneficiary_refuses_rather_than_rendering_a_blank_addressee():
    """A direct call used to render 'to , for the following purpose' — a document
    that looks complete and names nobody. It cannot be delivered to anyone."""
    with pytest.raises(Exception) as exc:
        gen_notice({"distribution_amount": "$15,000",
                    "distribution_purpose": "Tuition."})
    assert "Beneficiary" in str(exc.value)

# ── the notice is NOT wrapped in the meeting shell ─────────────────────────
def _wrapped(**over):
    from routers.minutes import generate_template_document
    data = dict(FULL)
    data.update(over)
    return generate_template_document(
        {"name": "The Kohler Family Trust", "trustees": ["Jeffrey Kohler", "Ann Kohler"]},
        "beneficiary_distribution_notice", data,
    )


@pytest.mark.parametrize("unsupported", [
    "CERTIFICATION",
    "true and complete record of the action",
    "Date of Action",
    "MATTERS CONSIDERED AND RESOLUTIONS ADOPTED",
    "ADJOURNMENT",
    "quorum",
])
def test_notice_is_not_wrapped_in_the_meeting_shell(unsupported):
    """Independent review 2026-12-30: the shell certified a 'record of the action'
    on a document that announces a distribution that has not happened, signed by
    every trustee when one trustee gives the notice. A notice is given, not
    adopted or certified."""
    assert unsupported.lower() not in _wrapped().lower()


def test_notice_still_identifies_sender_and_recipient():
    doc = _wrapped()
    assert "To: Sarah Chen" in doc
    assert "From: Jeffrey Kohler" in doc


# ── the frontend must not coerce a recorded amount to a number ─────────────
def test_frontend_builder_passes_amount_through_as_text():
    """parseNumberOrBlank turned '$500 per month' into null, so a recorded
    instalment reached the generator as a missing fact and the notice claimed the
    amount was not recorded."""
    import pathlib
    js = pathlib.Path(
        os.path.join(BACKEND, "..", "frontend", "src", "pages",
                     "minutesTemplateForm", "templateDataBuilders.js")
    ).read_text()
    start = js.find("const buildBeneficiaryDistributionNotice")
    assert start > -1
    block = js[start:start + 900]
    assert "distribution_amount: distributionNoticeData.distribution_amount" in block
    assert "parseNumberOrBlank(distributionNoticeData.distribution_amount)" not in block


# ── a recorded bracket is still a placeholder, wherever it sits ────────────
@pytest.mark.parametrize("field,bracket", [
    ("distribution_purpose", "[Purpose]"),
    ("distribution_date", "[Date]"),
    ("distribution_amount", "[Amount]"),
])
def test_recorded_bracket_in_any_field_is_refused(field, bracket):
    """Independent review 2026-12-30: the refusal list covered Beneficiary Name,
    Trustee Name and Amount only, so '[Purpose]' and '[Date]' passed the ban layer
    and reached the document. A bracket is a blank-fill slot whoever typed it —
    the trustee's own paste of a template value is still nobody's recorded fact."""
    with pytest.raises(Exception) as exc:
        _wrapped(**{field: bracket})
    assert "placeholder" in str(exc.value).lower()


# ── the notice is signed, by the one trustee who gives it ──────────────────
def test_notice_carries_a_single_signatory_block():
    """The spec is singular: 'The notice is signed by a trustee'. Unwrapping the
    shell removed the all-trustees block and left the notice unsigned — a notice
    a trustee cannot sign is not a notice the trustee sent."""
    doc = _wrapped()
    assert "Signed: ____" in doc
    assert "Jeffrey Kohler, Trustee" in doc
    # Exactly one signatory line, and not the second trustee.
    assert doc.count("Signed: ____") == 1
    assert "Ann Kohler" not in doc


def test_no_sender_means_no_signature_line():
    """A blank signature line invites a signature under a name nobody entered."""
    with pytest.raises(Exception) as exc:
        _wrapped(trustee_name="")
    assert "trustee giving this notice is required" in str(exc.value)

