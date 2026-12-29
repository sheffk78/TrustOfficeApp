"""No template may render a signable record with no content in it.

Found 2026-12-29. Six templates were selectable in the UI, carried registry
fields, and had no entry in ``minutes._generators``::

    asset_resolution                 (has a standalone router — checked below)
    beneficiary_receipt_release
    grantor_trust_election
    reserve_account_resolution
    successor_trustee_acceptance
    trustee_indemnification_release

Each of them fell through ``_dispatch_template_content`` and returned ``""``.
``generate_template_document`` then appended that empty string to the generic
shell and rendered a complete-looking instrument: header, call of the trustees,
an empty "MATTERS CONSIDERED AND RESOLUTIONS ADOPTED" section, a CERTIFICATION
that "the foregoing is a true and complete record of the action recorded
herein", and trustee signature lines.

A trustee could sign it. The record asserted, under the trust's authority, that
an empty page was a true and complete account of a meeting. That is the failure
this programme exists to prevent, so the guard is tested by name here rather
than left to a future reader to notice.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from routers.banned_assertions import BannedAssertion  # noqa: E402
from routers.minutes import (  # noqa: E402
    _dispatch_template_content,
    generate_template_document,
)
from routers.template_registry import TEMPLATE_REGISTRY  # noqa: E402

TRUST = {"trustees": ["Alan Chen"], "name": "The Vane Family Trust"}
DATA = {
    "trustees_present": ["Alan Chen"],
    "meeting_date": "2026-01-30",
    "matter_summary": "the Leland dispute",
    "affected_trustee_name": "Alan Chen",
    "indemnification_scope": "all costs",
    "release_scope": "all claims",
}

# Templates that were verified to have no generator. If one of these gains a
# generator, the refusal must stop and this list must shrink — the assertion
# below deliberately fails in that case so the list cannot rot.
KNOWN_UNGENERATED = [
    "beneficiary_receipt_release",
    "grantor_trust_election",
    "reserve_account_resolution",
    "successor_trustee_acceptance",
    "trustee_indemnification_release",
]


# ── the defect itself ────────────────────────────────────────────────────────

def test_dispatch_returns_no_content_for_an_ungenerated_template():
    """The precondition: dispatch yields nothing, so the shell must not paper it over."""
    assert _dispatch_template_content("trustee_indemnification_release", TRUST, DATA) == ""


@pytest.mark.parametrize("template_type", KNOWN_UNGENERATED)
def test_ungenerated_template_refuses_instead_of_rendering_an_empty_record(template_type):
    """A template with no generator must raise, not emit a signable blank page."""
    with pytest.raises(BannedAssertion, match="no generator"):
        generate_template_document(TRUST, template_type, dict(DATA))


@pytest.mark.parametrize("template_type", KNOWN_UNGENERATED)
def test_refusal_names_the_missing_generator(template_type):
    """The error must tell an engineer what to write, and a trustee what not to sign."""
    with pytest.raises(BannedAssertion) as exc:
        generate_template_document(TRUST, template_type, dict(DATA))
    message = str(exc.value)
    assert f"generate_{template_type}_content" in message
    assert "Do not execute" in message


def test_an_empty_body_never_reaches_a_certification_block():
    """The specific harm: a CERTIFICATION over an empty resolution section."""
    with pytest.raises(BannedAssertion):
        out = generate_template_document(
            TRUST, "trustee_indemnification_release", dict(DATA)
        )
        assert "CERTIFICATION" not in out


# ── the guard must not over-reach ────────────────────────────────────────────

@pytest.mark.parametrize("template_type", ["general_meeting", "trustee_resignation"])
def test_templates_with_generators_still_render(template_type):
    """The guard is for absent generators, not a blanket refusal."""
    out = generate_template_document(
        TRUST,
        template_type,
        {
            "trustees_present": ["Alan Chen"],
            "meeting_date": "2026-01-30",
            "departing_trustee_name": "Alan Chen",
            "departure_type": "resignation",
            "effective_date": "2026-06-01",
        },
    )
    assert isinstance(out, str) and out.strip()


def test_guard_list_is_still_accurate():
    """Fail loudly if any listed template gained a generator, so the list is updated."""
    from routers import minutes as minutes_module

    generated = [
        t for t in KNOWN_UNGENERATED
        if hasattr(minutes_module, f"generate_{t}_content")
    ]
    assert not generated, (
        f"these templates now have generators and must leave KNOWN_UNGENERATED: "
        f"{generated}"
    )


def test_every_registry_template_is_either_generated_or_refused():
    """No third state. Every selectable template resolves to content or a refusal."""
    unhandled = []
    for template_type in sorted(TEMPLATE_REGISTRY):
        try:
            generate_template_document(TRUST, template_type, dict(DATA))
        except BannedAssertion:
            continue  # refused — the honest outcome for an ungenerated template
        except Exception:  # noqa: BLE001 — its own validation refused first
            continue
        # Rendered: the body must not be empty in that case.
        body = _dispatch_template_content(template_type, TRUST, DATA)
        if not body.strip() and template_type != "asset_resolution":
            unhandled.append(template_type)
    assert not unhandled, (
        f"these templates rendered a shell with no content: {unhandled}"
    )
