"""
TrustOffice API - Main Server Entry Point
Reduced from ~7600 lines to ~350 lines through modular refactoring (95% reduction)

All business logic has been migrated to routers/:
- auth.py, trusts.py, entities.py, tasks.py, trust_units.py
- minutes.py, schedule_a.py, distributions.py, benevolence.py
- compensation.py, governance.py, subscriptions.py, exports.py
- preferences.py, email.py, background_jobs.py, categories.py
- beneficiaries.py, demo.py

This file contains only:
- FastAPI app configuration
- CORS middleware
- Subscription middleware (read-only enforcement)
- Router registration
- Database index creation
- Background task lifecycle
"""
from fastapi import FastAPI, Request, HTTPException as FastAPIHTTPException
from fastapi.staticfiles import StaticFiles
from fastapi.exceptions import RequestValidationError
from dotenv import load_dotenv
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse
from motor.motor_asyncio import AsyncIOMotorClient
import os
import logging
from datetime import datetime, timezone
from utils.tax_calendar_math import INCOME_TAX_DEADLINE_TYPES
from pathlib import Path
import jwt

ROOT_DIR = Path(__file__).parent
load_dotenv(ROOT_DIR / '.env')

# Import background tasks
from background_tasks import background_runner

# Import subscription state helper from dependencies
from dependencies import (
    get_subscription_state,
    READ_ONLY_ERROR_MESSAGE,
    READ_ONLY_ERROR_CODE,
    _extract_token,
    JWT_SECRET,
    JWT_ALGORITHM,
    touch_session,
    _toggle_institution,
    _toggle_trust_parties,
)
from routers.trust_admin_service import _user_has_tas_status_access

# Import all routers
from routers.distributions import router as distributions_router
from migrations.onboarding_fields import OnboardingMigration
from routers.governance import router as governance_router
from routers.meetings import router as meetings_router
from routers.clients import router as clients_router
from routers.health import router as health_router
from routers.deadlines import router as deadlines_router
from routers.beneficiary_reports import router as beneficiary_reports_router
from routers.educational import router as educational_router
from routers.exports_enhanced import router as exports_enhanced_router
from routers.minutes import router as minutes_router, ensure_minutes_asset_indexes
from routers.schedule_a import router as schedule_a_router
from routers.asset_resolution import router as asset_resolution_router
from routers.compensation import router as compensation_router
from routers.subscriptions import router as subscriptions_router
from routers.benevolence import router as benevolence_router
from routers.benevolence_policy import router as benevolence_policy_router
from routers.benevolence_policy import router as benevolence_policy_router, ensure_indexes as ensure_benevolence_policy_indexes
from routers.assistant_preferences import router as assistant_preferences_router
from services.class_member_indexes import ensure_class_member_indexes
from services.user_preferences import ensure_indexes as ensure_user_preferences_indexes
from routers.exports import router as exports_router
from routers.full_export import router as full_export_router
from routers.mcp_bridge import router as mcp_bridge_router
from routers.bridge import router as bridge_router
from routers.expenses import router as expenses_router
from routers.calendar import router as calendar_router
from routers.trust_units import router as trust_units_router
from routers.trusts import router as trusts_router
from routers.successor import router as successor_router
from routers.entities import router as entities_router
from routers.tasks import router as tasks_router
from routers.orgs import router as orgs_router
from routers.org_search import router as org_search_router
from routers.org_queue import router as org_queue_router
from routers.defense_summary import router as defense_summary_router
from routers.auth import router as auth_router
from routers.totp_2fa import router as totp_2fa_router
from routers.preferences import router as preferences_router
from routers.email import router as email_router
from routers.background_jobs import router as background_jobs_router
from routers.categories import router as categories_router
from routers.beneficiaries import router as beneficiaries_router
from routers.demo import router as demo_router
from routers.ai import router as ai_router
from routers.guided_minutes import router as guided_minutes_router
from routers.referrals import router as referrals_router
from routers.admin import router as admin_router
from routers.trust_admin_service import router as trust_admin_service_router
from routers.contact import router as contact_router
from routers.admin_api import router as admin_api_router
from routers.leads_service import router as leads_service_router
from routers.bland_webhook import router as bland_webhook_router
from routers.service_errors import router as service_errors_router
from routers.internal_agent import router as internal_agent_router
from routers.quarterly_scanner import router as quarterly_scanner_router
from routers.annual_scanner import router as annual_scanner_router
from routers.stats import router as stats_router
from routers.transactions import router as transactions_router
from routers.alerts import router as alerts_router
from routers.banking import router as banking_router
from routers.audit_defense import router as audit_defense_router
from routers.tax_calendar import router as tax_calendar_router
from routers.state_compliance import router as state_compliance_router
from routers.state_deep_knowledge import router as state_deep_knowledge_router
from routers.investments import router as investments_router
from routers.actions import router as actions_router
from action_layer import register_all as register_seed_actions
from routers.communications import router as communications_router
from routers.email_archive import router as email_archive_router, ensure_email_archive_indexes
from routers.email_minutes import router as email_minutes_router, ensure_email_minutes_indexes
from routers.vault import router as vault_router
from routers.risk_dashboard import router as risk_dashboard_router
from routers.binder import router as binder_router
from routers.external import router as external_router
from routers.wingpoint_connect import router as wingpoint_connect_router
from routers.external_trust_docs import router as external_trust_docs_router
from routers.courses import router as courses_router
from routers.leads import router as leads_router
from routers.client_notes import router as client_notes_router
from routers.knowledge import router as knowledge_router
from routers.messaging import router as messaging_router
from routers.notifications import router as notifications_router
from routers.assessments import router as assessments_router
from routers.chat import router as chat_router  # Trust Assistant
from routers.chat import public_config_router  # unauthenticated /api/config/public
from routers.attention import router as attention_router  # Needs-Attention scan
from routers.performance import router as performance_router
from routers.trust_doc_analysis import router as trust_doc_analysis_router
from routers.marketing_expenses import router as marketing_expenses_router
from routers.trust_parties import router as trust_parties_router
from routers.trust_admin_kits import router as trust_admin_kits_router
from routers.legal_facts import router as legal_facts_router

from routers.page_agent import router as page_agent_router  # Page Agent LLM proxy
from routers.analytics import router as analytics_router  # Analytics events + funnel
from routers.feedback import router as feedback_router  # User product feedback
from routers.support_tickets import router as support_tickets_router  # In-app support tickets
# Contact Memory — customer memory system + inbound email flow
from routers.contact_memory import router as contact_memory_router
# Knowledge Base Retrieval — read-only search source for support agents
from routers.knowledge_retrieval import router as knowledge_retrieval_router

# Error alerting: global exception handler + frontend error reporting endpoint
from error_alerting import ErrorReporter
from routers.error_reports import router as error_reports_router
# In-app error logging (MongoDB-backed, queryable via admin API)
from routers.error_log import router as error_log_router
from routers.error_log import admin_router as error_log_admin_router

# Cloud backup
from routers.cloud_backup import router as cloud_backup_router
from cloud_backup_scheduler import init_backup_scheduler, shutdown_backup_scheduler

# Records Repository (F1 Delta, 2026-09-12): account exit-summary + repository checkout
from routers.account_summary import router as account_summary_router
from routers.repository import router as repository_router

# Import security middleware
from security import (
    RateLimitMiddleware,
    RateLimitConfig,
    SecurityHeadersMiddleware,
    InputSanitizer
)

# MongoDB connection with pool configuration
mongo_url = os.environ['MONGO_URL']
client = AsyncIOMotorClient(
    mongo_url,
    maxPoolSize=20,
    minPoolSize=5,
    maxIdleTimeMS=30000,
    serverSelectionTimeoutMS=5000,
    connectTimeoutMS=5000,
)
db = client[os.environ['DB_NAME']]

# JWT Config
JWT_SECRET = os.environ.get('JWT_SECRET')
if not JWT_SECRET:
    raise RuntimeError("JWT_SECRET environment variable is required. Set it in Railway env vars.")
JWT_ALGORITHM = "HS256"

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Create the main app
app = FastAPI(title="TrustOffice API")

# ==================== 4XX REJECTION CAPTURE (Jeff directive 2026-09-19) ====================
# Dedicated handlers for HTTPException / RequestValidationError so server-side
# REJECTIONS (e.g. the minutes-template 422 that ran 38 days unnoticed) land in
# error_logs like 500s already do. Response bodies are unchanged — clients see
# the exact same {"detail": ...}. See http_4xx_capture.py.
from http_4xx_capture import install_4xx_capture
install_4xx_capture(app)

# ==================== GLOBAL EXCEPTION HANDLER ====================
# Catches ALL unhandled exceptions (500s), logs with full context, and sends a
# deduped Discord alert via error_alerting.report_error.
#
# IMPORTANT: HTTPException and RequestValidationError are FastAPI's built-in
# error responses (4xx with structured detail). They must NOT be swallowed by
# the global handler — otherwise legitimate 402/403/404/422 responses get
# converted to generic 500s, hiding the real error from the user.
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    """Catch all unhandled exceptions, alert Discord, and return a generic 500.

    HTTPException (FastAPI and Starlette) and RequestValidationError are
    re-raised so FastAPI's default handlers format them correctly with the
    original status code and detail.
    """
    # Let FastAPI/Starlette handle HTTP exceptions (404, 402, 403, 422, etc.)
    if isinstance(exc, (FastAPIHTTPException, StarletteHTTPException, RequestValidationError)):
        raise exc
    return await ErrorReporter.handle_uncaught(request, exc)

# ==================== SUBSCRIPTION MIDDLEWARE ====================

# Paths that don't require active subscription (full access - both read and write)
SUBSCRIPTION_EXEMPT_PATHS = {
    "/api/auth/register",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/session",
    "/api/auth/me",
    "/api/auth/forgot-password",
    "/api/auth/reset-password",
    "/api/auth/verify-reset-token",
    "/api/auth/connect/wingpoint/confirm",
    # 2FA: enrollment/status are account-security work; 2fa/login is part of
    # the login flow (user may not hold a paid session mid-login).
    "/api/auth/2fa/enroll",
    "/api/auth/2fa/verify",
    "/api/auth/2fa/disable",
    "/api/auth/2fa/status",
    "/api/auth/2fa/login",
    "/api/subscription",
    "/api/subscription/create-checkout",
    "/api/subscription/verify-payment",
    "/api/subscription/create-portal",
    "/api/subscription/cancel",
    "/api/subscription/reactivate",
    "/api/subscription/upgrade",
    "/api/stripe/webhook",
    "/api/categories",
# External partner API (auth via API key, not user session)
    "/api/external/provision-trustoffice",
    "/api/external/provision-trustoffice/resend",
    "/api/external/provision-trustoffice/status",
    "/api/external/trust-documents",
    "/api/external/trust-documents/health",
    # Course routes (public enrollment, landing page, curriculum — no subscription needed)
    "/api/courses/trustee-101/enroll",
    "/api/courses/trustee-101",
    "/api/courses/trustee-101/curriculum",
    # Assessment routes (public — no subscription needed)
    "/api/assessments/fiduciary-compliance/submit",
    # Frontend error reporting (auth-optional, no subscription needed)
    "/api/report-error",
    # In-app error logging (auth-optional, no subscription needed)
    "/api/error-log",
    # Facebook Lead Ads webhook (no auth — Facebook signs payloads)
    "/api/admin/leads/facebook-webhook",
    # Public marketing-activity logging (video watch / PDF download by email)
    "/api/admin/leads/activity",
    # Admin notification endpoints (admin-only, no subscription check needed)
    "/api/admin/notifications",
    "/api/admin/notifications/unread-count",
    "/api/admin/notifications/triage",
    "/api/admin/notifications/templates",
}

# HTTP methods that modify data (write operations)
WRITE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

# Paths that should allow write access even in read-only mode (subscription management)
WRITE_EXEMPT_PATHS = {
    "/api/subscription/create-checkout",
    "/api/subscription/verify-payment",
    "/api/subscription/create-portal",
    "/api/subscription/cancel",
    "/api/subscription/reactivate",
    "/api/subscription/upgrade",
    "/api/subscription/change-plan",
    "/api/stripe/webhook",
    "/api/auth/register",
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/session",
    "/api/auth/forgot-password",
    "/api/auth/reset-password",
    "/api/auth/connect/wingpoint/confirm",
    # WingPoint Connect Flow v2 — these run BEFORE a subscription exists
    # (the member has no account yet, or an account with no plan). They must
    # not be blocked by the paywall middleware.
    "/api/wingpoint-connect/resolve",
    "/api/wingpoint-connect/claim/request-code",
    "/api/wingpoint-connect/claim/verify",
    "/api/wingpoint-connect/signup",
    # 2FA login step is part of the login flow (write-exempt mid-login)
    "/api/auth/2fa/login",
    # Contact Memory — inbound email flow + interaction logging are write operations
    "/api/contact-memory/email-flow",
    "/api/contact-memory/interactions",
}

# Paths unpaid accounts can still READ (account/session + subscription state
# so the pricing/subscribe flow works). Everything else requires payment.
READ_EXEMPT_PATHS = {
    "/api/auth/me",
    "/api/auth/session",
    "/api/subscription",
    "/api/subscription/state",
    "/api/subscription/verify-payment",
    "/api/subscription/features",
}


async def _user_has_payment_history(user_id: str) -> bool:
    """True if this user ever had a real Stripe subscription or successful payment.

    Churned payers keep read-only access to their records (never hold customer
    data hostage); never-paid accounts get nothing. Cached per-request loop via
    lru would be wrong (subscription changes), but this is a single indexed query.
    """
    sub = await db.subscriptions.find_one(
        {"user_id": user_id, "stripe_subscription_id": {"$nin": [None, ""]}},
        {"_id": 1}
    )
    if sub:
        return True
    txn = await db.payment_transactions.find_one(
        {"user_id": user_id, "payment_status": {"$in": ["paid", "succeeded"]}},
        {"_id": 1}
    )
    return txn is not None


class SubscriptionMiddleware(BaseHTTPMiddleware):
    """
    Middleware to check subscription status for protected routes.
    
    Read-only mode behavior:
    - GET requests: Always allowed (users can view all their data)
    - POST/PUT/PATCH/DELETE requests: Blocked with 403 if subscription is inactive
    
    This ensures users can always access their data but cannot modify it without
    an active subscription.
    """
    
    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        method = request.method
        
        # Skip middleware for multipart upload endpoints — BaseHTTPMiddleware
        # buffers the entire request body, which breaks file uploads.
        # Auth on these endpoints is still enforced by the route's own Depends(get_current_user).
        if "/vault/upload" in path:
            return await call_next(request)
        
        # Skip subscription check for fully exempt paths or external API (auth via API key)
        if path in SUBSCRIPTION_EXEMPT_PATHS or path.startswith("/api/external/") or path.startswith("/api/admin/notifications/") or path.startswith("/api/admin/leads") or not path.startswith("/api/"):
            return await call_next(request)

        # MCP bridge: agent tokens carry their own subscription gate — the token
        # is only issued to subscribed users (checked at issuance), and its tools
        # are read-only. Agent traffic doesn't burn the user's read-only posture.
        if path.startswith("/api/mcp/"):
            return await call_next(request)

        # Agent Bridge admin endpoints are admin-JWT only and do not use the
        # paid-user subscription gate.
        if path.startswith("/api/bridge/admin/"):
            return await call_next(request)
        
        # Skip for OPTIONS requests (CORS preflight)
        if method == "OPTIONS":
            return await call_next(request)
        
        # Get auth token
        session_token = request.cookies.get("session_token")
        auth_header = request.headers.get("Authorization")
        token = None
        
        if auth_header and auth_header.startswith("Bearer "):
            token = auth_header.split(" ")[1]
        elif session_token:
            token = session_token
        
        # If no token, let the endpoint handle authentication
        if not token:
            return await call_next(request)
        
        # Decode token to get user_id
        try:
            payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
            user_id = payload.get("user_id")
            if not user_id:
                return await call_next(request)
        except jwt.InvalidTokenError:
            return await call_next(request)
        
        # Get subscription state
        state = await get_subscription_state(user_id)
        
        # Checkout-first model: never-paid accounts have NO product access.
        # GET requests are only allowed for session/account paths (READ_EXEMPT_PATHS),
        # active subscriptions (incl. gifts/forever-free/admin), and users who
        # previously paid (churned customers keep read access to their records).
        if method == "GET":
            if path in READ_EXEMPT_PATHS or state.is_active:
                return await call_next(request)
            if path == "/api/trust-admin-service/scheduling" and await _user_has_tas_status_access(user_id):
                # Only the current member's service status is exempt. The expired
                # base subscription still protects all other reads and every write.
                return await call_next(request)
            if await _user_has_payment_history(user_id):
                return await call_next(request)  # churned payer — read-only by design
            return JSONResponse(
                status_code=READ_ONLY_ERROR_CODE,
                content={
                    "detail": "An active subscription is required to access TrustOffice. Subscribe at /pricing to continue.",
                    "subscription_status": state.status,
                    "is_read_only": True,
                    "trial_days_remaining": state.trial_days_remaining
                },
                headers={"X-Subscription-Status": state.status}
            )
        
        # For write operations, check if subscription is active
        if method in WRITE_METHODS:
            # Skip check for write-exempt paths (subscription management, auth)
            if path in WRITE_EXEMPT_PATHS:
                return await call_next(request)
            
            # If subscription is inactive and user is in read-only mode, block write
            if state.is_read_only:
                return JSONResponse(
                    status_code=READ_ONLY_ERROR_CODE,
                    content={
                        "detail": READ_ONLY_ERROR_MESSAGE,
                        "subscription_status": state.status,
                        "is_read_only": True,
                        "trial_days_remaining": state.trial_days_remaining
                    },
                    headers={"X-Subscription-Status": state.status}
                )
        
        return await call_next(request)

class SessionHeartbeatMiddleware(BaseHTTPMiddleware):
    """Throttled session last_seen_at heartbeat for authenticated API requests.

    For requests carrying a valid access token, bump the corresponding
    user_sessions.last_seen_at (at most once per 5 min per jti) so the
    device/session manager shows accurate 'last active' times without writing to
    the DB on every request. Never inspects the body and never blocks requests.
    """

    async def dispatch(self, request: Request, call_next):
        # Only operate on /api/ routes; skip preflight + static.
        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)

        # Fire-and-forget: tracking failure must never break the request.
        try:
            token = _extract_token(request)
            if token:
                payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM], options={"verify_exp": False})
                jti = payload.get("jti")
                user_id = payload.get("user_id")
                if jti and user_id:
                    await touch_session(user_id, jti, request)
        except Exception:
            # Tracking is strictly best-effort.
            pass

        return await call_next(request)

# Import SSN intake-guard middleware (NOW-phase security package)
from security import SSNGuardMiddleware

# ==================== MIDDLEWARE & ROUTER REGISTRATION ====================
# NOTE: In FastAPI/Starlette, middleware is LIFO — the LAST added executes FIRST.
# CORS must be outermost (added last) so it handles preflight before other middleware.

# Security headers middleware (OWASP recommendations)
app.add_middleware(SecurityHeadersMiddleware)

# NOW-phase SSN intake guard: reject SSN-shaped JSON body input with HTTP 422
app.add_middleware(SSNGuardMiddleware)

# FEATURE 5 item 2: throttled session heartbeat (updates last_seen_at, never blocks)
app.add_middleware(SessionHeartbeatMiddleware)

# Rate limiting middleware
app.add_middleware(RateLimitMiddleware, config=RateLimitConfig())

# Subscription enforcement middleware
app.add_middleware(SubscriptionMiddleware)

# CORS middleware — added LAST so it executes FIRST (outermost)
# Security: CORS_ORIGINS must be set explicitly. Wildcard (*) is rejected.
cors_origins_str = os.environ.get('CORS_ORIGINS', '')
if not cors_origins_str or cors_origins_str.strip() == '*':
    raise RuntimeError(
        "CORS_ORIGINS environment variable is required for security. "
        "Set it to a comma-separated list of allowed origins (e.g., 'https://app.trustoffice.app'). "
        "Wildcard '*' is not allowed."
    )
CORS_ORIGINS = [origin.strip() for origin in cors_origins_str.split(',') if origin.strip()]
logger.info(f"CORS origins configured: {CORS_ORIGINS}")

app.add_middleware(
    CORSMiddleware,
    allow_credentials=True,
    allow_origins=CORS_ORIGINS,
    allow_methods=["*"],
    allow_headers=["*"],
    # Make non-standard auth response headers readable by JS cross-origin
    # (fetch/XHR can only see simple + explicitly-exposed headers).
    expose_headers=["X-2FA-Challenge-Token", "X-2FA-Required"],
)

# Register all routers
app.include_router(orgs_router, prefix="/api")
app.include_router(org_search_router, prefix="/api")
app.include_router(org_queue_router, prefix="/api")
app.include_router(defense_summary_router, prefix="/api")
app.include_router(auth_router, prefix="/api")
app.include_router(totp_2fa_router, prefix="/api")
app.include_router(quarterly_scanner_router, prefix="/api")
app.include_router(annual_scanner_router, prefix="/api")
app.include_router(actions_router, prefix="/api")
app.include_router(trusts_router, prefix="/api")
app.include_router(successor_router, prefix="/api")
app.include_router(entities_router, prefix="/api")
app.include_router(tasks_router, prefix="/api")
app.include_router(trust_units_router, prefix="/api")
app.include_router(minutes_router, prefix="/api")
app.include_router(schedule_a_router, prefix="/api")
app.include_router(asset_resolution_router, prefix="/api")
app.include_router(distributions_router, prefix="/api")
app.include_router(benevolence_router, prefix="/api")
app.include_router(benevolence_policy_router, prefix="/api")
app.include_router(assistant_preferences_router, prefix="/api")
app.include_router(compensation_router, prefix="/api")
app.include_router(governance_router, prefix="/api")
app.include_router(meetings_router, prefix="/api")
app.include_router(clients_router, prefix="/api")
app.include_router(health_router, prefix="/api")
app.include_router(deadlines_router, prefix="/api")
app.include_router(beneficiary_reports_router, prefix="/api")
app.include_router(educational_router, prefix="/api")
app.include_router(exports_enhanced_router, prefix="/api")
app.include_router(subscriptions_router, prefix="/api")
app.include_router(exports_router, prefix="/api")
app.include_router(full_export_router, prefix="/api")
app.include_router(mcp_bridge_router, prefix="/api")
app.include_router(bridge_router, prefix="/api")
app.include_router(expenses_router, prefix="/api")
app.include_router(calendar_router, prefix="/api")
app.include_router(preferences_router, prefix="/api")
app.include_router(email_router, prefix="/api")
app.include_router(background_jobs_router, prefix="/api")
app.include_router(categories_router, prefix="/api")
app.include_router(leads_service_router, prefix="/api")
app.include_router(bland_webhook_router, prefix="/api")
app.include_router(service_errors_router, prefix="/api")
from routers.people_service import router as people_service_router  # noqa: E402 (P2 people lane, same scoped key)
app.include_router(people_service_router, prefix="/api")
app.include_router(beneficiaries_router, prefix="/api")
app.include_router(demo_router, prefix="/api")
app.include_router(ai_router, prefix="/api")
app.include_router(guided_minutes_router, prefix="/api")
app.include_router(referrals_router, prefix="/api")
app.include_router(admin_router, prefix="/api")
app.include_router(trust_admin_service_router, prefix="/api")
app.include_router(contact_router, prefix="/api")
app.include_router(admin_api_router, prefix="/api")
# Internal agent API — separate auth namespace from customer-facing and admin-api routes
app.include_router(internal_agent_router, prefix="/api")
app.include_router(stats_router, prefix="/api")
app.include_router(transactions_router, prefix="/api")
app.include_router(alerts_router, prefix="/api")
app.include_router(banking_router, prefix="/api")
app.include_router(audit_defense_router, prefix="/api")
app.include_router(tax_calendar_router, prefix="/api")
app.include_router(state_compliance_router, prefix="/api")
app.include_router(state_deep_knowledge_router, prefix="/api")
app.include_router(investments_router, prefix="/api")
app.include_router(communications_router, prefix="/api")
app.include_router(email_archive_router, prefix="/api")
app.include_router(email_minutes_router, prefix="/api")
app.include_router(vault_router, prefix="/api")
app.include_router(risk_dashboard_router, prefix="/api")
app.include_router(binder_router, prefix="/api")
# External partner API — WingPoint provision endpoints (Emergent built)
app.include_router(external_router, prefix="/api")
# WingPoint Connect Flow v2 — scoped three-branch resolution at connect entry.
# Public (member-facing) but requires a valid WP connect context on every call.
app.include_router(wingpoint_connect_router, prefix="/api")
# External partner API — WingPoint document delivery (Kit built)
app.include_router(external_trust_docs_router)
# Course routes
app.include_router(courses_router, prefix="/api")
# Lead management (admin)
app.include_router(leads_router, prefix="/api")
from routes.leads_email import router as leads_email_router
app.include_router(leads_email_router, prefix="/api")
# Client conversation history & CRM notes (Kit / admin access)
app.include_router(client_notes_router, prefix="/api")
# Knowledge Base / Resource Hub
app.include_router(knowledge_router, prefix="/api")
# Admin notifications + triage + email templates
app.include_router(messaging_router, prefix="/api")
app.include_router(notifications_router, prefix="/api")
# Fiduciary assessment (public)
app.include_router(assessments_router, prefix="/api")
# Trust Assistant conversational AI
app.include_router(chat_router, prefix="/api")
app.include_router(public_config_router, prefix="/api")  # /api/config/public — no /ai prefix
# Needs-Attention deterministic trust health scan
app.include_router(attention_router, prefix="/api")
# Trust Document Intelligence — AI extraction from trust documents
app.include_router(trust_doc_analysis_router, prefix="/api")
# Marketing Expenses — categorized spend tracking for investor/stats dashboard
app.include_router(marketing_expenses_router, prefix="/api")
# Performance Dashboard — contractor/lead performance metrics
app.include_router(performance_router, prefix="/api")
# Trust Administration Kits — auto-gathered paperwork packets (vehicle retitle, bank, real estate, etc.)
app.include_router(trust_parties_router, prefix="/api")
app.include_router(trust_admin_kits_router, prefix="/api")
app.include_router(legal_facts_router, prefix="/api")

# Page Agent — authenticated LLM proxy for the onboarding Page Agent pilot
app.include_router(page_agent_router, prefix="/api")
# Frontend error reporting endpoint (POST /api/report-error)
app.include_router(error_reports_router, prefix="/api")
# In-app error logging (POST /api/error-log + GET /api/admin-api/error-log)
app.include_router(error_log_router, prefix="/api")
app.include_router(error_log_admin_router, prefix="/api")
# Contact Memory — customer memory system + inbound email flow
app.include_router(contact_memory_router, prefix="/api")
# Knowledge Base Retrieval — read-only search source for support agents
app.include_router(knowledge_retrieval_router, prefix="/api")
# Analytics — durable funnel event recording (purchase, activation, lead capture)
app.include_router(analytics_router, prefix="/api")
app.include_router(feedback_router, prefix="/api")
app.include_router(support_tickets_router, prefix="/api")
app.include_router(cloud_backup_router, prefix="/api")
# Records Repository checkouts + account exit-summary (F1 Delta, 2026-09-12)
app.include_router(repository_router, prefix="/api")
app.include_router(account_summary_router, prefix="/api")

# Serve static files (PDF checklists, etc.)
STATIC_DIR = Path(__file__).parent / "static"
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


# ==================== ROBOTS.TXT ====================
# Block all crawlers from the API host (api.trustoffice.app).
# Googlebot discovers form-action URLs in the marketing site's JS bundle and
# crawls them with GET; POST-only endpoints answer 405 and Search Console
# flags the host with "Blocked due to other 4xx issue" (GSC incident 2026-09-14:
# /api/assessments/fiduciary-compliance/submit).

@app.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(
        "User-agent: *\nDisallow: /\n",
        media_type="text/plain",
    )


# ==================== HEALTH CHECK ====================

@app.get("/health")
async def health_check():
    """Health check endpoint for monitoring and load balancers"""
    try:
        await db.command("ping")
        return {"status": "ok", "service": "trustoffice-api", "db": "connected"}
    except Exception as e:
        from fastapi.responses import JSONResponse
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "service": "trustoffice-api", "db": f"error: {str(e)[:100]}"}
        )


# ==================== LIFECYCLE EVENTS ====================

@app.on_event("startup")
async def startup_event():
    """Start background task runner and create indexes on app startup"""
    startup_errors = []

    # ---- Alert-webhook assertion (2026-10-23) ----------------------------
    # The leads pipeline monitor posts its RED alert to Discord. Both alert
    # webhook env vars were UNSET on the production service, so every RED
    # alert was silently discarded and the monitoring layer went dark for
    # weeks with no trace. Assert loudly at startup so this can never
    # happen unnoticed again: log at ERROR and surface it in the startup
    # error summary.
    try:
        from discord_service import missing_alert_webhook_env
        _missing_alert_env = missing_alert_webhook_env()
        if _missing_alert_env:
            logger.error(
                "ALERT WEBHOOK MISCONFIGURATION - the monitoring layer can go "
                f"dark silently. Missing env var(s): {', '.join(_missing_alert_env)}. "
                "Set them on the service (Railway: TrustOfficeApp-backend-v2) "
                "so RED pipeline alerts are delivered. A hard-coded fallback "
                "webhook is used in the meantime, but the env vars are the "
                "source of truth."
            )
            startup_errors.append(f"alert_webhooks_missing: {_missing_alert_env}")
        else:
            logger.info("Alert webhook configuration OK (both env vars set)")
    except Exception as e:
        logger.error(f"Failed to assert alert webhook configuration: {e}")
        startup_errors.append(f"alert_webhook_check: {e}")

    # Shared action layer: import seed actions so their @action decorators
    # run before the API serves any traffic (fail-soft: registry stays
    # empty rather than crashing the app if a seed module breaks).
    try:
        n_actions = register_seed_actions()
        logger.info(f"Action layer registered {n_actions} actions")
    except Exception as e:
        logger.error(f"Failed to register seed actions: {e}")
        startup_errors.append(f"action_layer: {e}")

    try:
        await background_runner.start()
        logger.info("Background task runner started successfully")
    except Exception as e:
        logger.error(f"Failed to start background runner: {e}")
        startup_errors.append(f"background_runner: {e}")

    # Start cloud backup scheduler
    try:
        init_backup_scheduler()
        logger.info("Cloud backup scheduler started successfully")
    except Exception as e:
        logger.error(f"Failed to start cloud backup scheduler: {e}")
        startup_errors.append(f"backup_scheduler: {e}")

    # Bland dispatch controller --- dormant unless BLAND_DISPATCH_ENABLED=true
    # AND BLAND_API_KEY is provisioned in Railway. No new env vars are set by
    # this deploy; the controller ships dormant and stays dormant until the key
    # exists and Jeff flips BLAND_FRESH_ENABLED / BLAND_AGED_ENABLED.
    try:
        from routers.bland_dispatcher import maybe_start_dispatcher
        await maybe_start_dispatcher()
    except Exception as e:  # noqa: BLE001 --- never crash startup
        logger.error(f"Bland dispatch controller failed to start: {e}")
        startup_errors.append(f"bland_dispatcher: {e}")
    
    # Create database indexes for performance
    try:
        # User-related indexes
        await db.users.create_index("email", unique=True)
        await db.users.create_index("user_id", unique=True)
        
        # Subscription indexes
        await db.subscriptions.create_index("user_id", unique=True)
        await db.subscriptions.create_index("stripe_customer_id", sparse=True)
        
        # Trust indexes
        await ensure_minutes_asset_indexes(db)
        await db.trusts.create_index("user_id")
        await db.trusts.create_index("trust_id", unique=True)
        await db.trust_unit_certificates.create_index(
            [("trust_id", 1), ("user_id", 1), ("certificate_number", 1)], unique=True
        )
        await db.trust_unit_counters.create_index(
            [("trust_id", 1), ("user_id", 1)], unique=True
        )
        # Partial unique index on wingpoint_ref — only string values participate
        # so older trusts without a wingpoint_ref don't collide on null.
        await db.trusts.create_index(
            "wingpoint_ref",
            unique=True,
            partialFilterExpression={"wingpoint_ref": {"$type": "string"}}
        )
        
        # Entity indexes
        await db.entities.create_index([("trust_id", 1), ("user_id", 1)])
        await db.entities.create_index("entity_id", unique=True)
        
        # Governance tasks indexes
        await db.governance_tasks.create_index([("trust_id", 1), ("user_id", 1)])
        await db.governance_tasks.create_index([("user_id", 1), ("due_date", 1)])
        await db.governance_tasks.create_index("task_id", unique=True)
        
        # Minutes indexes
        await db.minutes_records.create_index([("trust_id", 1), ("user_id", 1)])
        await db.minutes_records.create_index([("user_id", 1), ("meeting_date", -1)])
        await db.minutes_records.create_index("minutes_id", unique=True)
        await db.minutes_records.create_index([("user_id", 1), ("status", 1)])  # For drafts filtering
        # Per-asset resolutions (Phase 1, 2026-12-08): one row per printed
        # version; executed rows are append-only. Acknowledgment/seal metadata
        # is deliberately absent per the owner override (msg 1580041853380730961).
        await db.resolution_executions.create_index("resolution_id", unique=True)
        await db.resolution_executions.create_index([("item_id", 1), ("created_at", -1)])
        await db.resolution_executions.create_index([("item_id", 1), ("state", 1)])

        # One compliance record per trust+state. Without this, the read path and
        # the document logger could each create a row for the same trust (they
        # did: find-then-insert races), and every deadline read then depended on
        # which row MongoDB returned first — a generated notice visible in one
        # row's documents_log and invisible in the other. Both writers now upsert
        # on this key, so the index is what makes "one row" a guarantee.
        try:
            await db.trust_state_compliance.create_index(
                [("trust_id", 1), ("state_code", 1)], unique=True
            )
        except Exception as e:  # noqa: BLE001
            # Pre-existing duplicate rows block a unique index. Report loudly and
            # keep booting: the upsert still converges on one row for new writes,
            # and this must not take down every index created after it.
            logger.error(
                "trust_state_compliance unique index NOT created "
                "(duplicate rows likely present — dedupe, then restart): %s", e
            )
            startup_errors.append(f"trust_state_compliance unique index: {e}")

        await db.trust_legal_facts.create_index([("trust_id", 1), ("field_key", 1)])
        await db.trust_legal_facts.create_index("fact_id", unique=True)

        
        # Distribution indexes
        await db.distribution_records.create_index([("trust_id", 1), ("user_id", 1)])
        await db.distribution_records.create_index([("user_id", 1), ("date", -1)])
        await db.distribution_records.create_index("distribution_id", unique=True)
        
        # Health score snapshots indexes
        await db.health_score_snapshots.create_index([("trust_id", 1), ("calculated_at", -1)])
        await db.health_score_snapshots.create_index("snapshot_id", unique=True)
        
        # Dismissed insights indexes
        await db.dismissed_insights.create_index([("trust_id", 1), ("user_id", 1)])
        await db.dismissed_insights.create_index([("trust_id", 1), ("criterion_name", 1)], unique=True)
        
        # Session indexes. session_token is only present on Google-OAuth cookie
        # sessions (auth.py Google flow); the JWT path keys sessions on
        # (user_id, jti) and has no session_token field, which a plain unique
        # index treats as null -> duplicate-key failure on EVERY deploy start
        # (caught 2026-10-01). Partial index: only real token strings compete.
        await db.user_sessions.create_index(
            "session_token",
            unique=True,
            partialFilterExpression={"session_token": {"$type": "string"}},
        )
        await db.user_sessions.create_index("user_id")
        
        # Password reset with TTL (auto-expire after 2 hours)
        await db.password_resets.create_index("token", unique=True)
        await db.password_resets.create_index("user_id", unique=True)

        # WingPoint Connect Flow v2 — account-claim verification codes.
        # One live code per email (the doc is replaced on each request).
        await db.wingpoint_connect_codes.create_index("email", unique=True)
        # Connect-flow rate-limit buckets (fixed-window counters).
        await db.wingpoint_connect_rate_limits.create_index("bucket", unique=True)
        
        # Audit logs
        await db.audit_logs.create_index([("user_id", 1), ("timestamp", -1)])
        await db.audit_logs.create_index("audit_id", unique=True)

        # Agent Bridge indexes
        await db.agent_tokens.create_index("token_hash", unique=True)
        await db.agent_tokens.create_index("token_id", unique=True)
        await db.agent_tokens.create_index([("customer_id", 1), ("status", 1)])
        await db.agent_tokens.create_index([("user_id", 1), ("status", 1)])
        await db.agent_tokens.create_index("expires_at")
        await db.bridge_audit.create_index("seq", unique=True)
        await db.bridge_audit.create_index([("token_id", 1), ("seq", -1)])
        await db.bridge_audit.create_index([("customer_id", 1), ("seq", -1)])
        await db.bridge_audit.create_index("entry_hash")
        # Agent MCP audit log (same hash-chain structure)
        await db.agent_audit_log.create_index("seq", unique=True)
        await db.agent_audit_log.create_index([("token_id", 1), ("seq", -1)])
        await db.agent_audit_log.create_index([("user_id", 1), ("seq", -1)])
        await db.agent_audit_log.create_index("entry_hash")

        # One-time successor access links (MongoDB removes them after expiry)
        await db.successor_access.create_index("token_hash", unique=True)
        await db.successor_access.create_index("expires_at", expireAfterSeconds=0)
        # Access-code method: hashed-code lookup + revocation queries (kind/code_hash)
        await db.successor_access.create_index([("kind", 1), ("code_hash", 1)])
        await db.successor_access.create_index([("trust_id", 1), ("kind", 1), ("revoked_at", 1)])
        # Death-certificate review queue
        await db.successor_claims.create_index("claim_id", unique=True)
        await db.successor_claims.create_index([("status", 1), ("submitted_at", 1)])
        
        # Referral indexes
        await db.referral_codes.create_index("user_id", unique=True)
        await db.referral_codes.create_index("code", unique=True)
        await db.referral_tracking.create_index("referrer_user_id")
        await db.referral_tracking.create_index("referee_user_id", unique=True)

        # Referral credits ledger
        await db.referral_credits.create_index("credit_id", unique=True)
        await db.referral_credits.create_index("user_id")
        await db.referral_credits.create_index([("user_id", 1), ("status", 1)])
        await db.referral_credits.create_index("source_referral_id", unique=True)

        # Cloud backup connections
        await db.cloud_backup_connections.create_index([("user_id", 1), ("provider", 1)], unique=True)
        await db.cloud_backup_connections.create_index("is_active")

        # Vault backup tracking
        await db.vault_documents.create_index([("user_id", 1), ("last_backup_at", 1)])
        await db.referral_credits.create_index([("status", 1), ("expires_at", 1)])
        
        # OAuth auth codes (one-time use, short-lived)
        await db.oauth_auth_codes.create_index("code", unique=True)
        await db.oauth_auth_codes.create_index("expires_at", expireAfterSeconds=0)  # Auto-delete expired
        
        # JWT revocation indexes (auto-cleanup via TTL)
        await db.jwt_revocations.create_index("jti")
        await db.jwt_revocations.create_index("user_id")
        await db.jwt_revocations.create_index("expires_at", expireAfterSeconds=0)  # Auto-delete expired revocations

        # Refresh tokens (session-hardening): opaque tokens, SHA-256 hashed
        await db.refresh_tokens.create_index("token_hash", unique=True)
        await db.refresh_tokens.create_index("user_id")
        await db.refresh_tokens.create_index("expires_at", expireAfterSeconds=0)  # Auto-delete expired
        
        # Admin audit log with TTL (90 days)
        await db.admin_audit_log.create_index([("user_id", 1), ("timestamp", -1)])
        await db.admin_audit_log.create_index("timestamp", expireAfterSeconds=7776000)  # 90 days
        
        # AI usage tracking indexes (for cost protection)
        await db.ai_usage_tracking.create_index([("user_id", 1), ("endpoint", 1), ("date", 1)], unique=True)
        await db.ai_usage_tracking.create_index("date")  # For monthly aggregation queries

        # External API indexes (WingPoint integration)
        await db.external_provisions.create_index("wingpoint_ref", unique=True)
        await db.external_provisions.create_index("user_id")
        # Older records may predate idempotency tracking and have a missing or
        # null idem_key. A plain unique index treats all of those as the same
        # value and fails startup with E11000. Only real string keys participate
        # in uniqueness; current provisioning writes always provide one.
        await db.external_provisions.create_index(
            "idem_key",
            name="idem_key_1",
            unique=True,
            partialFilterExpression={"idem_key": {"$type": "string"}},
        )
        await db.external_provisions.create_index("email")
        await db.external_api_audit.create_index([("partner_id", 1), ("timestamp", 1)])
        await db.external_api_audit.create_index("timestamp", expireAfterSeconds=7776000)  # 90 days TTL
        await db.partner_api_keys.create_index("api_key")
        
        # AI suggestion cache indexes (1hr TTL)
        await db.ai_suggestion_cache.create_index([("user_id", 1), ("trust_id", 1)], unique=True)
        await db.ai_suggestion_cache.create_index("cached_at")  # For cache expiry queries
        
        # Admin user index
        await db.users.create_index("is_admin", sparse=True)
        
        # Chat conversation indexes (Trust Assistant)
        await db.chat_conversations.create_index([("user_id", 1), ("updated_at", -1)])
        await db.chat_conversations.create_index("conversation_id", unique=True)
        await db.chat_conversations.create_index("updated_at", expireAfterSeconds=15552000)  # 180 days TTL
        
        # Transaction ledger indexes
        await db.transactions.create_index([("trust_id", 1), ("user_id", 1), ("date", -1)])
        await db.transactions.create_index([("entity_id", 1), ("user_id", 1)])
        await db.transactions.create_index("transaction_id", unique=True)
        await db.transaction_audit_log.create_index("transaction_id")
        await db.transaction_audit_log.create_index("audit_id", unique=True)
        
        # Separation alerts indexes
        await db.separation_alerts.create_index([("trust_id", 1), ("user_id", 1), ("status", 1)])
        await db.separation_alerts.create_index([("transaction_id", 1), ("alert_type", 1)])
        await db.separation_alerts.create_index("alert_id", unique=True)
        await db.alert_audit_log.create_index("alert_id")
        await db.alert_audit_log.create_index("audit_id", unique=True)
        # Course leads index (unique email)
        await db.course_leads.create_index("email", unique=True)
        
        # Lead management indexes
        await db.leads.create_index("email", unique=True)
        await db.leads.create_index([("stage", 1), ("created_at", -1)])
        await db.leads.create_index("source")
        await db.leads.create_index("lead_id", unique=True)
        await db.lead_activities.create_index([("lead_id", 1), ("created_at", -1)])
        await db.lead_activities.create_index("activity_id", unique=True)
        
        # Notification indexes (admin notification feed)
        await db.notifications.create_index("notification_id", unique=True)
        await db.notifications.create_index([("read", 1), ("created_at", -1)])
        await db.notifications.create_index("created_at", expireAfterSeconds=2592000)  # 30-day TTL
        
        # Lead triage query indexes
        await db.leads.create_index([("booked_call", 1), ("stage", 1), ("booked_call_at", -1)])
        await db.leads.create_index([("stage", 1), ("updated_at", -1), ("score", -1)])
        await db.leads.create_index([("score", -1), ("stage", 1)])
        await db.leads.create_index([("stage", 1), ("updated_at", -1)])
        
        # Lead email template indexes
        await db.lead_email_templates.create_index("template_id", unique=True)
        
        # Client notes indexes (conversation history & CRM)
        await db.client_notes.create_index("note_id", unique=True)
        await db.client_notes.create_index("client_email")
        await db.client_notes.create_index("client_user_id", sparse=True)
        await db.client_notes.create_index([("client_email", 1), ("created_at", -1)])
        await db.client_notes.create_index([("resolution_status", 1), ("created_at", -1)])
        await db.client_notes.create_index([("note_type", 1), ("created_at", -1)])
        await db.client_notes.create_index([("severity", 1), ("created_at", -1)])
        await db.client_notes.create_index("email_thread_id", sparse=True)
        await db.client_notes.create_index("agent")
        await db.client_notes.create_index("tags")
        
        # Class beneficiary indexes
        await db.class_beneficiaries.create_index([("trust_id", 1), ("user_id", 1)])
        await db.class_beneficiaries.create_index("class_beneficiary_id", unique=True)

        # Class member indexes (named class members — 2026-10-07 council design:
        # collection had ZERO indexes — multi-tenant collection scans on every
        # roster read). Single shared definition (explicit names, idempotent)
        # also used by scripts/migrate_class_member_shares.py so deploy-time
        # and migration-time indexes can never drift apart.
        await ensure_class_member_indexes(db)
        
        # Personal vendor index for separation alerts
        await db.personal_vendors.create_index("user_id")
        
        # Expenses indexes
        await db.expenses.create_index([("trust_id", 1), ("user_id", 1), ("date", -1)])
        await db.expenses.create_index("expense_id", unique=True)
        
        # Trust document analysis indexes (Trust Document Intelligence)
        await db.trust_document_analysis.create_index([("trust_id", 1), ("status", 1)])
        await db.trust_document_analysis.create_index("analysis_id", unique=True)
        await db.trust_document_analysis.create_index([("trust_id", 1), ("created_at", -1)])
        await db.trust_document_analysis.create_index("vault_document_id")

        # Action execution ledger indexes (idempotency + replay protection)
        await db.action_executions.create_index("execution_id", unique=True)
        await db.action_executions.create_index("idempotency_key", unique=True)
        await db.action_executions.create_index([("conversation_id", 1), ("action_type", 1)])
        await db.action_executions.create_index([("trust_id", 1), ("user_id", 1), ("created_at", -1)])

        # Fiduciary assessment indexes
        await db.fiduciary_assessments.create_index("email")
        await db.fiduciary_assessments.create_index("assessment_id", unique=True)
        await db.fiduciary_assessments.create_index([("lead_id", 1), ("created_at", -1)])
        
        # Webhook event idempotency index (prevents duplicate event processing)
        await db.webhook_events.create_index("event_id", unique=True)
        
        # Trust Admin Kits indexes
        await db.trust_admin_kits.create_index("kit_id", unique=True)
        await db.trust_admin_kits.create_index([("user_id", 1), ("trust_id", 1)])
        await db.trust_admin_kits.create_index([("user_id", 1), ("created_at", -1)])

        # Org skeleton indexes (M1) — gated on TOGGLE_INSTITUTION
        if _toggle_institution():
            await db.orgs.create_index("owner_user_id")
            await db.org_members.create_index([("org_id", 1), ("status", 1)])
            await db.org_members.create_index("email")
            await db.trust_grants.create_index([("trust_id", 1), ("status", 1)])
            await db.trust_grants.create_index([("org_id", 1), ("member_id", 1)])
        
        # Trust-party indexes (M2) — gated on TOGGLE_TRUST_PARTIES
        if _toggle_trust_parties():
            await db.trust_parties.create_index([("trust_id", 1), ("party_type", 1)])
            await db.trust_parties.create_index("email")
            await db.party_grants.create_index([("trust_id", 1), ("status", 1)])
            await db.party_grants.create_index("party_id")
            await db.party_audit.create_index([("trust_id", 1), ("at", -1)])
        
        # Bank accounts indexes
        await db.bank_accounts.create_index([("trust_id", 1), ("user_id", 1)])
        await db.bank_accounts.create_index([("entity_id", 1), ("user_id", 1)])
        
        # Bank statements indexes
        await db.bank_statements.create_index("statement_id", unique=True)
        await db.bank_statements.create_index([("trust_id", 1), ("user_id", 1)])
        await db.bank_statements.create_index([("account_id", 1), ("statement_period_end", -1)])
        await db.bank_statements.create_index("vault_document_id")

        # Messaging indexes
        await db.conversations.create_index([("participants", 1), ("updated_at", -1)])
        await db.conversations.create_index("conversation_id", unique=True)
        await db.messages.create_index([("conversation_id", 1), ("created_at", -1)])
        await db.messages.create_index("message_id", unique=True)
        await db.messages.create_index([("conversation_id", 1), ("read_by", 1)])

        # Error logs indexes (in-app error reporting)
        await db.error_logs.create_index("error_id", unique=True)
        await db.error_logs.create_index([("timestamp", -1)])
        await db.error_logs.create_index("resolved")
        await db.error_logs.create_index("user_id", sparse=True)
        await db.error_logs.create_index([("error_type", 1), ("timestamp", -1)])

        # Marketing expenses indexes (investor/stats dashboard)
        await db.marketing_expenses.create_index("expense_id", unique=True)
        await db.marketing_expenses.create_index("category")
        await db.marketing_expenses.create_index("expense_date")
        
        # Benevolence policy indexes (policy container + versioning)
        await ensure_benevolence_policy_indexes()
        
        # Email archive indexes (BCC capture feature)
        await ensure_email_archive_indexes()
        
        # Email→minutes capture indexes (slug lookup + MessageId dedup)
        await ensure_email_minutes_indexes()

        # Internal agent indexes
        await db.agent_activity.create_index([("customer_id", 1), ("ts", -1)])
        await db.agent_activity.create_index("activity_id", unique=True)
        await db.agent_activity.create_index("run_id")
        await db.agent_communications.create_index([("customer_id", 1), ("ts", -1)])
        await db.agent_communications.create_index("communication_id", unique=True)
        await db.agent_communications.create_index("run_id")

        # Org activity feed indexes (item 5: org console activity panel)
        await db.org_activity.create_index([("org_id", 1), ("created_at", -1)])
        await db.org_activity.create_index([("trust_id", 1), ("created_at", -1)])

        # Member preference file indexes (chat customization): one doc per
        # user on ta_preferences — the unique user_id index is the
        # serialization boundary for the race-safe cap path in
        # add_preference (guarded insert + DuplicateKeyError retry).
        await ensure_user_preferences_indexes()

        logger.info("Database indexes created/verified successfully")
        
        # Ensure primary admin account exists
        await ensure_primary_admin()
        
        # Backfill [Jeff doctrine 2026-10-16]: pre-existing WingPoint-sourced trusts get
        # benevolence_enabled + 508 tax status + their income-tax calendar entries purged,
        # matching what new provisions now receive at creation. Idempotent — no-ops after first run.
        try:
            _wp = {"source": "wingpoint", "benevolence_doctrine_applied": {"$ne": True}}
            updated = 0
            async for t in db.trusts.find(_wp, {"trust_id": 1}):
                await db.trusts.update_one(
                    {"trust_id": t["trust_id"]},
                    {"$set": {"benevolence_enabled": True, "tax_status": "508",
                              "benevolence_doctrine_applied": True,
                              "updated_at": datetime.now(timezone.utc).isoformat()}},
                )
                await db.tax_calendar.delete_many({
                    "trust_id": t["trust_id"],
                    "deadline_type": {"$in": sorted(INCOME_TAX_DEADLINE_TYPES)},
                })
                updated += 1
            if updated:
                logger.info(f"WingPoint doctrine backfill: {updated} trusts set to benevolence+508")
        except Exception as e:
            logger.error(f"WingPoint doctrine backfill failed (non-fatal): {e}")

        # Migrate onboarding state: rename old fields to new fields
        try:
            migrator = OnboardingMigration()
            migrated = await migrator.migrate_onboarding_fields()
            if migrated > 0:
                logger.info(f"Migrated {migrated} onboarding records to new field names")
        except Exception as e:
            logger.warning(f"Onboarding migration failed (non-fatal): {e}")
        
    except Exception as e:
        logger.error(f"Failed to create indexes: {e}")
        startup_errors.append(f"indexes: {e}")
    
    if startup_errors:
        logger.warning(f"App started with {len(startup_errors)} errors: {startup_errors}")

    # ===== Records Repository wiring (F1 Delta, 2026-09-12) =====
    # Explicit one-time backfill: stamp status="active" on legacy trusts that
    # predate the dissolve model (no per-read collection-scan defaults).
    try:
        from services.trust_archive import backfill_trust_status, apply_archive_guard
        await backfill_trust_status()
        apply_archive_guard(app)
    except Exception as e:
        logger.error(f"Failed to wire Records Repository archive state: {e}")
        startup_errors.append(f"trust_archive: {e}")


async def ensure_primary_admin():
    """Ensure the primary admin account (contact@trustoffice.app) exists.
    
    Security: ADMIN_DEFAULT_PASSWORD is required. If not set, the admin account
    will not be created — this prevents hardcoded credentials in source code.
    The password must be rotated periodically and should match a strong generated value.
    """
    import uuid
    import bcrypt
    from datetime import datetime, timezone

    primary_admin_email = "contact@trustoffice.app"
    default_password = os.environ.get('ADMIN_DEFAULT_PASSWORD')
    if not default_password:
        logger.error("ADMIN_DEFAULT_PASSWORD not set — admin account creation skipped. Set ADMIN_DEFAULT_PASSWORD in Railway env vars.")
        return
    
    if len(default_password) < 12:
        logger.error("ADMIN_DEFAULT_PASSWORD too short (minimum 12 characters) — admin account creation skipped for security.")
        return
    
    existing = await db.users.find_one({"email": primary_admin_email}, {"_id": 0})
    
    if existing:
        # Ensure admin flag is set and password exists
        updates = {}
        if not existing.get("is_admin"):
            updates["is_admin"] = True
        if not existing.get("password_hash"):
            updates["password_hash"] = bcrypt.hashpw(default_password.encode(), bcrypt.gensalt()).decode()
        
        if updates:
            await db.users.update_one(
                {"email": primary_admin_email},
                {"$set": updates}
            )
            logger.info(f"Updated {primary_admin_email} with admin status and/or password")
    else:
        # Create admin account with password
        now = datetime.now(timezone.utc)
        user_id = f"user_{uuid.uuid4().hex[:12]}"
        
        await db.users.insert_one({
            "user_id": user_id,
            "email": primary_admin_email,
            "name": "TrustOffice Admin",
            "password_hash": bcrypt.hashpw(default_password.encode(), bcrypt.gensalt()).decode(),
            "is_admin": True,
            "created_at": now.isoformat()
        })
        
        # Create forever_free subscription
        await db.subscriptions.insert_one({
            "subscription_id": f"sub_{uuid.uuid4().hex[:12]}",
            "user_id": user_id,
            "plan_type": "forever_free",
            "status": "active",
            "created_at": now.isoformat(),
            "updated_at": now.isoformat()
        })
        
        # Initialize onboarding (mark as complete for admin)
        await db.user_onboarding.insert_one({
            "user_id": user_id,
                    "formation_date_added": True,
                    "ein_entered": True,
                    "trust_doc_uploaded": True,
                    "ein_doc_uploaded": True,
                    "beneficiaries_added": True,
                    "assets_added": True,
                    "minutes_generated": True,
                    "calendar_set": True,
            "checklist_dismissed": True,
            "created_at": now.isoformat(),
            "updated_at": now.isoformat()
        })
        
        logger.info(f"Created primary admin account: {primary_admin_email}")


@app.on_event("shutdown")
async def shutdown_db_client():
    """Stop background tasks and close database connection"""
    try:
        from routers.bland_dispatcher import stop_dispatcher
        await stop_dispatcher()
    except Exception:  # noqa: BLE001
        logger.exception("Bland dispatch controller shutdown failed")
    await background_runner.stop()
    shutdown_backup_scheduler()
    client.close()
