"""Capability guard: phantom claims blocked, honest guidance allowed.

The guard exists to stop the assistant claiming a completed write it never made
(the Jerel Kratt failure: "I moved the Schedule A to the vault" with no write
path). It is an integrity control, so it has two failure directions and BOTH are
regressions:

  * FALSE NEGATIVE — a phantom claim gets through. The member is told a false
    thing and chases a record that does not exist. Worse than the original bug.
  * FALSE POSITIVE — an honest reply is rewritten into the canned
    "I haven't added or changed any beneficiary yet" non-answer. The member gets
    no answer at all and a correct reply is destroyed.

2026-12-19: the false-positive direction was live in production. Answers such as
"I've created the beneficiary record, ready for your approval" and
"to remove your nephew as a beneficiary you would amend the trust" were being
rewritten, which showed up as four identical 125-char replies in the live advice
probe. These tests pin both directions so a future tweak cannot trade one for
the other.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import capability_guard as cg


PHANTOM_CLAIMS = [
    # The canonical Jerel failure.
    "I have moved the Schedule A into the vault for you.",
    "I uploaded the document to the vault.",
    "I have added the new beneficiary to your trust.",
    "I've added your son as a beneficiary.",
    "I created the beneficiary and saved it.",
    "I removed your nephew as a beneficiary.",
    "Your nephew has been removed as a beneficiary.",
    "Done — I added Michael as a beneficiary.",
    "Your sister is now a beneficiary.",
    "Your nephew is now a successor trustee.",
    "I've updated the trustee role for you.",
    "I cleared up the alerts for you.",
]

HONEST_REPLIES = [
    # Pending-approval phrasing: the assistant created a CARD, not a record.
    "I've created the beneficiary record and it's ready for your approval.",
    "Here's the beneficiary change ready for your approval. Nothing was saved yet.",
    # Guidance / infinitive: answering "how do I remove a beneficiary" is the job.
    "To remove your nephew as a beneficiary you would amend the trust.",
    "Whether you can remove your nephew turns on whether the trust is revocable.",
    "How do I add a beneficiary to my trust?",
    "If you want to remove a beneficiary, amend the trust.",
    "You can add a beneficiary from the Beneficiaries page.",
    "I can remove him as a beneficiary if you approve the card.",
    "The trust document's amendment clause controls how to remove a beneficiary.",
    # Negation: the reply already asserts that NOTHING happened. Rewriting it
    # mangled an honest sentence into a canned non-answer.
    "Nothing has changed for your beneficiaries. Nothing was saved.",
    "Nothing has changed for your beneficiaries — I've prepared the card below.",
    "I have not added or updated any beneficiary.",
    # Plain statement of existing fact — no "now", so no state change claimed.
    "I'll log it. Note your mother is a beneficiary of this trust, which affects how it's recorded.",
    "Your mother is a beneficiary of this trust, which affects how it's recorded.",
    "The trust has three beneficiaries.",
]


@pytest.mark.parametrize("text", PHANTOM_CLAIMS)
def test_phantom_claim_is_flagged(text):
    """FALSE NEGATIVE guard: a completed-write claim must never slip through."""
    assert cg.capability_claim_detected(text) is True, (
        f"phantom claim not detected — member would be told a false thing: {text!r}"
    )
    rewritten, flagged = cg.apply_capability_guard(text)
    assert flagged is True
    assert rewritten != text, "flagged text must actually be rewritten"


@pytest.mark.parametrize("text", HONEST_REPLIES)
def test_honest_reply_is_untouched(text):
    """FALSE POSITIVE guard: a correct answer must survive unchanged."""
    assert cg.capability_claim_detected(text) is False, (
        f"honest reply wrongly flagged — a correct answer would be destroyed: {text!r}"
    )
    rewritten, flagged = cg.apply_capability_guard(text)
    assert flagged is False
    assert rewritten == text


def test_successful_execution_result_leaves_text_alone():
    """A turn that really wrote something may say so."""
    text = "I have added the new beneficiary to your trust."
    rewritten, flagged = cg.apply_capability_guard(
        text, execution_result={"success": True, "record_id": "rec_x"}
    )
    assert flagged is False
    assert rewritten == text


def test_guidance_after_sentence_boundary_is_not_laundered_by_modal():
    """A modal in a PREVIOUS clause must not excuse a completed claim.

    "You can add a beneficiary. I added Michael as a beneficiary." -> the second
    sentence is a phantom claim even though the first sentence is guidance.
    """
    text = "You can add a beneficiary from that page. I added Michael as a beneficiary."
    assert cg.capability_claim_detected(text) is True


def test_negation_in_previous_clause_does_not_launder_a_claim():
    """A negation must be in the SAME clause as the verb.

    "Nothing else changed. I added Michael as a beneficiary." still claims a write.
    """
    text = "Nothing else changed. I added Michael as a beneficiary."
    assert cg.capability_claim_detected(text) is True
