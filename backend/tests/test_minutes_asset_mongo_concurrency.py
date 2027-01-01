"""Real local MongoDB proof for source-scoped minutes asset concurrency.

Binds a child mongod to 127.0.0.1 on an ephemeral port and uses a fresh scratch
path/DB. Cleanup always drops that DB, closes Motor, and stops the child process.
No default port, production URI, or customer data is used.
"""
import asyncio
import os
import shutil
import socket
import subprocess
import tempfile
import time
from pathlib import Path

import pytest
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo.errors import DuplicateKeyError

from routers import minutes


@pytest.mark.asyncio
async def test_real_mongod_simultaneous_bank_and_property_upserts(monkeypatch):
    # Resolve mongod via PATH, not a hardcoded Homebrew prefix. This test proves
    # a real-Mongo duplicate-key race, so it must genuinely run where a mongod
    # exists — but the binary lives at /opt/homebrew/bin/mongod on macOS only.
    # CI runs Ubuntu with the distro/CI service binary, so the hardcoded path
    # made this the one test that could not pass anywhere but Jeff's laptop: it
    # hard-failed (not skipped) and took the whole backend job down with it.
    found = shutil.which("mongod")
    mongod = Path(found) if found else Path("/opt/homebrew/bin/mongod")
    if not mongod.is_file():
        pytest.skip(
            "no mongod binary on PATH; this test proves a real-Mongo race and "
            "cannot be meaningfully faked, so it skips where Mongo is absent "
            "rather than failing the suite for an environmental reason"
        )
    # Pick a scratch root that is actually writable. CI sets TMPDIR=/Users on
    # the runner, and /Users *exists* there — so an isdir() check passes and
    # mkdtemp then dies with PermissionError: [Errno 13] '/Users'. Test
    # writability by creating and removing a probe dir, falling through to the
    # platform temp dir and finally the home cache.
    scratch_root = None
    for cand in (os.environ.get("TMPDIR"), tempfile.gettempdir(),
                 os.path.expanduser("~/.hermes/cache/scratch")):
        if not cand:
            continue
        try:
            p = Path(cand)
            p.mkdir(parents=True, exist_ok=True)
            os.rmdir(tempfile.mkdtemp(prefix=".wprobe-", dir=p))
            scratch_root = p
            break
        except OSError:
            continue
    if scratch_root is None:
        pytest.skip("no writable scratch directory available for the mongod proof")
    work = Path(tempfile.mkdtemp(prefix="trustoffice-mongo-proof-", dir=scratch_root))
    dbpath = work / "data"
    dbpath.mkdir()
    port = 0
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = (work / "mongod.log").open("wb")
    proc = subprocess.Popen([
        str(mongod), "--dbpath", str(dbpath), "--bind_ip", "127.0.0.1",
        "--port", str(port), "--noauth", "--quiet", "--logpath", str(work / "mongod.log"),
    ], stdout=log, stderr=subprocess.STDOUT)
    client = None
    original_db = minutes.db
    try:
        uri = f"mongodb://127.0.0.1:{port}"
        client = AsyncIOMotorClient(uri, serverSelectionTimeoutMS=1000, connectTimeoutMS=1000)
        deadline = time.monotonic() + 25
        while True:
            if proc.poll() is not None:
                pytest.fail(f"Isolated mongod exited with {proc.returncode}")
            try:
                await client.admin.command("ping")
                break
            except Exception:
                if time.monotonic() >= deadline:
                    raise
                await asyncio.sleep(0.1)
        db = client[f"trustoffice_scratch_{os.getpid()}_{port}"]
        monkeypatch.setattr(minutes, "db", db)
        await minutes.ensure_minutes_asset_indexes(db)
        await db.entities.insert_one({"entity_id": "entity_local", "trust_id": "trust_local", "user_id": "user_local"})
        await db.trusts.insert_one({"trust_id": "trust_local", "user_id": "user_local"})
        bank_data = {
            "bank_name": "Synthetic Bank", "account_number": "9876",
            "account_type": "checking", "initial_deposit": "$2,560.00",
        }
        results = await asyncio.gather(*[
            minutes._auto_create_draft_asset_from_minutes(
                trust_id="trust_local", user_id="user_local", minutes_id="minutes_local",
                template_type="bank_account_authorization", template_data=bank_data,
                meeting_date="2026-12-15",
            ) for _ in range(8)
        ])
        assert await db.bank_accounts.count_documents({"user_id": "user_local", "source_minutes_id": "minutes_local"}) == 1
        assert await db.schedule_a_items.count_documents({"user_id": "user_local", "source_minutes_id": "minutes_local"}) == 1
        assert len({result["bank_account_id"] for result in results}) == 1
        asset = await db.schedule_a_items.find_one({})
        assert asset["approximate_value"] == 2560.00
        property_doc = {
            "minutes_id": "property_local", "trust_id": "trust_local", "user_id": "user_local",
            "template_type": "acceptance_of_property", "meeting_date": "2026-12-15",
            "template_data": {
                "add_to_schedule_a": True, "property_description": "Synthetic property",
                "property_value": "100.00", "schedule_a_category": "personal_property",
            },
        }
        await asyncio.gather(*[
            minutes._reconcile_property_assets("property_local", {"user_id": "user_local"}, property_doc)
            for _ in range(8)
        ])
        assert await db.schedule_a_items.count_documents({"user_id": "user_local", "source_minutes_id": "property_local", "source_property_index": 0}) == 1
        with pytest.raises(DuplicateKeyError):
            await db.bank_accounts.insert_one({"user_id": "user_local", "source_minutes_id": "minutes_local"})
        await db.bank_accounts.insert_many([
            {"user_id": "other_user", "source_minutes_id": "minutes_local"},
            {"user_id": "manual_without_source"},
        ])
        await db.minutes_templates.insert_one({
            "minutes_id": "minutes_final_race", "trust_id": "trust_local", "user_id": "user_local",
            "template_type": "bank_account_authorization", "status": "draft", "meeting_date": "2026-12-15",
            "template_data": bank_data, "generated_document": "TRUST MINUTES\n\nSynthetic trustee.",
        })
        finalize_results = await asyncio.gather(*[
            minutes._finalize_minutes_template("minutes_final_race", {"user_id": "user_local"}, {
                "minutes_id": "minutes_final_race", "trust_id": "trust_local", "user_id": "user_local",
                "template_type": "bank_account_authorization", "status": "draft", "meeting_date": "2026-12-15",
                "template_data": bank_data,
            }, {}) for _ in range(8)
        ])
        assert all(result["draft_asset"] for result in finalize_results)
        assert await db.bank_accounts.count_documents({"source_minutes_id": "minutes_final_race"}) == 1
        assert await db.schedule_a_items.count_documents({"source_minutes_id": "minutes_final_race"}) == 1
        assert (await db.minutes_templates.find_one({"minutes_id": "minutes_final_race"}))["status"] == "final"
        indexes = await db.bank_accounts.index_information()
        assert indexes["minutes_bank_source_unique"]["unique"] is True

        # Eight ordinary draft edits can all legitimately commit because they
        # leave the record a draft. The guard under test specifically rejects
        # the remaining stale writes once one request finalizes the record.
        await db.minutes_records.insert_one({
            "minutes_id": "direct_record_race", "trust_id": "trust_local", "user_id": "user_local",
            "template_type": "general", "status": "draft", "meeting_date": "2026-12-15",
            "template_data": {}, "generated_content": "Original operative body.",
        })
        results = await asyncio.gather(*[
            db.minutes_records.update_one(
                {"minutes_id": "direct_record_race", "user_id": "user_local", "status": {"$ne": "finalized"}},
                {"$set": {"decisions_text": f"Competing body {index}"}},
            ) for index in range(8)
        ])
        assert all(result.matched_count == 1 for result in results)
        final = await db.minutes_records.find_one({"minutes_id": "direct_record_race"})
        assert final["decisions_text"].startswith("Competing body ")

        # Once the finalized status lands, every stale draft write must match 0.
        await db.minutes_records.update_one(
            {"minutes_id": "direct_record_race", "user_id": "user_local"},
            {"$set": {"status": "finalized"}},
        )
        stale_results = await asyncio.gather(*[
            db.minutes_records.update_one(
                {"minutes_id": "direct_record_race", "user_id": "user_local", "status": {"$ne": "finalized"}},
                {"$set": {"decisions_text": f"Stale body {index}"}},
            ) for index in range(8)
        ])
        assert all(result.matched_count == 0 for result in stale_results)
        assert (await db.minutes_records.find_one({"minutes_id": "direct_record_race"}))["decisions_text"] == final["decisions_text"]
    finally:
        minutes.db = original_db
        if client is not None:
            try:
                await client.drop_database(f"trustoffice_scratch_{os.getpid()}_{port}")
            finally:
                client.close()
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
        log.close()
        assert proc.poll() is not None, "scratch mongod was not shut down"
        shutil.rmtree(work)
