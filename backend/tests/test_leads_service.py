"""Tests for the TrustOffice "leads service" lane (routers/leads_service.py).

Phase 1 OS-overview-card endpoints: scoped key auth (X-Service-Key) + three
read/write routes against the leads + lead_activities collections.

Uses an in-memory mongomock_motor shim (no real DB, no network), mounting the
router directly on a minimal FastAPI app and driving it with TestClient ÃÂ¢ÃÂÃÂ the
same matrix as tests/test_org_entry_http_e2e.py.
"""
import os
import sys
from datetime import datetime, timezone, timedelta

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_leads_service")
os.environ.setdefault("JWT_SECRET", "test-secret-leads-service")
# Dummy service key for local tests; never a real provisioned key.
os.environ.setdefault("TRUSTOFFICE_LEADS_SERVICE_KEY", "test-service-key-1234")

import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import pytest
import pytest_asyncio
from fastapi import FastAPI
from fastapi.testclient import TestClient

import database
import routers.leads_service as leads_service

SERVICE_KEY = "test-service-key-1234"
AUTH = {"X-Service-Key": SERVICE_KEY}

db = database.db


@pytest_asyncio.fixture(autouse=True)
async def clean_db():
    """Fresh collections around every test."""
    colls = (
        "leads",
        "lead_activities",
        "users",
        "subscriptions",
        "payment_transactions",
        "course_leads",
        "fiduciary_assessments",
    )
    for coll in colls:
        await db[coll].delete_many({})
    yield
    for coll in colls:
        await db[coll].delete_many({})


@pytest.fixture
def client():
    app = FastAPI()
    app.include_router(leads_service.router, prefix="/api")
    return TestClient(app)


async def _seed_leads(n=3, with_activities=True):
    """Insert n leads (lead_0 is newest) and 3 activities each."""
    now = datetime.now(timezone.utc)
    for i in range(n):
        lid = f"lead_{i}"
        ts = now - timedelta(hours=i)
        await db.leads.insert_one(
            {
                "lead_id": lid,
                "name": f"Lead {i}",
                "email": f"lead{i}@example.com",
                "phone": f"555-000-{i}",
                "stage": "new",
                "source": "blog-subscribe",
                "created_at": ts.isoformat(),
                "updated_at": ts.isoformat(),
                "notes": "",
            }
        )
        if with_activities:
            for j in range(3):
                # activities 0..2 get progressively newer timestamps
                await db.lead_activities.insert_one(
                    {
                        "activity_id": f"act_{lid}_{j}",
                        "lead_id": lid,
                        "action_type": "note",
                        # >600 chars to verify view truncation downstream
                        "content": f"activity {j} for lead {i} " + "y" * 700,
                        "created_at": now - timedelta(minutes=(3 - j) * 10),
                    }
                )


# ==================== auth ====================

class TestAuth:
    def test_missing_key_returns_401(self, client):
        r = client.get("/api/service/leads/latest")
        assert r.status_code == 401
        assert "Missing service key" in r.json()["detail"]

    def test_wrong_key_returns_401(self, client):
        r = client.get(
            "/api/service/leads/latest",
            headers={"X-Service-Key": "definitely-not-it"},
        )
        assert r.status_code == 401
        assert "Invalid service key" in r.json()["detail"]

    def test_service_not_configured_returns_503(self, client, monkeypatch):
        monkeypatch.delenv("TRUSTOFFICE_LEADS_SERVICE_KEY", raising=False)
        r = client.get("/api/service/leads/latest", headers=AUTH)
        assert r.status_code == 503
        assert "not configured" in r.json()["detail"]


# ==================== GET /latest ====================

class TestLatest:
    @pytest.mark.asyncio
    async def test_latest_returns_newest_three_with_activities(self, client):
        await _seed_leads(5)
        r = client.get("/api/service/leads/latest", headers=AUTH)
        assert r.status_code == 200, r.text
        body = r.json()
        assert "asOf" in body
        assert "leads" in body
        leads = body["leads"]
        assert len(leads) == 3
        # newest first: lead_0 is the most recent
        assert [l["lead_id"] for l in leads] == ["lead_0", "lead_1", "lead_2"]
        for lead in leads:
            # projected fields present, no _id
            assert "lead_id" in lead and "_id" not in lead
            assert {"name", "email", "phone", "stage", "source", "created_at",
                    "updated_at", "notes"} <= set(lead.keys())
            # exactly 3 activities, each truncated + iso timestamps
            acts = lead["activities"]
            assert len(acts) == 3
            for a in acts:
                assert set(a.keys()) == {"action_type", "content", "created_at"}
                assert a["content"].startswith("activity")
                assert len(a["content"]) == 600  # truncated to ACTIVITY_CONTENT_LIMIT (600 since 2026-11-18)
                # iso timestamp parses
                datetime.fromisoformat(a["created_at"])

    @pytest.mark.asyncio
    async def test_latest_empty_when_no_leads(self, client):
        r = client.get("/api/service/leads/latest", headers=AUTH)
        assert r.status_code == 200
        assert r.json()["leads"] == []


# ==================== POST /{lead_id}/note ====================

class TestAddNote:
    @pytest.mark.asyncio
    async def test_note_lands_in_lead_activities(self, client):
        await _seed_leads(1, with_activities=False)
        r = client.post(
            "/api/service/leads/lead_0/note",
            headers=AUTH,
            json={"content": "  spoke with lead, very interested  "},
        )
        assert r.status_code == 200, r.text
        assert r.json() == {"success": True}

        acts = [
            a
            async for a in db.lead_activities.find({"lead_id": "lead_0"})
        ]
        assert len(acts) == 1
        assert acts[0]["action_type"] == "manual"
        assert acts[0]["content"] == "spoke with lead, very interested"  # trimmed

    @pytest.mark.asyncio
    async def test_empty_note_rejected(self, client):
        await _seed_leads(1, with_activities=False)
        r = client.post(
            "/api/service/leads/lead_0/note",
            headers=AUTH,
            json={"content": "   "},
        )
        assert r.status_code == 400

    @pytest.mark.asyncio
    async def test_unknown_lead_note_returns_404(self, client):
        r = client.post(
            "/api/service/leads/lead_nope/note",
            headers=AUTH,
            json={"content": "hi"},
        )
        assert r.status_code == 404


# ==================== PATCH /{lead_id}/stage ====================

class TestSetStage:
    @pytest.mark.asyncio
    async def test_stage_change_updates_lead_and_logs_activity(self, client):
        await _seed_leads(1, with_activities=False)
        r = client.patch(
            "/api/service/leads/lead_0/stage",
            headers=AUTH,
            json={"stage": "warm"},
        )
        assert r.status_code == 200, r.text
        assert r.json() == {"success": True, "stage": "warm"}

        lead = await db.leads.find_one({"lead_id": "lead_0"})
        assert lead["stage"] == "warm"

        acts = [
            a
            async for a in db.lead_activities.find({"lead_id": "lead_0"})
        ]
        assert len(acts) == 1
        assert acts[0]["action_type"] == "system"
        assert "Stage set to warm from OS overview by Kit" == acts[0]["content"]

    @pytest.mark.asyncio
    async def test_bad_stage_returns_400(self, client):
        await _seed_leads(1, with_activities=False)
        r = client.patch(
            "/api/service/leads/lead_0/stage",
            headers=AUTH,
            json={"stage": "not-a-real-stage"},
        )
        assert r.status_code == 400

    @pytest.mark.asyncio
    async def test_unknown_lead_stage_returns_404(self, client):
        r = client.patch(
            "/api/service/leads/lead_nope/stage",
            headers=AUTH,
            json={"stage": "warm"},
        )
        assert r.status_code == 404


# ==================== P2: PEOPLE SERVICE (routers/people_service.py) ====================
# Same fake-db pattern: the router module shares database.db with this file,
# so seeding leads/lead_activities/users/subscriptions here is exactly what
# the endpoints read. The P2 app mounts both routers to prove /latest keeps
# working alongside the new routes.

import routers.people_service as people_service  # noqa: E402


@pytest.fixture
def people_client():
    app = FastAPI()
    app.include_router(leads_service.router, prefix="/api")
    app.include_router(people_service.router, prefix="/api")
    return TestClient(app)


async def _seed_user_sub(
    email="buyer1@example.com",
    user_id="user_buyer1",
    plan="trustee",
    status="active",
    created_at=None,
    with_user=True,
    stripe_sub=None,
    billing_period=None,
    current_period_end=None,
    stripe_customer_id=None,
    wp_ref=None,
    created_via=None,
):
    """One subscription (+ optional user doc) in the fake db.

    billing_period / current_period_end / stripe_customer_id drive the
    enrichment economics; wp_ref / created_via on the USER doc drive
    is_wingpoint_user() (the WingPoint single source of truth).
    """
    now = created_at or datetime.now(timezone.utc)
    sub = {
        "subscription_id": "sub_test_" + user_id,
        "user_id": user_id,
        "plan_type": plan,
        "status": status,
        "stripe_subscription_id": stripe_sub or f"stripe_sub_{user_id}",
        "stripe_customer_id": stripe_customer_id,
        "billing_period": billing_period,
        "current_period_end": current_period_end,
        "created_at": now.isoformat(),
        "updated_at": now.isoformat(),
    }
    await db.subscriptions.insert_one(sub)
    if with_user:
        user_doc = {
            "user_id": user_id,
            "email": email,
            "full_name": "Buyer " + user_id,
            "first_name": "Buyer",
            "last_name": user_id,
            "created_at": now.isoformat(),
        }
        if wp_ref is not None:
            user_doc["wp_ref"] = wp_ref
        if created_via is not None:
            user_doc["created_via"] = created_via
        await db.users.insert_one(user_doc)
    return sub


async def _seed_payment(user_id, amount_dollars, created_at, status="paid"):
    """A stored invoice.paid trail row (payment_transactions, dollars)."""
    await db.payment_transactions.insert_one(
        {
            "transaction_id": f"txn_{user_id}_{int(created_at.timestamp())}",
            "user_id": user_id,
            "amount": float(amount_dollars),
            "currency": "usd",
            "payment_status": status,
            "created_at": created_at.isoformat(),
        }
    )


async def _seed_signups(email, course_source="trustee-101-landing", asessment_score=80):
    """A newsletter (course_leads) + assessment (fiduciary_assessments) row for email."""
    now = datetime.now(timezone.utc)
    await db.course_leads.insert_one(
        {
            "email": email,
            "name": "Signup " + email,
            "source": course_source,
            "lesson_1_watched": True,
            "course_purchased": False,
            "created_at": now.isoformat(),
        }
    )
    await db.fiduciary_assessments.insert_one(
        {
            "assessment_id": "fa_" + email,
            "email": email,
            "score": asessment_score,
            "created_at": now.isoformat(),
        }
    )


async def _seed_converted_lead(
    email="converted@example.com",
    lead_id="lead_conv",
    user_id="user_buyer1",
    name="Converted Person",
):
    """A converted lead with a converted activity + a later non-stage activity."""
    now = datetime.now(timezone.utc)
    await db.leads.insert_one(
        {
            "lead_id": lead_id,
            "name": name,
            "email": email,
            "stage": "converted",
            "source": "trustee-101-landing",
            "created_at": (now - timedelta(days=20)).isoformat(),
            "updated_at": (now - timedelta(days=1)).isoformat(),
            "user_id": user_id,
            "converted_at": (now - timedelta(days=2)).isoformat(),
            "notes": "",
        }
    )
    await db.lead_activities.insert_many(
        [
            {
                "activity_id": "act_" + lead_id + "_created",
                "lead_id": lead_id,
                "action_type": "created",
                "content": "Lead captured via trustee-101-landing",
                "created_at": now - timedelta(days=20),
            },
            {
                "activity_id": "act_" + lead_id + "_converted",
                "lead_id": lead_id,
                "action_type": "converted",
                "content": "Lead converted to subscriber (user_id "
                + user_id
                + ") — linked from warm",
                "created_at": now - timedelta(days=2),
            },
            # a newer non-stage activity after conversion (last_activity_at)
            {
                "activity_id": "act_" + lead_id + "_email",
                "lead_id": lead_id,
                "action_type": "email",
                "content": "Sent via MailerCloud: receipt for your subscription",
                "created_at": now - timedelta(hours=5),
            },
        ]
    )


class TestNoiseSender:
    @pytest.mark.parametrize(
        "addr,name,expected",
        [
            ("no-reply@trustoffice.app", None, True),
            ("noreply@stripe.com", None, True),
            ("dmarc@trustoffice.app", None, True),
            ("postmaster@gmail.com", None, True),
            ("bounce+123abc@sendgrid.net", None, True),
            ("bounces+9@em.mailercloud.net", None, True),
            ("mailer-daemon@mx1.example.com", None, True),
            ("claude@anthropic.com", None, True),
            ("notifications@github.com", None, True),
            ("alerts@google.com", None, True),
            ("googleads-noreply@google.com", None, True),  # domain + token
            ("someone@anthropic.com", None, True),
            ("someone@google.com", None, True),
            ("real.person@example.com", None, False),
            ("Claudette Brice", "claudette.brice@example.com", False),
            ("claudette.fan@example.com", None, False),  # word-boundary check
            ("kit@anthropicwatchers.org", None, False),  # substring, not domain
            ("bob@gmail.community", None, False),  # domain must match exactly
            ("", None, False),
            # display name trips even when the address is a relay alias
            ("alias+cafetcg@example.com", "Google Alerts", True),
        ],
    )
    def test_cases(self, addr, name, expected):
        assert (
            people_service.is_noise_sender(email=addr, name=name or "") is expected
        )


class TestPeopleRoster:
    @pytest.mark.asyncio
    async def test_converted_lead_becomes_purchaser(self, people_client):
        await _seed_converted_lead(user_id="user_conv")
        await _seed_user_sub(email="converted@example.com", user_id="user_conv")
        r = people_client.get("/api/service/people", headers=AUTH)
        assert r.status_code == 200, r.text
        body = r.json()
        assert "as_of" in body and "counts" in body and "people" in body
        people = body["people"]
        assert len(people) == 1
        person = people[0]
        assert person["kind"] == "purchaser"
        assert person["id"].startswith("purchaser:")
        assert person["email"] == "converted@example.com"
        assert person["stage"] is None
        assert person["plan"] == "trustee"
        # purchased_at = conversion activity / converted_at (never invented)
        assert person["purchased_at"] is not None
        datetime.fromisoformat(person["purchased_at"])
        counts = body["counts"]
        assert counts["purchasers"] == 1 and counts["leads"] == 0

    @pytest.mark.asyncio
    async def test_dedupe_by_email_converted_wins(self, people_client):
        now = datetime.now(timezone.utc)
        # two lead docs with the same email (cased differently); one converted
        await db.leads.insert_one(
            {
                "lead_id": "lead_dup_a",
                "name": "Dup A",
                "email": "dup@example.com",
                "stage": "converted",
                "source": "web",
                "created_at": (now - timedelta(hours=10)).isoformat(),
                "updated_at": now.isoformat(),
                "user_id": "user_dup",
                "notes": "",
            }
        )
        await db.leads.insert_one(
            {
                "lead_id": "lead_dup_b",
                "name": "Dup B",
                "email": "DUP@example.com",
                "stage": "warm",
                "source": "referral",
                "created_at": (now - timedelta(hours=1)).isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        r = people_client.get("/api/service/people", headers=AUTH)
        body = r.json()
        assert len(body["people"]) == 1
        person = body["people"][0]
        assert person["kind"] == "purchaser"  # converted wins
        assert body["counts"]["purchasers"] == 1
        assert body["counts"]["leads"] == 0

    @pytest.mark.asyncio
    async def test_non_converted_leads_stay_leads_sorted_by_activity(self, people_client):
        now = datetime.now(timezone.utc)
        for i, (lid, hours_ago) in enumerate([("lead_a", 50), ("lead_b", 1)]):
            await db.leads.insert_one(
                {
                    "lead_id": lid,
                    "name": f"Lead {lid}",
                    "email": f"{lid}@example.com",
                    "stage": "engaged" if i == 0 else "warm",
                    "source": "seo-blog",
                    "created_at": (now - timedelta(days=5)).isoformat(),
                    "updated_at": now.isoformat(),
                    "notes": "",
                }
            )
            await db.lead_activities.insert_one(
                {
                    "activity_id": f"act_{lid}",
                    "lead_id": lid,
                    "action_type": "email",
                    "content": f"Sent welcome email to {lid}",
                    "created_at": now - timedelta(hours=hours_ago),
                }
            )
        r = people_client.get("/api/service/people", headers=AUTH)
        body = r.json()
        people = body["people"]
        assert [p["kind"] for p in people] == ["lead", "lead"]
        # lead_b has the newer last_activity_at -> first among leads
        assert people[0]["email"] == "lead_b@example.com"
        assert people[0]["stage"] == "warm"
        assert people[0]["last_activity_at"] is not None
        assert body["counts"]["leads"] == 2
        assert body["counts"]["by_stage"] == {"engaged": 1, "warm": 1}

    @pytest.mark.asyncio
    async def test_subscription_only_purchaser_included(self, people_client):
        # buyer never created a lead
        await _seed_user_sub(email="subonly@example.com", user_id="user_subonly")
        r = people_client.get("/api/service/people", headers=AUTH)
        body = r.json()
        sub_people = [p for p in body["people"] if p["email"] == "subonly@example.com"]
        assert len(sub_people) == 1
        person = sub_people[0]
        assert person["kind"] == "purchaser"
        assert person["source"] == "subscription"
        assert person["plan"] == "trustee"
        assert person["purchased_at"] is not None
        assert body["counts"]["purchasers"] == 1
        assert body["counts"]["leads"] == 0

    @pytest.mark.asyncio
    async def test_noise_senders_excluded_and_counted(self, people_client):
        now = datetime.now(timezone.utc)
        for i, (lid, email, name) in enumerate(
            [
                ("lead_nr", "no-reply@trustoffice.app", "No Reply"),
                ("lead_cl", "claude@anthropic.com", "Claude"),
                ("lead_ga", "alias@example.com", "Google Alerts"),
                ("lead_ok", "realperson@example.com", "Real Person"),
            ]
        ):
            await db.leads.insert_one(
                {
                    "lead_id": lid,
                    "name": name,
                    "email": email,
                    "stage": "new",
                    "source": "seed",
                    "created_at": (now - timedelta(hours=i)).isoformat(),
                    "updated_at": now.isoformat(),
                    "notes": "",
                }
            )
        r = people_client.get("/api/service/people", headers=AUTH)
        body = r.json()
        emails = [p["email"] for p in body["people"]]
        assert emails == ["realperson@example.com"]
        assert body["counts"]["excluded_noise"] == 3

    @pytest.mark.asyncio
    async def test_purchasers_sorted_before_leads(self, people_client):
        now = datetime.now(timezone.utc)
        # a super-recent lead and an old purchaser
        await db.leads.insert_one(
            {
                "lead_id": "lead_recent",
                "name": "Recent Lead",
                "email": "recent@example.com",
                "stage": "new",
                "source": "web",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        await db.lead_activities.insert_one(
            {
                "activity_id": "act_recent",
                "lead_id": "lead_recent",
                "action_type": "note",
                "content": "just came in",
                "created_at": now,
            }
        )
        await db.leads.insert_one(
            {
                "lead_id": "lead_oldpurch",
                "name": "Old Purchaser",
                "email": "oldpurch@example.com",
                "stage": "converted",
                "source": "web",
                "created_at": (now - timedelta(days=30)).isoformat(),
                "updated_at": (now - timedelta(days=25)).isoformat(),
                "user_id": "user_oldpurch",
                "converted_at": (now - timedelta(days=25)).isoformat(),
                "notes": "",
            }
        )
        r = people_client.get("/api/service/people", headers=AUTH)
        body = r.json()
        people = body["people"]
        assert [p["kind"] for p in people] == ["purchaser", "lead"]
        assert people[0]["email"] == "oldpurch@example.com"


class TestPeopleCounts:
    @pytest.mark.asyncio
    async def test_counts_endpoint_matches_roster(self, people_client):
        await _seed_converted_lead(user_id="user_conv")
        await _seed_user_sub(email="converted@example.com", user_id="user_conv")
        await _seed_user_sub(email="subonly@example.com", user_id="user_subonly")
        roster = people_client.get("/api/service/people", headers=AUTH).json()
        counts = people_client.get("/api/service/people/counts", headers=AUTH).json()
        assert counts["counts"] == roster["counts"]
        assert "as_of" in counts


class TestPersonEmails:
    @pytest.mark.asyncio
    async def test_latest_10_activities_newest_first(self, people_client):
        now = datetime.now(timezone.utc)
        for i in range(12):
            await db.lead_activities.insert_one(
                {
                    "activity_id": f"act_{i}",
                    "lead_id": "lead_emails",
                    "action_type": "email",
                    "content": f"Sent via MailerCloud: weekly digest {i} - body here",
                    "created_at": now - timedelta(hours=i),
                }
            )
        person_id = "lead:lead_emails"
        r = people_client.get(
            f"/api/service/people/{person_id}/emails", headers=AUTH
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["person"]["id"] == person_id
        assert body["person"]["email"] == ""
        emails = body["emails"]
        assert len(emails) == 10  # capped
        assert "as_of" in body
        # newest first (i=0 is the newest)
        assert "digest 0" in emails[0]["subject"] or "digest 0" in emails[0]["snippet"]

    @pytest.mark.asyncio
    async def test_unknown_person_id_returns_200_empty_not_404(self, people_client):
        r = people_client.get("/api/service/people/nobody:idk/emails", headers=AUTH)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["emails"] == []
        assert body["person"]["id"] == "nobody:idk"

    @pytest.mark.asyncio
    async def test_unknown_purchaser_id_200_empty(self, people_client):
        r = people_client.get(
            "/api/service/people/purchaser:ghost@example.com/emails", headers=AUTH
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["emails"] == []
        assert body["person"]["email"] == "ghost@example.com"

    @pytest.mark.asyncio
    async def test_email_direction_and_subject_snippet_split(self, people_client):
        now = datetime.now(timezone.utc)
        await db.lead_activities.insert_many(
            [
                {
                    "activity_id": "act_out",
                    "lead_id": "lead_email_dir",
                    "action_type": "email",
                    "content": "Sent via MailerCloud: Your trust checklist - inside: 5 steps to fund your trust",
                    "created_at": now - timedelta(hours=2),
                },
                {
                    "activity_id": "act_note",
                    "lead_id": "lead_email_dir",
                    "action_type": "manual",
                    "content": "spoke on phone, wants pricing",
                    "created_at": now - timedelta(hours=1),
                },
                {
                    "activity_id": "act_stage",
                    "lead_id": "lead_email_dir",
                    "action_type": "system",
                    "content": "Stage set to warm from OS overview by Kit",
                    "created_at": now,
                },
            ]
        )
        r = people_client.get(
            "/api/service/people/lead:lead_email_dir/emails", headers=AUTH
        )
        body = r.json()
        by_subject = {e["subject"]: e for e in body["emails"]}
        out_row = by_subject["Sent via MailerCloud: Your trust checklist"]
        assert out_row["direction"] == "out"
        assert out_row["snippet"].startswith("inside: 5 steps")
        assert len(out_row["snippet"]) <= 600  # ACTIVITY_CONTENT_LIMIT (600 since 2026-11-18)
        assert out_row["type"] == "email"
        note_row = by_subject["spoke on phone, wants pricing"]
        assert note_row["direction"] == "system"  # manual notes are system rows
        stage_row = by_subject["Stage set to warm from OS overview by Kit"]
        assert stage_row["direction"] == "system"
        # newest first overall
        ats = [e["at"] for e in body["emails"]]
        assert ats == sorted(ats, reverse=True)

    @pytest.mark.asyncio
    async def test_inbound_collection_used_when_discovered(self, people_client, monkeypatch):
        now = datetime.now(timezone.utc)
        await db.leads.insert_one(
            {
                "lead_id": "lead_inbound",
                "name": "Inbound Person",
                "email": "person@example.com",
                "stage": "warm",
                "source": "seed",
                "created_at": (now - timedelta(days=3)).isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        await db.lead_activities.insert_one(
            {
                "activity_id": "act_out_only",
                "lead_id": "lead_inbound",
                "action_type": "email",
                "content": "Sent welcome email",
                "created_at": now - timedelta(hours=1),
            }
        )
        # simulate a LIVE db with an inbound collection (runtime discovery)
        inbound = db["emails"]
        await inbound.insert_one(
            {
                "to": "person@example.com",
                "from": "friend@other.com",
                "subject": "Question about trusts",
                "snippet": "Can I move my house into the trust?",
                "type": "inbound",
                "created_at": now,
            }
        )

        async def fake_discovery():
            return "emails"

        monkeypatch.setattr(people_service, "_inbound_collection_name", fake_discovery)
        r = people_client.get(
            "/api/service/people/lead:lead_inbound/emails", headers=AUTH
        )
        assert r.status_code == 200, r.text
        body = r.json()
        directions = [e["direction"] for e in body["emails"]]
        assert "in" in directions
        inbound_row = next(e for e in body["emails"] if e["direction"] == "in")
        assert inbound_row["subject"] == "Question about trusts"
        # newest (inbound, now) sorts before the 1h-old outbound send
        assert inbound_row is body["emails"][0]

    @pytest.mark.asyncio
    async def test_no_inbound_invented_without_discovery(self, people_client):
        # default fixture: discovery returns None => only lead_activities rows
        await _seed_converted_lead(user_id="user_conv")
        person_id = "lead:lead_conv"
        r = people_client.get(
            f"/api/service/people/{person_id}/emails", headers=AUTH
        )
        body = r.json()
        for e in body["emails"]:
            assert e["direction"] != "in"
        assert body["person"]["email"] == "converted@example.com"


class TestBackwardCompatLatest:
    @pytest.mark.asyncio
    async def test_latest_still_works_alongside_people_routes(self, people_client):
        await _seed_leads(2)
        r = people_client.get("/api/service/leads/latest", headers=AUTH)
        assert r.status_code == 200, r.text
        body = r.json()
        assert "asOf" in body
        assert len(body["leads"]) == 2
        for lead in body["leads"]:
            assert set(lead.keys()) == {
                "lead_id",
                "name",
                "email",
                "phone",
                "stage",
                "source",
                "created_at",
                "updated_at",
                "notes",
                "activities",
            }

    @pytest.mark.asyncio
    async def test_latest_empty_db_still_fine(self, people_client):
        r = people_client.get("/api/service/leads/latest", headers=AUTH)
        assert r.status_code == 200
        assert r.json()["leads"] == []


class TestPeopleAuth:
    def test_people_missing_key_401(self, people_client):
        r = people_client.get("/api/service/people")
        assert r.status_code == 401

    def test_people_invalid_key_401(self, people_client):
        r = people_client.get(
            "/api/service/people", headers={"X-Service-Key": "wrong"}
        )
        assert r.status_code == 401

    def test_people_emails_missing_key_401(self, people_client):
        r = people_client.get("/api/service/people/lead:x/emails")
        assert r.status_code == 401

    def test_people_counts_missing_key_401(self, people_client):
        r = people_client.get("/api/service/people/counts")
        assert r.status_code == 401


# ==================== P3: GET /{id}/detail ====================


class TestPersonDetail:
    @pytest.mark.asyncio
    async def test_detail_purchaser_bundle_shape(self, people_client):
        await _seed_converted_lead(
            user_id="user_d1", email="buyer_d1@example.com", lead_id="lead_d1"
        )
        await _seed_user_sub(email="buyer_d1@example.com", user_id="user_d1")
        r = people_client.get(
            "/api/service/people/purchaser:buyer_d1@example.com/detail", headers=AUTH
        )
        assert r.status_code == 200, r.text
        body = r.json()
        # docstring contract: person, status, emails, activities, notes, next_action, as_of
        for key in (
            "person",
            "status",
            "emails",
            "activities",
            "notes",
            "next_action",
            "as_of",
        ):
            assert key in body
        assert body["person"]["kind"] == "purchaser"
        assert body["person"]["id"] == "purchaser:buyer_d1@example.com"
        assert body["person"]["email"] == "buyer_d1@example.com"
        for k in ("stage", "source", "converted_at", "user_id"):
            assert k in body["status"]
        # emails populated from the converted lead's outbound 'email' activity
        assert isinstance(body["emails"], list) and len(body["emails"]) >= 1
        assert datetime.fromisoformat(body["as_of"])
        # activities newest-first, capped + iso stamped
        acts = body["activities"]
        assert len(acts) >= 1
        ats = [datetime.fromisoformat(a["created_at"]) for a in acts]
        assert ats == sorted(ats, reverse=True)

    @pytest.mark.asyncio
    async def test_detail_lead_bundle_shape(self, people_client):
        now = datetime.now(timezone.utc)
        await db.leads.insert_one(
            {
                "lead_id": "lead_d2",
                "name": "Lead D2",
                "email": "lead_d2@example.com",
                "stage": "warm",
                "source": "web",
                "created_at": (now - timedelta(days=3)).isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        await db.lead_activities.insert_many(
            [
                {
                    "activity_id": "a1",
                    "lead_id": "lead_d2",
                    "action_type": "email",
                    "content": "Sent via MailerCloud: welcome - inside",
                    "created_at": now - timedelta(hours=3),
                },
                {
                    "activity_id": "a2",
                    "lead_id": "lead_d2",
                    "action_type": "note_added",
                    "content": "called, wants pricing",
                    "created_at": now - timedelta(hours=1),
                },
            ]
        )
        r = people_client.get("/api/service/people/lead:lead_d2/detail", headers=AUTH)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["person"]["kind"] == "lead"
        assert body["person"]["id"] == "lead:lead_d2"
        assert body["status"]["stage"] == "warm"
        assert any(e["type"] == "email" for e in body["emails"])

    @pytest.mark.asyncio
    async def test_detail_notes_present(self, people_client):
        now = datetime.now(timezone.utc)
        await db.leads.insert_one(
            {
                "lead_id": "lead_d3",
                "name": "Lead D3",
                "email": "lead_d3@example.com",
                "stage": "warm",
                "source": "web",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        await db.lead_activities.insert_many(
            [
                {
                    "activity_id": "n1",
                    "lead_id": "lead_d3",
                    "action_type": "note_added",
                    "content": "PATCH-note: interested in trustee plan",
                    "created_at": now - timedelta(minutes=10),
                },
                {
                    "activity_id": "n2",
                    "lead_id": "lead_d3",
                    "action_type": "manual",
                    "content": "manual note: left voicemail",
                    "created_at": now - timedelta(minutes=5),
                },
                {
                    "activity_id": "x1",
                    "lead_id": "lead_d3",
                    "action_type": "email",
                    "content": "Sent via MailerCloud: receipt",
                    "created_at": now - timedelta(minutes=1),
                },
            ]
        )
        r = people_client.get("/api/service/people/lead:lead_d3/detail", headers=AUTH)
        assert r.status_code == 200, r.text
        body = r.json()
        # P4 contract: `notes`/`tasks` come from the server-side store
        # (people_notes / people_tasks) keyed by the EXACT person id.
        assert body["notes"] == []
        assert body["tasks"] == []
        # Legacy admin/manual note rows remain visible in the activity history
        # (never the email row) — same _activity_view shape as before.
        note_acts = [a for a in body["activities"] if a["action_type"] in ("note_added", "manual")]
        assert len(note_acts) == 2
        for a in note_acts:
            assert set(a.keys()) == {"action_type", "content", "created_at"}
            assert a["action_type"] in ("note_added", "manual")
        assert "PATCH-note: interested in trustee plan" in (
            a["content"] for a in note_acts
        )
        email_acts = [a for a in body["activities"] if a["action_type"] == "email"]
        assert len(email_acts) == 1

    @pytest.mark.asyncio
    async def test_detail_downloads_in_activities(self, people_client):
        now = datetime.now(timezone.utc)
        await db.leads.insert_one(
            {
                "lead_id": "lead_d4",
                "name": "Lead D4",
                "email": "lead_d4@example.com",
                "stage": "engaged",
                "source": "web",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        await db.lead_activities.insert_many(
            [
                {
                    "activity_id": "dl1",
                    "lead_id": "lead_d4",
                    "action_type": "download",
                    "content": "Downloaded trust-funding checklist PDF",
                    "created_at": now - timedelta(minutes=30),
                },
                {
                    "activity_id": "vw1",
                    "lead_id": "lead_d4",
                    "action_type": "video_watch",
                    "content": "Watched 'What is a trust' (80%)",
                    "created_at": now - timedelta(minutes=20),
                },
                {
                    "activity_id": "em1",
                    "lead_id": "lead_d4",
                    "action_type": "email",
                    "content": "Sent via MailerCloud: your download",
                    "created_at": now - timedelta(minutes=10),
                },
            ]
        )
        r = people_client.get("/api/service/people/lead:lead_d4/detail", headers=AUTH)
        assert r.status_code == 200, r.text
        acts = r.json()["activities"]
        types = [a["action_type"] for a in acts]
        # downloads + video opens/watches are surfaced within the contact history
        assert "download" in types
        assert "video_watch" in types

    @pytest.mark.asyncio
    async def test_detail_emails_merged_from_collections(
        self, people_client, monkeypatch
    ):
        now = datetime.now(timezone.utc)
        await db.leads.insert_one(
            {
                "lead_id": "lead_d5",
                "name": "Lead D5",
                "email": "lead_d5@example.com",
                "stage": "warm",
                "source": "web",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        # outbound send in lead_activities
        await db.lead_activities.insert_one(
            {
                "activity_id": "out1",
                "lead_id": "lead_d5",
                "action_type": "email",
                "content": "Sent via MailerCloud: weekly digest - body here",
                "created_at": now - timedelta(hours=1),
            }
        )
        # inbound reply in the live inbound collection (runtime discovery)
        inbound = db["emails"]
        await inbound.insert_one(
            {
                "to": "lead_d5@example.com",
                "from": "friend@other.com",
                "subject": "Question about trusts",
                "snippet": "Can I move my house into the trust?",
                "type": "inbound",
                "created_at": now,
            }
        )

        async def fake_discovery():
            return "emails"

        monkeypatch.setattr(people_service, "_inbound_collection_name", fake_discovery)
        r = people_client.get("/api/service/people/lead:lead_d5/detail", headers=AUTH)
        assert r.status_code == 200, r.text
        emails = r.json()["emails"]
        directions = [e["direction"] for e in emails]
        assert "in" in directions   # from inbound collection
        assert "out" in directions  # from lead_activities
        # newest (inbound, now) sorts first
        assert emails[0]["direction"] == "in"
        assert emails[0]["subject"] == "Question about trusts"

    @pytest.mark.asyncio
    async def test_detail_activities_newest_first(self, people_client):
        now = datetime.now(timezone.utc)
        await db.leads.insert_one(
            {
                "lead_id": "lead_d6",
                "name": "Lead D6",
                "email": "lead_d6@example.com",
                "stage": "new",
                "source": "web",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        await db.lead_activities.insert_many(
            [
                {
                    "activity_id": "o1",
                    "lead_id": "lead_d6",
                    "action_type": "email",
                    "content": "old",
                    "created_at": now - timedelta(days=3),
                },
                {
                    "activity_id": "o2",
                    "lead_id": "lead_d6",
                    "action_type": "email",
                    "content": "mid",
                    "created_at": now - timedelta(days=1),
                },
                {
                    "activity_id": "o3",
                    "lead_id": "lead_d6",
                    "action_type": "email",
                    "content": "new",
                    "created_at": now - timedelta(hours=1),
                },
            ]
        )
        r = people_client.get("/api/service/people/lead:lead_d6/detail", headers=AUTH)
        assert r.status_code == 200, r.text
        acts = r.json()["activities"]
        ats = [datetime.fromisoformat(a["created_at"]) for a in acts]
        assert ats == sorted(ats, reverse=True)
        assert acts[0]["content"] == "new"

    @pytest.mark.asyncio
    async def test_detail_next_action_present(self, people_client):
        now = datetime.now(timezone.utc)
        await db.leads.insert_one(
            {
                "lead_id": "lead_d7",
                "name": "Lead D7",
                "email": "lead_d7@example.com",
                "stage": "warm",
                "source": "web",
                "next_action": "Send pricing PDF by Friday",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        r = people_client.get("/api/service/people/lead:lead_d7/detail", headers=AUTH)
        assert r.status_code == 200, r.text
        assert r.json()["next_action"] == "Send pricing PDF by Friday"

    @pytest.mark.asyncio
    async def test_detail_subscription_only_purchaser_empty_history(self, people_client):
        # buyer exists only as a subscription/user doc, no lead -> honest empty history
        await _seed_user_sub(email="subonly_d@example.com", user_id="user_subd")
        r = people_client.get(
            "/api/service/people/purchaser:subonly_d@example.com/detail", headers=AUTH
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["person"]["kind"] == "purchaser"
        assert body["person"]["email"] == "subonly_d@example.com"
        assert body["person"]["name"]  # resolved from user doc
        assert body["activities"] == []
        assert body["notes"] == []
        assert body["emails"] == []

    def test_detail_missing_key_401(self, people_client):
        r = people_client.get("/api/service/people/lead:x/detail")
        assert r.status_code == 401

    @pytest.mark.asyncio
    async def test_detail_unknown_id_200_empty_bundle(self, people_client):
        # Docstring contract: unknown id => 200 + empty bundle, never 404
        # (matches /emails; the OS frontend relies on the 200-empty shape).
        r = people_client.get(
            "/api/service/people/lead:ghostperson/detail", headers=AUTH
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["emails"] == []
        assert body["activities"] == []
        assert body["notes"] == []
        assert body["person"]["id"] == "lead:ghostperson"
        assert body["person"]["kind"] == "lead"
        assert "as_of" in body


class TestRosterDetailRoundTrip:
    """Regression: the id the roster hands out MUST resolve in /{id}/detail.

    Live bug found 2026-11-05: `_person_id_for_entry` read entry["lead_id"],
    but roster entries carry `lead_ids` (a list). Every lead therefore shipped
    `lead:<email>` while /detail looked up db.leads by lead_id -> every real
    lead's detail bundle was silently empty (0 activities, 0 emails) even
    though the roster showed last_activity_at. Purchasers were unaffected,
    which is why the P3 unit tests (which pass ids by hand) stayed green.
    """

    @pytest.mark.asyncio
    async def test_roster_lead_id_resolves_in_detail(self, people_client):
        now = datetime.now(timezone.utc)
        await db.leads.insert_one(
            {
                "lead_id": "lead_rt01",
                "name": "Round Trip",
                "email": "roundtrip@example.com",
                "stage": "new",
                "source": "facebook-lead-ad",
                "phone": "+15550001111",
                "next_action": "Call the lead",
                "created_at": (now - timedelta(days=1)).isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        await db.lead_activities.insert_one(
            {
                "activity_id": "act_rt1",
                "lead_id": "lead_rt01",
                "action_type": "email",
                "content": "Sent welcome email - hello there",
                "created_at": now,
            }
        )
        roster = people_client.get("/api/service/people", headers=AUTH).json()
        assert len(roster["people"]) == 1
        person = roster["people"][0]
        # the id must be the lead_id form, not the email
        assert person["id"] == "lead:lead_rt01"
        assert person["email"] == "roundtrip@example.com"

        detail = people_client.get(
            f"/api/service/people/{person['id']}/detail", headers=AUTH
        )
        assert detail.status_code == 200, detail.text
        body = detail.json()
        assert body["person"]["name"] == "Round Trip"
        assert body["person"]["email"] == "roundtrip@example.com"
        assert body["person"]["phone"] == "+15550001111"
        assert body["status"]["stage"] == "new"
        assert body["next_action"] == "Call the lead"
        # the whole point: real history, not an empty shell
        assert len(body["activities"]) == 1
        assert len(body["emails"]) == 1

        emails = people_client.get(
            f"/api/service/people/{person['id']}/emails", headers=AUTH
        ).json()
        assert len(emails["emails"]) == 1

    @pytest.mark.asyncio
    async def test_legacy_email_keyed_lead_id_still_resolves(self, people_client):
        # Ids minted before the fix carried the email inside the lead: slot.
        now = datetime.now(timezone.utc)
        await db.leads.insert_one(
            {
                "lead_id": "lead_legacy",
                "name": "Legacy Link",
                "email": "legacy@example.com",
                "stage": "warm",
                "source": "web",
                "created_at": now.isoformat(),
                "updated_at": now.isoformat(),
                "notes": "",
            }
        )
        await db.lead_activities.insert_one(
            {
                "activity_id": "act_legacy",
                "lead_id": "lead_legacy",
                "action_type": "manual",
                "content": "called, left voicemail",
                "created_at": now,
            }
        )
        r = people_client.get(
            "/api/service/people/lead:legacy@example.com/detail", headers=AUTH
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["person"]["name"] == "Legacy Link"
        assert body["status"]["stage"] == "warm"
        assert len(body["activities"]) == 1


class TestRosterEnrichment:
    """P2 deepen: every roster person carries real behavior + economics + WingPoint truth.

    Additive keys only; every value derives from stored data. Where the TO product
    keeps no server-side record (page views, resource downloads) the list is empty.
    """

    @pytest.mark.asyncio
    async def test_purchaser_economics_full(self, people_client):
        now = datetime.now(timezone.utc)
        await _seed_user_sub(
            email="eco@example.com", user_id="u_eco",
            plan="trustee", status="active",
            billing_period="monthly",
            current_period_end="2027-02-01T00:00:00+00:00",
            stripe_customer_id="cus_eco",
        )
        # newest first; stored invoice.paid trail (dollars in payment_transactions)
        await _seed_payment("u_eco", 99.00, now - timedelta(days=50))
        await _seed_payment("u_eco", 99.00, now - timedelta(days=20))
        await _seed_signups("eco@example.com")
        r = people_client.get("/api/service/people", headers=AUTH)
        assert r.status_code == 200, r.text
        person = [p for p in r.json()["people"] if p["email"] == "eco@example.com"][0]

        # ---- purchaser economics (all from stored data) ----
        assert person["kind"] == "purchaser"
        assert person["product"] == "Trustee"
        assert person["amount_cents"] == 9900
        assert person["billing_period"] == "monthly"
        assert person["last_amount_cents"] == 9900
        assert person["last_paid_at"] is not None
        assert person["next_due_at"] == "2027-02-01T00:00:00+00:00"

        # ---- WingPoint truth via is_wingpoint_user (single source) ----
        assert person["wp_origin"] is False
        assert person["wp_product"] is False

        # ---- behavior: page_events/resources not stored server-side -> empty ----
        assert person["behavior"]["page_events"] == []
        assert person["behavior"]["resources"] == []
        # signups matched by email from course_leads + fiduciary_assessments
        kinds = {s["kind"] for s in person["behavior"]["signups"]}
        assert "newsletter" in kinds and "assessment" in kinds

    @pytest.mark.asyncio
    async def test_wingpoint_origin_and_product(self, people_client):
        await _seed_user_sub(
            email="wp@example.com", user_id="u_wp",
            plan="wingpoint_trustee", status="active",
            billing_period="annual",
            current_period_end="2027-03-01T00:00:00+00:00",
            wp_ref="WP-ABC12345-DE67",
        )
        await _seed_payment("u_wp", 758.00, datetime.now(timezone.utc) - timedelta(days=10))
        r = people_client.get("/api/service/people", headers=AUTH)
        assert r.status_code == 200, r.text
        person = [p for p in r.json()["people"] if p["email"] == "wp@example.com"][0]
        # is_wingpoint_user() is the single source of truth
        assert person["wp_origin"] is True
        assert person["wp_product"] is True
        assert person["product"] == "WingPoint Trustee"
        # amount_cents is the CURRENT plan price from the canonical PLAN_AMOUNTS
        # map (routers/subscriptions.py:89), per the roster-enrichment contract
        # (2a7acf3: "amount_cents + billing_period (canonical PLAN_AMOUNTS)").
        # wingpoint_trustee/annual is 780.00 since d5e6ed0 (2026-12-16, Jeff
        # approval msg 1582879732557676678); the old 758.00 rate is retired.
        assert person["amount_cents"] == 78000
        # The amount actually paid lives in last_amount_cents (payment_transactions
        # trail, Stripe fallback only when the stored trail is empty).
        assert person["last_amount_cents"] == 75800
        assert person["last_paid_at"] is not None
        assert person["billing_period"] == "annual"
        assert person["next_due_at"] == "2027-03-01T00:00:00+00:00"

    @pytest.mark.asyncio
    async def test_lead_without_wp_and_signups(self, people_client):
        now = datetime.now(timezone.utc)
        await db.leads.insert_one({
            "lead_id": "lead_enr1", "name": "Enr Lead",
            "email": "enr@example.com", "stage": "warm",
            "source": "web", "created_at": now.isoformat(),
            "updated_at": now.isoformat(), "notes": "",
        })
        await _seed_signups("enr@example.com")
        r = people_client.get("/api/service/people", headers=AUTH)
        assert r.status_code == 200, r.text
        person = [p for p in r.json()["people"] if p["email"] == "enr@example.com"][0]
        assert person["kind"] == "lead"
        # purchaser economics are null for leads
        assert person["product"] is None
        assert person["amount_cents"] is None
        assert person["next_due_at"] is None
        assert person["wp_origin"] is False
        assert person["wp_product"] is False
        # behavior.signups populated from stored rows; page/resources empty
        kinds = {s["kind"] for s in person["behavior"]["signups"]}
        assert kinds == {"newsletter", "assessment"}
        assert person["behavior"]["page_events"] == []
        assert person["behavior"]["resources"] == []

    @pytest.mark.asyncio
    async def test_no_payment_trail_last_paid_null(self, people_client):
        # Subscription exists but no payment_transactions and no Stripe key in test
        # env -> last payment stays null (never invented). Current price still derives.
        await _seed_user_sub(
            email="nope@example.com", user_id="u_nope", plan="estate",
            billing_period="monthly",
            current_period_end="2027-01-01T00:00:00+00:00",
            stripe_customer_id="cus_nope",
        )
        r = people_client.get("/api/service/people", headers=AUTH)
        assert r.status_code == 200, r.text
        person = [p for p in r.json()["people"] if p["email"] == "nope@example.com"][0]
        assert person["amount_cents"] == 18900
        assert person["billing_period"] == "monthly"
        assert person["next_due_at"] == "2027-01-01T00:00:00+00:00"
        assert person["last_paid_at"] is None
        assert person["last_amount_cents"] is None

    @pytest.mark.asyncio
    async def test_stripe_fallback_when_trail_empty(self, people_client, monkeypatch):
        # Purchaser with empty stored trail; Stripe Invoice retrieve fills last payment.
        import stripe as _stripe

        await _seed_user_sub(
            email="fb@example.com", user_id="u_fb", plan="trustee",
            billing_period="monthly",
            current_period_end="2027-04-01T00:00:00+00:00",
            stripe_customer_id="cus_fb",
        )

        class _Inv:
            def __init__(self, paid_at_ts, cents):
                self.status_transitions = type("st", (), {"paid_at": paid_at_ts})()
                self.amount_paid = cents

        class _List:
            def __init__(self, inv):
                self.data = [inv]

        paid_ts = int(datetime(2026, 12, 1, tzinfo=timezone.utc).timestamp())
        monkeypatch.setattr(
            _stripe, "Invoice",
            type("Invoice", (), {"list": staticmethod(lambda **kw: _List(_Inv(paid_ts, 9900)))}),
        )
        monkeypatch.setenv("STRIPE_SECRET_KEY", "sk_test_fb")
        r = people_client.get("/api/service/people", headers=AUTH)
        assert r.status_code == 200, r.text
        person = [p for p in r.json()["people"] if p["email"] == "fb@example.com"][0]
        assert person["last_paid_at"] is not None
        assert person["last_amount_cents"] == 9900
        assert person["next_due_at"] == "2027-04-01T00:00:00+00:00"

