"""Regression: per-trust sequential minute numbering (Jeff 2026-12-02).

Bug: every minutes-creation surface hardcoded "{year}-001" (chat paths,
template-render fallback, frontend form default) — a trust's later documents
stamped 001 too. Caught when a client's acceptance-of-property minutes rendered
001 despite a prior minutes existing (trust_52799b4041b5, prod evidence:
49 of 63 rendered docs carried "2026-001").

Fix: routers.minutes.next_minute_number() counts the trust's prior minutes docs
(minutes_templates, minutes_records, meeting_minutes), parses any written
numbers (top-level, template_data.minute_number, rendered body), and returns
max(highest written, prior count) + 1 as "{year}-NNN". ensure_minute_number()
heals the legacy duplicate-001 default at the template-create endpoint.

Runs fully in-process against mongomock; no live server, no prod writes.
(Also protected by tests/conftest.py: blocked entirely if a prod URL is set.)
"""
import os
import sys

os.environ.setdefault("MONGO_URL", "mongodb://localhost:27017")
os.environ.setdefault("DB_NAME", "trustoffice_minute_num_test")
os.environ.setdefault("JWT_SECRET", "test-jwt-secret")

# Route database.py's Motor client to mongomock (in-process) BEFORE import.
import motor.motor_asyncio
import mongomock_motor

motor.motor_asyncio.AsyncIOMotorClient = mongomock_motor.AsyncMongoMockClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
import pytest_asyncio

import database
from routers import minutes as minutes_router

db = database.db

YEAR = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).year


def _doc(trust_id, generated=None, minute_number=None, td_number=None):
    d = {"trust_id": trust_id}
    if generated is not None:
        d["generated_document"] = generated
    if minute_number is not None:
        d["minute_number"] = minute_number
    if td_number is not None:
        d["template_data"] = {"minute_number": td_number}
    return d


@pytest_asyncio.fixture(autouse=True)
async def _clean():
    for coll in ("minutes_templates", "minutes_records", "meeting_minutes"):
        await db[coll].delete_many({"trust_id": {"$in": [__name__ + "_t1", __name__ + "_t2"]}})
    yield
    for coll in ("minutes_templates", "minutes_records", "meeting_minutes"):
        await db[coll].delete_many({"trust_id": {"$in": [__name__ + "_t1", __name__ + "_t2"]}})


@pytest.mark.asyncio
async def test_first_minutes_is_001():
    """Empty history -> 001."""
    assert await minutes_router.next_minute_number(__name__ + "_t1") == f"{YEAR}-001"


@pytest.mark.asyncio
async def test_second_rendered_doc_is_002():
    """A prior template-rendered doc with 'Minute Number: 2026-001' -> next is 002."""
    await db.minutes_templates.insert_one(
        _doc(__name__ + "_t1", generated=f"Minute Number: {YEAR}-001\n"))
    assert await minutes_router.next_minute_number(__name__ + "_t1") == f"{YEAR}-002"


@pytest.mark.asyncio
async def test_count_fallback_when_no_numbers_writable():
    """Records-path docs carry no number fields — count drives the sequence."""
    for i in range(3):
        await db.minutes_records.insert_one(_doc(__name__ + "_t1"))
    assert await minutes_router.next_minute_number(__name__ + "_t1") == f"{YEAR}-004"


@pytest.mark.asyncio
async def test_manual_number_respected_and_extended():
    """A manually entered high number wins over plain count."""
    await db.minutes_records.insert_one(_doc(__name__ + "_t1"))
    await db.minutes_records.insert_one(_doc(__name__ + "_t1", minute_number=f"{YEAR}-007"))
    assert await minutes_router.next_minute_number(__name__ + "_t1") == f"{YEAR}-008"


@pytest.mark.asyncio
async def test_wildcard_year_is_parsed():
    """Older-year numbers still count toward NNN (year label is current year)."""
    await db.minutes_records.insert_one(_doc(__name__ + "_t1", generated="Minute Number: 2020-003\n"))
    await db.minutes_records.insert_one(_doc(__name__ + "_t1"))
    assert await minutes_router.next_minute_number(__name__ + "_t1") == f"{YEAR}-004"


@pytest.mark.asyncio
async def test_trusts_are_independent():
    """Two trusts never share a sequence."""
    await db.minutes_records.insert_one(_doc(__name__ + "_t1"))
    await db.minutes_records.insert_one(_doc(__name__ + "_t1"))
    assert (f"{YEAR}-003") == await minutes_router.next_minute_number(__name__ + "_t1")
    assert (f"{YEAR}-001") == await minutes_router.next_minute_number(__name__ + "_t2")


@pytest.mark.asyncio
async def test_ensure_heals_default_001_with_prior_history():
    """The client bug: trust with a prior doc sends the legacy '-001' default -> healed."""
    await db.minutes_templates.insert_one(
        _doc(__name__ + "_t1", generated=f"Minute Number: {YEAR}-001\n"))
    td = await minutes_router.ensure_minute_number(__name__ + "_t1", {"minute_number": f"{YEAR}-001"})
    assert td["minute_number"] == f"{YEAR}-002"


@pytest.mark.asyncio
async def test_ensure_keeps_001_for_first_doc():
    """No prior docs + '-001' provided (form default) -> kept as-is."""
    td = await minutes_router.ensure_minute_number(__name__ + "_t2", {"minute_number": f"{YEAR}-001"})
    assert td["minute_number"] == f"{YEAR}-001"


@pytest.mark.asyncio
async def test_ensure_assigns_when_blank_with_prior_history():
    """Blank number + trust with history -> next number assigned."""
    await db.minutes_records.insert_one(_doc(__name__ + "_t1"))
    await db.minutes_records.insert_one(_doc(__name__ + "_t1"))
    td = await minutes_router.ensure_minute_number(__name__ + "_t1", {})
    assert td["minute_number"] == f"{YEAR}-003"


@pytest.mark.asyncio
async def test_ensure_leaves_manual_custom_number_alone():
    """A deliberately entered non-001 number is never overwritten."""
    td = await minutes_router.ensure_minute_number(__name__ + "_t1", {"minute_number": f"{YEAR}-041"})
    assert td["minute_number"] == f"{YEAR}-041"
