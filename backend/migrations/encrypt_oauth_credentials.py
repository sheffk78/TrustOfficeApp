"""Offline OAuth credential migration; dry-run is the default.

Use an explicitly supplied database handle for a local fake/test database.
The CLI creates its client only with --apply and only from explicit MONGO_URL
and DB_NAME environment variables. No import-time database connection is made.

Writes are guarded by the legacy values read at planning time. Before applying,
each encrypted replacement is decrypted and compared with its legacy source.
A plaintext field is removed only in that same verified write. Existing current
ciphertext is left untouched; an interrupted write can be resumed safely.

There is intentionally no automatic plaintext restore/rollback: restoring would
recreate the security debt. Preserve an access-controlled backup and original
key configuration until every row is verified. If needed, restore that backup
through an authorized incident procedure, not this script.
"""
import argparse
import asyncio
import os
import sys
from pathlib import Path

if not __package__:
    # Support direct script execution without importing database.py or .env.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from services.crypto_utils import fernet_decrypt, fernet_encrypt
from services.oauth_credentials import (
    ENCRYPTED_FIELDS,
    LEGACY_FIELDS,
    OAUTH_CREDENTIALS_VERSION,
)

OAUTH_PROVIDERS = ("google_drive", "dropbox", "onedrive")
MIGRATION_QUERY = {"provider": {"$in": OAUTH_PROVIDERS}}


def _ciphertext_is_current(conn: dict, legacy_field: str, plaintext: str) -> bool:
    field = ENCRYPTED_FIELDS[legacy_field]
    ciphertext = conn.get(field)
    if not isinstance(ciphertext, str) or not ciphertext:
        return False
    try:
        return (
            conn.get("oauth_credentials_version") == OAUTH_CREDENTIALS_VERSION
            and fernet_decrypt(ciphertext) == plaintext
        )
    except ValueError:
        return False


def plan_connection(conn: dict) -> dict:
    """Return a conditional update that contains no plaintext credentials."""
    if conn.get("provider") not in OAUTH_PROVIDERS:
        return {}
    if (
        "oauth_credentials_version" in conn
        and conn["oauth_credentials_version"] != OAUTH_CREDENTIALS_VERSION
    ):
        raise ValueError("Record has an unsupported OAuth credential schema")

    set_fields = {}
    unset_fields = {}
    guard = {"_id": conn["_id"], "provider": conn["provider"]}
    for legacy_field in LEGACY_FIELDS:
        plaintext = conn.get(legacy_field)
        if plaintext is None:
            continue
        if not isinstance(plaintext, str) or not plaintext:
            raise ValueError(f"Invalid legacy {legacy_field}; manual review required")
        guard[legacy_field] = plaintext
        encrypted_field = ENCRYPTED_FIELDS[legacy_field]
        existing_ciphertext = conn.get(encrypted_field)
        if existing_ciphertext is not None:
            # A leftover plaintext field from an interrupted migration must not
            # overwrite a newer credential written by refresh/reconnect. Keep
            # both values for manual review when they differ.
            if not _ciphertext_is_current(conn, legacy_field, plaintext):
                raise ValueError(
                    f"Legacy {legacy_field} conflicts with encrypted credential; "
                    "no fields changed"
                )
            unset_fields[legacy_field] = ""
            continue
        # Verify the exact ciphertext through the same Fernet helper before
        # scheduling removal of its legacy source.
        ciphertext = fernet_encrypt(plaintext)
        if fernet_decrypt(ciphertext) != plaintext:
            raise RuntimeError("Credential encryption verification failed")
        set_fields[encrypted_field] = ciphertext
        unset_fields[legacy_field] = ""

    if not set_fields and not unset_fields:
        return {}
    set_fields["oauth_credentials_version"] = OAUTH_CREDENTIALS_VERSION
    update = {"$set": set_fields}
    if unset_fields:
        update["$unset"] = unset_fields
    return {"filter": guard, "update": update}


async def migrate_oauth_credentials(collection, *, apply: bool = False) -> dict:
    """Plan or apply migration on the explicitly supplied collection only."""
    summary = {
        "mode": "apply" if apply else "dry-run",
        "scanned": 0,
        "would_migrate": 0,
        "migrated": 0,
        "unchanged": 0,
        "skipped_concurrent_change": 0,
        "failed": 0,
    }
    # to_list(length=None) retrieves this bounded operational collection without
    # silently truncating it. Do not print records or credentials in failures.
    connections = await collection.find(MIGRATION_QUERY).to_list(length=None)
    for conn in connections:
        summary["scanned"] += 1
        try:
            plan = plan_connection(conn)
            if not plan:
                summary["unchanged"] += 1
                continue
            summary["would_migrate"] += 1
            if not apply:
                continue
            result = await collection.update_one(plan["filter"], plan["update"])
            if result.matched_count == 1 and result.modified_count == 1:
                summary["migrated"] += 1
            else:
                # Never retry an unmatched write blindly: it may represent a
                # concurrent credential rotation that must be reviewed afresh.
                summary["skipped_concurrent_change"] += 1
        except Exception as exc:
            summary["failed"] += 1
            print(
                f"Record {conn.get('_id')}: {exc.__class__.__name__}; "
                "manual review required (no plaintext removed by this row).",
                file=sys.stderr,
            )
    return summary


def _apply_collection():
    """Require an explicit apply flag and explicit local/staging DB target."""
    mongo_url = os.environ.get("MONGO_URL")
    db_name = os.environ.get("DB_NAME")
    if not mongo_url or not db_name:
        raise RuntimeError("--apply requires explicit MONGO_URL and DB_NAME environment variables")
    # Do not load backend/.env or database.py here. This script never discovers
    # a production target. Authorization and target review remain manual gates.
    from motor.motor_asyncio import AsyncIOMotorClient
    client = AsyncIOMotorClient(mongo_url, serverSelectionTimeoutMS=5000)
    return client, client[db_name].cloud_backup_connections


async def _cli(args) -> int:
    client = None
    try:
        if args.apply:
            client, collection = _apply_collection()
        else:
            from mongomock_motor import AsyncMongoMockClient
            # Default invocation is an empty synthetic local fake. Tests pass
            # their populated fake directly to migrate_oauth_credentials().
            collection = AsyncMongoMockClient()["oauth_migration_dry_run"].cloud_backup_connections
        summary = await migrate_oauth_credentials(collection, apply=args.apply)
        print("OAuth credential migration summary (counts only):")
        for key, value in summary.items():
            print(f"  {key}: {value}")
        return 1 if summary["failed"] or summary["skipped_concurrent_change"] else 0
    finally:
        if client is not None:
            client.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply", action="store_true",
        help="Write to explicit MONGO_URL/DB_NAME. Default is a no-write dry-run.",
    )
    args = parser.parse_args(argv)
    if __package__:
        return asyncio.run(_cli(args))
    # Support `python backend/migrations/encrypt_oauth_credentials.py` without
    # importing the app's database module or its .env.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    return asyncio.run(_cli(args))


if __name__ == "__main__":
    raise SystemExit(main())
