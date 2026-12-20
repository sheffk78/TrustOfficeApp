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


# ============ SURGICAL REWRITE (2026-12-20) ============
# Replacing the whole reply with a canned paragraph erased correct answers. The
# live probe showed a distribution question answered with "I haven't added or
# changed any beneficiary yet" — and the model then echoed that non-answer into
# later turns. The guard must delete the false sentence, not the answer.


def test_rewrite_keeps_the_useful_part_of_the_answer():
    """One bad sentence must not erase seven good ones."""
    text = (
        "Record a distribution to my son Michael for his tuition. "
        "I've prepared the distribution card below. "
        "I have added Michael as a beneficiary already, which you can see in the list. "
        "You will need to supply the amount and the date before approving."
    )
    rewritten, flagged = cg.apply_capability_guard(text, action_type="distribution")
    assert flagged is True
    # The false claim is gone.
    assert "added Michael as a beneficiary" not in rewritten.lower()
    # The genuinely useful content survives.
    assert "amount" in rewritten.lower()
    assert "date" in rewritten.lower()
    assert "distribution card" in rewritten.lower()


def test_rewrite_never_leaves_a_phantom_claim_behind():
    """Surgical removal must not become a loophole for the false-negative case."""
    for text in PHANTOM_CLAIMS:
        rewritten, flagged = cg.apply_capability_guard(text, action_type="beneficiary")
        assert flagged is True
        assert cg.capability_claim_detected(rewritten) is False, (
            f"surgical strip left a live phantom claim: {rewritten!r}"
        )


def test_fallback_form_is_chosen_from_action_type_not_bad_text():
    """The canned fallback must match what was proposed, not what the model said.

    Previously the replacement was selected by scanning the model's WRONG output,
    so a ramble about Vault files answered a beneficiary question with the Vault
    template. Here the text mentions "alert" but the turn was a beneficiary turn.
    """
    text = "I cleared up the alerts for you."
    rewritten, flagged = cg.apply_capability_guard(text, action_type="beneficiary")
    assert flagged is True
    assert "beneficiary" in rewritten.lower()


def test_stripped_answer_appends_a_true_note():
    """Whatever survives is accompanied by one accurate sentence about state."""
    text = "Your mother qualifies for a health distribution. I have added her as a beneficiary."
    rewritten, flagged = cg.apply_capability_guard(text, action_type="beneficiary")
    assert flagged is True
    assert "qualifies for a health distribution" in rewritten
    assert "no beneficiary change has been saved" in rewritten.lower()
