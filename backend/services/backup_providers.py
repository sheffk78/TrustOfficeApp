"""Cloud backup providers for TrustOffice vault documents.

Provider errors contain actionable, non-secret summaries rather than raw
response payloads. All HTTP calls are injectable for local mocked tests.
"""
import os
import json
import logging
import httpx
from services.proton_provider import ProtonDriveProvider
from services.oauth_credentials import (
    apply_credentials_to_memory,
    decrypt_oauth_credential,
    oauth_credential_update,
)

logger = logging.getLogger(__name__)


class ProviderError(RuntimeError):
    """A provider failure with a safe summary and machine-readable context."""

    def __init__(self, provider: str, operation: str, message: str,
                 status_code: int | None = None, code: str | None = None):
        self.provider = provider
        self.operation = operation
        self.status_code = status_code
        self.code = code
        super().__init__(message)


async def _provider_request(provider: str, operation: str, method: str, url: str,
                            *, timeout: float = 30, allow_status: tuple = (), **kwargs) -> httpx.Response:
    """Check HTTP contracts without exposing tokens or raw response bodies."""
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(method, url, **kwargs)
    except httpx.HTTPError as exc:
        raise ProviderError(
            provider, operation,
            f"{provider} could not be reached during {operation}. Please try again.",
        ) from exc
    if response.is_error and response.status_code not in allow_status:
        code = None
        try:
            body = response.json()
            if isinstance(body, dict):
                code = body.get("error") or body.get("error_summary")
                if isinstance(code, dict):
                    code = code.get("error") or code.get("code")
                if not isinstance(code, str):
                    code = None
        except (ValueError, AttributeError):
            pass
        if response.status_code in (401, 403):
            message = (f"{provider} authorization failed during {operation}. "
                       "Please reconnect this cloud provider.")
        elif response.status_code == 409:
            message = f"{provider} rejected {operation} because of a path conflict."
        elif response.status_code == 429:
            message = f"{provider} rate-limited {operation}. Please try again later."
        elif response.status_code == 507:
            message = f"{provider} has insufficient storage for {operation}."
        else:
            message = f"{provider} {operation} failed (HTTP {response.status_code})."
        if code and len(code) <= 120 and all(ord(c) >= 32 for c in code):
            message += f" Provider code: {code}."
        raise ProviderError(provider, operation, message, response.status_code, code)
    return response


def _json_response(response: httpx.Response, provider: str, operation: str) -> dict:
    try:
        data = response.json()
    except ValueError as exc:
        raise ProviderError(provider, operation,
                            f"{provider} returned an invalid response during {operation}.") from exc
    if not isinstance(data, dict):
        raise ProviderError(provider, operation,
                            f"{provider} returned an invalid response during {operation}.")
    return data


class BaseBackupProvider:
    PROVIDER_NAME = "unknown"

    async def refresh_token_if_needed(self, conn: dict) -> str:
        raise NotImplementedError

    async def ensure_backup_folder(self, access_token: str, conn: dict) -> str:
        raise NotImplementedError

    async def upload_file(self, access_token: str, folder_ref: str, path: str,
                          content: bytes, content_type: str):
        raise NotImplementedError

    async def update_manifest(self, access_token: str, folder_ref: str, manifest_data: dict):
        raise NotImplementedError

    async def revoke_token(self, refresh_token: str):
        raise NotImplementedError


class OAuthBackupProvider(BaseBackupProvider):
    """Shared OAuth refresh contract: preserve a rotated refresh token."""
    TOKEN_URL = ""
    CLIENT_ID_ENV = ""
    CLIENT_SECRET_ENV = ""

    async def refresh_token_if_needed(self, conn: dict) -> str:
        """Decrypt only here, at the OAuth provider boundary."""
        from datetime import datetime, timezone, timedelta
        from database import db

        expires_at = conn.get("token_expires_at")
        access_token = decrypt_oauth_credential(conn, "access_token")
        refresh_token = decrypt_oauth_credential(conn, "refresh_token")
        if expires_at:
            try:
                exp = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
                if exp.tzinfo is None:
                    exp = exp.replace(tzinfo=timezone.utc)
                if exp > datetime.now(timezone.utc) + timedelta(minutes=1) and access_token:
                    return access_token
            except (ValueError, TypeError):
                pass

        client_id = os.environ.get(self.CLIENT_ID_ENV)
        client_secret = os.environ.get(self.CLIENT_SECRET_ENV)
        if not client_id or not client_secret:
            raise ProviderError(self.PROVIDER_NAME, "token refresh",
                                f"{self.PROVIDER_NAME} is not configured for token refresh.")
        if not refresh_token:
            raise ProviderError(self.PROVIDER_NAME, "token refresh",
                                "No refresh token is stored. Please reconnect this cloud provider.")

        data = {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
        if self.PROVIDER_NAME == "onedrive":
            data["scope"] = "Files.ReadWrite offline_access"
        response = await _provider_request(self.PROVIDER_NAME, "token refresh", "POST", self.TOKEN_URL, data=data)
        tokens = _json_response(response, self.PROVIDER_NAME, "token refresh")
        access_token = tokens.get("access_token")
        if not isinstance(access_token, str) or not access_token.strip():
            raise ProviderError(self.PROVIDER_NAME, "token refresh",
                                "The provider did not return an access token. Please reconnect.")
        try:
            expires_in = max(1, int(tokens.get("expires_in", 3600)))
        except (TypeError, ValueError) as exc:
            raise ProviderError(self.PROVIDER_NAME, "token refresh",
                                "The provider returned an invalid token expiry. Please reconnect.") from exc
        replacement_refresh = tokens.get("refresh_token")
        if replacement_refresh is not None and (
            not isinstance(replacement_refresh, str) or not replacement_refresh.strip()
        ):
            raise ProviderError(self.PROVIDER_NAME, "token refresh",
                                "The provider returned an invalid refresh token. Please reconnect.")

        # An omitted replacement retains the old credential. A legacy plaintext
        # refresh token is encrypted before its legacy field is removed.
        updates = oauth_credential_update(
            access_token, replacement_refresh, existing=conn,
        )
        updates["$set"]["token_expires_at"] = (
            datetime.now(timezone.utc) + timedelta(seconds=expires_in)
        ).isoformat()
        await db.cloud_backup_connections.update_one({"_id": conn["_id"]}, updates)
        apply_credentials_to_memory(conn, updates)
        return access_token


class GoogleDriveProvider(OAuthBackupProvider):
    PROVIDER_NAME = "google_drive"
    TOKEN_URL = "https://oauth2.googleapis.com/token"
    CLIENT_ID_ENV = "GOOGLE_CLIENT_ID"
    CLIENT_SECRET_ENV = "GOOGLE_CLIENT_SECRET"
    DRIVE_API = "https://www.googleapis.com/drive/v3"
    DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3"

    @staticmethod
    def _escape_query(value: str) -> str:
        # A document title containing an apostrophe must not change the query.
        return value.replace("\\", "\\\\").replace("'", "\\'")

    async def ensure_backup_folder(self, access_token: str, conn: dict) -> str:
        if conn.get("backup_folder_id"):
            return conn["backup_folder_id"]
        response = await _provider_request(
            self.PROVIDER_NAME, "folder lookup", "GET", f"{self.DRIVE_API}/files",
            headers={"Authorization": f"Bearer {access_token}"},
            params={"q": "name='TrustOffice-Backup' and mimeType='application/vnd.google-apps.folder' and trashed=false"},
        )
        files = _json_response(response, self.PROVIDER_NAME, "folder lookup").get("files", [])
        if files:
            return files[0]["id"]
        response = await _provider_request(
            self.PROVIDER_NAME, "folder creation", "POST", f"{self.DRIVE_API}/files",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"name": "TrustOffice-Backup", "mimeType": "application/vnd.google-apps.folder"},
        )
        return _json_response(response, self.PROVIDER_NAME, "folder creation")["id"]

    async def upload_file(self, access_token: str, folder_ref: str, path: str,
                          content: bytes, content_type: str):
        parts = path.split("/")
        filename = parts[-1]
        current_parent = folder_ref
        for folder_name in parts[1:-1]:
            current_parent = await self._find_or_create_folder(access_token, current_parent, folder_name)
        query = (f"name='{self._escape_query(filename)}' and '{current_parent}' in parents "
                 "and trashed=false")
        response = await _provider_request(
            self.PROVIDER_NAME, "file lookup", "GET", f"{self.DRIVE_API}/files",
            headers={"Authorization": f"Bearer {access_token}"}, params={"q": query},
        )
        existing = _json_response(response, self.PROVIDER_NAME, "file lookup").get("files", [])
        if existing:
            await _provider_request(
                self.PROVIDER_NAME, "file update", "PATCH",
                f"{self.DRIVE_UPLOAD}/files/{existing[0]['id']}", timeout=120,
                headers={"Authorization": f"Bearer {access_token}"},
                params={"uploadType": "media"}, content=content,
            )
            return
        boundary = "trustoffice_boundary_12345"
        metadata = {"name": filename, "parents": [current_parent]}
        body = (
            f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
            f"{json.dumps(metadata)}\r\n--{boundary}\r\nContent-Type: {content_type}\r\n\r\n"
        ).encode() + content + f"\r\n--{boundary}--".encode()
        await _provider_request(
            self.PROVIDER_NAME, "file upload", "POST", f"{self.DRIVE_UPLOAD}/files", timeout=120,
            headers={"Authorization": f"Bearer {access_token}",
                     "Content-Type": f"multipart/related; boundary={boundary}"},
            params={"uploadType": "multipart"}, content=body,
        )

    async def _find_or_create_folder(self, access_token, parent_id, folder_name):
        response = await _provider_request(
            self.PROVIDER_NAME, "folder lookup", "GET", f"{self.DRIVE_API}/files",
            headers={"Authorization": f"Bearer {access_token}"},
            params={"q": f"name='{self._escape_query(folder_name)}' and '{parent_id}' in parents and mimeType='application/vnd.google-apps.folder' and trashed=false"},
        )
        files = _json_response(response, self.PROVIDER_NAME, "folder lookup").get("files", [])
        if files:
            return files[0]["id"]
        response = await _provider_request(
            self.PROVIDER_NAME, "folder creation", "POST", f"{self.DRIVE_API}/files",
            headers={"Authorization": f"Bearer {access_token}"},
            json={"name": folder_name, "mimeType": "application/vnd.google-apps.folder", "parents": [parent_id]},
        )
        return _json_response(response, self.PROVIDER_NAME, "folder creation")["id"]

    async def update_manifest(self, access_token: str, folder_ref: str, manifest_data: dict):
        content = json.dumps(manifest_data, indent=2).encode()
        await self.upload_file(access_token, folder_ref, "TrustOffice-Backup/_TrustOffice-Manifest.json", content, "application/json")

    async def revoke_token(self, refresh_token: str):
        await _provider_request(self.PROVIDER_NAME, "token revocation", "POST",
                                "https://oauth2.googleapis.com/revoke", timeout=15,
                                params={"token": refresh_token})


class DropboxProvider(OAuthBackupProvider):
    PROVIDER_NAME = "dropbox"
    TOKEN_URL = "https://api.dropboxapi.com/oauth2/token"
    CLIENT_ID_ENV = "DROPBOX_CLIENT_ID"
    CLIENT_SECRET_ENV = "DROPBOX_CLIENT_SECRET"
    UPLOAD_URL = "https://content.dropboxapi.com/2/files/upload"
    REVOKE_URL = "https://api.dropboxapi.com/2/auth/token/revoke"

    async def ensure_backup_folder(self, access_token: str, conn: dict) -> str:
        # Dropbox accepts a path and creates missing intermediate folders.
        return ""

    async def upload_file(self, access_token: str, folder_ref: str, path: str,
                          content: bytes, content_type: str):
        await _provider_request(
            self.PROVIDER_NAME, "file upload", "POST", self.UPLOAD_URL, timeout=120,
            headers={
                "Authorization": f"Bearer {access_token}",
                "Dropbox-API-Arg": json.dumps({
                    "path": f"/{path}", "mode": "overwrite", "autorename": False, "mute": True,
                }),
                "Content-Type": "application/octet-stream",
            },
            content=content,
        )

    async def update_manifest(self, access_token: str, folder_ref: str, manifest_data: dict):
        content = json.dumps(manifest_data, indent=2).encode()
        await self.upload_file(access_token, folder_ref, "TrustOffice-Backup/_TrustOffice-Manifest.json", content, "application/json")

    async def revoke_token(self, refresh_token: str):
        # Dropbox expects a current access token, not the offline refresh token.
        # The router passes the current token, not this legacy argument.
        raise ProviderError(
            self.PROVIDER_NAME, "token revocation",
            "Dropbox revocation requires the current access token; do not send a refresh token.",
        )

    async def revoke_access_token(self, access_token: str):
        await _provider_request(self.PROVIDER_NAME, "token revocation", "POST",
                                self.REVOKE_URL, timeout=15,
                                headers={"Authorization": f"Bearer {access_token}"})


class OneDriveProvider(OAuthBackupProvider):
    PROVIDER_NAME = "onedrive"
    TOKEN_URL = "https://login.microsoftonline.com/common/oauth2/v2.0/token"
    CLIENT_ID_ENV = "MICROSOFT_CLIENT_ID"
    CLIENT_SECRET_ENV = "MICROSOFT_CLIENT_SECRET"
    GRAPH_BASE = "https://graph.microsoft.com/v1.0"

    async def ensure_backup_folder(self, access_token: str, conn: dict) -> str:
        if conn.get("backup_folder_id"):
            return conn["backup_folder_id"]
        headers = {"Authorization": f"Bearer {access_token}"}
        # The trailing colon is the documented Graph path-addressing syntax.
        response = await _provider_request(
            self.PROVIDER_NAME, "folder lookup", "GET",
            f"{self.GRAPH_BASE}/me/drive/root:/TrustOffice-Backup:", headers=headers,
            allow_status=(404,),
        )
        if response.status_code == 200:
            return _json_response(response, self.PROVIDER_NAME, "folder lookup")["id"]
        # PATCH on a nonexistent driveItem cannot create a root child. Use the
        # Graph children collection instead (a 404 on lookup is expected here).
        response = await _provider_request(
            self.PROVIDER_NAME, "folder creation", "POST",
            f"{self.GRAPH_BASE}/me/drive/root/children", headers=headers,
            json={"name": "TrustOffice-Backup", "folder": {},
                  "@microsoft.graph.conflictBehavior": "replace"},
        )
        return _json_response(response, self.PROVIDER_NAME, "folder creation")["id"]

    async def upload_file(self, access_token: str, folder_ref: str, path: str,
                          content: bytes, content_type: str):
        onedrive_path = f"/TrustOffice-Backup/{'/'.join(path.split('/')[1:])}"
        await _provider_request(
            self.PROVIDER_NAME, "file upload", "PUT",
            f"{self.GRAPH_BASE}/me/drive/root:{onedrive_path}:/content", timeout=120,
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": content_type},
            content=content,
        )

    async def update_manifest(self, access_token: str, folder_ref: str, manifest_data: dict):
        content = json.dumps(manifest_data, indent=2).encode()
        await self.upload_file(access_token, folder_ref, "TrustOffice-Backup/_TrustOffice-Manifest.json", content, "application/json")

    async def revoke_token(self, refresh_token: str):
        # Microsoft does not expose a compatible simple revoke endpoint here.
        return None


PROVIDERS = {
    "google_drive": GoogleDriveProvider,
    "dropbox": DropboxProvider,
    "onedrive": OneDriveProvider,
    "proton_drive": ProtonDriveProvider,
}


def get_provider(provider_name: str) -> BaseBackupProvider:
    cls = PROVIDERS.get(provider_name)
    if not cls:
        raise ValueError(f"Unknown backup provider: {provider_name}")
    return cls()
