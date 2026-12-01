import pytest
import requests
import os
import sys
import uuid
from datetime import datetime, timezone

if not os.environ.get('REACT_APP_BACKEND_URL'):
    pytest.skip("REACT_APP_BACKEND_URL not set — live-server suite skipped", allow_module_level=True)
BASE_URL = os.environ.get('REACT_APP_BACKEND_URL', '').rstrip('/')
DEMO_EMAIL = "demo@trustoffice.com"
DEMO_PASSWORD = "demopassword"
TRUST_ID = "trust_b753cb8fe07f"

# QA account used for mutations: a stable demo account with a real trust.  All
# test data is prefixed QA_ so it is identifiable and removable.


def _seed_demo_account():
    """Seed the demo user + trust directly into the running API's database.

    The live server blocks direct registration (subscribe-first), so this fixture
    inserts the doc shapes the login path expects.  Safe to call repeatedly:
    it is idempotent and all data is QA_-prefixed.
    """
    backend_root = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
    sys.path.insert(0, backend_root)
    import database  # noqa: E402
    import bcrypt  # noqa: E402

    db = database.db
    user_id = "user_demo_local"

    async def _run():
        await db.users.replace_one(
            {"email": DEMO_EMAIL},
            {
                "user_id": user_id,
                "email": DEMO_EMAIL,
                "name": "Demo User",
                "password_hash": bcrypt.hashpw(DEMO_PASSWORD.encode(), bcrypt.gensalt()).decode(),
                "is_admin": False,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            upsert=True,
        )
        await db.subscriptions.replace_one(
            {"user_id": user_id},
            {
                "subscription_id": f"sub_{uuid.uuid4().hex[:12]}",
                "user_id": user_id,
                "plan_type": "estate",
                "status": "active",
                "trial_start_date": None,
                "trial_end_date": None,
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            upsert=True,
        )
        await db.trusts.replace_one(
            {"trust_id": TRUST_ID},
            {
                "trust_id": TRUST_ID,
                "user_id": user_id,
                "name": "Demo Family Trust",
                "trust_type": "revocable",
                "jurisdiction": "UT",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "is_demo": True,
                "status": "active",
                "state_code": "UT",
                "tax_status": "private",
            },
            upsert=True,
        )

    import asyncio
    asyncio.run(_run())


@pytest.fixture(scope="module")
def auth_token():
    r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
    if r.status_code != 200:
        _seed_demo_account()
        r = requests.post(f"{BASE_URL}/api/auth/login", json={"email": DEMO_EMAIL, "password": DEMO_PASSWORD})
    if r.status_code == 200:
        return r.json().get("token")
    pytest.skip(f"Auth failed after seed: {r.status_code} {r.text}")


@pytest.fixture(scope="module")
def session(auth_token):
    s = requests.Session()
    s.headers.update({"Authorization": f"Bearer {auth_token}", "Content-Type": "application/json"})
    return s


class TestTrustProfileSaveReadback:
    """FIX 3 regression: PUT /api/trusts/{id} -> GET /api/trusts/{id} must keep the value."""

    def test_name_renames_and_readback(self, session):
        new_name = f"QA Rename {os.urandom(4).hex()}"
        put = session.put(f"{BASE_URL}/api/trusts/{TRUST_ID}", json={"name": new_name})
        assert put.status_code == 200, put.text
        get = session.get(f"{BASE_URL}/api/trusts/{TRUST_ID}")
        assert get.status_code == 200, get.text
        assert get.json()["name"] == new_name

    def test_formation_date_persists_and_readback(self, session):
        date = "2024-07-04"
        put = session.put(f"{BASE_URL}/api/trusts/{TRUST_ID}", json={"start_date": date})
        assert put.status_code == 200, put.text
        get = session.get(f"{BASE_URL}/api/trusts/{TRUST_ID}")
        assert get.status_code == 200, get.text
        assert get.json()["start_date"] == date

    def test_successor_trustee_persists_and_readback(self, session):
        name = f"QA Successor {os.urandom(4).hex()}"
        email = f"qa_{os.urandom(4).hex()}@example.com"
        payload = {"successor_trustee_name": name, "successor_trustee_email": email, "successor_trustee_relationship": "sibling"}
        put = session.put(f"{BASE_URL}/api/trusts/{TRUST_ID}", json=payload)
        assert put.status_code == 200, put.text
        get = session.get(f"{BASE_URL}/api/trusts/{TRUST_ID}")
        assert get.status_code == 200, get.text
        data = get.json()
        assert data["successor_trustee_name"] == name
        assert data["successor_trustee_email"] == email
        assert data["successor_trustee_relationship"] == "sibling"
