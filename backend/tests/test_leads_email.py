"""Tests for the Leads email inbox module.

All tests use mocked IMAP and the existing email_service in skipped/mock mode
— no live IMAP or Postmark server is required.
"""
from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_leads_email")
os.environ.setdefault("JWT_SECRET", "test-secret-leads-email")
os.environ.setdefault("TRUSTOFFICE_LEADS_SERVICE_KEY", "test-service-key-1234")
os.environ.setdefault("POSTMARK_SERVER_TOKEN", "")
os.environ.setdefault("MAIL_IMAP_HOST", "mail.example.com")
os.environ.setdefault("MAIL_IMAP_USER", "marty@trustoffice.app")
os.environ.setdefault("MAIL_IMAP_PASSWORD", "test-password")

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from bson import ObjectId
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
import dependencies
import routes.leads_email as leads_email_mod
import routers.leads as leads_router_mod
from models_email import MessageBrief

SERVICE_KEY = "test-service-key-1234"
AUTH_SERVICE = {"X-Service-Key": SERVICE_KEY}

DB_NAME = os.environ["DB_NAME"]


@pytest_asyncio.fixture
async def hermetic_db():
    """Provide an isolated mongomock DB and force the JWT secret used by auth.

    Earlier test modules (e.g. tests/test_class_member_dashboard.py) set
    ``os.environ["JWT_SECRET"]`` at module import time and import
    ``dependencies`` before this file runs.  Because ``dependencies.py`` reads
    ``JWT_SECRET`` once at import time, those earlier modules leave the global
    auth secret set to a value different from the one used to sign our test
    bearer tokens.  They also leave ``database.db`` pointing at a real-motor
    client bound to a different event loop / DB name.

    This fixture replaces the module-level ``db`` references that the request
    path actually uses with a fresh mongomock database, and forces the auth
    secret to our expected value for the duration of each test.
    """
    mock_client = mongomock_motor.AsyncMongoMockClient()
    mock_db = mock_client[DB_NAME]

    # Modules whose `db` binding must be swapped for this test's request path.
    targets = (database, dependencies, leads_email_mod, leads_router_mod)
    saved = {}
    for mod in targets:
        saved[mod] = getattr(mod, "db", None)
        mod.db = mock_db

    saved_jwt_secret = getattr(dependencies, "JWT_SECRET", None)
    dependencies.JWT_SECRET = os.environ["JWT_SECRET"]

    yield mock_db

    for mod in targets:
        mod.db = saved[mod]
    dependencies.JWT_SECRET = saved_jwt_secret


@pytest_asyncio.fixture(autouse=True)
async def clean_db(hermetic_db):
    """Fresh collections around every test."""
    db = hermetic_db
    for coll in ("leads", "lead_activities", "users", "user_sessions"):
        await db[coll].delete_many({})
    yield
    for coll in ("leads", "lead_activities", "users", "user_sessions"):
        await db[coll].delete_many({})


@pytest.fixture
def client(hermetic_db):
    app = FastAPI()
    app.include_router(leads_email_mod.router, prefix="/api")
    return TestClient(app)


async def _make_user(
    user_id: str,
    email: str,
    *,
    is_admin: bool = False,
    is_leads_user: bool = False,
):
    await database.db.users.insert_one({
        "user_id": user_id,
        "email": email,
        "name": "Test User",
        "is_admin": is_admin,
        "is_leads_user": is_leads_user,
    })


def _bearer(user_id: str = "user_leads") -> str:
    import jwt
    token = jwt.encode(
        {
            "sub": user_id,
            "user_id": user_id,
            "email": f"{user_id}@example.com",
            "type": "access",
            "jti": f"jti_{user_id}",
            "iat": datetime.now(timezone.utc),
            "exp": datetime.now(timezone.utc).replace(hour=23, minute=59),
        },
        os.environ["JWT_SECRET"],
        algorithm="HS256",
    )
    return f"Bearer {token}"


def _make_imap_conn(total_uids: int = 1):
    """Build a MagicMock IMAP connection that mimics imaplib.IMAP4_SSL."""
    conn = MagicMock()

    def uid(command, *args):
        if command == "search":
            uids = b" ".join(str(i + 1).encode() for i in range(total_uids))
            return ("OK", [uids])
        if command == "fetch":
            uid_arg = args[0]
            fetch_spec = args[1]
            if b"HEADER" in fetch_spec.encode():
                header = (
                    b"Subject: Test Subject\r\n"
                    b"From: sender@example.com\r\n"
                    b"Date: Wed, 01 Jan 2025 00:00:00 +0000\r\n"
                    b"\r\n"
                )
                return (
                    "OK",
                    [
                        (
                            f"1 (UID {int(uid_arg)} FLAGS (\\\\Seen) BODY[HEADER] {{19}}".encode(),
                            header,
                        ),
                        b")",
                    ],
                )
            # BODY[] full fetch
            body = (
                b"From: sender@example.com\r\n"
                b"To: recipient@example.com\r\n"
                b"Subject: Test Subject\r\n"
                b"Date: Wed, 01 Jan 2025 00:00:00 +0000\r\n"
                b"\r\n"
                b"hello world\r\n"
            )
            return (
                "OK",
                [
                    (
                        f"1 (UID {int(uid_arg)} FLAGS (\\\\Seen) BODY[] {{200}}".encode(),
                        body,
                    ),
                    b")",
                ],
            )
        if command == "store":
            return ("OK", [b"1"])
        return ("NO", [b""])

    conn.uid.side_effect = uid
    return conn


# ═══════════════════════════════════════════════════════════════════════════
# Auth gate
# ═══════════════════════════════════════════════════════════════════════════

class TestAuthGate:
    @pytest.mark.asyncio
    async def test_inbox_rejects_non_leads_non_admin_user(self, client):
        await _make_user("user_plain", "plain@example.com")
        with patch("services.inbox_imap.imaplib.IMAP4_SSL") as mock_imap:
            mock_imap.return_value = _make_imap_conn()
            r = client.get(
                "/api/leads-email/inbox",
                headers={"Authorization": _bearer("user_plain")},
            )
        assert r.status_code == 403

    @pytest.mark.asyncio
    async def test_inbox_allows_leads_user(self, client):
        await _make_user("user_leads", "leads@example.com", is_leads_user=True)
        with patch("services.inbox_imap.imaplib.IMAP4_SSL") as mock_imap:
            mock_imap.return_value = _make_imap_conn()
            r = client.get(
                "/api/leads-email/inbox",
                headers={"Authorization": _bearer("user_leads")},
            )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["total"] == 1
        assert len(body["messages"]) == 1

    @pytest.mark.asyncio
    async def test_inbox_allows_admin_user(self, client):
        await _make_user("user_admin", "admin@example.com", is_admin=True)
        with patch("services.inbox_imap.imaplib.IMAP4_SSL") as mock_imap:
            mock_imap.return_value = _make_imap_conn()
            r = client.get(
                "/api/leads-email/inbox",
                headers={"Authorization": _bearer("user_admin")},
            )
        assert r.status_code == 200, r.text


# ═══════════════════════════════════════════════════════════════════════════
# Inbox listing (mocked IMAP)
# ═══════════════════════════════════════════════════════════════════════════

class TestInbox:
    @pytest_asyncio.fixture(autouse=True)
    async def leads_user(self):
        await _make_user("user_leads", "leads@example.com", is_leads_user=True)

    @pytest.mark.asyncio
    async def test_inbox_happy_path(self, client):
        with patch("services.inbox_imap.imaplib.IMAP4_SSL") as mock_imap:
            mock_imap.return_value = _make_imap_conn(total_uids=3)
            r = client.get(
                "/api/leads-email/inbox",
                headers={"Authorization": _bearer("user_leads")},
            )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["total"] == 3
        assert body["page"] == 1
        assert body["per_page"] == 25
        assert len(body["messages"]) == 3
        msg = body["messages"][0]
        assert msg["uid"] == 1
        assert msg["subject"] == "Test Subject"
        assert msg["from_addr"] == "sender@example.com"
        assert msg["is_known_lead"] is False

    @pytest.mark.asyncio
    async def test_inbox_unread_filter_uses_unseen_criteria(self, client):
        with patch("services.inbox_imap.imaplib.IMAP4_SSL") as mock_imap:
            mock_imap.return_value = _make_imap_conn(total_uids=2)
            r = client.get(
                "/api/leads-email/inbox?unread=true",
                headers={"Authorization": _bearer("user_leads")},
            )
        assert r.status_code == 200, r.text
        # First uid call is search; assert it used UNSEEN
        call_args = mock_imap.return_value.uid.call_args_list[0]
        assert call_args[0][2] == "UNSEEN"


# ═══════════════════════════════════════════════════════════════════════════
# Message detail
# ═══════════════════════════════════════════════════════════════════════════

class TestMessageDetail:
    @pytest_asyncio.fixture(autouse=True)
    async def leads_user(self):
        await _make_user("user_leads", "leads@example.com", is_leads_user=True)

    @pytest.mark.asyncio
    async def test_message_detail_marks_seen(self, client):
        with patch("services.inbox_imap.imaplib.IMAP4_SSL") as mock_imap:
            mock_imap.return_value = _make_imap_conn(total_uids=1)
            r = client.get(
                "/api/leads-email/messages/1",
                headers={"Authorization": _bearer("user_leads")},
            )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["uid"] == 1
        assert body["body_text"] == "hello world"
        # message_service calls store +FLAGS \Seen
        store_calls = [
            c for c in mock_imap.return_value.uid.call_args_list
            if c[0][0] == "store"
        ]
        assert len(store_calls) == 1
        assert store_calls[0][0][3] == "\\Seen"

    @pytest.mark.asyncio
    async def test_message_detail_404_on_missing(self, client):
        conn = MagicMock()
        conn.uid.side_effect = lambda *a, **kw: ("OK", [b""])
        with patch("services.inbox_imap.imaplib.IMAP4_SSL", return_value=conn):
            r = client.get(
                "/api/leads-email/messages/999",
                headers={"Authorization": _bearer("user_leads")},
            )
        assert r.status_code == 404


# ═══════════════════════════════════════════════════════════════════════════
# Lead enrichment
# ═══════════════════════════════════════════════════════════════════════════

class TestLeadEnrichment:
    @pytest_asyncio.fixture(autouse=True)
    async def leads_user(self):
        await _make_user("user_leads", "leads@example.com", is_leads_user=True)

    @pytest.mark.asyncio
    async def test_enrichment_matches_known_lead(self, client):
        await database.db.leads.insert_one({
            "lead_id": "lead_matched",
            "email": "known.lead@example.com",
            "name": "Known Lead",
            "source": "blog-subscribe",
            "stage": "new",
            "created_at": datetime.now(timezone.utc).isoformat(),
        })
        lead_doc = await database.db.leads.find_one({"lead_id": "lead_matched"})
        expected_id = str(lead_doc["_id"])

        conn = MagicMock()

        def uid(command, *args):
            if command == "search":
                return ("OK", [b"1"])
            if command == "fetch":
                header = (
                    b"Subject: Hi\r\n"
                    b"From: known.lead@example.com\r\n"
                    b"Date: Wed, 01 Jan 2025 00:00:00 +0000\r\n\r\n"
                )
                return (
                    "OK",
                    [(b"1 (UID 1 FLAGS () BODY[HEADER] {20}", header), b")"],
                )
            return ("NO", [b""])

        conn.uid.side_effect = uid
        with patch("services.inbox_imap.imaplib.IMAP4_SSL", return_value=conn):
            r = client.get(
                "/api/leads-email/inbox",
                headers={"Authorization": _bearer("user_leads")},
            )
        assert r.status_code == 200, r.text
        msg = r.json()["messages"][0]
        assert msg["is_known_lead"] is True
        assert msg["lead_id"] == expected_id
        assert msg["lead_name"] == "Known Lead"
        # ObjectId safety: model construction succeeds
        brief = MessageBrief(**msg)
        assert brief.lead_id == expected_id

    @pytest.mark.asyncio
    async def test_enrichment_no_match_leaves_defaults(self, client):
        conn = MagicMock()

        def uid(command, *args):
            if command == "search":
                return ("OK", [b"1"])
            if command == "fetch":
                header = (
                    b"Subject: Hi\r\n"
                    b"From: stranger@example.com\r\n"
                    b"Date: Wed, 01 Jan 2025 00:00:00 +0000\r\n\r\n"
                )
                return (
                    "OK",
                    [(b"1 (UID 1 FLAGS () BODY[HEADER] {20}", header), b")"],
                )
            return ("NO", [b""])

        conn.uid.side_effect = uid
        with patch("services.inbox_imap.imaplib.IMAP4_SSL", return_value=conn):
            r = client.get(
                "/api/leads-email/inbox",
                headers={"Authorization": _bearer("user_leads")},
            )
        assert r.status_code == 200, r.text
        msg = r.json()["messages"][0]
        assert msg["is_known_lead"] is False
        assert msg["lead_id"] is None
        assert msg["lead_name"] is None


# ═══════════════════════════════════════════════════════════════════════════
# Reply + activity logging
# ═══════════════════════════════════════════════════════════════════════════

class TestReply:
    @pytest_asyncio.fixture(autouse=True)
    async def leads_user(self):
        await _make_user("user_leads", "leads@example.com", is_leads_user=True)

    @pytest.mark.asyncio
    async def test_reply_writes_activity_on_linked_lead(self, client):
        oid = ObjectId()
        await database.db.leads.insert_one({
            "lead_id": "lead_reply",
            "email": "reply.from@example.com",
            "name": "Reply Lead",
            "source": "direct",
            "stage": "new",
            "created_at": datetime.now(timezone.utc).isoformat(),
        })

        conn = MagicMock()

        def uid(command, *args):
            if command == "search":
                return ("OK", [b"1"])
            if command == "fetch":
                # full body fetch for reply
                body = (
                    b"From: reply.from@example.com\r\n"
                    b"To: marty@trustoffice.app\r\n"
                    b"Subject: Original\r\n"
                    b"Date: Wed, 01 Jan 2025 00:00:00 +0000\r\n"
                    b"\r\n"
                    b"original body\r\n"
                )
                return (
                    "OK",
                    [(b"1 (UID 1 FLAGS () BODY[] {150}", body), b")"],
                )
            if command == "store":
                return ("OK", [b"1"])
            return ("NO", [b""])

        conn.uid.side_effect = uid

        with patch("services.inbox_imap.imaplib.IMAP4_SSL", return_value=conn):
            with patch.object(
                leads_email_mod.email_service,
                "send_email",
                new_callable=AsyncMock,
                return_value={"status": "sent", "message_id": "msg-123"},
            ):
                r = client.post(
                    "/api/leads-email/reply",
                    headers={"Authorization": _bearer("user_leads")},
                    json={"message_uid": 1, "body_html": "Thanks for reaching out."},
                )

        assert r.status_code == 200, r.text
        assert r.json()["success"] is True

        acts = [
            a async for a in database.db.lead_activities.find({"lead_id": "lead_reply"})
        ]
        assert len(acts) == 1
        assert acts[0]["action_type"] == "email_reply"
        assert "Replied to email from reply.from@example.com" in acts[0]["content"]
        assert "Re: Original" in acts[0]["content"]


# ═══════════════════════════════════════════════════════════════════════════
# Compose
# ═══════════════════════════════════════════════════════════════════════════

class TestCompose:
    @pytest_asyncio.fixture(autouse=True)
    async def leads_user(self):
        await _make_user("user_leads", "leads@example.com", is_leads_user=True)

    @pytest.mark.asyncio
    async def test_compose_logs_activity_for_known_lead(self, client):
        await database.db.leads.insert_one({
            "lead_id": "lead_compose",
            "email": "compose.to@example.com",
            "name": "Compose Lead",
            "source": "direct",
            "stage": "new",
            "created_at": datetime.now(timezone.utc).isoformat(),
        })

        with patch.object(
            leads_email_mod.email_service,
            "send_email",
            new_callable=AsyncMock,
            return_value={"status": "sent", "message_id": "msg-456"},
        ):
            r = client.post(
                "/api/leads-email/compose",
                headers={"Authorization": _bearer("user_leads")},
                json={
                    "to": "compose.to@example.com",
                    "subject": "Hello",
                    "html_body": "<p>Hi there</p>",
                },
            )

        assert r.status_code == 200, r.text
        assert r.json()["success"] is True

        acts = [
            a async for a in database.db.lead_activities.find({"lead_id": "lead_compose"})
        ]
        assert len(acts) == 1
        assert acts[0]["action_type"] == "email_sent"
        assert "Outbound email sent" in acts[0]["content"]

    @pytest.mark.asyncio
    async def test_compose_uses_explicit_from_address(self, client):
        mock_send = AsyncMock(return_value={"status": "sent", "message_id": "msg-789"})
        with patch.object(leads_email_mod.email_service, "send_email", mock_send):
            r = client.post(
                "/api/leads-email/compose",
                headers={"Authorization": _bearer("user_leads")},
                json={
                    "to": "nobody@example.com",
                    "subject": "Hello",
                    "html_body": "<p>Hi</p>",
                },
            )
        assert r.status_code == 200, r.text
        _, kwargs = mock_send.call_args
        assert kwargs["from_addr"] == "marty@trustoffice.app"


# ═══════════════════════════════════════════════════════════════════════════
# ObjectId → str safety (regression lock)
# ═══════════════════════════════════════════════════════════════════════════

class TestObjectIdSafety:
    def test_message_brief_accepts_objectid_lead_id(self):
        oid = ObjectId("6a70a455b13567fa788913ad")
        msg = MessageBrief(
            uid=1,
            subject="Test",
            from_addr="x@example.com",
            flags={},
            is_known_lead=True,
            lead_id=str(oid),
        )
        assert msg.lead_id == str(oid)


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
