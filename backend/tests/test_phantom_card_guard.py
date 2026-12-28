"""Tests for the phantom action-card guard (2026-12-28).

The failure: assistant says "I've prepared the card below" while the turn
emitted no action_card. Reproduced 2/3 on prod before the fix.

The guard must be narrow. Genuine offers ("Want me to prepare that card?")
are honest and must survive untouched -- rewriting them would destroy real
answers, which is the failure mode this codebase already fixed once in
_capability_claims (2026-12-19).
"""
import pytest

from capability_guard import (
    phantom_card_detected,
    strip_phantom_card_claims,
)

# The exact phrasings captured from production on 2026-12-28.
PHANTOM = [
    "I can record the asset for you right now — I've prepared the card below. "
    "Tell me the property description and value if you want them included "
    "before you approve.",
    "I can record it for you right now. I've prepared the asset record below — "
    "tell me the property description and value if you want them on the card "
    "before you approve, or approve as-is and I'll add what I have.",
    "I've prepared the card below for your review.",
    "The card below has everything I could infer.",
    "Have a look at the action card underneath.",
    "Approve as-is and we can fill in the details after.",
]

# Honest text that must never be rewritten.
HONEST = [
    # An offer, not a claim.
    "If the property is being contributed into the trust, I can do both at "
    "once. Want me to prepare that card?",
    "Tell me the property and I'll build the action card to add it to "
    "Schedule A.",
    # Plain guidance with no claim at all.
    "Schedule A is the trust's asset inventory — that's where real property "
    "goes. Open it from the Money section.",
    # Past-tense approval after a real write is handled by the other guard;
    # this guard must not fire on it.
    "You approved the contribution, so the asset now appears on your "
    "Schedule A.",
]


@pytest.mark.parametrize("text", PHANTOM)
def test_detects_phantom_card_claims(text):
    assert phantom_card_detected(text, card_present=False) is True


@pytest.mark.parametrize("text", HONEST)
def test_honest_text_not_flagged(text):
    assert phantom_card_detected(text, card_present=False) is False


@pytest.mark.parametrize("text", PHANTOM)
def test_no_flag_when_card_present(text):
    """When a card really was emitted, the claim is true."""
    assert phantom_card_detected(text, card_present=True) is False


def test_strip_keeps_the_useful_sentences():
    text = (
        "There isn't a separate 'add property' menu item — assets are recorded "
        "on your Schedule A page. I've prepared the card below for your review."
    )
    out = strip_phantom_card_claims(text)
    assert "Schedule A" in out          # the real answer survives
    assert "prepared the card" not in out.lower()


def test_strip_returns_empty_when_nothing_real_remains():
    assert strip_phantom_card_claims("I've prepared the card below.") == ""


def test_question_framing_is_not_a_claim():
    # Ends in '?' -> an offer, not an assertion of existence.
    assert phantom_card_detected(
        "I can build that card now — want me to prepare the card below?",
        card_present=False,
    ) is False
