"""Spec path resolution for backend tests.

WHY THIS EXISTS (2027-01-01)
    Template specs are authored in the brand tree
    (Kit/life/brands/TrustOffice/specs/) and vendored into backend/specs/, which
    is the copy the container and CI can actually read. Test modules resolved the
    AUTHORED path and opened it unconditionally.

    In the monorepo that path exists, so tests pass. CI checks out ONLY
    TrustOfficeApp, so `BRAND_DIR/specs` does not exist there. Two modules opened
    the spec at import time, which raised FileNotFoundError during COLLECTION and
    aborted the entire unit run with exit 2 — so a repo that was green locally
    could never go green in CI. The other spec modules failed at test time on
    every one of their assertions.

    Nothing about this was visible before 2027-01-01 because backend CI was
    already dying earlier in collection (the TO_UNIT_MONGO / tests/golden guard),
    so the run never reached these files.

CONTRACT
    - resolve_spec(name): the authored copy when present, else the vendored copy.
      Never raises for a normal layout; a missing vendored copy is a real error
      because production reads it.
    - require_authored(name): the authored path, or pytest.skip when absent. Use
      for assertions about the AUTHORED copy specifically (byte-identity drift),
      which cannot be checked in a repo-only checkout.

    Drift between the two copies is caught by test_spec_vendoring_sync.py and the
    per-template byte-identity tests, both of which run in the monorepo layout
    where both trees exist. Skipping them in CI is correct, not a gap: CI has one
    copy and therefore nothing to compare.
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.dirname(HERE)
VENDORED_DIR = os.path.join(BACKEND, "specs")
# backend -> TrustOfficeApp -> projects -> TrustOffice
BRAND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(BACKEND)))
AUTHORED_DIR = os.path.join(BRAND_DIR, "specs")


def vendored(name):
    """Path to the copy that ships in this repo. This is what production reads."""
    return os.path.join(VENDORED_DIR, name)


def authored(name):
    """Path to the authoring copy in the brand tree (monorepo layout only)."""
    return os.path.join(AUTHORED_DIR, name)


def authored_present(name):
    return os.path.isfile(authored(name))


def resolve_spec(name):
    """The authored copy if this checkout has one, else the vendored copy.

    Preferring the authored copy preserves the existing local behaviour exactly
    (tests keep running against what the author is editing, so a stale vendored
    copy cannot mask an edit in progress). CI falls through to the vendored copy,
    which is byte-identical by construction and enforced by the sync tests.
    """
    if authored_present(name):
        return authored(name)
    path = vendored(name)
    if not os.path.isfile(path):
        raise RuntimeError(
            f"spec {name!r} found neither authored ({authored(name)}) nor "
            f"vendored ({path}). Production reads the vendored copy from "
            f"backend/specs/, so a missing vendored spec silently disables "
            f"enforcement in the container."
        )
    return path


def require_authored(name):
    """The authored path, or skip. For assertions that need the authoring tree.

    Byte-identity between authored and vendored can only be checked where both
    exist. Skipping in a repo-only checkout is the honest outcome; asserting
    equal paths would be a tautology that hides real drift.
    """
    import pytest

    path = authored(name)
    if not os.path.isfile(path):
        pytest.skip(
            f"authored spec {name!r} not present (repo-only checkout; "
            f"BRAND_DIR={BRAND_DIR}). Drift is checked where both copies exist."
        )
    return path
