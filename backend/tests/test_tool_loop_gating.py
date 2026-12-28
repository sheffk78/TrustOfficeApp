"""Which turns the grounded tool loop is allowed to answer.

The loop answers in one burst and can only read. Both properties are wrong for
some turns, and getting that wrong is user-visible:

* An action turn ("add an asset") ends in an approval card built by the
  deterministic path. If the loop took it, the card never appears and the member
  is told the change happened. That is the bug these tests exist to prevent.
* A greeting does not need a tool, and paying a burst-only reply for "hi" is a
  visible regression from today's token-by-token stream.
"""

import pytest

import tool_loop


class TestRecordQuestionsGetTools:
    """Questions about the member's own records must be grounded."""

    @pytest.mark.parametrize("intent", ["ask_knowledge"])
    def test_grounded_intents_use_tools(self, intent):
        assert tool_loop.should_use_tools(intent, "anything at all") is True

    def test_review_document_is_deterministic_not_grounded(self):
        """review_document renders a vault locator card, so it must not be grounded.

        Pinned explicitly because the intent name reads like document Q&A and is
        the easiest one to 'fix' in the wrong direction.
        """
        assert tool_loop.should_use_tools("review_document", "find my trust") is False

    @pytest.mark.parametrize(
        "message",
        [
            "Who are the trustees of my trust?",
            "What assets are on my Schedule A?",
            "What does my trust document say about cryptocurrency?",
            "According to my trust, can I remove a beneficiary?",
            "How many items are in my vault?",
        ],
    )
    def test_record_phrasing_uses_tools_even_with_generic_intent(self, message):
        assert tool_loop.should_use_tools("general_chat", message) is True

    def test_record_question_that_also_reads_as_a_deadline_question(self):
        """Wording alone cannot beat the intent: check_deadlines owns the card.

        "What are my deadlines this month?" matches the "my deadline" marker, but
        it classifies as check_deadlines and renders a deadline card. The intent
        wins, and the card is what the member should see.
        """
        assert tool_loop.should_use_tools(
            "check_deadlines", "What are my deadlines this month?"
        ) is False


class TestActionTurnsAreNeverGrounded:
    """The dangerous case: a write turn must reach its approval card."""

    @pytest.mark.parametrize(
        "intent",
        [
            "add_asset",
            "contribute_asset",
            "update_asset",
            "log_minutes",
            "create_distribution",
            "create_beneficiary",
            "remove_beneficiary",
            "schedule_task",
            "add_transaction",
            "upload_document",
            "prepare_funding",
            "change_settings",
        ],
    )
    def test_write_intents_keep_the_deterministic_path(self, intent):
        assert tool_loop.should_use_tools(intent, "add a new brokerage account") is False

    @pytest.mark.parametrize(
        "intent",
        [
            "check_compliance",
            "deadline_inbox",
            "financial_overview",
            "weekly_digest",
            "health_check",
            "change_brief",
        ],
    )
    def test_card_intents_keep_the_deterministic_path(self, intent):
        """These render a card. Prose from the loop would replace it."""
        assert tool_loop.should_use_tools(intent, "show me where I stand") is False


class TestUntopicalTurnsStayStreamed:
    @pytest.mark.parametrize(
        "message",
        [
            "Hi there",
            "thanks!",
            "Hello",
            "good morning",
            "What is a revocable living trust?",       # education, not their file
            "What states recognize perpetual trusts?",
        ],
    )
    def test_greetings_and_general_education_do_not_use_tools(self, message):
        assert tool_loop.should_use_tools("general_chat", message) is False

    def test_empty_message(self):
        assert tool_loop.should_use_tools("general_chat", "") is False
        assert tool_loop.should_use_tools(None, None) is False


class TestDeterministicIntentsCannotBeOverriddenByWording:
    """A write or card intent must win even when the wording looks like a lookup.

    This is the regression that nearly shipped: "what are my deadlines this
    month?" classifies as check_deadlines and renders a deadline card, but the
    phrase "my deadline" also matches a record marker. Without the
    deterministic-first check the marker list wins and the card is replaced by
    prose. Same shape for any write intent mentioning "my trust".
    """

    @pytest.mark.parametrize(
        "intent,message",
        [
            ("check_deadlines", "What are my deadlines this month?"),
            ("deadline_inbox", "show me everything in my deadline inbox"),
            ("add_asset", "add my trust's brokerage account to schedule a"),
            ("contribute_asset", "contribute this to my trust"),
            ("create_distribution", "distribute from my trust to my beneficiary"),
            ("check_compliance", "am I compliant with my trust requirements?"),
            ("financial_overview", "what is my account worth in my trust?"),
            ("prepare_funding", "prepare funding for my trust account"),
        ],
    )
    def test_card_and_write_intents_win_over_record_phrasing(self, intent, message):
        assert tool_loop.should_use_tools(intent, message) is False


class TestCrisisTurnsNeverGetARecordsLookup:
    """A death, a fraud, or a lawsuit must reach the escalation path.

    "My trustee just passed away, what do I do about my trust?" contains two
    record markers. Answering it with a document lookup would be the worst
    failure mode in this feature, so crisis wording outranks the markers.
    """

    @pytest.mark.parametrize(
        "message",
        [
            "My trustee just passed away, what do I do about my trust?",
            "I think there's fraud on my trust account",
            "Someone stole money from my trust account",
            "We got a subpoena about my trust",
            "I received a creditor claim against my trust",
            "My mother died and I need my trust document, what now?",
            "There's a lawsuit involving my trust",
            "urgent: my beneficiary is being exploited",
        ],
    )
    def test_crisis_wording_beats_record_markers(self, message):
        assert tool_loop.should_use_tools("ask_knowledge", message) is False

    def test_emergency_intent_is_never_grounded(self):
        assert tool_loop.should_use_tools("emergency", "who are my trustees") is False

    def test_ordinary_record_question_is_unaffected(self):
        """Guard against the crisis list being too broad."""
        assert tool_loop.should_use_tools(
            "ask_knowledge", "Who are the trustees of my trust?"
        ) is True


class TestDeterministicSetDoesNotDrift:
    def test_covers_every_action_intent(self):
        """DETERMINISTIC_INTENTS must be a superset of chat_service.ACTION_INTENTS.

        If a new action intent is added there and not here, the loop could take
        that turn and swallow its approval card. Rather than trust review, the
        test pins the relationship.
        """
        import chat_service

        missing = chat_service.ACTION_INTENTS - tool_loop.DETERMINISTIC_INTENTS
        assert not missing, (
            f"action intents missing from tool_loop.DETERMINISTIC_INTENTS: "
            f"{sorted(missing)}"
        )

    def test_grounded_and_deterministic_are_disjoint(self):
        assert not (tool_loop.GROUNDED_INTENTS & tool_loop.DETERMINISTIC_INTENTS)

