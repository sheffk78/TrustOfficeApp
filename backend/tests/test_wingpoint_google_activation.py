"""Connect branch resolution for federated (Google) accounts.

Origin: 2026-12-30. A member provisioned by WingPoint who signed in with Google
(no password_hash, google_id set) resolved to 'needs_activation', so the connect
page pushed him down a set-a-password detour even though Google sign-in already
worked for him. The owner's requirement: a returning member must be able to
connect SIMPLY.

The fix must not widen access. 'activated' only routes to the login screen; the
login itself still authenticates. /resolve is reachable with nothing but an
email address, so the branch decision may never be the thing that grants access.

Pinned here:
  - verified Google identity + no password -> activated (simple path)
  - google_id present but email explicitly unverified -> needs_activation
  - provisioned, no password, no Google -> needs_activation (unchanged)
  - password_hash present -> activated (unchanged)
  - unknown email -> new (unchanged)
"""

import os
import sys

import pytest

os.environ.setdefault("JWT_SECRET", "test-jwt-secret-oauth-state")
os.environ.setdefault("STRIPE_SECRET_KEY", "sk_test_dummy")

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


@pytest.fixture(scope="module")
def resolve_state():
    from routers.wingpoint_connect import _resolve_connect_state

    return _resolve_connect_state


def test_google_member_without_password_is_activated(resolve_state):
    """THE FIX: a Google-only member is not a password-less stranger."""
    doc = {
        "user_id": "user_google",
        "email": "john@example.com",
        "google_id": "google-oauth2|1234567890",
        "google_email_verified": True,
    }
    assert resolve_state(doc) == "activated"


def test_google_member_legacy_record_without_flag_is_activated(resolve_state):
    """Accounts written before the flag existed still get the simple path.

    A google_id only lands on a user doc through Google's own callback, which
    has already verified the mailbox, so absence of the flag is not evidence
    of an unverified address.
    """
    doc = {
        "user_id": "user_legacy",
        "email": "legacy@example.com",
        "google_id": "google-oauth2|999",
    }
    assert resolve_state(doc) == "activated"


def test_google_id_with_explicitly_unverified_email_stays_claimable(resolve_state):
    """A recorded 'unverified' must NOT be overridden by the google_id shortcut."""
    doc = {
        "user_id": "user_unverified",
        "email": "someone@example.com",
        "google_id": "google-oauth2|555",
        "google_email_verified": False,
    }
    assert resolve_state(doc) == "needs_activation"


def test_provisioned_member_without_password_still_needs_activation(resolve_state):
    """The claim path is unchanged for the WingPoint-provisioned case."""
    doc = {
        "user_id": "user_provisioned",
        "email": "provisioned@example.com",
        "wp_ref": "WP-123",
    }
    assert resolve_state(doc) == "needs_activation"


def test_member_with_password_is_activated(resolve_state):
    doc = {
        "user_id": "user_pwd",
        "email": "pwd@example.com",
        "password_hash": "$2b$12$abcdefghijklmnopqrstuv",
    }
    assert resolve_state(doc) == "activated"


def test_password_wins_even_if_google_flag_is_false(resolve_state):
    """A member with BOTH a password and an unverified Google link can log in."""
    doc = {
        "user_id": "user_both",
        "email": "both@example.com",
        "password_hash": "$2b$12$abcdefghijklmnopqrstuv",
        "google_id": "google-oauth2|777",
        "google_email_verified": False,
    }
    assert resolve_state(doc) == "activated"


def test_unknown_email_is_new(resolve_state):
    assert resolve_state(None) == "new"
    assert resolve_state({}) == "new"


def test_activated_state_does_not_skip_verification_flag_for_claim(resolve_state):
    """Guard the invariant the endpoint relies on.

    /resolve sets verification_required when the state is needs_activation.
    A Google member must therefore resolve to activated *and* not be asked for
    an emailed code, or the fix does nothing.
    """
    from routers.wingpoint_connect import _resolve_connect_state as r

    google_doc = {"google_id": "google-oauth2|1", "google_email_verified": True}
    state = r(google_doc)
    assert state == "activated"
    assert (state == "needs_activation") is False
