"""
Core backup service — orchestrates vault document backups to cloud providers.
"""
import logging
import uuid
import asyncio
from datetime import datetime, timezone

from database import db
from services.backup_providers import get_provider

logger = logging.getLogger(__name__)

# Category folder mapping — converts internal category keys to human-readable folder names
CATEGORY_FOLDER_MAP = {
    "trust_instrument": "Trust-Instruments",
    "amendment": "Amendments",
    "schedule_a": "Schedule-A",
    "minutes": "Minutes",
    "tax_return": "Tax-Returns",
    "k1": "Schedule-K1",
    "ein_letter": "EIN-Letters",
    "irs_determination": "IRS-Determination",
    "financial_statement": "Financial-Statements",
    "appraisal": "Appraisals",
    "notice": "Beneficiary-Notices",
    "insurance": "Insurance",
    "deed": "Deeds",
    "bank_statement": "Bank-Statements",
    "legal_opinion": "Legal-Opinions",
    "court_order": "Court-Orders",
    "other": "Other",
}

MAX_RETRIES = 3
RETRY_DELAYS = [60, 300, 900]  # 1 min, 5 min, 15 min


async def run_scheduled_backups():
    """Run weekly backup for all users with active connections."""
    cursor = db.cloud_backup_connections.find({
        "is_active": True,
        "status": {"$nin": ["pending", "failed", "expired"]},
    })
    async for conn in cursor:
        try:
            await backup_user_vault(conn["user_id"], conn)
        except Exception as e:
            logger.error("Backup failed for user %s: %s", conn["user_id"], _provider_upload_error(e))
            await db.cloud_backup_connections.update_one(
                {"_id": conn["_id"]},
                {"$set": {
                    "last_backup_status": "failed",
                    "last_backup_error": _provider_upload_error(e),
                    "last_backup_at": datetime.now(timezone.utc).isoformat(),
                }}
            )


async def backup_user_vault(user_id: str, conn: dict):
    """Back up all changed vault documents for a user."""
    provider = get_provider(conn["provider"])

    # Refresh token if needed
    access_token = await provider.refresh_token_if_needed(conn)

    # Ensure backup folder exists
    folder_ref = await provider.ensure_backup_folder(access_token, conn)

    # Store folder ref for future use
    if folder_ref and folder_ref != conn.get("backup_folder_id"):
        await db.cloud_backup_connections.update_one(
            {"_id": conn["_id"]},
            {"$set": {"backup_folder_id": folder_ref}}
        )

    # Mark backup as in progress
    await db.cloud_backup_connections.update_one(
        {"_id": conn["_id"]},
        {"$set": {"last_backup_status": "in_progress", "last_backup_error": None}}
    )

    # Find documents that need backup
    cursor = db.vault_documents.find({
        "user_id": user_id,
        "file_content": {"$ne": None},
        "$or": [
            {f"backup_connections.{conn['_id']}.last_backup_at": {"$exists": False}},
            {"$expr": {
                "$gt": [
                    {"$ifNull": ["$updated_at", ""]},
                    {"$ifNull": [f"$backup_connections.{conn['_id']}.last_backup_at", ""]},
                ]
            }},
        ],
    })

    backed_up = 0
    failed = 0
    manifest_docs = []
    failures = []

    is_proton = conn.get("provider") == "proton_drive"

    async for doc in cursor:
        try:
            category = doc.get("category", "other")
            category_folder = CATEGORY_FOLDER_MAP.get(category, "Other")
            file_name = doc.get("file_name", f"{doc['doc_id']}.bin")
            backup_path = f"TrustOffice-Backup/{category_folder}/{file_name}"

            # Upload with retry
            if is_proton:
                success, upload_error = await _upload_proton_with_retry(
                    conn, backup_path,
                    doc["file_content"],
                    doc.get("file_content_type", "application/octet-stream")
                )
            else:
                success, upload_error = await _upload_with_retry(
                    provider, access_token, folder_ref, backup_path,
                    doc["file_content"],
                    doc.get("file_content_type", "application/octet-stream")
                )

            if success:
                now_iso = datetime.now(timezone.utc).isoformat()
                await db.vault_documents.update_one(
                    {"_id": doc["_id"]},
                    {"$set": {
                        # Per-connection history prevents one provider's success
                        # from suppressing another provider's required upload.
                        f"backup_connections.{conn['_id']}": {
                            "last_backup_at": now_iso,
                            "backup_path": backup_path,
                        },
                    }}
                )
                manifest_docs.append({
                    "doc_id": doc["doc_id"],
                    "title": doc.get("title", ""),
                    "category": category,
                    "file_name": file_name,
                    "backup_path": backup_path,
                    "backup_date": now_iso,
                })
                backed_up += 1
            else:
                failed += 1
                failures.append(f"{doc.get('doc_id', 'document')}: {upload_error or 'upload failed'}")
        except Exception as e:
            safe_error = _provider_upload_error(e)
            logger.error("Failed to back up doc %s: %s", doc.get("doc_id"), safe_error)
            failed += 1
            failures.append(f"{doc.get('doc_id', 'document')}: {safe_error}")

    # The manifest is part of a complete backup; a warning here must not be
    # recorded or displayed as success.
    manifest_error = None
    manifest = {
        "backup_date": datetime.now(timezone.utc).isoformat(),
        "total_documents": backed_up,
        "documents": manifest_docs,
    }
    try:
        if is_proton:
            await get_provider("proton_drive").update_manifest_with_conn(conn, manifest)
        else:
            await provider.update_manifest(access_token, folder_ref, manifest)
    except Exception as e:
        manifest_error = _provider_upload_error(e)
        logger.error(f"Manifest upload failed: {manifest_error}")

    status = "success" if failed == 0 and not manifest_error else (
        "partial" if backed_up > 0 else "failed"
    )
    error_parts = failures[:10]
    if len(failures) > 10:
        error_parts.append(f"and {len(failures) - 10} more failed documents")
    if manifest_error:
        error_parts.append(f"Manifest upload failed: {manifest_error}")
    last_error = "; ".join(error_parts)[:4000] or None
    now_iso = datetime.now(timezone.utc).isoformat()
    await db.cloud_backup_connections.update_one(
        {"_id": conn["_id"]},
        {"$set": {
            "last_backup_at": now_iso,
            "last_backup_status": status,
            "last_backup_error": last_error,
            "last_backup_doc_count": backed_up,
            "last_backup_failed_count": failed,
            "backup_folder_id": folder_ref,
        }}
    )

    # Notification delivery is best-effort and cannot reverse a completed backup.
    try:
        await _send_backup_notification(user_id, status, backed_up, failed, manifest_error=manifest_error)
    except Exception as e:
        logger.error("Backup result notification failed for user %s: %s", user_id, e.__class__.__name__)

    logger.info(f"Backup complete for user {user_id}: {backed_up} backed up, {failed} failed; status={status}")
    return {
        "backed_up": backed_up,
        "failed": failed,
        "status": status,
        "error": last_error,
        "manifest_uploaded": manifest_error is None,
    }


def _provider_upload_error(exc: Exception) -> str:
    """Retain a bounded, non-secret provider reason in connection history."""
    # Known provider adapters sanitize at the trust boundary. Unknown failures
    # get a stable category rather than an arbitrary message that could contain
    # a URL credential, authorization header, or provider response fragment.
    if exc.__class__.__module__ not in {"services.backup_providers", "services.proton_provider"}:
        return "The provider could not complete the operation. Please reconnect or try again."
    message = " ".join(str(exc).split())
    if len(message) > 300:
        message = message[:297] + "..."
    return message or exc.__class__.__name__


async def _upload_with_retry(provider, access_token, folder_ref, path, content, content_type):
    """Upload a file with exponential backoff retry, retaining its last error."""
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            await provider.upload_file(access_token, folder_ref, path, content, content_type)
            return True, None
        except Exception as e:
            last_error = _provider_upload_error(e)
            if attempt < MAX_RETRIES - 1:
                logger.warning(f"Upload attempt {attempt+1} failed for {path}: {last_error}. Retrying in {RETRY_DELAYS[attempt]}s")
                await asyncio.sleep(RETRY_DELAYS[attempt])
            else:
                logger.error(f"Upload failed after {MAX_RETRIES} attempts for {path}: {last_error}")
    return False, last_error


async def _upload_proton_with_retry(conn: dict, path: str, content: bytes, content_type: str):
    """Upload via the Proton bridge with the same retry cadence as OAuth providers."""
    from services.proton_provider import ProtonDriveProvider
    provider = ProtonDriveProvider()
    last_error = None
    for attempt in range(MAX_RETRIES):
        try:
            await provider.upload_file_with_conn(conn, path, content, content_type)
            return True, None
        except Exception as e:
            last_error = _provider_upload_error(e)
            if attempt < MAX_RETRIES - 1:
                logger.warning(f"Proton upload attempt {attempt+1} failed for {path}: {last_error}. Retrying in {RETRY_DELAYS[attempt]}s")
                await asyncio.sleep(RETRY_DELAYS[attempt])
            else:
                logger.error(f"Proton upload failed after {MAX_RETRIES} attempts for {path}: {last_error}")
    return False, last_error


async def _send_backup_notification(user_id: str, status: str, backed_up: int, failed: int,
                                    *, manifest_error: str | None = None):
    """Send an in-app notification that matches the persisted backup result."""
    if status == "success":
        message = f"Cloud backup complete: {backed_up} document(s) backed up successfully."
    elif status == "partial" and manifest_error and failed == 0:
        message = (
            f"Cloud backup incomplete: {backed_up} document(s) uploaded, but the backup manifest failed. "
            "Please retry the backup."
        )
    elif status == "partial":
        message = f"Cloud backup partially complete: {backed_up} backed up, {failed} failed. We'll retry failed files next time."
    else:
        message = "Cloud backup failed. We'll retry automatically. Please check your cloud connection in Settings."

    await db.notifications.insert_one({
        # This collection has a unique notification_id index. Omitting it made
        # later backup notifications fail with E11000 after files uploaded.
        "notification_id": f"backup_{uuid.uuid4().hex}",
        "user_id": user_id,
        "type": "backup_status",
        "message": message,
        "status": status,
        "read": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    })