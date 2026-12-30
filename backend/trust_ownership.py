"""
Trust ownership — the single definition of "does this user own this trust?".

Why this module exists
----------------------
Six services each carried a private copy of ``get_owned_trust``: meeting,
health, beneficiary_report, export, deadline and educational. All six were
behaviourally identical, but their docstrings traced a chain of copies —
health said it "mirrors meeting_service", meeting said it "mirrors minutes.py
pattern". A chain of copies that cite each other is not a canonical source:
it has no owner, no test of its own, and every new copy inherits whatever the
last author believed the previous one did.

For a predicate that answers an authorization question, that is the wrong
shape. If one copy is ever relaxed (a missing ``user_id`` filter, an ``$or``
added for a legitimate-looking reason), that service silently begins serving
trusts a user does not own, and nothing fails. Consolidating here means a
single predicate, a single test file, and a change that has to be read.

Contract
--------
``get_owned_trust`` returns the trust document **only** if the caller owns it,
otherwise ``None``. It never raises: callers turn ``None`` into a 404, so an
unowned trust and a missing trust are indistinguishable from outside. That is
deliberate — a distinct 403 for "exists but not yours" confirms the existence
of another user's trust id.

Not to be confused with
-----------------------
``routers/trusts.py`` uses ``{"trust_id": trust_id, "user_id": user_id}``
lookups inline for its own CRUD routes. Those are equivalent and intentionally
left in place; this module exists to stop new *copies* appearing, not to
rewrite working route handlers.
"""

from __future__ import annotations

import logging
from typing import Optional

import database

logger = logging.getLogger(__name__)


async def get_owned_trust(
    trust_id: Optional[str], user_id: Optional[str]
) -> Optional[dict]:
    """
    Fetch a trust only if it is owned by ``user_id``.

    :param trust_id: the trust being requested.
    :param user_id: the authenticated caller's user id.
    :return: the trust document (``_id`` excluded), or ``None`` when the trust
             does not exist *or* belongs to someone else.

    An empty or missing ``user_id`` returns ``None`` rather than querying with
    ``None``. ``{"user_id": None}`` would match documents where the field is
    absent, which is a different question from the one being asked.

    ``database.db`` is resolved at CALL time, not bound at import. Callers and
    tests swap the database by patching ``database.db`` (or their own module's
    ``db``); binding ``db`` at import here would freeze this module onto the
    original handle and quietly bypass that swap — which is exactly how it
    broke tests/test_state_compliance_phase_c.py, reading the real database
    while the fake was seeded. Same object in production, correct seam in tests.
    """
    if not trust_id or not user_id:
        return None

    return await database.db.trusts.find_one(
        {"trust_id": trust_id, "user_id": user_id}, {"_id": 0}
    )
