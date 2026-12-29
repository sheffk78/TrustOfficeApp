#!/usr/bin/env python3
"""Local-only seed repair for the minutes browser harness. NEVER run against
anything but a local test DB (loopback guard below refuses remote hosts).

Why this exists (found while building the harness, both pre-existing):
  1. backend/scripts/gate4_seed_local.py writes `trustees` as a list of dicts,
     but TrustResponse (backend/models.py) accepts only str | List[str]. The
     backend logs "Skipping unrenderable trust" and GET /api/trusts returns []
     for that user, so the frontend guard bounces every page to /onboarding and
     no minutes template can ever be reached with that seed.
  2. The same seed stores trust_type="revocable", a value the app never writes:
     POST /trusts stores TrustType enum values ("revocable_living"), and the
     minutes header maps "revocable_living" -> "Private Revocable Living Trust".
     A fixture trust must use the value the real write path produces, or the
     harness would pass against a record shape production can't generate.

This script normalizes ONLY the harness's own seeded local trust to the shape
the application itself writes. It does not touch the seed script, the backend,
or any tracked file.
"""
import os
import sys
from urllib.parse import urlparse

MONGO_URL = os.environ.get("MONGO_URL", "mongodb://127.0.0.1:27017")
DB_NAME = os.environ.get("DB_NAME", "trustoffice_local_test")
TRUST_ID = os.environ.get("MINUTES_E2E_TRUST_ID", "trust_gate4_alpha")

from urllib.parse import urlparse

host = urlparse(MONGO_URL).hostname or ""
if host not in ("127.0.0.1", "localhost", "::1"):
    sys.exit(f"REFUSING: MONGO_URL host {host!r} is not loopback")
if not (DB_NAME.startswith("trustoffice_local") or "test" in DB_NAME):
    sys.exit(f"REFUSING: DB_NAME {DB_NAME!r} does not look like a local test DB")

try:
    from pymongo import MongoClient
except ImportError:
    sys.exit("pymongo not available in this interpreter (run with backend/.venv/bin/python)")

client = MongoClient(MONGO_URL, serverSelectionTimeoutMS=5000)
db = client[DB_NAME]
trust = db.trusts.find_one({"trust_id": TRUST_ID})
if not trust:
    sys.exit(f"no trust {TRUST_ID} in {DB_NAME}; run gate4_seed_local.py first")

changes = {}

# 1. trustees -> List[str] (the shape TrustResponse validates and the app writes)
if isinstance(trust.get("trustees"), list) and any(isinstance(t, dict) for t in trust["trustees"]):
    changes["trustees"] = [t.get("name", "") for t in trust["trustees"] if t.get("name")]

# 2. trust_type -> the enum value the real POST /trusts path stores
if trust.get("trust_type") == "revocable":
    changes["trust_type"] = "revocable_living"

if changes:
    db.trusts.update_one({"_id": trust["_id"]}, {"$set": changes})
    print("NORMALIZED", TRUST_ID, "->", {k: v for k, v in changes.items()})
else:
    print("NORMALIZED nothing to do for", TRUST_ID)
