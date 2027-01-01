"""Every shipped template must be reachable from Trust Assistant, and walkable.

WHY THIS EXISTS (Jeff directive 2026-12-30)
    "Build into the process a review at each major build so that we're sure the
    work is being built correctly both for the Minutes generator but also for
    Trust Assistant and that it can walk a person through the minutes."

    routers/chat.py bridges the assistant to the minutes engine through a
    hand-maintained dict, `_MINUTES_TYPE_TO_TEMPLATE`. Nothing compared that dict
    to TEMPLATE_REGISTRY, so it sat at ten entries while the registry grew to
    forty-five. Thirty-five templates were unreachable: a member could say
    "I want to wind up the trust" and the assistant would recognise the intent,
    find no template, and drop the request. The generator being correct did not
    matter, because nothing could get to it.

    These tests make the gap loud instead of silent. They live in the backend
    suite rather than the review script so they run in CI, on every push, for
    free — the external script is for the richer walk/spec/council report.

The one honest escape hatch is KNOWN_UNREACHABLE in
SYSTEM/scripts/minutes-build-review.py: a gap someone has decided to accept is
recorded with a reason. An unrecorded gap fails here and there.
"""
import ast
import json
import os
import sys
from pathlib import Path

import pytest

BACKEND = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BACKEND)

from routers.template_registry import TEMPLATE_REGISTRY  # noqa: E402


def _read(rel: str) -> str:
    with open(os.path.join(BACKEND, rel), encoding="utf-8") as fh:
        return fh.read()


def _dict_assignments(tree, name):
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign):
            if getattr(node.target, "id", None) == name and isinstance(node.value, ast.Dict):
                yield node.value
        elif isinstance(node, ast.Assign):
            if any(getattr(t, "id", None) == name for t in node.targets) and isinstance(
                node.value, ast.Dict
            ):
                yield node.value


def _ta_map() -> dict[str, str]:
    """The live assistant -> template map, read from source.

    Importing routers.chat pulls in the whole app; parsing the literal is
    sufficient and keeps this test fast and dependency-free.
    """
    tree = ast.parse(_read("routers/chat.py"))
    for d in _dict_assignments(tree, "_MINUTES_TYPE_TO_TEMPLATE"):
        out = {}
        for k, v in zip(d.keys, d.values):
            if isinstance(k, ast.Constant) and isinstance(v, ast.Constant):
                out[k.value] = v.value
        return out
    pytest.fail("_MINUTES_TYPE_TO_TEMPLATE not found in routers/chat.py")


def _script_known_unreachable() -> dict[str, str]:
    """Gaps deliberately accepted, read from the review script.

    Source of truth is SYSTEM/scripts/minutes-build-review.py, which lives in the
    workspace repo — not in TrustOfficeApp. CI checks out this app alone, so the
    walk-up below finds nothing there and the guard aborted with

        review script not found at /nonexistent/minutes-build-review.py

    (3 tests, 2027-01-01). The script itself is deliberately not vendored into
    the app repo (it is a workspace-level tool), so the allowlist it defines is
    vendored as data in tests/fixtures/known_unreachable.json instead. That is a
    real risk of divergence, so test_vendored_allowlist_matches_the_review_script
    below re-derives the dict from the script and fails on drift whenever the
    script is reachable — which keeps the copy honest without importing a
    workspace-repo dependency into the app repo's CI.
    """
    # Walk up until the workspace root is in sight, rather than counting
    # parent directories. A hardcoded depth broke twice while writing this
    # (once landing in Kit/, once in Kit/life/), and a brittle path in a guard
    # means the guard is wrong about what it is guarding.
    path = None
    for parent in Path(BACKEND).resolve().parents:
        candidate = parent / "SYSTEM" / "scripts" / "minutes-build-review.py"
        if candidate.exists():
            path = candidate
            break

    if path is None:
        fixture = Path(BACKEND) / "tests" / "fixtures" / "known_unreachable.json"
        if not fixture.is_file():
            pytest.fail(
                f"neither the review script nor its vendored allowlist is "
                f"reachable (script walk-up from {BACKEND} found nothing; "
                f"fixture {fixture} missing). The reach gate cannot verify "
                f"known gaps without one of them. Fix this path, do not delete "
                f"the assertion."
            )
        return json.loads(fixture.read_text(encoding="utf-8"))

    tree = ast.parse(open(path, encoding="utf-8").read())
    for node in ast.walk(tree):
        if isinstance(node, ast.AnnAssign):
            if getattr(node.target, "id", None) == "KNOWN_UNREACHABLE" and isinstance(
                node.value, ast.Dict
            ):
                return {
                    k.value: v.value
                    for k, v in zip(node.value.keys, node.value.values)
                    if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
                }
        if isinstance(node, ast.Assign):
            if any(getattr(t, "id", None) == "KNOWN_UNREACHABLE" for t in node.targets):
                if isinstance(node.value, ast.Dict):
                    return {
                        k.value: v.value
                        for k, v in zip(node.value.keys, node.value.values)
                        if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
                    }
    return {}


def test_vendored_allowlist_matches_the_review_script():
    """The vendored copy must not silently drift from the real script.

    CI reads tests/fixtures/known_unreachable.json because the review script
    lives in the workspace repo and is not present in this app's checkout. A
    vendored copy is a snapshot, and a stale snapshot would quietly widen the
    escape hatch: gaps deleted from the script (because they shipped) would
    never come back and the reach gate would keep excusing them. So whenever the
    script IS reachable — locally, and in any checkout that has the workspace —
    re-derive the dict and require an exact match. Skips only where the script
    cannot be found at all.
    """
    path = None
    for parent in Path(BACKEND).resolve().parents:
        candidate = parent / "SYSTEM" / "scripts" / "minutes-build-review.py"
        if candidate.exists():
            path = candidate
            break
    if path is None:
        pytest.skip("review script not reachable from here; nothing to compare")

    tree = ast.parse(open(path, encoding="utf-8").read())
    live = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.AnnAssign, ast.Assign)):
            target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0]
            if getattr(target, "id", None) == "KNOWN_UNREACHABLE" and isinstance(node.value, ast.Dict):
                live = {
                    k.value: v.value
                    for k, v in zip(node.value.keys, node.value.values)
                    if isinstance(k, ast.Constant) and isinstance(v, ast.Constant)
                }
                break
    assert live is not None, f"KNOWN_UNREACHABLE not found in {path}"

    fixture = Path(BACKEND) / "tests" / "fixtures" / "known_unreachable.json"
    vendored = json.loads(fixture.read_text(encoding="utf-8"))

    added = sorted(set(live) - set(vendored))
    removed = sorted(set(vendored) - set(live))
    changed = sorted(k for k in set(live) & set(vendored) if live[k] != vendored[k])
    assert not (added or removed or changed), (
        f"tests/fixtures/known_unreachable.json is out of date with {path}\n"
        f"  in script but not vendored: {added}\n"
        f"  vendored but not in script: {removed}\n"
        f"  reason text changed: {changed}\n"
        f"Regenerate: python3 -c \"import ast,json;t=ast.parse(open('{path}').read());"
        f"d=[n for n in ast.walk(t) if isinstance(n,ast.AnnAssign) and getattr(n.target,'id',None)=='KNOWN_UNREACHABLE'][0];"
        f"json.dump(dict(sorted({{k.value:v.value for k,v in zip(d.value.keys,d.value.values)}})),"
        f"open('{fixture}','w'),indent=2)\""
    )


def test_ta_map_targets_exist_in_registry():
    """The assistant must never route to a template that does not exist.

    A stale entry is worse than a missing one: the member is told the assistant
    can build the document, and the build then fails at generation time.
    """
    ta = _ta_map()
    unknown = sorted(set(ta.values()) - set(TEMPLATE_REGISTRY))
    assert not unknown, f"_MINUTES_TYPE_TO_TEMPLATE targets not in registry: {unknown}"


def test_every_registry_template_is_reachable_or_recorded():
    """The core invariant: no template may be silently unreachable from chat."""
    ta = _ta_map()
    reachable = set(ta.values())
    known = _script_known_unreachable()
    missing = sorted(set(TEMPLATE_REGISTRY) - reachable - set(known))
    assert not missing, (
        f"{len(missing)} template(s) unreachable from Trust Assistant and not "
        f"recorded as a known gap: {missing}\n"
        "Either add a _MINUTES_TYPE_TO_TEMPLATE entry or give a reason in "
        "KNOWN_UNREACHABLE (SYSTEM/scripts/minutes-build-review.py)."
    )


def test_known_unreachable_entries_are_still_unreachable():
    """A recorded gap that has since been fixed must be deleted from the list.

    Otherwise the list becomes a place where gaps go to be forgotten.
    """
    ta = _ta_map()
    reachable = set(ta.values())
    known = _script_known_unreachable()
    stale = sorted(set(known) & reachable)
    assert not stale, f"KNOWN_UNREACHABLE lists templates that are now reachable: {stale}"


def test_known_unreachable_entries_are_real_templates():
    known = _script_known_unreachable()
    bogus = sorted(set(known) - set(TEMPLATE_REGISTRY))
    assert not bogus, f"KNOWN_UNREACHABLE names templates that do not exist: {bogus}"


# ── walkability: can the assistant interview a person through the template? ───

SHELL_FIELDS = {
    "minute_number", "meeting_date", "meeting_time", "meeting_type", "location",
    "participants", "trustees_present", "quorum_met", "additional_notes",
    "state_compliance_text", "vote",
}


def _templates_with_specs():
    """Templates that have been through the spec process (have a vendored spec)."""
    spec_dir = os.path.join(BACKEND, "specs")
    out = []
    for fname in os.listdir(spec_dir):
        if fname.endswith(".json"):
            t = fname[:-5]
            if t in TEMPLATE_REGISTRY:
                out.append(t)
    return sorted(out)


@pytest.mark.parametrize("template", _templates_with_specs())
def test_specced_template_declares_interviewable_fields(template):
    """A specced template must give the assistant something to ask about.

    "Walk a person through the minutes" means the assistant has to know what the
    instrument needs. A template with no fields — which trust_termination had
    until 2026-12-30 — leaves the member guessing, and the assistant cannot tell
    them what is missing.
    """
    entry = TEMPLATE_REGISTRY[template]
    fields = [f for f in entry.get("fields", []) if f.get("name") not in SHELL_FIELDS]
    assert fields, f"{template} declares no template-specific fields"


# Required fields with no help text, as measured 2026-12-30. This is a BASELINE,
# not an approval: 21 of the 24 specced templates have required fields the
# assistant cannot explain. It is recorded rather than fixed because adding help
# text to ~60 fields across 21 templates is a per-template build task, and
# fixing it blind — without a spec and a review pass per template — would repeat
# exactly the defect this gate exists to catch.
#
# What this test DOES enforce: the set never grows. A new template arriving with
# silent required fields fails here. Shrinking is the work; the gate tracks it.
SILENT_HELP_BASELINE = {
    "annual_review", "assignment_of_personal_property",
    "beneficiary_loan", "beneficiary_receipt_release",
    "bill_of_sale", "evaluate_distribution",
    "general_assignment", "grantor_trust_election",
    "initial_trustee_meeting", "loan_authorization", "real_estate_purchase",
    "reserve_account_resolution", "spending_authorization",
    "successor_trustee_acceptance", "trustee_compensation",
    "trustee_indemnification_release", "trustee_resignation",
}


@pytest.mark.parametrize("template", _templates_with_specs())
def test_required_fields_explain_themselves(template):
    """Every NEW template's required fields carry help text.

    The assistant's ability to walk someone through an instrument depends on
    knowing what each required field means. trust_termination was built with all
    five fields carrying help; the 21 templates listed in SILENT_HELP_BASELINE
    predate that standard and are recorded as debt, not as an exemption for
    anything built from here on.
    """
    entry = TEMPLATE_REGISTRY[template]
    silent = [
        f["name"]
        for f in entry.get("fields", [])
        if f.get("required")
        and f.get("name") not in SHELL_FIELDS
        and not str(f.get("help") or "").strip()
    ]
    if template in SILENT_HELP_BASELINE:
        return  # recorded debt; see comment above
    assert not silent, f"{template}: required field(s) with no help text: {silent}"


def test_silent_help_baseline_does_not_grow():
    """A template that has been fixed must be removed from the baseline."""
    stale = []
    for template in sorted(SILENT_HELP_BASELINE):
        if template not in TEMPLATE_REGISTRY:
            stale.append(template)
            continue
        entry = TEMPLATE_REGISTRY[template]
        silent = [
            f["name"]
            for f in entry.get("fields", [])
            if f.get("required")
            and f.get("name") not in SHELL_FIELDS
            and not str(f.get("help") or "").strip()
        ]
        if not silent:
            stale.append(template)
    assert not stale, (
        f"these templates no longer have silent required fields — remove them from "
        f"SILENT_HELP_BASELINE so the debt count stays honest: {stale}"
    )


def test_trust_termination_is_reachable_and_walkable():
    """The template this whole gate was built for. Pinned explicitly.

    A parametrized invariant can be satisfied by deleting the template; this one
    cannot.
    """
    ta = _ta_map()
    assert "trust_termination" in ta.values(), "Trust Assistant cannot reach trust_termination"

    fields = {f["name"] for f in TEMPLATE_REGISTRY["trust_termination"]["fields"]}
    for required in (
        "termination_date",
        "termination_reason",
        "distribution_plan",
        "outstanding_obligations",
    ):
        assert required in fields, f"trust_termination is missing field {required}"
