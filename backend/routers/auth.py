# Auth router - handles authentication, registration, password reset, and OAuth
from fastapi import APIRouter, HTTPException, Depends, Response, Request, BackgroundTasks
from fastapi.responses import RedirectResponse, JSONResponse
from datetime import datetime, timezone, timedelta
from typing import Optional
from pydantic import BaseModel
import uuid
import secrets
import hashlib
import logging
import os
import httpx
import re
import jwt
import urllib.parse
from collections import defaultdict
from time import time

from database import db
from dependencies import (
    get_current_user,
    hash_password,
    verify_password,
    create_jwt_token,
    JWT_EXPIRATION_HOURS,
    ACCESS_TOKEN_EXPIRATION_MINUTES,
    REFRESH_TOKEN_EXPIRATION_DAYS,
    REFRESH_ROTATION_GRACE_SECONDS,
    JWT_SECRET,
    JWT_ALGORITHM,
    create_refresh_token_record,
    hash_refresh_token,
    revoke_all_user_refresh_tokens,
    revoke_all_user_access_tokens,
    revoke_refresh_token_by_hash,
    record_session_for_token,
    get_active_sessions,
    revoke_user_session,
    revoke_all_other_sessions,
    touch_session,
    _extract_token,
)
from models import UserCreate, UserLogin, UserResponse, PasswordResetRequest, PasswordResetConfirm, PasswordChange, ProfileUpdate
from services.wingpoint_identity import is_wingpoint_user
from email_service import email_service
from security import InputSanitizer
from services.security_events import record_security_event, check_security_alert
from services import totp_service as totps


def _clean_utm(value: Optional[str], max_len: int = 200) -> Optional[str]:
    """Sanitize a UTM/attribution value to a safe length, or None if empty."""
    if not value:
        return None
    value = value.strip()
    if not value or len(value) > max_len:
        return value[:max_len] if value else None
    return value


def _client_ip(request: Request) -> Optional[str]:
    """Best-effort client IP honoring X-Forwarded-For for proxied requests."""
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else None

from mailercloud_service import add_to_trial_list
from utils.audit import log_audit_event

logger = logging.getLogger(__name__)

router = APIRouter(tags=["auth"])


# ==================== RATE LIMITING ====================
# NOTE: This is a simple in-memory rate limiter that works within a single
# process. It does NOT work across multiple workers/processes. For production
# with multiple uvicorn/gunicorn workers, use a Redis-backed limiter (e.g.
# slowapi with a Redis storage backend) so that rate limit state is shared
# across all workers.
_rate_limit_store: defaultdict = defaultdict(list)


def rate_limit(max_requests: int, window_seconds: int = 60):
    """
    FastAPI dependency that enforces per-IP, per-endpoint rate limiting.
    Raises HTTP 429 when the limit is exceeded.

    RATE_LIMIT_DISABLED=1 disables this limiter entirely (no-op dependency).
    Default OFF — prod behavior unchanged; the flag exists so local
    live-server test suites that log in once per test class aren't throttled.
    """
    # 2026-11-01 (session-kickout chunk): disabled-flag is read PER REQUEST,
    # not at decoration time. Several test modules set RATE_LIMIT_DISABLED=1
    # during their own arrange phase; if the decorator baked the flag in at
    # import/decoration time, any test that later needs the limiter ACTIVE
    # (e.g. test_session_jti_fallback T5/T5b) inherits disabled=True baked by
    # earlier-collected files. Reading inside the closure honors both intents:
    # limiter off when the env var is set, on when it isn't.
    async def _check_rate_limit(request: Request):
        if os.environ.get("RATE_LIMIT_DISABLED", "") == "1":
            return
        client_ip = request.client.host if request.client else "unknown"
        # Honour X-Forwarded-For for proxied requests
        forwarded = request.headers.get("X-Forwarded-For", "")
        if forwarded:
            # Use rightmost IP (set by closest trusted proxy) — leftmost is client-spoofable
            client_ip = forwarded.split(",")[-1].strip()

        now = time()
        key = f"{client_ip}:{request.url.path}"

        # Clean expired entries
        _rate_limit_store[key] = [
            t for t in _rate_limit_store[key] if t > now - window_seconds
        ]

        if len(_rate_limit_store[key]) >= max_requests:
            raise HTTPException(
                status_code=429,
                detail=f"Too many requests. Try again in {window_seconds} seconds.",
            )
        _rate_limit_store[key].append(now)

    return _check_rate_limit

# Google OAuth Configuration
GOOGLE_CLIENT_ID = os.environ.get('GOOGLE_CLIENT_ID')
GOOGLE_CLIENT_SECRET = os.environ.get('GOOGLE_CLIENT_SECRET')
# GOOGLE_LOGIN_REDIRECT_URI: sign-in OAuth redirect — decoupled from the backup
# connect redirect per the 2026-11-06 fix (the backup callback lives at
# /api/backup/oauth/callback and validates JWT state; see routers/cloud_backup.py).
GOOGLE_LOGIN_REDIRECT_URI_DEFAULT = "https://api.trustoffice.app/api/auth/google/callback"


def _google_redirect_uri() -> str:
    """Resolve the Google sign-in redirect URI lazily at call time.

    Precedence: GOOGLE_LOGIN_REDIRECT_URI (decoupled sign-in redirect), then the
    legacy GOOGLE_REDIRECT_URI env var, then the documented default. Resolving at
    call time (not import time) means env vars set by a test suite after this
    module was already imported are still honored, and the value is never None.
    """
    return (
        os.environ.get("GOOGLE_LOGIN_REDIRECT_URI")
        or os.environ.get("GOOGLE_REDIRECT_URI")
        or GOOGLE_LOGIN_REDIRECT_URI_DEFAULT
    )


def __getattr__(name):  # PEP 562: lazy module-attribute access
    if name == "GOOGLE_REDIRECT_URI":
        return _google_redirect_uri()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"


# ==================== INPUT VALIDATION HELPERS ====================

def validate_password_strength(password: str) -> tuple[bool, str]:
    """
    Validate password meets security requirements.
    Returns (is_valid, error_message)
    """
    if len(password) < 8:
        return False, "Password must be at least 8 characters long"
    if len(password) > 128:
        return False, "Password must be less than 128 characters"
    if not re.search(r'[A-Za-z]', password):
        return False, "Password must contain at least one letter"
    if not re.search(r'\d', password):
        return False, "Password must contain at least one number"
    return True, ""


def validate_email_format(email: str) -> bool:
    """Validate email format"""
    pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
    return bool(re.match(pattern, email)) and len(email) <= 254


def sanitize_name(name: str) -> str:
    """Sanitize user name input"""
    # Remove HTML, limit length, strip whitespace
    name = InputSanitizer.sanitize_html(name)
    name = name.strip()[:100]
    return name


# ==================== REGISTRATION & LOGIN ====================

@router.post("/auth/register", response_model=UserResponse)
async def register(user: UserCreate, background_tasks: BackgroundTasks, _rl: None = Depends(rate_limit(5, 60))):
    """DISABLED (checkout-first model, 2026-09-04): account creation happens
    only after payment via Stripe checkout.session.completed webhook
    (_provision_guest_account in routers/subscriptions.py).

    Kept as a hard stop so stale frontends / bookmarked clients get a clear
    410 instead of silently re-opening a free-registration door.
    """
    raise HTTPException(
        status_code=410,
        detail="Direct signup is disabled. TrustOffice is subscribe-first — please choose a plan at /pricing to create your account.",
    )


@router.post("/auth/login")
async def login(user: UserLogin, response: Response, background_tasks: BackgroundTasks, request: Request, _rl: None = Depends(rate_limit(10, 60))):
    """Login with email/password"""
    # Validate email format
    if not validate_email_format(user.email):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    
    email = user.email.lower().strip()
    
    user_doc = await db.users.find_one({"email": email}, {"_id": 0})
    if not user_doc:
        # Use generic message to prevent email enumeration
        raise HTTPException(status_code=401, detail="Invalid credentials")
    
    if not user_doc.get("password_hash"):
        # Checkout-first accounts have no password until the user sets one via
        # the email link — point them at forgot-password, not Google.
        raise HTTPException(status_code=401, detail="Your account is ready but no password is set yet. Use 'Forgot password' below to set one — the link is in your welcome email.")
    
    if not verify_password(user.password, user_doc["password_hash"]):
        # Log failed login attempt (for security monitoring)
        logger.warning(f"Failed login attempt for email: {email}")
        await log_audit_event(user_doc["user_id"], "login_failed", "user", user_doc["user_id"], {"email": email})
        # Security event logging + anomaly alerting (best-effort, never breaks login)
        try:
            ip = _client_ip(request)
            ua = request.headers.get("User-Agent")
            await record_security_event(
                user_doc["user_id"], "login_failed",
                ip=ip, user_agent=ua, details={"email": email},
            )
            await check_security_alert("login_failed", user_id=user_doc["user_id"], email=email)
        except Exception as sec_exc:
            logger.warning(f"Security event logging for login_failed failed (non-fatal): {sec_exc}")
        raise HTTPException(status_code=401, detail="Invalid credentials")

    # ==================== 2FA GATE ====================
    # Password OK but 2FA enabled -> NO session yet. Issue a short-lived
    # (5-min) challenge JWT scoped to the 2FA step only (type='2fa_challenge'
    # — get_current_user enforces type=='access', so this token is
    # session-inert and cannot be replayed as a session). The client completes
    # login via POST /auth/2fa/login.
    if totps.is_2fa_enabled(user_doc):
        challenge_token = totps.create_challenge_token(user_doc["user_id"], user_doc["email"])
        try:
            ip = _client_ip(request)
            ua = request.headers.get("User-Agent")
            await record_security_event(
                user_doc["user_id"], "login_2fa_required",
                ip=ip, user_agent=ua, details={"email": email},
            )
        except Exception as sec_exc:
            logger.warning(f"Security event logging for 2fa challenge failed (non-fatal): {sec_exc}")
        # 401 (no session issued) + machine-readable flag for the frontend.
        # Flat JSON body is the cross-client contract: {"detail":"2fa_required",
        # "challenge_token": ...}. The token ALSO rides in a response header for
        # API clients (and our tests); body is authoritative because the browser
        # frontend parses only the body on non-2xx, and cross-origin JS cannot
        # read arbitrary response headers without CORS expose-headers.
        return JSONResponse(
            status_code=401,
            content={"detail": "2fa_required", "challenge_token": challenge_token},
            headers={"X-2FA-Challenge-Token": challenge_token, "X-2FA-Required": "true"},
        )

    # Auto-grant admin status for primary admin email
    PRIMARY_ADMIN_EMAIL = "contact@trustoffice.app"
    if email == PRIMARY_ADMIN_EMAIL:
        # Always ensure admin status and forever_free subscription
        if not user_doc.get("is_admin"):
            await db.users.update_one(
                {"user_id": user_doc["user_id"]},
                {"$set": {"is_admin": True}}
            )
        # Always ensure forever_free active subscription
        # Use $setOnInsert for fields that should only be set on creation (like subscription_id)
        await db.subscriptions.update_one(
            {"user_id": user_doc["user_id"]},
            {
                "$set": {
                    "plan_type": "forever_free", 
                    "status": "active",
                    "updated_at": datetime.now(timezone.utc).isoformat()
                },
                "$setOnInsert": {
                    "subscription_id": f"sub_{uuid.uuid4().hex[:12]}",
                    "trial_start_date": None,
                    "trial_end_date": None,
                    "stripe_customer_id": None,
                    "stripe_subscription_id": None,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                    "notes": "Forever free admin account"
                }
            },
            upsert=True
        )
        logger.info(f"Ensured admin status and subscription for {email}")
    
    token = create_jwt_token(user_doc["user_id"], user_doc["email"])

    # FEATURE 5 item 2: track this session (device/IP/last-seen) by its jti.
    try:
        token_payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"verify_exp": False})
        await record_session_for_token(user_doc["user_id"], token_payload.get("jti"), request, email=user_doc.get("email"))
    except Exception as sess_exc:  # pragma: no cover - non-fatal
        logger.warning(f"Session tracking on login failed (non-fatal): {sess_exc}")

    # Issue an opaque refresh token (SHA-256 hashed in the refresh_tokens collection)
    refresh_raw = await create_refresh_token_record(user_doc["user_id"])

    # Track last login and check if this is the first login (for WingPoint webhook)
    now_iso = datetime.now(timezone.utc).isoformat()
    previous_login = user_doc.get("last_login")

    # Update last_login timestamp
    await db.users.update_one(
        {"user_id": user_doc["user_id"]},
        {"$set": {"last_login": now_iso}}
    )

    # Log successful login for audit trail
    await log_audit_event(user_doc["user_id"], "login", "user", user_doc["user_id"], {"email": email, "first_login": not previous_login})
    # Security event logging (best-effort, never breaks login)
    try:
        ip = _client_ip(request)
        ua = request.headers.get("User-Agent")
        await record_security_event(
            user_doc["user_id"], "login_success",
            ip=ip, user_agent=ua, details={"email": email, "first_login": not previous_login},
        )
    except Exception as sec_exc:
        logger.warning(f"Security event logging for login_success failed (non-fatal): {sec_exc}")
    
    # Fire first_login webhook for WingPoint-provisioned users (only on first login)
    # A first login = no previous last_login timestamp
    if not previous_login:
        try:
            from routers.external import fire_activation_webhook
            background_tasks.add_task(fire_activation_webhook, user_doc["user_id"], "first_login")
        except Exception as e:
            logger.warning(f"Failed to queue first_login webhook for {user_doc['user_id']}: {e}")

    # Access token cookie (30-min, httponly)
    response.set_cookie(
        key="session_token",
        value=token,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=ACCESS_TOKEN_EXPIRATION_MINUTES * 60,
        path="/"
    )
    # Refresh token cookie (30d, httponly, secure, samesite=lax).
    # Path MUST match the endpoint's mounted path (/api/auth/*) so the browser
    # sends it back to POST /api/auth/refresh — a narrower path silently breaks
    # the refresh flow (2026-09-15: path="/auth" matched nothing; users were
    # hard-logged-out at access-token expiry).
    response.set_cookie(
        key="refresh_token",
        value=refresh_raw,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=REFRESH_TOKEN_EXPIRATION_DAYS * 24 * 3600,
        path="/api/auth"
    )
    # Purge any legacy cookie scoped to the old (never-matching) path.
    response.delete_cookie(key="refresh_token", path="/auth")

    login_payload = {
        "token": token,
        "user": {
            "user_id": user_doc["user_id"],
            "email": user_doc["email"],
            "name": user_doc["name"],
            "picture": user_doc.get("picture"),
            "is_admin": user_doc.get("is_admin", False) or email == PRIMARY_ADMIN_EMAIL,
            "is_stats_user": user_doc.get("is_stats_user", False),
            "is_leads_user": user_doc.get("is_leads_user", False),
            "wp_ref": user_doc.get("wp_ref"),
            "is_wingpoint": bool(
                is_wingpoint_user(user_doc)
            )
        }
    }

    # Admin 2FA enforcement: flag (never lock out) so the frontend can nag.
    if login_payload["user"]["is_admin"] and not totps.is_2fa_enabled(user_doc):
        login_payload["needs_2fa_enrollment"] = True

    return login_payload


# ==================== REFRESH TOKEN SYSTEM ====================

async def _consume_refresh_token(raw_token: str, user_id: str) -> dict:
    """Validate and consume a refresh token.

    Returns the stored refresh-token doc. On a revoked/rotated/expired token,
    triggers reuse detection: revokes ALL of the user's refresh tokens, records
    a security event, and raises 401.
    """
    token_hash = hash_refresh_token(raw_token)
    record = await db.refresh_tokens.find_one({"token_hash": token_hash, "user_id": user_id})

    if record is None:
        # Unknown token (never issued or already fully deleted). Treat as reuse.
        await revoke_all_user_refresh_tokens(user_id)
        await log_audit_event(
            user_id, "refresh_token_reuse_detected", "user", user_id,
            {"reason": "unknown_refresh_token"},
        )
        logger.warning(f"Refresh token reuse (unknown token) for user {user_id} — revoked all refresh tokens")
        raise HTTPException(status_code=401, detail="Refresh token invalid — all sessions revoked for security")

    if record.get("revoked") or record.get("rotated_from") is not None:
        # Presented a token that was already rotated (single-use chain) or revoked.
        # This is the classic token-reuse signal: revoke everything + log it —
        # UNLESS the rotation happened within the grace window (multiple tabs of
        # the same browser race the single-use refresh; the losers present the
        # just-rotated token seconds later). Within REFRESH_ROTATION_GRACE_SECONDS
        # we serve a fresh token chain instead of nuking every session.
        rotated_at = record.get("rotated_at")
        in_grace = False
        if rotated_at:
            try:
                ra = datetime.fromisoformat(rotated_at.replace('Z', '+00:00'))
                if ra.tzinfo is None:
                    ra = ra.replace(tzinfo=timezone.utc)
                in_grace = (datetime.now(timezone.utc) - ra).total_seconds() <= REFRESH_ROTATION_GRACE_SECONDS
            except (ValueError, TypeError):
                in_grace = False
        if not in_grace:
            await revoke_all_user_refresh_tokens(user_id)
            await log_audit_event(
                user_id, "refresh_token_reuse_detected", "user", user_id,
                {"reason": "revoked_or_rotated_refresh_token", "token_id": str(record.get("_id"))},
            )
            logger.warning(f"Refresh token reuse (revoked/rotated) for user {user_id} — revoked all refresh tokens")
            raise HTTPException(status_code=401, detail="Refresh token reuse detected — all sessions revoked for security")
        # In grace: fall through and serve a fresh chain (tab-race loser gets
        # its own token instead of a mass logout).

    # Expiry check (defensive — also enforced by cookie max_age)
    expires_at = record.get("expires_at")
    if expires_at:
        exp = datetime.fromisoformat(expires_at.replace('Z', '+00:00'))
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            await revoke_all_user_refresh_tokens(user_id)
            await log_audit_event(
                user_id, "refresh_token_reuse_detected", "user", user_id,
                {"reason": "expired_refresh_token"},
            )
            raise HTTPException(status_code=401, detail="Refresh token expired — all sessions revoked for security")

    return record


@router.post("/auth/refresh")
async def refresh_token(request: Request, response: Response, _rl: None = Depends(rate_limit(30, 60))):
    """Rotate the refresh token: old invalidated, new issued + new access token returned.

    Reads the refresh_token cookie. On a reused (revoked/rotated/expired) token,
    revokes all of the user's refresh tokens and records a security event.

    Rate limit 30/60s (2026-11-01, session-kickout fix): the browser fires one
    refresh per 401-recovery, but multi-tab bursts legitimately fire several at
    once (shared refresh cookie + single-flight is per-tab), and a 429 here
    would kick the user out — the exact bug this fix removes. Budget sized
    generously above per-tab single-flight (1 refresh/tab/burst) while still
    bounding brute-force probing of the endpoint.
    """
    raw = request.cookies.get("refresh_token")
    if not raw:
        raise HTTPException(status_code=401, detail="No refresh token")

    # Identify the user from the (still-valid) access token if present, else
    # from the refresh record itself after lookup. We must find the record first
    # to know the user, but reuse detection needs the user_id. Use the cookie
    # payload's hash to locate; for the user_id we trust the record match.
    token_hash = hash_refresh_token(raw)
    probe = await db.refresh_tokens.find_one({"token_hash": token_hash}, {"_id": 0, "user_id": 1})
    if not probe:
        # Unknown token — cannot attribute to a user reliably. Reject.
        logger.warning("Refresh attempt with unknown refresh token")
        raise HTTPException(status_code=401, detail="Invalid refresh token")

    user_id = probe["user_id"]
    record = await _consume_refresh_token(raw, user_id)

    # Rotate: mark the old token rotated, issue a brand-new one chained from it.
    await db.refresh_tokens.update_one(
        {"token_hash": token_hash, "user_id": user_id},
        {"$set": {"revoked": True, "rotated_from": record.get("rotated_from"), "rotated_at": datetime.now(timezone.utc).isoformat()}},
    )

    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0})
    if not user_doc:
        raise HTTPException(status_code=401, detail="User not found")

    new_access = create_jwt_token(user_id, user_doc.get("email", ""))
    new_refresh_raw = await create_refresh_token_record(user_id, rotated_from=token_hash)

    # FEATURE 5 item 2: record the newly issued access token as a session.
    try:
        token_payload = jwt.decode(new_access, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"verify_exp": False})
        await record_session_for_token(user_id, token_payload.get("jti"), request, email=user_doc.get("email"))
    except Exception as sess_exc:  # pragma: no cover - non-fatal
        logger.warning(f"Session tracking on refresh failed (non-fatal): {sess_exc}")

    # Set the new access token cookie (mirrors login)
    response.set_cookie(
        key="session_token",
        value=new_access,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=ACCESS_TOKEN_EXPIRATION_MINUTES * 60,
        path="/"
    )
    response.set_cookie(
        key="refresh_token",
        value=new_refresh_raw,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=REFRESH_TOKEN_EXPIRATION_DAYS * 24 * 3600,
        path="/api/auth"
    )
    # Purge any legacy cookie scoped to the old (never-matching) path.
    response.delete_cookie(key="refresh_token", path="/auth")

    return {
        "token": new_access,
        "user": {
            "user_id": user_doc["user_id"],
            "email": user_doc["email"],
            "name": user_doc.get("name"),
            "picture": user_doc.get("picture"),
            "is_admin": user_doc.get("is_admin", False),
        }
    }


@router.post("/auth/logout-all")
async def logout_all(request: Request, response: Response, user: dict = Depends(get_current_user)):
    """Revoke all refresh tokens for the user and clear auth cookies."""
    user_id = user["user_id"]
    await revoke_all_user_refresh_tokens(user_id, reason="logout_all")
    response.delete_cookie(key="session_token", path="/")
    response.delete_cookie(key="refresh_token", path="/api/auth")
    response.delete_cookie(key="refresh_token", path="/auth")
    return {"message": "Logged out of all sessions"}




@router.post("/auth/forgot-password")
async def forgot_password(request: PasswordResetRequest, background_tasks: BackgroundTasks, req: Request, _rl: None = Depends(rate_limit(3, 60))):
    """Request a password reset email"""
    # 2026-12-02 (JOB-20261202-TO-PURCHASE-FORENSICS B3): normalize like
    # login/checkout do — a mobile-typed "PaulGavic@Gmail.Com" used to miss
    # silently and return the generic message (read as "doesn't recognize
    # me"), sending nothing and writing no row.
    lookup_email = (request.email or "").strip().lower()
    user = await db.users.find_one({"email": lookup_email}, {"_id": 0})
    
    # Always return success to prevent email enumeration
    if not user:
        return {"message": "If an account exists with this email, you will receive a password reset link."}
    
    # Passwordless account (checkout-first provisioning): issue a SET-password
    # token instead of silently doing nothing. These users were told to use
    # this flow — a lost/expired welcome link must not lock a paying customer out.
    if not user.get("password_hash"):
        set_token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(hours=72)
        await db.password_resets.update_one(
            {"user_id": user["user_id"]},
            {
                "$set": {
                    "token": set_token,
                    "expires_at": expires_at.isoformat(),
                    "created_at": datetime.now(timezone.utc).isoformat(),
                },
                "$setOnInsert": {"purpose": "set_password"},
            },
            upsert=True
        )
        frontend_url = os.environ.get('FRONTEND_URL', '')
        reset_url = f"{frontend_url}/reset-password?token={set_token}"
        background_tasks.add_task(
            email_service.send_password_reset_email,
            to_email=user["email"],
            user_name=user.get("name", ""),
            reset_url=reset_url
        )
        return {"message": "If an account exists with this email, you will receive a password reset link."}
    
    # Generate reset token (expires in 1 hour)
    reset_token = secrets.token_urlsafe(32)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=1)
    
    # Store reset token
    await db.password_resets.update_one(
        {"user_id": user["user_id"]},
        {
            "$set": {
                "token": reset_token,
                "expires_at": expires_at.isoformat(),
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            "$setOnInsert": {"purpose": "reset"},
        },
        upsert=True
    )
    
    # Send reset email
    frontend_url = os.environ.get('FRONTEND_URL', '')
    reset_url = f"{frontend_url}/reset-password?token={reset_token}"
    
    background_tasks.add_task(
        email_service.send_password_reset_email,
        to_email=user["email"],
        user_name=user.get("name", ""),
        reset_url=reset_url
    )
    
    # Security event logging for password reset request (best-effort)
    try:
        ip = _client_ip(req)
        ua = req.headers.get("User-Agent")
        await record_security_event(
            user["user_id"], "password_reset_requested",
            ip=ip, user_agent=ua, details={"email": user["email"]},
        )
    except Exception as sec_exc:
        logger.warning(f"Security event logging for password_reset_requested failed (non-fatal): {sec_exc}")

    return {"message": "If an account exists with this email, you will receive a password reset link."}


@router.post("/auth/reset-password")
async def reset_password(request: PasswordResetConfirm, background_tasks: BackgroundTasks, req: Request, _rl: None = Depends(rate_limit(5, 60))):
    """Reset password using token"""
    # Find valid reset token
    reset_record = await db.password_resets.find_one(
        {"token": request.token, "purpose": {"$in": [None, "reset", "set_password"]}},
        {"_id": 0}
    )
    
    if not reset_record:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")
    
    # Check expiration
    expires_at = datetime.fromisoformat(reset_record["expires_at"].replace('Z', '+00:00'))
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    
    if expires_at < datetime.now(timezone.utc):
        await db.password_resets.delete_one({"token": request.token})
        raise HTTPException(status_code=400, detail="Reset token has expired. Please request a new one.")
    
    # Validate password strength (same requirements as registration)
    is_valid, error_msg = validate_password_strength(request.new_password)
    if not is_valid:
        raise HTTPException(status_code=400, detail=error_msg)
    
    # Update password
    new_hash = hash_password(request.new_password)
    # Fetch the user BEFORE updating to check whether this is a first-time
    # password set (no existing hash) or a reset of an existing password.
    # The "password_set" activation webhook should only fire the first time.
    _user_before = await db.users.find_one(
        {"user_id": reset_record["user_id"]},
        {"password_hash": 1, "_id": 0},
    )
    _had_password = bool(_user_before and _user_before.get("password_hash"))
    await db.users.update_one(
        {"user_id": reset_record["user_id"]},
        {"$set": {"password_hash": new_hash}}
    )
    
    # Delete used token
    await db.password_resets.delete_one({"token": request.token})

    # Log password reset for audit trail
    await log_audit_event(reset_record["user_id"], "password_reset", "user", reset_record["user_id"], {})

    # Security event logging for password reset/change (best-effort)
    try:
        ip = _client_ip(req)
        ua = req.headers.get("User-Agent")
        await record_security_event(
            reset_record["user_id"], "password_changed",
            ip=ip, user_agent=ua, details={"first_set": not _had_password},
        )
    except Exception as sec_exc:
        logger.warning(f"Security event logging for password_changed failed (non-fatal): {sec_exc}")

    
    # Invalidate all sessions for this user
    await db.user_sessions.delete_many({"user_id": reset_record["user_id"]})

    # Security (session-hardening): revoke all refresh tokens AND all outstanding
    # access tokens so a reset fully locks out prior sessions.
    await revoke_all_user_refresh_tokens(reset_record["user_id"], reason="password_reset")

    # Revoke all existing JWT tokens for this user
    await db.jwt_revocations.insert_one({
        "user_id": reset_record["user_id"],
        "jti": "all",  # Special marker: revoke ALL tokens for this user
        "created_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": (datetime.now(timezone.utc) + timedelta(days=7)).isoformat()  # Auto-cleanup after max token lifetime
    })
    
    # Fire activation webhook for WingPoint-provisioned users (fire-and-forget).
    # Only fire on the FIRST password set — a reset of an existing password is
    # not an activation event and must not retrigger the WingPoint webhook.
    if not _had_password:
        try:
            from routers.external import fire_activation_webhook
            background_tasks.add_task(fire_activation_webhook, reset_record["user_id"], "password_set")
        except Exception as e:
            logger.warning(f"Failed to queue password_set webhook for {reset_record['user_id']}: {e}")
    else:
        logger.info(f"Skipping password_set webhook for {reset_record['user_id']} (password reset, not first set)")
    
    return {"message": "Password has been reset successfully. Please log in with your new password."}


@router.get("/auth/verify-reset-token")
async def verify_reset_token(token: str):
    """Verify if a reset token is valid"""
    reset_record = await db.password_resets.find_one(
        {"token": token, "purpose": {"$in": [None, "reset", "set_password"]}},
        {"_id": 0}
    )
    
    if not reset_record:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token. Please request a new password reset link.")
    
    expires_at = datetime.fromisoformat(reset_record["expires_at"].replace('Z', '+00:00'))
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    
    if expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=400, detail="Reset token has expired. Please request a new password reset link.")
    
    return {"valid": True}


# ==================== OAUTH / SESSION ====================

@router.post("/auth/session")
async def exchange_session(request: Request, response: Response):
    """Exchange a one-time authorization code for a JWT token.
    
    This replaces the old JWT-in-URL pattern. The OAuth callback now generates
    a short-lived auth code that the frontend exchanges for the actual JWT.
    """
    body = await request.json()
    code = body.get("code")
    
    if not code:
        raise HTTPException(status_code=400, detail="Authorization code is required. Please restart the login flow from the beginning.")
    
    # Look up the auth code
    auth_record = await db.oauth_auth_codes.find_one({"code": code})
    if not auth_record:
        raise HTTPException(status_code=400, detail="Invalid or expired authorization code")
    
    # Check expiration
    expires_at = datetime.fromisoformat(auth_record["expires_at"].replace('Z', '+00:00'))
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    
    if expires_at < datetime.now(timezone.utc):
        await db.oauth_auth_codes.delete_one({"code": code})
        raise HTTPException(status_code=400, detail="Authorization code has expired. Please restart the login flow from the beginning.")
    
    # Delete the code (one-time use)
    await db.oauth_auth_codes.delete_one({"code": code})
    
    # Return the JWT and user info
    user_doc = await db.users.find_one({"user_id": auth_record["user_id"]}, {"_id": 0})
    if not user_doc:
        raise HTTPException(status_code=404, detail="User account not found. The account may have been deleted. Please contact support@trustoffice.app if this is unexpected.")
    
    jwt_token = auth_record["jwt_token"]
    
    # Also set the session cookie
    response.set_cookie(
        key="session_token",
        value=auth_record["session_token"],
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=7 * 24 * 3600,
        path="/"
    )
    
    PRIMARY_ADMIN_EMAIL = "contact@trustoffice.app"
    is_admin = user_doc.get("is_admin", False) or user_doc.get("email", "").lower() == PRIMARY_ADMIN_EMAIL
    
    return {
        "token": jwt_token,
        "user": {
            "user_id": user_doc["user_id"],
            "email": user_doc["email"],
            "name": user_doc["name"],
            "picture": user_doc.get("picture"),
            "is_admin": is_admin,
            "wp_ref": user_doc.get("wp_ref"),
            "is_wingpoint": bool(
                is_wingpoint_user(user_doc)
            )
        }
    }


# ==================== USER PROFILE ====================

@router.get("/auth/me", response_model=UserResponse)
async def get_me(user: dict = Depends(get_current_user)):
    """Get current user profile"""
    PRIMARY_ADMIN_EMAIL = "contact@trustoffice.app"
    is_admin = user.get("is_admin", False) or user.get("email", "").lower() == PRIMARY_ADMIN_EMAIL
    is_stats_user = user.get("is_stats_user", False)
    is_leads_user = user.get("is_leads_user", False)
    
    return UserResponse(
        user_id=user["user_id"],
        email=user["email"],
        name=user["name"],
        picture=user.get("picture"),
        created_at=user.get("created_at", ""),
        is_admin=is_admin,
        is_stats_user=is_stats_user,
        is_leads_user=is_leads_user,
        wp_ref=user.get("wp_ref"),
        is_wingpoint=is_wingpoint_user(user),
    )


@router.put("/auth/profile")
async def update_profile(profile: ProfileUpdate, user: dict = Depends(get_current_user)):
    """Update user profile (name)"""
    update_fields = {}
    
    if profile.name is not None:
        if len(profile.name.strip()) < 1:
            raise HTTPException(status_code=400, detail="Name cannot be empty. Please enter a name and try again.")
        update_fields["name"] = profile.name.strip()
    
    if not update_fields:
        raise HTTPException(status_code=400, detail="Please provide at least one field to update (e.g., name).")
    
    await db.users.update_one(
        {"user_id": user["user_id"]},
        {"$set": update_fields}
    )
    
    # Get updated user
    updated_user = await db.users.find_one({"user_id": user["user_id"]}, {"_id": 0})
    
    return {
        "message": "Profile updated successfully",
        "user": {
            "user_id": updated_user["user_id"],
            "email": updated_user["email"],
            "name": updated_user["name"],
            "picture": updated_user.get("picture"),
            "wp_ref": updated_user.get("wp_ref"),
            "is_wingpoint": is_wingpoint_user(updated_user)
        }
    }


@router.post("/auth/logout")
async def logout(request: Request, response: Response):
    """Logout and clear session"""
    session_token = request.cookies.get("session_token")
    user_id = None
    if session_token:
        await db.user_sessions.delete_one({"session_token": session_token})
        # Best-effort: resolve the user for the security event
        sess = await db.user_sessions.find_one({"session_token": session_token}, {"_id": 0, "user_id": 1})
        if sess:
            user_id = sess.get("user_id")

    # Security event logging (best-effort, never breaks logout)
    try:
        ip = _client_ip(request)
        ua = request.headers.get("User-Agent")
        await record_security_event(
            user_id, "logout", ip=ip, user_agent=ua,
            details={"session_token_present": bool(session_token)},
        )
    except Exception as sec_exc:
        logger.warning(f"Security event logging for logout failed (non-fatal): {sec_exc}")

    response.delete_cookie(key="session_token", path="/")
    # Clear the refresh cookie too (old sessions may carry it at the legacy
    # path, current ones at the endpoint path). Belt-and-suspenders so logout
    # never leaves a live refresh token in the browser.
    response.delete_cookie(key="refresh_token", path="/api/auth")
    response.delete_cookie(key="refresh_token", path="/auth")
    return {"message": "Logged out"}


# ---------------------------------------------------------------------------
# FEATURE 5 item 2: device/session management endpoints
# ---------------------------------------------------------------------------

def _current_jti(user: dict, request: Request) -> Optional[str]:
    """Resolve the jti of the access token used for the current request."""
    token = _extract_token(request)
    if not token:
        return None
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"verify_exp": False})
        return payload.get("jti")
    except Exception:
        return None


# Dependency-level hook: throttled last_seen_at update on authenticated requests.
async def touch_current_session(request: Request, user: dict = Depends(get_current_user)) -> dict:
    """Record activity for the requesting session (throttled to 1 write / 5 min).

    Returns the user unchanged so it can be used in place of get_current_user.
    """
    jti = _current_jti(user, request)
    await touch_session(user.get("user_id"), jti, request)
    return user


@router.get("/auth/sessions")
async def list_sessions(request: Request, user: dict = Depends(get_current_user)):
    """List the user's active (non-revoked, non-expired) sessions, newest first.

    Marks which session is the caller's current session (is_current).
    """
    # Keep the current session's last_seen fresh (throttled) on list view.
    await touch_session(user.get("user_id"), _current_jti(user, request), request)
    sessions = await get_active_sessions(user["user_id"], _current_jti(user, request))
    return {"sessions": sessions}


@router.delete("/auth/sessions/{jti}")
async def revoke_session(request: Request, jti: str, user: dict = Depends(get_current_user)):
    """Revoke a single session by jti.

    Rejects (400) when the caller targets the session of the request itself.
    """
    current_jti = _current_jti(user, request)
    if jti == current_jti:
        raise HTTPException(
            status_code=400,
            detail="You cannot sign out your current session from this view. Use 'Sign out' to end this session.",
        )
    revoked = await revoke_user_session(user["user_id"], jti)
    if not revoked:
        raise HTTPException(status_code=404, detail="Session not found or already revoked")

    # Security event logging (best-effort).
    try:
        ip = _client_ip(request)
        ua = request.headers.get("User-Agent")
        await record_security_event(
            user["user_id"], "remote_session_sign_out",
            ip=ip, user_agent=ua, details={"revoked_jti": jti},
        )
    except Exception as sec_exc:
        logger.warning(f"Security event logging for remote_session_sign_out failed (non-fatal): {sec_exc}")

    return {"message": "Session revoked", "jti": jti}


@router.post("/auth/sessions/revoke-all")
async def revoke_all_sessions(request: Request, user: dict = Depends(get_current_user)):
    """Revoke every session except the caller's current one.

    Reuses the session revocation helpers. Returns the count revoked.
    """
    current_jti = _current_jti(user, request)
    count = await revoke_all_other_sessions(user["user_id"], current_jti)

    # Security event logging (best-effort).
    try:
        ip = _client_ip(request)
        ua = request.headers.get("User-Agent")
        await record_security_event(
            user["user_id"], "sessions_revoked_all",
            ip=ip, user_agent=ua, details={"revoked_count": count},
        )
    except Exception as sec_exc:
        logger.warning(f"Security event logging for sessions_revoked_all failed (non-fatal): {sec_exc}")

    return {"revoked_count": count, "message": f"Revoked {count} other session(s)"}


@router.post("/auth/password/change")
async def change_password(body: PasswordChange, request: Request, response: Response, user: dict = Depends(get_current_user)):
    """Authenticated in-session password change.

    Requires the current password, updates the hash, and (session-hardening)
    revokes ALL of the user's refresh tokens AND all outstanding access tokens
    so a changed password locks out every other active session.
    """
    user_id = user["user_id"]
    user_doc = await db.users.find_one({"user_id": user_id}, {"_id": 0, "password_hash": 1})
    if not user_doc or not user_doc.get("password_hash"):
        raise HTTPException(status_code=400, detail="No password set on this account. Use 'Forgot password' to set one.")

    if not verify_password(body.current_password, user_doc["password_hash"]):
        raise HTTPException(status_code=401, detail="Current password is incorrect")

    is_valid, error_msg = validate_password_strength(body.new_password)
    if not is_valid:
        raise HTTPException(status_code=400, detail=error_msg)

    await db.users.update_one(
        {"user_id": user_id},
        {"$set": {"password_hash": hash_password(body.new_password)}}
    )

    # Invalidate all sessions for this user
    await db.user_sessions.delete_many({"user_id": user_id})

    # Session-hardening: revoke refresh tokens + all outstanding access tokens.
    await revoke_all_user_refresh_tokens(user_id, reason="password_change")
    await revoke_all_user_access_tokens(user_id)

    await log_audit_event(user_id, "password_change", "user", user_id, {})

    # Re-issue a fresh access + refresh token pair for the current session so the
    # user isn't immediately logged out by the access-token revocation above.
    new_access = create_jwt_token(user_id, user.get("email", ""))
    new_refresh_raw = await create_refresh_token_record(user_id)

    # FEATURE 5 item 2: record the reissued access token as a session.
    try:
        token_payload = jwt.decode(new_access, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"verify_exp": False})
        await record_session_for_token(user_id, token_payload.get("jti"), request, email=user.get("email"))
    except Exception as sess_exc:  # pragma: no cover - non-fatal
        logger.warning(f"Session tracking on password change failed (non-fatal): {sess_exc}")

    response.set_cookie(
        key="session_token",
        value=new_access,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=ACCESS_TOKEN_EXPIRATION_MINUTES * 60,
        path="/"
    )
    response.set_cookie(
        key="refresh_token",
        value=new_refresh_raw,
        httponly=True,
        secure=True,
        samesite="lax",
        max_age=REFRESH_TOKEN_EXPIRATION_DAYS * 24 * 3600,
        path="/api/auth"
    )
    # Purge any legacy cookie scoped to the old (never-matching) path.
    response.delete_cookie(key="refresh_token", path="/auth")

    return {"message": "Password changed successfully", "token": new_access}



# ==================== CUSTOM GOOGLE OAUTH ====================

def _safe_oauth_relative_redirect(value, default="/onboarding"):
    """Return only a same-origin-relative path/query for the SPA to route.

    OAuth state is server-side, but its stored target originally came from a
    query parameter. Never turn an absolute/scheme-relative target into an
    off-site redirect, and never reflect OAuth credentials into that target.
    """
    if not isinstance(value, str) or not value.startswith("/"):
        return default
    if value.startswith("//") or "\\" in value or any(ord(c) < 32 for c in value):
        return default
    parsed = urllib.parse.urlsplit(value)
    if parsed.scheme or parsed.netloc:
        return default
    return value


def _unknown_google_redirect(frontend_url, redirect_after, email, name):
    """Keep a validated, allowlisted WP continuation without creating a user.

    The connect page resolves the WingPoint-supplied email to its real signup,
    login, or verified recovery branch. The Google email/name are deliberately
    not copied onto this private-plan path, and no auth code/session is minted.
    Non-WP and invalid targets retain the existing generic pricing fallback.
    """
    candidate = _safe_oauth_relative_redirect(redirect_after, default="")
    if candidate:
        parsed = urllib.parse.urlsplit(candidate)
        raw_params = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
        allowed_keys = {
            "wp", "action", "plan", "billing", "coupon", "email", "wp_ref",
            "trust_name", "redirect_url", "app_id",
        }
        params = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        is_wp_purchase = (
            not parsed.fragment
            and parsed.path in ("/pricing", "/connect/wingpoint")
            and all(key in allowed_keys for key, _ in raw_params)
            and all(len(params[key]) == 1 for key in params)
            and params.get("wp") == ["1"]
            and params.get("action") == ["subscribe"]
            and params.get("plan") in (["wingpoint_trustee"], ["wingpoint"])
            and params.get("billing") in (["monthly"], ["annual"])
        )
        if is_wp_purchase:
            params["error"] = ["google_account_not_found"]
            query = urllib.parse.urlencode(
                [(key, values[0]) for key, values in params.items()], doseq=False
            )
            return RedirectResponse(url=f"{frontend_url}{parsed.path}?{query}")

    pricing_params = urllib.parse.urlencode({
        "google_email": email,
        "google_name": name or "",
        "error": "signup_disabled",
    })
    return RedirectResponse(url=f"{frontend_url}/pricing?{pricing_params}")


@router.get("/auth/google/login")
async def google_login(request: Request):
    """
    Initiate Google OAuth flow.
    Redirects user to Google's consent screen with TrustOffice branding.
    """
    if not GOOGLE_CLIENT_ID or not _google_redirect_uri():
        raise HTTPException(status_code=500, detail="Google OAuth is not configured. Please contact support@trustoffice.app.")
    
    # Get the redirect URL from query params (where to go after successful auth)
    redirect_after = request.query_params.get("redirect", "/onboarding")
    
    # Capture WingPoint ref (if signup originated from WingPoint landing page)
    wp_ref = request.query_params.get("wp_ref")
    wp_trust_name = request.query_params.get("wp_trust_name")
    
    # Generate state token for CSRF protection
    state = secrets.token_urlsafe(32)
    
    # Store state with redirect info (expires in 10 minutes)
    state_doc = {
        "state": state,
        "redirect_after": redirect_after,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "expires_at": (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
    }
    # Preserve WingPoint attribution through the OAuth round-trip
    if wp_ref:
        state_doc["wp_ref"] = wp_ref
    if wp_trust_name:
        state_doc["wp_trust_name"] = wp_trust_name

    await db.oauth_states.update_one(
        {"state": state},
        {"$set": state_doc},
        upsert=True
    )
    
    # Build Google OAuth URL
    params = {
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": _google_redirect_uri(),
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "access_type": "offline",
        "prompt": "select_account"
    }
    
    auth_url = f"{GOOGLE_AUTH_URL}?{urllib.parse.urlencode(params)}"
    
    return RedirectResponse(url=auth_url)


@router.get("/auth/google/callback")
async def google_callback(request: Request, response: Response, code: str = None, state: str = None, error: str = None):
    """
    Handle Google OAuth callback.
    Exchanges authorization code for tokens, fetches user info, and creates/updates user.
    """
    frontend_url = os.environ.get('FRONTEND_URL', '')
    
    # Handle OAuth errors
    if error:
        logger.error(f"Google OAuth error: {error}")
        return RedirectResponse(url=f"{frontend_url}/login?error=oauth_failed")
    
    if not code or not state:
        return RedirectResponse(url=f"{frontend_url}/login?error=missing_params")
    
    # Verify state token
    state_record = await db.oauth_states.find_one({"state": state}, {"_id": 0})

    # 2026-11-06: cloud-backup multiplexing. Google's OAuth console registers ONLY
    # this callback (verified live: every /api/backup/oauth/callback variant returns
    # redirect_uri_mismatch), so the Drive backup connect tags its state (flow=
    # cloud_backup) and routes here. Route BEFORE login-state validation; the backup
    # completer re-verifies its own JWT state (the tag only routes — never authorizes).
    if state_record and state_record.get("flow") == "cloud_backup":
        from routers.cloud_backup import complete_google_backup_connect
        return await complete_google_backup_connect(request)
    if not state_record:
        logger.warning(f"Invalid OAuth state: {state}")
        return RedirectResponse(url=f"{frontend_url}/login?error=invalid_state")
    
    # Check if state expired
    expires_at = datetime.fromisoformat(state_record["expires_at"].replace('Z', '+00:00'))
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    
    if expires_at < datetime.now(timezone.utc):
        await db.oauth_states.delete_one({"state": state})
        return RedirectResponse(url=f"{frontend_url}/login?error=state_expired")
    
    redirect_after = state_record.get("redirect_after", "/onboarding")
    # WingPoint attribution from OAuth state is carried into Stripe checkout
    # metadata by the pricing page (checkout-first model); no longer consumed
    # here since Google sign-in cannot create accounts.

    # Delete used state
    await db.oauth_states.delete_one({"state": state})
    
    try:
        # Exchange code for tokens
        async with httpx.AsyncClient() as client:
            token_response = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": GOOGLE_CLIENT_ID,
                    "client_secret": GOOGLE_CLIENT_SECRET,
                    "code": code,
                    "grant_type": "authorization_code",
                    "redirect_uri": _google_redirect_uri()
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"}
            )
            
            if token_response.status_code != 200:
                logger.error(f"Token exchange failed: status={token_response.status_code}")
                return RedirectResponse(url=f"{frontend_url}/login?error=token_exchange_failed")
            
            tokens = token_response.json()
            access_token = tokens.get("access_token")
            
            if not access_token:
                return RedirectResponse(url=f"{frontend_url}/login?error=no_access_token")
            
            # Fetch user info from Google
            userinfo_response = await client.get(
                GOOGLE_USERINFO_URL,
                headers={"Authorization": f"Bearer {access_token}"}
            )
            
            if userinfo_response.status_code != 200:
                logger.error(f"Failed to fetch user info: status={userinfo_response.status_code}")
                return RedirectResponse(url=f"{frontend_url}/login?error=userinfo_failed")
            
            google_user = userinfo_response.json()
        
        email = google_user.get("email")
        if not email:
            return RedirectResponse(url=f"{frontend_url}/login?error=no_email")
        
        # Check if user exists
        existing_user = await db.users.find_one({"email": email}, {"_id": 0})
        
        if existing_user:
            user_id = existing_user["user_id"]
            # Update user with latest Google info
            await db.users.update_one(
                {"user_id": user_id},
                {"$set": {
                    "name": google_user.get("name", existing_user.get("name")),
                    "picture": google_user.get("picture", existing_user.get("picture")),
                    "google_id": google_user.get("id"),
                    # Google reports email_verified on its userinfo response.
                    # Store it explicitly so downstream branch decisions read a
                    # recorded fact instead of inferring mailbox control.
                    "google_email_verified": bool(google_user.get("verified_email",
                                                                 google_user.get("email_verified", False))),
                    "updated_at": datetime.now(timezone.utc).isoformat()
                }}
            )
        else:
            # Checkout-first model: Google sign-in must NOT create free accounts.
            # New Google users are bounced to pricing to subscribe first; their
            # account gets created by the Stripe webhook on first payment.
            logger.info("Google OAuth signup blocked (checkout-first)")
            return _unknown_google_redirect(
                frontend_url, redirect_after, email, google_user.get("name", "")
            )
        
        # Note: Google OAuth no longer creates accounts (checkout-first model) —
        # existing-account sign-in continues below.
        # Note: No longer adding Google OAuth user to Mailercloud trial list — trial model removed
        
        # Generate JWT token
        jwt_token = create_jwt_token(user_id, email)
        
        # Create session
        session_token = secrets.token_urlsafe(32)
        expires_at = datetime.now(timezone.utc) + timedelta(days=7)
        
        await db.user_sessions.update_one(
            {"user_id": user_id},
            {"$set": {
                "user_id": user_id,
                "session_token": session_token,
                "expires_at": expires_at.isoformat(),
                "created_at": datetime.now(timezone.utc).isoformat()
            }},
            upsert=True
        )
        
        # Security: Use a one-time authorization code instead of passing JWT in the URL.
        # The frontend exchanges this code for the JWT via POST /auth/session/exchange.
        auth_code = secrets.token_urlsafe(48)
        auth_code_expires = datetime.now(timezone.utc) + timedelta(minutes=2)
        
        await db.oauth_auth_codes.insert_one({
            "code": auth_code,
            "jwt_token": jwt_token,
            "user_id": user_id,
            "session_token": session_token,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": auth_code_expires.isoformat(),
        })
        
        # Set session cookie
        redirect_after = _safe_oauth_relative_redirect(redirect_after)
        response = RedirectResponse(url=f"{frontend_url}/auth/callback?code={auth_code}&redirect={urllib.parse.quote(redirect_after)}")
        response.set_cookie(
            key="session_token",
            value=session_token,
            httponly=True,
            secure=True,
            samesite="lax",
            max_age=7 * 24 * 3600,
            path="/"
        )
        
        logger.info(f"Google OAuth successful for user {user_id} ({email})")
        
        return response
        
    except httpx.RequestError as e:
        logger.error(f"HTTP error during Google OAuth: {e}")
        return RedirectResponse(url=f"{frontend_url}/login?error=network_error")
    except Exception as e:
        logger.error(f"Unexpected error during Google OAuth: {e}")
        return RedirectResponse(url=f"{frontend_url}/login?error=unexpected_error")


# ==================== WINGPOINT CONNECT FLOW ====================
#
# Simple account-linking flow (NOT full OAuth):
#   1. WingPoint redirects user to https://app.trustoffice.app/connect/wingpoint
#      with redirect_url, wp_ref, trust_name query params.
#   2. TrustOffice frontend checks login state.
#      - Logged in  -> show confirmation page.
#      - Not logged -> show login form, then confirmation page.
#   3. User clicks "Confirm Connection" -> frontend calls
#      POST /api/auth/connect/wingpoint/confirm with the JWT + wp_ref.
#   4. Backend validates the user, mints a short-lived connect_token (5 min)
#      signed with a shared secret, and returns it.
#   5. Frontend redirects back to WingPoint's redirect_url with
#      ?trustoffice_user_id=...&connect_token=...
#   6. WingPoint verifies the connect_token using the shared secret and
#      links the accounts. No email guessing required.

# Shared secret for signing connect_tokens. WingPoint can verify with the same secret.
# Prefer a dedicated CONNECT_TOKEN_SECRET, fall back to EXTERNAL_API_KEY, then JWT_SECRET.
def _resolve_connect_token_secret():
    """Resolve the mint secret via the fallback chain, tracking WHICH source won.

    Resolution is byte-identical to the historical inline chain (empty env
    values are skipped, JWT_SECRET is the last resort). The source name exists
    so drift is observable in logs (JOB-C-2026-12-01: the chain silently
    resolved to EXTERNAL_API_KEY and shadowed the shared verify key).
    """
    for _source in ("CONNECT_TOKEN_SECRET", "EXTERNAL_API_KEY", "TRUSTOFFICE_EXTERNAL_API_KEY"):
        _value = os.environ.get(_source)
        if _value:
            return _value, _source
    return JWT_SECRET, "JWT_SECRET"


CONNECT_TOKEN_SECRET, CONNECT_TOKEN_MINT_SOURCE = _resolve_connect_token_secret()
# One-time drift-detection log: WHICH chain source the mint secret resolved
# from + a sha256[:8] fingerprint prefix. Never the secret value.
logger.info(
    "connect_token_mint_source=%s secret_fp=%s",
    CONNECT_TOKEN_MINT_SOURCE,
    hashlib.sha256(CONNECT_TOKEN_SECRET.encode()).hexdigest()[:8] if CONNECT_TOKEN_SECRET else "none",
)
CONNECT_TOKEN_TTL_MINUTES = 5


class WingPointConnectConfirm(BaseModel):
    """Request body for POST /auth/connect/wingpoint/confirm"""
    wp_ref: Optional[str] = None
    trust_name: Optional[str] = None


@router.post("/auth/connect/wingpoint/confirm")
async def connect_wingpoint_confirm(
    body: WingPointConnectConfirm,
    user: dict = Depends(get_current_user),
):
    """
    Confirm a WingPoint connection for the authenticated user.

    Returns a short-lived connect_token (JWT, 5 min TTL) signed with the
    shared CONNECT_TOKEN_SECRET. WingPoint verifies this token server-side
    to confirm the TrustOffice user identity — no email guessing needed.

    Requires an active TrustOffice session (JWT in Authorization header or
    session cookie). Subscription state is NOT checked — this is an auth/
    account-linking flow, not app functionality.
    """
    user_id = user.get("user_id")
    email = user.get("email")
    if not user_id or not email:
        raise HTTPException(status_code=401, detail="Not authenticated")

    # Reject a second connection before WingPoint receives a connect token and
    # calls link-trust. The link-trust write boundary enforces this too.
    if body.wp_ref:
        existing_trust = await db.trusts.find_one(
            {"wingpoint_ref": body.wp_ref, "user_id": user_id},
            {"_id": 0, "trust_id": 1},
        )
        if existing_trust:
            raise HTTPException(
                status_code=409,
                detail="This trust is already connected to your TrustOffice account.",
            )

    # Mint a short-lived connect_token. WingPoint verifies the signature
    # using the shared secret (CONNECT_TOKEN_SECRET / EXTERNAL_API_KEY).
    now = datetime.now(timezone.utc)
    connect_payload = {
        "user_id": user_id,
        "email": email,
        "wp_ref": body.wp_ref,
        "trust_name": body.trust_name,
        "type": "wingpoint_connect",
        "iat": now,
        "exp": now + timedelta(minutes=CONNECT_TOKEN_TTL_MINUTES),
    }
    connect_token = jwt.encode(
        connect_payload,
        CONNECT_TOKEN_SECRET,
        algorithm=JWT_ALGORITHM,
    )

    # Persist wp_ref on the user doc so the WingPoint attribution survives
    # beyond the JWT. Without this, /auth/me can't detect WingPoint customers
    # who connected (the wp_ref was only in the connect_token JWT, never saved).
    if body.wp_ref:
        await db.users.update_one(
            {"user_id": user_id},
            {"$set": {"wp_ref": body.wp_ref}},
        )

    # Audit the connection confirmation
    await log_audit_event(
        user_id,
        "wingpoint_connect_confirmed",
        "user",
        user_id,
        {"wp_ref": body.wp_ref, "trust_name": body.trust_name},
    )

    logger.info(
        f"WingPoint connect confirmed for user {user_id} ({email}) "
        f"wp_ref={body.wp_ref}"
    )

    return {
        "trustoffice_user_id": user_id,
        "email": email,
        "connect_token": connect_token,
        "expires_in": CONNECT_TOKEN_TTL_MINUTES * 60,
    }
