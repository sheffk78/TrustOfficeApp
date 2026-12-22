"""Canonical Getting Started checklist — single source of truth for the walkthrough.

Jeff 2026-12-20: "we have the getting started checklist and trust assistant if
someone was asking what they should do when they get a brand new account... trust
assistant would help people walk through each stage and know where to go. He would
be like an active version of that checklist... And keep in mind if we do change
that checklist this training or this process would need to be updated too."

The maintenance concern is the real design constraint here, so it drives the shape
of this module:

The checklist already existed in two places —
  * frontend/src/pages/dashboard/constants.js  (labels, order, routes)
  * backend/dependencies.py:auto_update_onboarding  (how completion is detected)
Neither is duplicated here. This module holds the STEP DEFINITIONS that the
Assistant must speak (label, route, why-it-matters, how-to), and every completion
fact is read LIVE from db.user_onboarding after auto_update_onboarding() refreshes
it. Nothing about the member's actual progress is ever cached in a prompt.

Why that matters: a prompt that says "step 3 is your EIN" goes stale the moment
the checklist changes. A prompt that says "call get_progress() and read the answer"
cannot go stale — it reports whatever is true right now.

drift_test (backend/tests/test_getting_started.py) parses constants.js and fails
CI if STEP_ORDER here no longer matches the frontend. That is the enforcement
Jeff asked for: change one side, the build breaks until both agree.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional

# Order matters — this is the sequence a member is walked through.
# Must stay in lockstep with constants.js getOnboardingProgress().
STEP_ORDER: List[str] = [
    "trust_doc",
    "beneficiaries",
    "ein",
    "assets",
    "ein_doc",
    "formation_date",
    "minutes",
    "calendar",
    "trustee_roles",
    "backup_connect",
]

# field = the db.user_onboarding key auto_update_onboarding() writes.
# action = the route the frontend already deep-links to (kept identical so the
#          Assistant points members at the same screen as the dashboard card).
STEPS: Dict[str, Dict[str, Any]] = {
    "trust_doc": {
        "label": "Add your trust document",
        "field": "trust_doc_uploaded",
        "where_plain": "your Vault",
        "action": "/vault",
        "why": "Everything else is checked against your actual trust instrument, so this comes first.",
        "how": "Upload the signed trust (and any amendments) to your Vault. PDF or photo of the signed pages both work.",
    },
    "beneficiaries": {
        "label": "Add beneficiaries",
        "field": "beneficiaries_added",
        "where_plain": "the Beneficiaries page",
        "action": "/beneficiaries",
        "why": "A trust with no named beneficiaries cannot do its job — this is who the assets are for.",
        "how": "Add each beneficiary with their share. You can edit shares later; getting them listed is what unlocks the rest.",
    },
    "ein": {
        "label": "Enter your EIN",
        "field": "ein_entered",
        "where_plain": "your Settings page",
        "action": "/settings#ein",
        "why": "Banks, brokerage accounts and the IRS all key off the EIN, not your SSN, once the trust is funded.",
        "how": "Enter the EIN in Settings. If you don't have one yet, you apply with the IRS on Form SS-4 — it's free and usually quick.",
    },
    "assets": {
        "label": "Add your trust assets",
        "field": "assets_added",
        "where_plain": "your Schedule A",
        "action": "/schedule-a",
        "why": "Schedule A is the legal inventory of what the trust actually owns. Untitled assets aren't really in the trust yet.",
        "how": "Add each asset on Schedule A — real estate, accounts, interests. Note which ones still need retitling to the trust.",
    },
    "ein_doc": {
        "label": "Add EIN letter to vault",
        "field": "ein_doc_uploaded",
        "where_plain": "your Vault, under EIN letter",
        "action": "/vault",
        "why": "The IRS EIN confirmation letter is the proof banks ask for when you open a trust account.",
        "how": "Upload the CP-575/EIN confirmation letter to the Vault under EIN letter.",
    },
    "formation_date": {
        "label": "Add formation date",
        "field": "formation_date_added",
        "where_plain": "your Settings page",
        "action": "/settings#formation-date",
        "why": "The formation date drives your annual review and tax calendar timing.",
        "how": "Enter the date the trust was signed in Settings.",
    },
    "minutes": {
        "label": "Hold your first trustee meeting",
        "field": "minutes_generated",
        "where_plain": "your Minutes section",
        "action": "/minutes/create?type=initial_trustee_meeting",
        "why": "A trust that never met looks neglected. The initial minutes are your founding record of accepting the trust and its assets.",
        "how": "Create the initial trustee meeting minutes — I can draft them with you, then you review and sign.",
    },
    "calendar": {
        "label": "Review your tax calendar",
        "field": "calendar_set",
        "where_plain": "your Calendar",
        "action": "/calendar",
        "why": "Trusts have their own filing obligations (Form 1041 and state filings) that differ from personal returns.",
        "how": "Open the Calendar and confirm the deadlines look right for your trust type and state.",
    },
    "trustee_roles": {
        "label": "Update trustee roles",
        "field": "successor_trustee_added",
        "where_plain": "your Trust Roles page",
        "action": "/trust-roles",
        "why": "If you are the only trustee with no successor named, the trust has no plan for incapacity. This is the gap families most often discover too late.",
        "how": "Name a successor trustee and confirm who holds each role.",
    },
    "backup_connect": {
        "label": "Connect your off-site backup",
        "field": "backup_connected",
        "where_plain": "your Vault, on the backup tab",
        "action": "/vault?tab=backup",
        "why": "Trust records need to survive a fire, a theft, or a locked account. Off-site backup is the difference between a bad day and a lost estate plan.",
        "how": "Connect a cloud backup from the Vault's backup tab.",
    },
}


async def load_progress(db, user_id: str) -> Dict[str, Any]:
    """Read the member's CURRENT checklist state and shape it for the Assistant.

    Reads the same db.user_onboarding document that auto_update_onboarding() and
    the dashboard write. It deliberately does NOT call auto_update_onboarding():
    that function runs its own detection queries and belongs on the write paths
    (upload, save, minutes generated). Chat is a read path — recomputing on every
    message would add latency to answer a question the stored state already
    answers, and could race a concurrent write.

    So: chat reports what was last detected, which is honest. If a member
    completed a step seconds ago and the detector hasn't run yet, the walkthrough
    is momentarily one step behind — it never claims work is done that isn't.
    """
    try:
        doc = await db.user_onboarding.find_one({"user_id": user_id}, {"_id": 0}) or {}
    except Exception:
        # Never let a checklist lookup break a chat turn — but never let it lie
        # either. Before 2026-12-22 this returned build_progress({}), which is
        # byte-identical to a brand-new member: a member nine steps in, hitting
        # one bad read, was told "You're 0 of 10 through setup. Next up: Add your
        # trust document." Unknown state is not empty state.
        import logging
        logging.getLogger(__name__).warning(
            "onboarding lookup failed for %s — withholding progress, not zeroing it",
            user_id, exc_info=True)
        return build_progress(state_unknown=True)
    return build_progress(doc)


def _is_done(onboarding: Dict[str, Any], step_id: str) -> bool:
    return bool((onboarding or {}).get(STEPS[step_id]["field"]))


def build_progress(onboarding: Optional[Dict[str, Any]] = None,
                   state_unknown: bool = False) -> Dict[str, Any]:
    """Shape live onboarding state into an ordered, speakable walkthrough.

    Pure function — no DB access, no AI. Given whatever db.user_onboarding holds
    right now, it says what's done, what's next, and what remains.

    state_unknown=True means the read failed and we know nothing. The counts are
    then meaningless, so next_step is suppressed and every consumer is expected
    to branch on the flag before speaking. Consumers that ignore it still can't
    invent a next step, because there isn't one.
    """
    onboarding = onboarding or {}
    steps = []
    for step_id in STEP_ORDER:
        meta = STEPS[step_id]
        steps.append({
            "id": step_id,
            "label": meta["label"],
            "where_plain": meta.get("where_plain", meta["action"]),
            "action": meta["action"],
            "done": False if state_unknown else _is_done(onboarding, step_id),
            "why": meta["why"],
            "how": meta["how"],
        })

    completed = [s for s in steps if s["done"]]
    remaining = [s for s in steps if not s["done"]]
    next_step = None if state_unknown else (remaining[0] if remaining else None)

    return {
        "state_unknown": state_unknown,
        "total": len(steps),
        "completed_count": len(completed),
        "remaining_count": len(remaining),
        # Never report completion we did not observe.
        "complete": False if state_unknown else not remaining,
        # A dismissed checklist is a member preference, not a completed step.
        # Surfaced so the Assistant can stay quiet unprompted without losing the
        # ability to answer when asked directly.
        "dismissed": bool((onboarding or {}).get("checklist_dismissed")),
        "next_step": next_step,
        "remaining": remaining,
        "steps": steps,
    }


def next_step_guidance(progress: Dict[str, Any]) -> str:
    """One-step-at-a-time phrasing for the Assistant.

    Deliberately returns ONE step, not the list. Jeff asked for an active
    walkthrough — one piece at a time — not a wall of ten checkboxes. A member who
    asks "what do I do?" and gets ten items does nothing; one item gets done.
    """
    if progress.get("state_unknown"):
        # We could not read the checklist. Say that plainly and offer the page —
        # never narrate a progress figure we did not observe, and never imply the
        # member has done nothing.
        return (
            "I can't see your setup checklist right now — the lookup didn't come "
            "back, so I won't guess at your progress. Your Getting Started page "
            "always shows the live state. Want me to walk you through a step you "
            "name, or try again in a moment?"
        )
    nxt = progress.get("next_step")
    if not nxt:
        return (
            "Your setup checklist is complete — all "
            f"{progress.get('total', 0)} steps are done. From here it's keeping "
            "records current: minutes for decisions, Schedule A for new assets, "
            "and the calendar for filings."
        )
    return (
        f"You're {progress['completed_count']} of {progress['total']} through setup. "
        f"Next up: {nxt['label']}. {nxt['why']} To do it: {nxt['how']} "
        f"That's in {nxt['where_plain']}. Want me to walk you through it?"
    )


def prompt_block(progress: Optional[Dict[str, Any]] = None) -> str:
    """Context block for the Assistant system prompt.

    Injects the current state as FACTS, and the rules for how to behave. The step
    definitions are described, not enumerated one-by-one in prose, because the
    model reads the live structure below rather than reciting a memorized list.
    """
    progress = progress or build_progress()
    lines = [
        "## Getting Started walkthrough (live member state)",
        "",
        "When a member asks what to do first, what's next, or how to set up their",
        "new account, walk them through the checklist ONE STEP AT A TIME. Never dump",
        "the whole list. Do not invent steps — the checklist below is authoritative,",
        "and completion state comes from the member's account, not from memory.",
        "",
    ]
    if progress.get("state_unknown"):
        # The lookup failed. The honest block is short: no counts, no next step,
        # no implication that anything is undone. Silence about progress is
        # correct; stating zero is not.
        lines += [
            "Your view of this member's checklist FAILED TO LOAD this turn.",
            "Do NOT state or imply a progress count, do NOT name a next step, and",
            "do NOT suggest they have not started. If they ask about setup, say you",
            "can't see the checklist right now and point them to their Getting",
            "Started page, which shows live state. Offer general help normally.",
            "",
            "Refer to screens in plain words — 'your Vault', 'your Schedule A'.",
            "Never print a route path or URL.",
            "",
            "If the member says the checklist is wrong or a step doesn't apply, do",
            "not argue and do not invent a workaround — treat it as product feedback",
            "and tell them you can pass it to the team.",
        ]
        return "\n".join(lines)

    lines.append(f"Progress: {progress['completed_count']} of {progress['total']} complete.")
    nxt = progress.get("next_step")
    if nxt:
        lines += [
            f"Next step: {nxt['label']}  (where: {nxt['where_plain']})",
            f"Why it matters: {nxt['why']}",
            f"How to do it: {nxt['how']}",
        ]
        done = [s["label"] for s in progress["steps"] if s["done"]]
        if done:
            lines.append("Already done: " + "; ".join(done) + ".")
    else:
        lines.append(
            "All steps are complete. Do not invent remaining setup work. Direct "
            "them to ongoing maintenance: minutes for decisions, Schedule A for "
            "new assets, calendar for filings."
        )
    lines += [
        "",
        "Refer to screens in plain words — 'your Vault', 'your Schedule A'. Never",
        "print a route path or URL.",
        "",
        "If the member says the checklist is wrong or a step doesn't apply, do not",
        "argue and do not invent a workaround — treat it as product feedback and",
        "tell them you can pass it to the team.",
    ]
    if progress.get("dismissed") and nxt:
        # Dismissal is a preference, not completion. Stay quiet unprompted, but
        # answer honestly if they ask — never claim the remaining work is done.
        open_count = progress["remaining_count"]
        total_count = progress["total"]
        lines += [
            "",
            "This member has dismissed the setup checklist. Do NOT raise setup or",
            "offer the next step unprompted. If they ask what remains, tell them",
            f"honestly that {open_count} of {total_count} steps are still open, and",
            "name the one above only because they asked.",
        ]
    return "\n".join(lines)
