"""The assistant must not fabricate an action card in prose.

Why this exists (live walkthrough, 2027-01-01): asked to appoint an additional
trustee, the assistant produced a fully formatted "## Action Card" section with a
| Field | Value | table, ended with "approve the card and I'll finalize it", and
attached no card — `action_card` was null and the intent had been classified
`general_chat`. The member had nothing to approve.

That failure is invisible to a unit test of the card builder, because the card
builder was never called. What is testable is the instruction: the prompt must
forbid imitating the card, and the classifier must treat a named trust document
as a minutes request rather than general chat.
"""
from pathlib import Path

PROMPTS = Path(__file__).resolve().parents[1] / "prompts"


def _read(name: str) -> str:
    return (PROMPTS / name).read_text()


def test_system_prompt_forbids_drawing_an_action_card():
    text = _read("chat_system_actions.md")
    lowered = text.lower()
    assert "never draw an action card yourself" in lowered, (
        "chat_system_actions.md no longer forbids fabricating a card. Without it "
        "the model will keep rendering card-shaped markdown that has no card behind it."
    )
    # The specific imitation shapes that actually appeared in production.
    assert "no \"## action card\"" in lowered or "## action card" in lowered, (
        "The ban should name the headings it forbids, not just state a principle."
    )
    assert "field | value" in lowered, (
        "The field-table imitation was the convincing part of the fake card; name it."
    )


def test_classifier_treats_a_named_document_as_a_minutes_request():
    text = _read("intent_classifier.md")
    assert "log_minutes" in text
    lowered = text.lower()
    assert "a named document is a minutes request" in lowered, (
        "Without this the classifier sends 'appoint my sister as an additional "
        "trustee' to general_chat, where no requires_write action exists and so "
        "no card is generated."
    )
    # Concrete phrasings, so the rule is anchored to real requests.
    for phrase in ("additional trustee", "investment policy", "situs"):
        assert phrase in lowered, f"missing worked example: {phrase}"


def test_classifier_distinguishes_document_creation_from_questions():
    """A question about a document is not a request to create it — the rule must
    not swallow ask_knowledge, or the assistant starts generating records for
    people who only asked what something means."""
    text = _read("intent_classifier.md")
    assert "ask_knowledge" in text
    lowered = text.lower()
    assert "where is the minutes button" in lowered, (
        "The existing broken-vs-question distinction should still be present; "
        "removing it makes every question about minutes into a write."
    )
