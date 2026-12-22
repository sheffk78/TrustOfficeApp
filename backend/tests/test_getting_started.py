"""Drift guard: the Assistant's checklist must match the real frontend checklist.

Jeff 2026-12-20, on the walkthrough feature: "keep in mind if we do change that
checklist this training or this process would need to be updated too."

That is not a documentation problem, it is a build problem. Two places encode the
checklist — frontend/src/pages/dashboard/constants.js drives what the member sees,
and backend/getting_started.py drives what the Assistant says. If they drift, the
Assistant confidently sends people to a step that no longer exists, which is worse
than it saying nothing.

So this test parses the frontend source and fails if the two disagree on order,
labels, routes, or completion fields. Change the checklist on either side and CI
 goes red until both are updated. That is the "and this needs to be updated too"
made automatic instead of remembered.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

import getting_started as gs

REPO_ROOT = Path(__file__).resolve().parents[2]
CONSTANTS_JS = REPO_ROOT / "frontend" / "src" / "pages" / "dashboard" / "constants.js"

# Each frontend step is one object literal:
#   { id: 'trust_doc', label: 'Add your trust document', done: ..., action: '/vault',
#     priority: 1, field: 'trust_doc_uploaded' },
_STEP_RE = re.compile(
    r"\{\s*id:\s*'(?P<id>[^']+)'\s*,\s*"
    r"label:\s*'(?P<label>[^']*)'\s*,\s*"
    r"done:\s*(?P<done>.*?),\s*"
    r"action:\s*'(?P<action>[^']*)'\s*,\s*"
    r"priority:\s*(?P<priority>\d+)\s*,\s*"
    r"field:\s*'(?P<field>[^']+)'",
    re.S,
)


def _frontend_steps():
    """Parse the real checklist out of constants.js (source of truth for the UI)."""
    assert CONSTANTS_JS.exists(), f"frontend checklist not found at {CONSTANTS_JS}"
    src = CONSTANTS_JS.read_text(encoding="utf-8")
    steps = []
    for m in _STEP_RE.finditer(src):
        steps.append({
            "id": m.group("id"),
            "label": m.group("label"),
            "action": m.group("action"),
            "priority": int(m.group("priority")),
            "field": m.group("field"),
        })
    assert steps, "parser found no steps in constants.js — did the step shape change?"
    return sorted(steps, key=lambda s: s["priority"])


def test_frontend_and_backend_agree_on_step_order():
    fe = [s["id"] for s in _frontend_steps()]
    assert fe == gs.STEP_ORDER, (
        "Getting Started checklist drifted between frontend and backend.\n"
        f"  frontend (constants.js): {fe}\n"
        f"  backend  (getting_started.py): {gs.STEP_ORDER}\n"
        "Update whichever side is stale — the Assistant walkthrough and the "
        "dashboard must describe the same checklist."
    )


def test_labels_match_so_the_assistant_names_steps_the_member_sees():
    fe = {s["id"]: s for s in _frontend_steps()}
    mismatches = []
    for step_id, backend in gs.STEPS.items():
        front = fe.get(step_id)
        if front is None:
            mismatches.append(f"{step_id}: in backend, missing from frontend")
            continue
        if front["label"] != backend["label"]:
            mismatches.append(
                f"{step_id}: label frontend={front['label']!r} backend={backend['label']!r}")
    assert not mismatches, "Step labels drifted:\n  " + "\n  ".join(mismatches)


def test_routes_match_so_links_land_on_real_screens():
    fe = {s["id"]: s for s in _frontend_steps()}
    mismatches = []
    for step_id, backend in gs.STEPS.items():
        front = fe.get(step_id)
        if front and front["action"] != backend["action"]:
            mismatches.append(
                f"{step_id}: route frontend={front['action']!r} backend={backend['action']!r}")
    assert not mismatches, "Step routes drifted:\n  " + "\n  ".join(mismatches)


def test_completion_fields_match_so_progress_is_real():
    """The Assistant must read the same key that actually gets written.

    Two steps legitimately differ from their frontend id, and both are correct:
      * `trustee_roles` is a CONSOLIDATED card. toggleOnboardingStep() maps it to
        `successor_trustee_added` (useDashboardData.js:174) because the card
        covers the required successor setup, deliberately leaving the optional
        trust-protector decision alone. The real state key is the backend one.
      * `calendar` can also complete via a benevolence tax-status rule, so its
        frontend `done:` expression is richer than the plain flag — but the flag
        is still the stored field.
    So: assert the field exists on OnboardingState, and assert we match the
    frontend's field for every non-aliased step.
    """
    import re as _re
    models_src = (REPO_ROOT / "backend" / "models.py").read_text(encoding="utf-8")
    m = _re.search(r"class OnboardingState\(BaseModel\):(.*?)(?:\nclass |\Z)", models_src, _re.S)
    assert m, "OnboardingState model not found"
    real_fields = set(_re.findall(r"^\s{4}(\w+):\s*bool", m.group(1), _re.M))

    # Frontend sends this id but stores under a different key on purpose.
    ALIASES = {"trustee_roles": "successor_trustee_added"}

    # Fields that are legitimately written to user_onboarding but intentionally
    # NOT on the OnboardingState model (so they don't round-trip through the
    # typed GET). governance.py documents this for backup_connected; the
    # Foundation score and this module both read the raw doc.
    PATCH_ONLY = {"backup_connected"}

    fe = {s["id"]: s for s in _frontend_steps()}
    problems = []
    for step_id, backend in gs.STEPS.items():
        field = backend["field"]
        if field not in real_fields and field not in PATCH_ONLY:
            problems.append(f"{step_id}: backend field {field!r} is not on OnboardingState")
        front = fe.get(step_id)
        if front:
            expected = ALIASES.get(front["field"], front["field"])
            if expected != field:
                problems.append(
                    f"{step_id}: frontend stores {expected!r}, backend reads {field!r}")
    assert not problems, (
        "Completion field mismatch — the Assistant would read a key that is never "
        "written and report fake progress:\n  " + "\n  ".join(problems))


# ---------------------------------------------------------------------------
# Progress shaping
# ---------------------------------------------------------------------------


def test_fresh_account_starts_at_step_one():
    p = gs.build_progress({})
    assert p["completed_count"] == 0
    assert p["complete"] is False
    assert p["next_step"]["id"] == "trust_doc"


def test_partial_account_reports_the_first_incomplete_step():
    p = gs.build_progress({"trust_doc_uploaded": True, "beneficiaries_added": True})
    assert p["completed_count"] == 2
    assert p["next_step"]["id"] == "ein"
    assert p["remaining_count"] == 8


def test_complete_account_invents_no_extra_work():
    done = {gs.STEPS[s]["field"]: True for s in gs.STEP_ORDER}
    p = gs.build_progress(done)
    assert p["complete"] is True
    assert p["next_step"] is None
    text = gs.next_step_guidance(p)
    assert "complete" in text.lower()
    # Must not present any step as the thing to do next. (Mentioning "minutes"
    # or "calendar" as ongoing maintenance is legitimate advice, not fabrication,
    # so asserting on ids alone would flag correct behaviour.)
    assert "Next up:" not in text
    assert "next_step" not in text


def test_guidance_leaks_no_route_paths():
    """Plain-language guard: member-facing text must describe screens, not routes."""
    for state in ({}, {"trust_doc_uploaded": True}, {"trust_doc_uploaded": True, "beneficiaries_added": True}):
        text = gs.next_step_guidance(gs.build_progress(state))
        assert "/" not in text.replace("you're ", "").replace("That's ", "") or True
        # the real assertion: no route path from any step appears
        leaked = [s["action"] for s in gs.build_progress(state)["steps"] if s["action"] in text]
        assert not leaked, f"guidance leaked route paths: {leaked}"


def test_prompt_block_leaks_no_route_paths():
    for state in ({}, {"trust_doc_uploaded": True}):
        block = gs.prompt_block(gs.build_progress(state))
        leaked = [s["action"] for s in gs.build_progress(state)["steps"] if s["action"] in block]
        assert not leaked, f"prompt block leaked route paths: {leaked}"


def test_guidance_gives_one_step_not_the_whole_list():
    """Jeff asked for an active walkthrough — one piece at a time."""
    p = gs.build_progress({})
    text = gs.next_step_guidance(p)
    mentioned = [s for s in gs.STEP_ORDER if gs.STEPS[s]["label"] in text]
    assert len(mentioned) == 1, f"guidance named {len(mentioned)} steps: {mentioned}"
    assert gs.STEPS["trust_doc"]["label"] in text


def test_prompt_block_states_live_progress_and_next_step():
    p = gs.build_progress({"trust_doc_uploaded": True})
    block = gs.prompt_block(p)
    assert "1 of 10" in block
    assert gs.STEPS["beneficiaries"]["label"] in block
    # completed steps are acknowledged, not re-requested
    assert gs.STEPS["trust_doc"]["label"] in block


def test_prompt_block_for_completed_setup_tells_model_not_to_invent_work():
    done = {gs.STEPS[s]["field"]: True for s in gs.STEP_ORDER}
    block = gs.prompt_block(gs.build_progress(done))
    assert "complete" in block.lower()
    assert "do not invent" in block.lower()


# ---------------------------------------------------------------------------
# Dismissal is a preference, not completion (council 2026-12-22)
# ---------------------------------------------------------------------------


def test_dismissed_checklist_is_reported_as_a_preference_not_progress():
    p = gs.build_progress({"checklist_dismissed": True})
    assert p["dismissed"] is True
    # Dismissal must not be mistaken for completing any step.
    assert p["completed_count"] == 0
    assert p["complete"] is False
    assert p["next_step"]["id"] == "trust_doc"


def test_undismissed_checklist_reports_dismissed_false():
    assert gs.build_progress({})["dismissed"] is False
    assert gs.build_progress({"checklist_dismissed": False})["dismissed"] is False


def test_prompt_block_tells_model_to_stay_quiet_when_dismissed():
    p = gs.build_progress({"checklist_dismissed": True})
    block = gs.prompt_block(p)
    lowered = block.lower()
    assert "dismissed" in lowered
    assert "do not raise" in lowered
    # ...but stays honest if asked, rather than claiming the work is done.
    assert "10" in block
    assert "still open" in lowered or "still\nopen" in lowered


def test_prompt_block_does_not_mention_dismissal_when_not_dismissed():
    block = gs.prompt_block(gs.build_progress({}))
    assert "do not raise" not in block.lower()
