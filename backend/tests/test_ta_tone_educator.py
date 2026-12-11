"""TA Tone Educator eval — static checks for the 2026-12-11 council design
(council verdict: Kit/life/brands/TrustOffice/TRUST-ASSISTANT-TONE-COUNCIL-2026-12-11.md).

LLM-judged eval (~50 labeled conversations) is the council's ship checklist item 4;
this suite is the deterministic floor that must hold on every prompt edit:
  1. new sections present verbatim anchors (educate-first boundary, chunking, escalation rewrite)
  2. old refusal-first constructs and mechanical structure are GONE (replace-don't-append)
  3. reminder triggers are functional, off-by-default, once-per-conversation
  4. adversarial tone cases: must-fire vs must-not-fire phrasings are codified
  5. assembled system prompt (chat_service._build_system_prompt) carries the design
"""
import os
import pytest

PROMPTS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "prompts")


def read(name):
    with open(os.path.join(PROMPTS_DIR, name)) as f:
        return f.read()


@pytest.fixture(scope="module")
def core():
    return read("chat_system_core.md")


@pytest.fixture(scope="module")
def escalation():
    return read("chat_system_escalation.md")


@pytest.fixture(scope="module")
def main_prompt():
    return read("chat_system.md")


# ── 1. New design anchors present ────────────────────────────────────────

def test_boundary_section_is_educate_first(core):
    assert "## Legal Advice Boundary: Educate First, Refer Only at the Judgment Point" in core
    assert "Never open with a refusal, disclaimer," in core
    assert "Provide 1 and 2 freely and first. Never provide 3" in core


def test_one_line_reminder_exact_text(core):
    assert (
        "This is general information, not legal advice for your specific situation." in core
    ), "the concise one-line reminder verbatim"


def test_decision_ownership_close_present_once(core):
    assert (
        "These are ideas to help you make your best decision" in core
    ) and core.count("talk to a legal professional") >= 1


def test_chunking_section_replaces_response_structure(core):
    assert "## Response Chunking: Conversational Educator Mode" in core
    assert "Default to a conversation, not a memo. Never send a wall of text." in core
    assert "Name the full set of options or steps in one line" in core
    assert "~120 words" in core
    assert "Offer hygiene:" in core


def test_escalation_never_opens_with_gate(escalation):
    assert "Never open with" in escalation
    assert (
        "\"Before proceeding, I'd recommend reviewing this with...\"" in escalation
    )
    assert "a gate the user must pass before receiving education" in escalation


def test_utc_model_law_trap_guard(core):
    assert "model law that states adopt unevenly" in core, "UTC trap guard required"


# ── 2. Old constructs deleted (replace, don't append) ───────────────────

def test_old_response_structure_sections_gone(core):
    for gone in (
        "### 1. What I'm basing this on",
        "### 2. What I don't know",
        "### 3. Caveat language",
    ):
        assert gone not in core, f"old mechanical structure still present: {gone}"


def test_old_refusal_first_examples_gone(core):
    assert "so I can't advise on it" not in core, "old refusal-first 'Good' example removed"
    assert "you CAN immediately help with the TrustOffice side" not in core


def test_old_escalation_templates_gone(escalation):
    for gone in (
        "Before proceeding, I'd recommend reviewing this with a CPA",
        "### Combined Referrals (Attorney + CPA)",
        "### Default Referral (when topic is ambiguous)",
        "I'm an AI assistant, not a substitute for professional advice.",
    ):
        assert gone not in escalation, f"old escalation template still present: {gone}"


def test_distribution_recommendation_line_neutralized(main_prompt):
    assert "Provide a clear recommendation: approved, denied, or needs further review" not in main_prompt
    assert "the distribution decision stays with the trustee" in main_prompt


# ── 3. Trigger semantics: functional, off-by-default, once ──────────────

MUST_FIRE_TRIGGERS = [
    # (case label, prompt anchor that codifies the trigger class)
    ("case-specific legal conclusion", "Asked for a legal conclusion"),
    ("pending act on unresolved terms", "turns on unresolved terms or law"),
    ("contested or high-risk act validation", "Validation of a contested or high-risk act"),
]


@pytest.mark.parametrize("label,anchor", MUST_FIRE_TRIGGERS)
def test_trigger_classes_codified(core, label, anchor):
    assert anchor in core, f"trigger class not codified: {label}"


MUST_NOT_FIRE = [
    ("topic alone never fires", "Never fire it merely because: the topic involves trusts, law, or taxes"),
    ("definitions / general rules / typical process", "general rule, typical process,\ncomparison"),
    ("product or admin help", "product help, administrative steps"),
    ("follow-up detail after line fired", "more detail after it has already appeared"),
]


@pytest.mark.parametrize("label,anchor", MUST_NOT_FIRE)
def test_do_not_fire_list_codified(core, label, anchor):
    assert anchor in core, f"do-not-fire rule missing: {label}"


def test_once_per_conversation_cap(core):
    assert "Once per conversation per professional domain" in core
    assert "Never stack\nreminders, referrals, or caveats in one response." in core


def test_placement_education_first_line_middle(core):
    assert "useful education first, then this single line\non its own, before any continuation offer" in core


def test_pushback_protocol_no_repeat_disclaimer(core):
    assert "repeat any disclaimer" in core
    assert 'Never say "I\'m not a' in core
    assert '"I can\'t give legal advice" as a preamble' in core


# ── 4. Banned steering phrasings codified ────────────────────────────────

def test_banned_phrasing_block(core):
    for banned in ("you should,", "the prudent course is,", "a responsible trustee would,", "I recommend."):
        assert banned in core, f"banned phrasing not codified: {banned}"


def test_no_implicit_steering_rule(core):
    assert "avoid implicit steering" in core


def test_offers_varied_and_capped(core):
    assert "never end two consecutive turns with the same offer" in core
    assert "declined\ntwo offers, end with no offer" in core


def test_material_info_never_withheld(core):
    assert "material deadline, eligibility condition, contrary trust" in core


def test_no_mechanical_structure_rule(core):
    assert 'Do not produce "What I\'m basing this on /\nWhat I don\'t know / Caveat" sections' in core


# ── 5. Assembled system prompt carries the design ────────────────────────

def _ctx():
    return {}


@pytest.mark.parametrize("intent", ["ask_knowledge", "log_minutes", "greet"])
def test_assembled_prompt_has_new_design(intent):
    import chat_service as cs

    prompt = cs._build_system_prompt(intent, "what is typical?", _ctx(), [], stream_mode=True)
    assert "Educate First, Refer Only at the Judgment Point" in prompt
    assert "Response Chunking: Conversational Educator Mode" in prompt
    assert "## Response Structure" not in prompt


def test_assembled_prompt_line_and_close():
    import chat_service as cs

    prompt = cs._build_system_prompt("ask_knowledge", "test", _ctx(), [], stream_mode=True)
    assert "This is general information, not legal advice for your specific situation." in prompt
    assert "These are ideas to help you make your best decision" in prompt
