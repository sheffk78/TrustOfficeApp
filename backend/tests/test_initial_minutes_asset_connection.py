"""Initial-minutes bank/deposit -> banking and Schedule A regression tests.

All cases use mongomock; no production data or external services are touched.
"""
import os
import sys

import mongomock_motor
import motor.motor_asyncio
import pytest
import pytest_asyncio

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient
os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_test_initial_assets")
os.environ.setdefault("JWT_SECRET", "test-secret")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import database
import dependencies
import routers.minutes as minutes
import routers.schedule_a as schedule_a

OWNER = {"user_id": "user_owner", "email": "owner@test.invalid", "name": "Test Owner"}
BANK_DATA = {
    "bank_name": "Test Institution",
    "account_number": "1234",
    "account_type": "checking",
    "initial_deposit": "$1,234.50",
}


@pytest_asyncio.fixture
async def ctx(monkeypatch):
    fresh = mongomock_motor.AsyncMongoMockClient()[os.environ["DB_NAME"]]
    for mod in (database, dependencies, minutes, schedule_a):
        monkeypatch.setattr(mod, "db", fresh)

    async def noop(*args, **kwargs):
        return None

    monkeypatch.setattr(minutes, "auto_update_onboarding", noop)
    await fresh.trusts.insert_one({"trust_id": "trust_a", "user_id": OWNER["user_id"]})
    await fresh.entities.insert_one({"entity_id": "entity_a", "trust_id": "trust_a", "user_id": OWNER["user_id"]})
    await fresh.entities.insert_one({"entity_id": "entity_other", "trust_id": "trust_a", "user_id": "user_other"})
    yield fresh


async def _seed_minutes(db, data=None, status="draft", user_id=OWNER["user_id"], minutes_id="minutes_a"):
    doc = {
        "minutes_id": minutes_id,
        "user_id": user_id,
        "trust_id": "trust_a",
        "template_type": "initial_trustee_meeting",
        "template_data": dict(BANK_DATA, **(data or {})),
        "meeting_date": "2026-12-15",
        "status": status,
    }
    await db.minutes_templates.insert_one(doc)
    return doc


@pytest.mark.asyncio
async def test_finalizing_initial_minutes_creates_linked_bank_and_draft(ctx):
    await _seed_minutes(ctx)
    updated = await minutes.update_minutes_template(
        "minutes_a", minutes.MinutesTemplateUpdate(status="final"), OWNER
    )

    assert updated["status"] == "final"
    account = await ctx.bank_accounts.find_one({"user_id": OWNER["user_id"]})
    asset = await ctx.schedule_a_items.find_one({"user_id": OWNER["user_id"]})
    assert account is not None
    assert asset is not None
    assert asset["category"] == "financial_accounts"
    assert asset["status"] == "draft"
    assert asset["approximate_value"] == 1234.50
    assert asset["source_minutes_id"] == "minutes_a"
    assert asset["minutes_ref"] == "minutes_a"
    assert asset["bank_account_id"] == account["account_id"]


@pytest.mark.asyncio
async def test_finalize_uses_payload_not_stale_template_data(ctx):
    await _seed_minutes(ctx, {"bank_name": "", "account_number": "", "initial_deposit": ""})
    await minutes.update_minutes_template(
        "minutes_a", minutes.MinutesTemplateUpdate(status="final", template_data=BANK_DATA), OWNER
    )
    assert await ctx.bank_accounts.count_documents({}) == 1
    assert await ctx.schedule_a_items.count_documents({}) == 1


@pytest.mark.asyncio
async def test_draft_save_does_not_create_asset(ctx):
    await _seed_minutes(ctx)
    await minutes.update_minutes_template(
        "minutes_a", minutes.MinutesTemplateUpdate(template_data=BANK_DATA), OWNER
    )
    assert await ctx.bank_accounts.count_documents({}) == 0
    assert await ctx.schedule_a_items.count_documents({}) == 0


@pytest.mark.asyncio
async def test_repeated_finalization_is_idempotent(ctx):
    await _seed_minutes(ctx)
    for _ in range(2):
        await minutes.update_minutes_template(
            "minutes_a", minutes.MinutesTemplateUpdate(status="final"), OWNER
        )
    assert await ctx.bank_accounts.count_documents({}) == 1
    assert await ctx.schedule_a_items.count_documents({}) == 1


@pytest.mark.asyncio
async def test_existing_account_is_linked_and_invalid_deposit_rejected(ctx):
    await _seed_minutes(ctx, {"initial_deposit": "not-a-number"})
    await ctx.bank_accounts.insert_one({
        "account_id": "account_existing", "trust_id": "trust_a",
        "user_id": OWNER["user_id"], "source_minutes_id": "minutes_a",
    })
    with pytest.raises(Exception) as exc:
        await minutes.update_minutes_template(
            "minutes_a", minutes.MinutesTemplateUpdate(status="final"), OWNER
        )
    assert "deposit" in str(exc.value).lower()
    # Validate before the minutes mutation so a failed finalization stays a draft.
    assert (await ctx.minutes_templates.find_one({}))["status"] == "draft"


@pytest.mark.asyncio
async def test_existing_asset_and_account_not_duplicated(ctx):
    await _seed_minutes(ctx)
    await ctx.bank_accounts.insert_one({
        "account_id": "account_existing", "trust_id": "trust_a",
        "user_id": OWNER["user_id"], "source_minutes_id": "minutes_a",
    })
    await ctx.schedule_a_items.insert_one({
        "item_id": "asset_existing", "trust_id": "trust_a",
        "user_id": OWNER["user_id"], "source_minutes_id": "minutes_a",
        "status": "draft", "category": "financial_accounts",
    })
    await minutes.update_minutes_template(
        "minutes_a", minutes.MinutesTemplateUpdate(status="final"), OWNER
    )
    assert await ctx.bank_accounts.count_documents({}) == 1
    assert await ctx.schedule_a_items.count_documents({}) == 1
    assert (await ctx.schedule_a_items.find_one({}))["bank_account_id"] == "account_existing"


@pytest.mark.asyncio
async def test_reconciliation_never_matches_another_tenant(ctx):
    await _seed_minutes(ctx, user_id="user_other", minutes_id="minutes_other")
    other = {"user_id": "user_other", "email": "other@test.invalid"}
    # Ownership of this deliberately separate tenant's record is explicit.
    await ctx.trusts.insert_one({"trust_id": "trust_a", "user_id": "user_other"})
    await minutes.update_minutes_template(
        "minutes_other", minutes.MinutesTemplateUpdate(status="final"), other
    )
    other_asset = await ctx.schedule_a_items.find_one({"user_id": "user_other"})

    await _seed_minutes(ctx)
    await ctx.schedule_a_items.update_one(
        {"item_id": other_asset["item_id"]}, {"$set": {"source_minutes_id": "minutes_a"}}
    )
    await ctx.bank_accounts.insert_one({
        "account_id": "account_other", "trust_id": "trust_a",
        "user_id": "user_other", "source_minutes_id": "minutes_a",
    })
    await minutes.update_minutes_template(
        "minutes_a", minutes.MinutesTemplateUpdate(status="final"), OWNER
    )
    assert await ctx.schedule_a_items.count_documents({"user_id": OWNER["user_id"]}) == 1
    assert await ctx.schedule_a_items.count_documents({"user_id": "user_other"}) == 1
    assert (await ctx.schedule_a_items.find_one({"user_id": OWNER["user_id"]}))["item_id"] != other_asset["item_id"]
    assert await ctx.bank_accounts.count_documents({"user_id": OWNER["user_id"]}) == 1


@pytest.mark.asyncio
async def test_acceptance_of_property_propagates_to_schedule_a(ctx):
    await ctx.minutes_templates.insert_one({
        "minutes_id": "minutes_property", "user_id": OWNER["user_id"],
        "trust_id": "trust_a", "template_type": "acceptance_of_property",
        "meeting_date": "2026-12-15", "status": "draft",
        "template_data": {
            "grantor_name": "Fixture Grantor", "property_description": "Fixture Property",
            "property_value": 100, "add_to_schedule_a": True,
            "schedule_a_category": "personal_property",
        },
    })
    await minutes.update_minutes_template(
        "minutes_property", minutes.MinutesTemplateUpdate(status="final"), OWNER
    )
    asset = await ctx.schedule_a_items.find_one({"source_minutes_id": "minutes_property"})
    assert asset is not None
    assert asset["category"] == "personal_property"
    assert asset["approximate_value"] == 100
