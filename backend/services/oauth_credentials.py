"""Versioned Fernet storage for OAuth cloud-backup credentials.

Only provider adapters decrypt these values. Routers encrypt new/refreshed
credentials and may preserve an existing encrypted refresh credential without
reading it. Legacy plaintext fields are read-only compatibility inputs and are
removed whenever a credential write has a verified encrypted replacement.
"""
from typing import Any

from services.crypto_utils import fernet_decrypt, fernet_encrypt

OAUTH_CREDENTIALS_VERSION = 1
ACCESS_TOKEN_FIELD = "access_token"
REFRESH_TOKEN_FIELD = "refresh_token"
ENCRYPTED_FIELDS = {
    ACCESS_TOKEN_FIELD: "oauth_access_token_encrypted",
    REFRESH_TOKEN_FIELD: "oauth_refresh_token_encrypted",
}
LEGACY_FIELDS = tuple(ENCRYPTED_FIELDS)
VERSION_FIELD = "oauth_credentials_version"


def _encrypted_field(token_kind: str) -> str:
    try:
        return ENCRYPTED_FIELDS[token_kind]
    except KeyError as exc:
        raise ValueError("Unknown OAuth credential kind") from exc


def decrypt_oauth_credential(conn: dict, token_kind: str) -> str | None:
    """Decrypt at a provider boundary, with legacy plaintext fallback.

    An encrypted value always wins over a legacy field. This fails closed on a
    bad key, tampering, or an unknown schema instead of using a stale token.
    """
    encrypted_field = _encrypted_field(token_kind)
    encrypted = conn.get(encrypted_field)
    if encrypted is not None:
        if conn.get(VERSION_FIELD) != OAUTH_CREDENTIALS_VERSION:
            raise ValueError("Unsupported OAuth credential schema")
        if not isinstance(encrypted, str) or not encrypted:
            raise ValueError("Invalid encrypted OAuth credential")
        return fernet_decrypt(encrypted)
    legacy = conn.get(token_kind)
    if legacy is not None and (not isinstance(legacy, str) or not legacy):
        raise ValueError("Invalid legacy OAuth credential")
    return legacy


def has_refresh_credential(conn: dict | None) -> bool:
    """Check refresh credential presence without decrypting ciphertext."""
    if not conn:
        return False
    return bool(conn.get(ENCRYPTED_FIELDS[REFRESH_TOKEN_FIELD]) or conn.get(REFRESH_TOKEN_FIELD))


def oauth_credential_update(
    access_token: str,
    refresh_token: str | None = None,
    *,
    existing: dict | None = None,
) -> dict[str, dict[str, Any]]:
    """Build an atomic Mongo update containing no plaintext credentials.

    When a provider omits a refresh token, retain an existing ciphertext or
    encrypt the legacy value before removing its plaintext copy. Callers must
    verify both replacement ciphertexts before destructive migration cleanup;
    normal writes use Fernet's authenticated roundtrip in ``_encrypt``.
    """
    if not isinstance(access_token, str) or not access_token.strip():
        raise ValueError("A non-empty OAuth access token is required")
    if refresh_token is not None and (
        not isinstance(refresh_token, str) or not refresh_token.strip()
    ):
        raise ValueError("OAuth refresh token must be a non-empty string when supplied")

    set_fields: dict[str, Any] = {
        ENCRYPTED_FIELDS[ACCESS_TOKEN_FIELD]: _encrypt(access_token),
        VERSION_FIELD: OAUTH_CREDENTIALS_VERSION,
    }
    unset_fields = {ACCESS_TOKEN_FIELD: ""}

    if refresh_token is not None:
        set_fields[ENCRYPTED_FIELDS[REFRESH_TOKEN_FIELD]] = _encrypt(refresh_token)
        unset_fields[REFRESH_TOKEN_FIELD] = ""
    elif existing and existing.get(REFRESH_TOKEN_FIELD) is not None:
        # Prefer existing ciphertext when stale legacy plaintext remains. A
        # reconnect must never downgrade a rotated refresh token.
        if existing.get(ENCRYPTED_FIELDS[REFRESH_TOKEN_FIELD]) is None:
            set_fields[ENCRYPTED_FIELDS[REFRESH_TOKEN_FIELD]] = _encrypt(
                existing[REFRESH_TOKEN_FIELD]
            )
        unset_fields[REFRESH_TOKEN_FIELD] = ""

    return {"$set": set_fields, "$unset": unset_fields}


def apply_credentials_to_memory(conn: dict, update: dict) -> None:
    """Keep the provider-local connection free of legacy plaintext fields."""
    conn.update(update.get("$set", {}))
    for field in update.get("$unset", {}):
        conn.pop(field, None)


def _encrypt(plaintext: str) -> str:
    ciphertext = fernet_encrypt(plaintext)
    # Never remove a plaintext legacy field unless its replacement decrypts.
    if fernet_decrypt(ciphertext) != plaintext:
        raise RuntimeError("OAuth credential encryption verification failed")
    return ciphertext
