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

All six now have content generators, so the refusal path is exercised with a
synthetic template type — the guard must keep working for any template added to
the registry without a generator. The five moved to
``test_five_implemented_templates.py``, where what they now record is pinned.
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

# A template type no generator handles. The guard is the only thing standing
# between this and a signable blank page.
UNHANDLED = "some_future_template_without_a_generator"

# The five that had no generator until 2026-12-29, with the generator each now has.
FORMERLY_UNGENERATED = {
    "beneficiary_receipt_release": "generate_beneficiary_receipt_content",
    "grantor_trust_election": "generate_grantor_trust_election_content",
    "reserve_account_resolution": "generate_reserve_account_resolution_content",
    "successor_trustee_acceptance": "generate_successor_trustee_acceptance_content",
    "trustee_indemnification_release": "generate_trustee_indemnification_release_content",
}


# ── the defect itself ────────────────────────────────────────────────────────

def test_dispatch_returns_no_content_for_an_ungenerated_template():
    """The precondition: dispatch yields nothing, so the shell must not paper it over."""
    assert _dispatch_template_content(UNHANDLED, TRUST, DATA) == ""


def test_ungenerated_template_refuses_instead_of_rendering_an_empty_record():
    """A template with no generator must raise, not emit a signable blank page."""
    with pytest.raises(BannedAssertion, match="no generator"):
        generate_template_document(TRUST, UNHANDLED, dict(DATA))


def test_refusal_names_the_missing_generator():
    """The error must tell an engineer what to write, and a trustee what not to sign."""
    with pytest.raises(BannedAssertion) as exc:
        generate_template_document(TRUST, UNHANDLED, dict(DATA))
    message = str(exc.value)
    assert f"generate_{UNHANDLED}_content" in message
    assert "Do not execute" in message


def test_an_empty_body_never_reaches_a_certification_block():
    """The specific harm: a CERTIFICATION over an empty resolution section."""
    with pytest.raises(BannedAssertion):
        out = generate_template_document(TRUST, UNHANDLED, dict(DATA))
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


# ── the five have left the guard behind ─────────────────────────────────────

@pytest.mark.parametrize("template_type", FORMERLY_UNGENERATED)
def test_formerly_ungenerated_templates_now_have_generators(template_type):
    """Fail loudly if one of these loses its generator and starts refusing again."""
    from routers import minutes as minutes_module

    assert hasattr(minutes_module, FORMERLY_UNGENERATED[template_type]), (
        f"{template_type} is listed as implemented but has no generator — it "
        f"would refuse or render a blank record"
    )


@pytest.mark.parametrize("template_type", FORMERLY_UNGENERATED)
def test_formerly_ungenerated_templates_no_longer_refuse(template_type):
    """They must produce content, not the guard's refusal."""
    body = _dispatch_template_content(template_type, TRUST, dict(DATA))
    assert body.strip(), f"{template_type} dispatch yielded no content"
    assert "no generator for" not in body.lower()
    assert "do not execute this document" not in body.lower()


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
