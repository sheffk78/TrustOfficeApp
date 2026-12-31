#!/usr/bin/env python3
"""Gate-4 browser pass fixture: a local user + trust with trustees NAMED.

Uses the real hash_password so login goes through the real endpoint.
DB is the local scratch DB (trustoffice_local_test) — never production.
"""
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.setdefault("MONGO_URL", "mongodb://127.0.0.1:27017")
os.environ.setdefault("DB_NAME", "trustoffice_local_test")

EMAIL = "jeff@socialize.video"   # in FOREVER_FREE_EMAILS -> full write access
PASSWORD = "Gate4-Local-2026"
USER_ID = "user_gate4_kit"
TRUST_ID = "trust_gate4_alpha"


async def main():
    import database
    from dependencies import hash_password

    db = database.db

    await db.users.update_one(
        {"user_id": USER_ID},
        {
            "$set": {
                "user_id": USER_ID,
                "email": EMAIL,
                "name": "Gate Four QA",
                "password_hash": hash_password(PASSWORD),
                "email_verified": True,
                "onboarding_complete": True,
                # The SubscriptionMiddleware serves GET only to an active
                # subscription, a churned payer, or an admin/forever-free user
                # (server.py:429). This is a local QA account with no billing
                # record, so it must be flagged admin or every page 403s and no
                # document can be rendered for gate 4/6. A test fixture only —
                # nothing here runs against production.
                "is_admin": True,
                "created_at": "2026-12-29T00:00:00Z",
            }
        },
        upsert=True,
    )

    await db.trusts.update_one(
        {"trust_id": TRUST_ID},
        {
            "$set": {
                "trust_id": TRUST_ID,
                "user_id": USER_ID,
                "name": "Kohler Family Trust",
                "trust_type": "revocable",
                "status": "active",
                "jurisdiction": "Utah",
                "state": "UT",
                "trust_date": "2019-05-14",
                # trustees NAMED — the whole point of this pass
                "trustees": [
                    {"name": "Jeffrey Kohler", "role": "Trustee", "email": "jeff@socialize.video"},
                    {"name": "Maren Kohler", "role": "Co-Trustee", "email": "maren@example.com"},
                ],
                "successor_trustees": [
                    {"name": "Daniel Kohler", "role": "Successor Trustee"},
                ],
                "beneficiaries": [
                    {"name": "Sarah Chen", "relationship": "daughter", "share": "60%"},
                    {"name": "David Chen", "relationship": "son", "share": "40%"},
                ],
            }
        },
        upsert=True,
    )

    # Solvency / balance context the record may cite
    await db.trust_accounts.update_one(
        {"trust_id": TRUST_ID, "account_id": "acct_gate4_checking"},
        {
            "$set": {
                "trust_id": TRUST_ID,
                "user_id": USER_ID,
                "account_id": "acct_gate4_checking",
                "name": "Trust Checking — First National Bank",
                "account_type": "checking",
                "institution": "First National Bank",
                "last_four": "4417",
                "current_balance": 412750.00,
                "as_of": "2026-12-20",
            }
        },
        upsert=True,
    )

    print("SEEDED", USER_ID, TRUST_ID, EMAIL)


asyncio.run(main())
