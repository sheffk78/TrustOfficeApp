"""
Cloud backup router — OAuth callbacks, connection management, manual trigger.

Endpoints:
  GET  /api/backup/oauth/connect    — initiate OAuth flow (returns auth_url)
  GET  /api/backup/oauth/callback    — OAuth callback from provider
  GET  /api/backup/status           — get backup connection + last backup status
  POST /api/backup/trigger          — trigger manual backup now
  DELETE /api/backup/disconnect     — revoke tokens, deactivate connection
"""
import os
import jwt
import secrets
import logging
import httpx
from datetime import datetime, timezone, timedelta
from typing import Optional
from fastapi import APIRouter, HTTPException, Depends, Request
from fastapi.responses import RedirectResponse
from urllib.parse import urlencode

from database import db
from dependencies import get_current_user
from services.backup_service import backup_user_vault
from services.backup_providers import get_provider
from services.proton_provider import ProtonDriveProvider, BridgeClientError
from services.oauth_credentials import (
    ENCRYPTED_FIELDS,
    decrypt_oauth_credential,
    has_refresh_credential,
    oauth_credential_update,
)

# Status responses allow operational metadata only. Keep plaintext and
# ciphertext credentials out even if a future schema adds another token field.
_BACKUP_CONNECTION_PUBLIC_FIELDS = {
    "provider", "status", "is_active", "connected_at", "created_at",
    "backup_frequency", "last_backup_at", "last_backup_status",
    "last_backup_error", "last_backup_doc_count", "last_backup_failed_count",
    "oauth_credentials_version",
}


def _public_connection(conn: dict) -> dict:
    return {
        key: value for key, value in conn.items()
        if key in _BACKUP_CONNECTION_PUBLIC_FIELDS
    }


def _credential_update(access_token: str, refresh_token: str | None, existing: dict | None) -> dict:
    return oauth_credential_update(access_token, refresh_token, existing=existing)

logger = logging.getLogger(__name__)
async def _mark_backup_step_complete(user_id: str, reason: str) -> None:
    """Mirror a successful backup connection onto the getting-started checklist.

    2026-12-20: onboarding step 10 ("Connect your off-site backup") was
    UNCOMPLETABLE. Three paths wrote db.cloud_backup_connections and redirected
    with ?backup_connected=true, but none of them ever set
    user_onboarding.backup_connected — and PATCH /onboarding silently dropped the
    key because it wasn't in its allowlist. So the dashboard showed the step as
    outstanding forever, and the Foundation & Setup health score counted it as
    never done (governance.py reads raw.backup_connected).

    Deliberately does NOT add a manual_override: this is detected state, so if the
    member later disconnects the backup, detection is free to flip it back off.
    """
    try:
        await db.user_onboarding.update_one(
            {"user_id": user_id},
            {"$set": {
                "backup_connected": True,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }},
            upsert=True,
        )
    except Exception:
        # Never fail a successful OAuth callback over a checklist flag.
        logger.warning("could not mark backup step complete for %s (%s)", user_id, reason, exc_info=True)


router = APIRouter(tags=["cloud_backup"])

# OAuth provider configuration
OAUTH_CONFIG = {
    "google_drive": {
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "scope": "https://www.googleapis.com/auth/drive.file",
        "client_id_env": "GOOGLE_CLIENT_ID",
        "client_secret_env": "GOOGLE_CLIENT_SECRET",
        # 2026-11-06 (2nd fix): Google's OAuth console registers ONLY the sign-in
        # callback (/api/auth/google/callback) — verified live: every backup-callback
        # variant returned redirect_uri_mismatch. So google_drive authorizes against
        # the shared login redirect and the login callback MULTIPLEXES by state flow
        # tag (flow=cloud_backup) back into this router (see complete_google_backup_connect).
        # GOOGLE_BACKUP_REDIRECT_URI stays reserved for a future dedicated console entry;
        # the JWT /backup/oauth/callback path below remains for dropbox/onedrive.
        "redirect_key": "GOOGLE_REDIRECT_URI",
    },
    "dropbox": {
        "auth_url": "https://www.dropbox.com/oauth2/authorize",
        "token_url": "https://api.dropboxapi.com/oauth2/token",
        "scope": "files.content.write files.content.read",
        "client_id_env": "DROPBOX_CLIENT_ID",
        "client_secret_env": "DROPBOX_CLIENT_SECRET",
        "redirect_key": "DROPBOX_REDIRECT_URI",
    },
    "onedrive": {
        "auth_url": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize",
        "token_url": "https://login.microsoftonline.com/common/oauth2/v2.0/token",
        "scope": "Files.ReadWrite offline_access",
        "client_id_env": "MICROSOFT_CLIENT_ID",
        "client_secret_env": "MICROSOFT_CLIENT_SECRET",
        "redirect_key": "MICROSOFT_REDIRECT_URI",
    },
}


def _create_oauth_state(user_id: str, provider: str) -> str:
    """Create a JWT-signed OAuth state parameter to prevent CSRF."""
    return jwt.encode({
        "user_id": user_id,
        "provider": provider,
        "nonce": secrets.token_urlsafe(16),
        "exp": datetime.utcnow() + timedelta(minutes=10),
    }, os.environ["JWT_SECRET"], algorithm="HS256")


def _verify_oauth_state(state: str) -> dict:
    """Verify and decode the OAuth state."""
    try:
        return jwt.decode(state, os.environ["JWT_SECRET"], algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=400, detail="OAuth state expired. Please try again.")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=400, detail="Invalid OAuth state. Please try again.")


@router.get("/backup/oauth/connect")
async def initiate_oauth(provider: str, user: dict = Depends(get_current_user)):
    """Initiate OAuth flow — returns the provider's authorization URL."""
    if provider not in OAUTH_CONFIG:
        raise HTTPException(status_code=400, detail=f"Unsupported provider: {provider}")

    config = OAUTH_CONFIG[provider]
    client_id = os.environ.get(config["client_id_env"])
    redirect_uri = os.environ.get(config["redirect_key"])

    if not client_id or not redirect_uri:
        raise HTTPException(
            status_code=500,
            detail=f"Cloud backup is not configured for {provider}. Please contact support."
        )

    state = _create_oauth_state(user["user_id"], provider)

    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": config["scope"],
        "state": state,
        "access_type": "offline",
        "prompt": "consent",  # Force consent to get refresh_token
    }

    # Dropbox requires an explicit token_access_type=offline on the AUTHORIZE
    # request to issue a refresh token; the access_type/prompt params above are
    # Google-only and Dropbox ignores them. Without this, Dropbox connections
    # get a ~4h access token only and the weekly scheduler breaks after expiry
    # (found during app-registration walkthrough 2026-12-07).
    if provider == "dropbox":
        params["token_access_type"] = "offline"

    # google_drive multiplexes through the (console-registered) login callback.
    # Tag the state in oauth_states so routers/auth.google_callback can hand the
    # round-trip back to complete_google_backup_connect (which verifies the JWT
    # state before proceeding — the tag only ROUTES, it never authorizes).
    if provider == "google_drive":
        from datetime import timedelta
        await db.oauth_states.update_one(
            {"state": state},
            {"$set": {
                "state": state,
                "flow": "cloud_backup",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
            }},
            upsert=True,
        )

    auth_url = f"{config['auth_url']}?{urlencode(params)}"
    return {"auth_url": auth_url}


async def complete_google_backup_connect(request: Request):
    """Finish a cloud_backup-tagged Google consent round-trip that landed on the
    shared login callback (routers/auth.py). Verifies the JWT state (the flow tag
    in oauth_states only routes — it never authorizes), then runs the normal
    backup connection save path with the authorize-time redirect_uri."""
    from routers.auth import GOOGLE_CLIENT_ID, GOOGLE_REDIRECT_URI

    _fe = (os.environ.get("FRONTEND_URL", "") or "").rstrip("/")
    if not _fe:
        logger.error("FRONTEND_URL not set — cannot return member to app after backup OAuth")
        return RedirectResponse(url="https://app.trustoffice.app/vault?backup_error=server_config")

    code = request.query_params.get("code")
    state = request.query_params.get("state")
    oauth_error = request.query_params.get("error")

    if oauth_error:
        return RedirectResponse(url=_fe + "/vault?backup_error=" + oauth_error)
    if not code or not state:
        return RedirectResponse(url=_fe + "/vault?backup_error=missing_params")

    try:
        state_data = _verify_oauth_state(state)  # JWT verify: user_id + provider
    except HTTPException as e:
        return RedirectResponse(url=_fe + "/vault?backup_error=state_" + str(e.status_code))

    # Single-use hygiene: consume the routing tag row (JWT state itself is
    # nonce-unique per attempt; this row is only the login-callback router key).
    await db.oauth_states.delete_one({"state": state, "flow": "cloud_backup"})

    user_id = state_data["user_id"]
    provider_name = state_data["provider"]
    if provider_name not in OAUTH_CONFIG:
        return RedirectResponse(url=_fe + "/vault?backup_error=invalid_provider")

    config = OAUTH_CONFIG[provider_name]
    client_id = os.environ.get(config["client_id_env"])
    client_secret = os.environ.get(config["client_secret_env"])
    redirect_uri = os.environ.get(config["redirect_key"])

    async with httpx.AsyncClient(timeout=30) as client:
        token_resp = await client.post(config["token_url"], data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        })

    if token_resp.status_code != 200:
        logger.error("Backup token exchange failed with HTTP %s", token_resp.status_code)
        return RedirectResponse(url=_fe + "/vault?backup_error=token_exchange_failed")

    tokens = token_resp.json()
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    expires_in = tokens.get("expires_in", 3600)

    if not access_token:
        return RedirectResponse(url=_fe + "/vault?backup_error=no_access_token")

    if not refresh_token:
        existing = await db.cloud_backup_connections.find_one({"user_id": user_id, "provider": provider_name})
        if has_refresh_credential(existing):
            credential_update = _credential_update(access_token, None, existing)
            credential_update["$set"].update({
                "status": "connected",
                "token_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat(),
                "is_active": True,
                "last_backup_status": "connected",
                "last_backup_error": None,
            })
            await db.cloud_backup_connections.update_one(
                {"_id": existing["_id"]}, credential_update,
            )
            await _mark_backup_step_complete(user_id, "google_refresh_path")
            return RedirectResponse(url=_fe + "/vault?backup_connected=true")
        return RedirectResponse(url=_fe + "/vault?backup_error=no_refresh_token")

    now_iso = datetime.now(timezone.utc).isoformat()
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
    credential_update = _credential_update(access_token, refresh_token, None)
    credential_update["$set"].update({
        "user_id": user_id,
        "provider": provider_name,
        "status": "connected",
        "token_expires_at": expires_at,
        "connected_at": now_iso,
        "backup_frequency": "weekly",
        "last_backup_at": None,
        "last_backup_status": "connected",
        "last_backup_error": None,
        "last_backup_doc_count": 0,
        "is_active": True,
    })
    await db.cloud_backup_connections.update_one(
        {"user_id": user_id, "provider": provider_name},
        credential_update,
        upsert=True,
    )

    logger.info(f"Cloud backup connected via multiplexed login callback: user={user_id}, provider={provider_name}")
    await _mark_backup_step_complete(user_id, "multiplexed_login")
    return RedirectResponse(url=_fe + "/vault?backup_connected=true")


@router.get("/backup/oauth/callback")
async def oauth_callback(
    request: Request,
    code: Optional[str] = None,
    state: Optional[str] = None,
    provider: Optional[str] = None,
    error: Optional[str] = None,
):
    """Handle OAuth callback from cloud provider."""
    # Redirects must be ABSOLUTE app URLs: this endpoint serves on
    # api.trustoffice.app, and relative redirects land the member on the
    # backend domain (404) instead of the app. Google's multiplexed path got
    # this fix 2026-11-06; this 2026-12-07 change fixes dropbox/onedrive.
    _fe = (os.environ.get("FRONTEND_URL", "") or "").rstrip("/")
    if not _fe:
        _fe = "https://app.trustoffice.app"

    def _redirect(path: str) -> RedirectResponse:
        return RedirectResponse(url=_fe + path)

    if error:
        logger.warning(f"OAuth callback error: {error}")
        return _redirect("/settings?backup_error=" + error)

    if not code or not state:
        return _redirect("/settings?backup_error=missing_params")

    # Verify state JWT
    state_data = _verify_oauth_state(state)
    user_id = state_data["user_id"]
    provider_name = state_data["provider"]

    # Determine provider from state (not query param, for security)
    if provider_name not in OAUTH_CONFIG:
        return _redirect("/settings?backup_error=invalid_provider")

    config = OAUTH_CONFIG[provider_name]
    client_id = os.environ.get(config["client_id_env"])
    client_secret = os.environ.get(config["client_secret_env"])
    redirect_uri = os.environ.get(config["redirect_key"])

    # Exchange code for tokens
    async with httpx.AsyncClient(timeout=30) as client:
        token_resp = await client.post(config["token_url"], data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        })

    if token_resp.status_code != 200:
        logger.error("Token exchange failed with HTTP %s", token_resp.status_code)
        return _redirect("/settings?backup_error=token_exchange_failed")

    tokens = token_resp.json()
    access_token = tokens.get("access_token")
    refresh_token = tokens.get("refresh_token")
    expires_in = tokens.get("expires_in", 3600)

    if not access_token:
        return _redirect("/settings?backup_error=no_access_token")

    if not refresh_token:
        # Some providers omit refresh_token on re-auth. Preserve an existing
        # encrypted credential without decrypting it in the router.
        existing = await db.cloud_backup_connections.find_one({"user_id": user_id, "provider": provider_name})
        if has_refresh_credential(existing):
            credential_update = _credential_update(access_token, None, existing)
            credential_update["$set"].update({
                "status": "connected",
                "token_expires_at": (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat(),
                "is_active": True,
                "last_backup_status": "connected",
                "last_backup_error": None,
            })
            await db.cloud_backup_connections.update_one(
                {"_id": existing["_id"]}, credential_update,
            )
            await _mark_backup_step_complete(user_id, "proton_path_a")
            return _redirect("/vault?backup_connected=true")
        return _redirect("/settings?backup_error=no_refresh_token")

    # Store connection in DB
    now_iso = datetime.now(timezone.utc).isoformat()
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()

    # Upsert — one connection per provider per user
    credential_update = _credential_update(access_token, refresh_token, None)
    credential_update["$set"].update({
        "user_id": user_id,
        "provider": provider_name,
        "status": "connected",
        "token_expires_at": expires_at,
        "connected_at": now_iso,
        "backup_frequency": "weekly",
        "last_backup_at": None,
        "last_backup_status": "connected",
        "last_backup_error": None,
        "last_backup_doc_count": 0,
        "is_active": True,
    })
    await db.cloud_backup_connections.update_one(
        {"user_id": user_id, "provider": provider_name},
        credential_update,
        upsert=True,
    )

    logger.info(f"Cloud backup connected: user={user_id}, provider={provider_name}")
    await _mark_backup_step_complete(user_id, "oauth_callback")
    return _redirect("/vault?backup_connected=true")


# ---------------------------------------------------------------------------
# Proton Drive — session-fork flow (no OAuth; bridge-mediated)
# ---------------------------------------------------------------------------

def _encrypt_proton_credentials(creds: dict) -> str:
    """Fernet-encrypt Proton session credentials for MongoDB at-rest."""
    import json as _json
    from services.crypto_utils import fernet_encrypt, fernet_decrypt
    return fernet_encrypt(_json.dumps(creds))


@router.post("/backup/proton/connect/start")
async def proton_connect_start(user: dict = Depends(get_current_user)):
    """Start a Proton connect: member completes sign-in on Proton's own page.
    The member's Proton password and 2FA code never touch TrustOffice."""
    provider = ProtonDriveProvider()
    try:
        result = await provider.start_connect()
    except Exception as e:
        logger.error("Proton connect start failed: %s", e.__class__.__name__)
        raise HTTPException(status_code=502, detail="Proton connect unavailable. Please try again.")
    await db.cloud_backup_connections.update_one(
        {"user_id": user["user_id"], "connect_id": result["connect_id"]},
        {"$set": {
            "user_id": user["user_id"],
            "provider": "proton_drive",
            "is_active": False,
            "status": "pending",
            "connect_id": result["connect_id"],
            "sign_in_url": result["sign_in_url"],
            "created_at": datetime.now(timezone.utc).isoformat(),
        }},
        upsert=True,
    )
    return result


@router.post("/backup/proton/connect/status")
async def proton_connect_status(user: dict = Depends(get_current_user)):
    """Poll the newest pending Proton connect for this user.

    On success: decrypts the bridge's envelope, re-encrypts with Fernet,
    stores it, and finalizes the connection doc.
    """
    doc = await db.cloud_backup_connections.find_one(
        {"user_id": user["user_id"], "provider": "proton_drive", "status": "pending"},
        sort=[("created_at", -1)],
    )
    if not doc:
        raise HTTPException(status_code=404, detail="No pending Proton connect. Start one first.")

    provider = ProtonDriveProvider()
    try:
        result = await provider.connect_status(
            doc["connect_id"], {"bridge_url": doc.get("bridge_url")}
        )
    except BridgeClientError as e:
        # Structured bridge error — translate known codes to terminal FE states
        # so the modal never silently polls into the void.
        if e.status == 404 and e.body.get("error") == "not_found":
            await db.cloud_backup_connections.delete_one({"_id": doc["_id"]})
            return {"status": "expired"}
        logger.error(f"Proton bridge returned error: {e.status} {e.body}")
        await db.cloud_backup_connections.update_one(
            {"_id": doc["_id"]},
            {"$set": {
                "status": "failed",
                "failed_at": datetime.now(timezone.utc).isoformat(),
                "bridge_error": e.body.get("error"),
                "bridge_message": e.body.get("message"),
            }},
        )
        return {"status": "failed", "error": e.body.get("error"), "message": e.body.get("message")}
    except Exception as e:
        logger.error("Proton connect status failed: %s", e.__class__.__name__)
        raise HTTPException(status_code=502, detail="Proton connect status unavailable.")

    bridge_status = result.get("status")
    # Bridge canonical vocabulary: 'completed' | 'pending' | 'failed'.
    # FE modal acts on 'complete' | 'expired' | 'failed'. We translate
    # bridge→API at this boundary so the frontend needs zero changes.
    if bridge_status == "completed":
        creds = result.get("credentials")
        if not isinstance(creds, dict):
            return {"status": "pending"}
        await db.cloud_backup_connections.update_one(
            {"_id": doc["_id"]},
            {"$set": {
                "status": "connected",
                "proton_credentials_encrypted": _encrypt_proton_credentials(creds),
                "connected_at": datetime.now(timezone.utc).isoformat(),
                "backup_frequency": "weekly",
                "last_backup_at": None,
                "last_backup_status": "connected",
                "last_backup_error": None,
                "last_backup_doc_count": 0,
                "backup_folder_id": None,
                "is_active": True,
            }, "$unset": {"connect_id": "", "sign_in_url": ""}},
        )
        logger.info(f"Proton connected: user={user['user_id']}")
        return {"status": "complete"}
    if bridge_status == "failed":
        await db.cloud_backup_connections.update_one(
            {"_id": doc["_id"]},
            {"$set": {
                "status": "failed",
                "failed_at": datetime.now(timezone.utc).isoformat(),
                # The bridge's 200 failed result can contain arbitrary upstream
                # text; use the same fixed member-safe message as HTTP errors.
                "bridge_error": "sign_in_failed",
                "bridge_message": "Proton sign-in did not complete. Please try again.",
            }},
        )
        return {
            "status": "failed",
            "error": "sign_in_failed",
            "message": "Proton sign-in did not complete. Please try again.",
        }
    # Bridge TTL is 12 min; after GC a stale connect_id returns 404.
    # The ProtonDriveProvider raises BridgeClientError with status 404.
    # We catch that above as Exception -> HTTP 502, but inside the result
    # we also explicitly handle an unknown connect_id as expired.
    if result.get("error") == "not_found" or bridge_status == "expired":
        await db.cloud_backup_connections.delete_one({"_id": doc["_id"]})
        return {"status": "expired"}
    return {"status": "pending"}



def _active_connection_query(user_id: str) -> dict:
    """Active rows include legacy OAuth connections without a status field."""
    return {
        "user_id": user_id,
        "is_active": True,
        "status": {"$nin": ["pending", "failed", "expired"]},
    }


@router.post("/backup/proton/verify")
async def proton_verify(user: dict = Depends(get_current_user)):
    """Ask the bridge to validate the stored session (cheap health check)."""
    conn = await db.cloud_backup_connections.find_one(
        {"user_id": user["user_id"], "provider": "proton_drive", "is_active": True,
         "status": {"$nin": ["pending", "failed", "expired"]}}
    )
    if not conn:
        raise HTTPException(status_code=404, detail="No active Proton connection.")
    provider = ProtonDriveProvider()
    try:
        result = await provider.verify(conn)
        return result
    except BridgeClientError as e:
        # Structured bridge error (e.g. 401 not_signed_in) — surface it honestly
        return {"ok": False, **e.body}
    except Exception as e:
        logger.error("Proton verify failed: %s", e.__class__.__name__)
        return {"ok": False, "error": "bridge_unreachable"}


@router.get("/backup/status")
async def get_backup_status(user: dict = Depends(get_current_user)):
    """Get backup connection status for the current user."""
    connections = []
    cursor = db.cloud_backup_connections.find(
        {"user_id": user["user_id"]},
        {"_id": 0, "access_token": 0, "refresh_token": 0,
         ENCRYPTED_FIELDS["access_token"]: 0,
         ENCRYPTED_FIELDS["refresh_token"]: 0},
    )
    async for conn in cursor:
        # Never expose pending handshakes, failed connects, bridge credentials,
        # or decrypted session material as if they were active connections.
        if conn.get("is_active") and conn.get("status") not in ("pending", "failed", "expired"):
            connections.append(_public_connection(conn))

    # Count documents backed up to at least one currently active connection.
    # Per-connection history avoids counting a document backed up to one provider
    # as covered for every provider, and ignores stale global legacy markers.
    active_connection_ids = [
        str(conn["_id"]) async for conn in db.cloud_backup_connections.find(
            _active_connection_query(user["user_id"]), {"_id": 1}
        )
    ]
    backed_up_count = await db.vault_documents.count_documents({
        "user_id": user["user_id"],
        "$or": [
            {f"backup_connections.{connection_id}.last_backup_at": {"$exists": True, "$ne": None}}
            for connection_id in active_connection_ids
        ] or [{"_id": None}],
    })
    total_docs = await db.vault_documents.count_documents({
        "user_id": user["user_id"],
        "file_content": {"$ne": None}
    })

    return {
        "connections": connections,
        "stats": {
            "total_documents": total_docs,
            "backed_up_documents": backed_up_count,
        }
    }


@router.post("/backup/trigger")
async def trigger_backup(user: dict = Depends(get_current_user)):
    """Trigger a manual backup for the current user.

    Fans out to ALL active connections (2026-12-08): previously find_one grabbed
    ONE arbitrary provider while the Sunday scheduler pushed to every connection —
    manual backup now matches scheduler semantics. Per-provider isolation: a
    failing provider is reported, it never blocks the others.
    """
    cursor = db.cloud_backup_connections.find(_active_connection_query(user["user_id"]))
    conns = [conn async for conn in cursor]
    if not conns:
        raise HTTPException(status_code=400, detail="No active cloud backup connection. Please connect a provider first.")

    results = {}
    for conn in conns:
        provider = conn.get("provider", "unknown")
        try:
            result = await backup_user_vault(user["user_id"], conn)
            # Adapters predating the status contract may return only counts;
            # normalize a legacy successful result to the explicit API contract.
            if isinstance(result, dict) and "backed_up" in result and "failed" in result:
                result.setdefault("status", "success" if result["failed"] == 0 else ("partial" if result["backed_up"] else "failed"))
            else:
                result = {"status": "failed", "backed_up": 0, "failed": 0, "error": "Backup returned an invalid result."}
            results[provider] = result
        except Exception as e:
            logger.error("Manual backup failed for user %s provider %s: %s", user["user_id"], provider, e.__class__.__name__)
            results[provider] = {
                "status": "failed", "backed_up": 0, "failed": 0,
                "error": "Backup could not run. Check your connection or reconnect this provider.",
            }

    total = len(conns)
    successful = sum(1 for r in results.values() if r.get("status") == "success")
    if successful == total:
        message = f"Backup complete to all {total} provider(s)"
    elif successful:
        message = f"Backup complete for {successful}/{total} provider(s); other providers need attention"
    else:
        message = "No provider completed successfully. Review the errors and check your connections."
    return {
        "success": successful == total,
        "message": message,
        "result": results,
    }


@router.delete("/backup/disconnect")
async def disconnect_backup(provider: Optional[str] = None, user: dict = Depends(get_current_user)):
    """Disconnect cloud backup — revoke tokens and remove connection."""
    query = {"user_id": user["user_id"]}
    if provider:
        query["provider"] = provider

    conn = await db.cloud_backup_connections.find_one(query)
    if not conn:
        raise HTTPException(status_code=404, detail="No backup connection found")

    # Decrypt at the provider/revocation boundary only.
    try:
        prov = get_provider(conn["provider"])
        if conn["provider"] == "dropbox":
            await prov.revoke_access_token(decrypt_oauth_credential(conn, "access_token") or "")
        else:
            await prov.revoke_token(decrypt_oauth_credential(conn, "refresh_token") or "")
    except Exception as e:
        logger.warning("Token revocation failed (continuing with cleanup): %s", e.__class__.__name__)
    # If the stored record is malformed, fail closed. Real Mongo reads include
    # `_id`, and an explicit disconnect must still clean up after revoke errors.
    if not conn.get("_id"):
        raise HTTPException(status_code=503, detail="The backup connection could not be disconnected. Please retry.")

    # Remove connection record
    await db.cloud_backup_connections.delete_one({"_id": conn["_id"]})

    # Clear only this connection's markers. Disconnecting one provider must not
    # cause another provider to skip unchanged documents.
    await db.vault_documents.update_many(
        {"user_id": user["user_id"], f"backup_connections.{conn['_id']}": {"$exists": True}},
        {"$unset": {f"backup_connections.{conn['_id']}": ""}}
    )

    logger.info(f"Cloud backup disconnected: user={user['user_id']}, provider={conn['provider']}")
    return {"message": "Cloud backup disconnected. Your files remain in your cloud storage."}