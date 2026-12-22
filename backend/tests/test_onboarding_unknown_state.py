"""Unknown onboarding state must never be spoken as zero progress (2026-12-22).

Bug this locks: load_progress() caught a failed db.user_onboarding read and
returned build_progress({}) — byte-identical to a brand-new member. A member nine
steps in, hitting one mongo hiccup, was told "You're 0 of 10 through setup. Next
up: Add your trust document." Same defect class as the structure_summary false
zero fixed in f757140: asserting a fact the code failed to measure.

The council's amendment 1 (2026-12-22) made this release-blocking:
"if freshness can't be established, suppress state-specific recommendations
rather than treating unknown as incomplete."

Guarantees:
  (a) a failed read is marked state_unknown, never a silent zero
  (b) unknown suppresses next_step and completion — no invented work, no
      invented progress
  (c) guidance and prompt block both refuse to narrate a count
  (d) a genuine new member (empty doc, successful read) still gets step one —
      the fix must not mute normal onboarding
"""
import asyncio
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "test_onboarding_unknown")
os.environ.setdefault("JWT_SECRET", "test-secret-onboarding-unknown")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
os.environ.setdefault("RATE_LIMIT_DISABLED", "1")

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import getting_started as gs


class _FailingCollection:
    async def find_one(self, *a, **kw):
        raise RuntimeError("mongo timeout")


class _FailingDB:
    user_onboarding = _FailingCollection()


class _EmptyCollection:
    async def find_one(self, *a, **kw):
        return None


class _EmptyDB:
    user_onboarding = _EmptyCollection()


def _load(db, user_id="u1"):
    return asyncio.run(gs.load_progress(db, user_id))


# ---------------------------------------------------------------- (a) --------

def test_failed_read_is_marked_unknown():
    p = _load(_FailingDB())
    assert p["state_unknown"] is True


def test_failed_read_is_not_mistaken_for_a_new_member():
    """The exact regression: unknown and empty used to be the same dict."""
    unknown = _load(_FailingDB())
    fresh = _load(_EmptyDB())
    assert unknown != fresh
    assert unknown["state_unknown"] is True
    assert fresh["state_unknown"] is False


# ---------------------------------------------------------------- (b) --------

def test_unknown_suppresses_next_step_and_completion():
    p = _load(_FailingDB())
    assert p["next_step"] is None, "must not nominate a step to do"
    assert p["complete"] is False, "must not claim the checklist is done"


def test_unknown_marks_no_step_done():
    """We observed nothing, so we claim nothing — in either direction."""
    p = _load(_FailingDB())
    assert all(s["done"] is False for s in p["steps"])


# ---------------------------------------------------------------- (c) --------

def test_guidance_refuses_to_narrate_a_count():
    text = gs.next_step_guidance(_load(_FailingDB()))
    assert "can't see your setup checklist" in text.lower()
    assert " of 10" not in text, f"invented a progress figure: {text!r}"
    assert "next up" not in text.lower()


def test_prompt_block_forbids_claiming_progress():
    block = gs.prompt_block(_load(_FailingDB()))
    lowered = block.lower()
    assert "failed to load" in lowered
    assert "do not state or imply a progress count" in lowered
    assert "progress:" not in lowered, "the model was handed a count anyway"
    assert "next step:" not in lowered, "the model was handed a next step anyway"


def test_prompt_block_does_not_imply_nothing_is_done():
    """The failure mode we are killing: 'you haven't started yet.'"""
    lowered = gs.prompt_block(_load(_FailingDB())).lower()
    assert "do not suggest they have not started" in lowered


# ---------------------------------------------------------------- (d) --------

def test_genuine_new_member_still_gets_step_one():
    """The fix must not mute normal onboarding."""
    p = _load(_EmptyDB())
    assert p["state_unknown"] is False
    assert p["next_step"]["id"] == "trust_doc"
    assert "Next up" in gs.next_step_guidance(p)


def test_healthy_read_is_untouched():
    class _DocCollection:
        async def find_one(self, *a, **kw):
            return {"user_id": "u1", "trust_doc_uploaded": True,
                    "beneficiaries_added": True}

    class _DB:
        user_onboarding = _DocCollection()

    p = asyncio.run(gs.load_progress(_DB(), "u1"))
    assert p["state_unknown"] is False
    assert p["completed_count"] == 2
    assert p["next_step"]["id"] == "ein"
    block = gs.prompt_block(p)
    assert "Progress: 2 of 10 complete." in block
    assert "failed to load" not in block.lower()


def test_dismissed_preference_survives_unknown_state():
    """Dismissal lives on the same unreadable doc, so it degrades to not-dismissed
    without crashing — and without inventing a preference we couldn't read."""
    p = _load(_FailingDB())
    assert p["dismissed"] is False
    assert "do not raise" not in gs.prompt_block(p).lower()


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-v"]))
