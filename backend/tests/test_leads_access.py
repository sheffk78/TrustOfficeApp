"""
Focused regression tests for leads-scoped user access.

Verifies:
  - /api/admin/leads routes accept leads-scoped users (GET /api/admin/leads).
  - /api/admin/leads routes accept admins.
  - /api/admin/leads routes reject plain users with 403.

Uses mongomock_motor so no real DB or prod calls are made.
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_leads_access")
os.environ.setdefault("JWT_SECRET", "test-secret-leads-access")

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from datetime import datetime, timezone, timedelta

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
import dependencies
import routers.auth as auth_router
import routers.leads as leads_router

JWT_SECRET = "test-secret-leads-access"

db = database.db


@pytest_asyncio.fixture(autouse=True)
async def clean_db():
    for coll in ("leads", "lead_activities", "users"):
        await db[coll].delete_many({})
    yield
    for coll in ("leads", "lead_activities", "users"):
        await db[coll].delete_many({})


async def _seed_user(user_id, email, is_admin=False, is_leads_user=False):
    await db.users.insert_one(
        {
            "user_id": user_id,
            "email": email,
            "is_admin": is_admin,
            "is_leads_user": is_leads_user,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    )
    return dependencies.create_jwt_token(user_id, email)


async def _seed_lead():
    await db.leads.insert_one(
        {
            "lead_id": "lead_test_1",
            "name": "Test Lead",
            "email": "test.lead@example.com",
            "phone": None,
            "stage": "new",
            "source": "blog-subscribe",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
            "notes": "",
        }
    )


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(auth_router.router, prefix="/api")
    app.include_router(leads_router.router, prefix="/api")
    app.dependency_overrides[dependencies.get_current_user] = auth_router.get_current_user
    return TestClient(app)


@pytest_asyncio.fixture
async def leads_user_token(client):
    return await _seed_user("user_leads", "leads@example.com", is_leads_user=True)


@pytest_asyncio.fixture
async def admin_token(client):
    return await _seed_user("user_admin", "admin@example.com", is_admin=True)


@pytest_asyncio.fixture
async def plain_user_token(client):
    return await _seed_user("user_plain", "plain@example.com")


@pytest_asyncio.fixture(autouse=True)
async def seeded_lead():
    await _seed_lead()


@pytest.mark.asyncio
async def test_leads_user_can_list_leads(client, leads_user_token):
    resp = client.get(
        "/api/admin/leads?page=1&limit=20",
        headers={"Authorization": f"Bearer {leads_user_token}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] >= 1
    assert any(l["lead_id"] == "lead_test_1" for l in body["leads"])


@pytest.mark.asyncio
async def test_admin_can_list_leads(client, admin_token):
    resp = client.get(
        "/api/admin/leads?page=1&limit=20",
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["total"] >= 1


@pytest.mark.asyncio
async def test_plain_user_cannot_list_leads(client, plain_user_token):
    resp = client.get(
        "/api/admin/leads?page=1&limit=20",
        headers={"Authorization": f"Bearer {plain_user_token}"},
    )
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_plain_user_cannot_read_lead_detail(client, plain_user_token):
    resp = client.get(
        "/api/admin/leads/lead_test_1",
        headers={"Authorization": f"Bearer {plain_user_token}"},
    )
    assert resp.status_code == 403, resp.text


@pytest.mark.asyncio
async def test_leads_user_can_read_lead_detail(client, leads_user_token):
    resp = client.get(
        "/api/admin/leads/lead_test_1",
        headers={"Authorization": f"Bearer {leads_user_token}"},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["lead_id"] == "lead_test_1"
