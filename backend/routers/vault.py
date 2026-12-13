# Vault router — trust document organization, reference tracking, and file upload
# File uploads stored as BSON binary in vault_documents (max 16MB per file)
from fastapi import APIRouter, HTTPException, Depends, UploadFile, File, Form, Query, Request
from fastapi.responses import Response
from datetime import datetime, timezone
from typing import Optional, List
import re
import uuid
import base64
import logging
from urllib.parse import quote

from pydantic import BaseModel, field_validator

from database import db
from dependencies import get_current_user, require_write_access
from routers.compensation import auto_update_onboarding
from utils.audit import log_audit_event
from services.security_events import record_security_event, check_security_alert
from utils.stepup_2fa import require_2fa_stepup
from models import BulkDeleteRequest

# Typed confirmation required by DELETE /vault/documents/bulk (frontend types
# exactly this phrase — see CancelFlowModal DELETE_PHRASE).
BULK_DELETE_CONFIRM_PHRASE = "DELETE"

logger = logging.getLogger(__name__)
router = APIRouter(tags=["vault"])

DOC_CATEGORIES = {
    "trust_instrument": "Trust Instrument / Governing Document",
    "amendment": "Trust Amendment / Restatement",
    "schedule_a": "Schedule A (Assets)",
    "minutes": "Minutes of Meetings",
    "tax_return": "Tax Return (Form 1041)",
    "k1": "Schedule K-1",
    "ein_letter": "EIN Confirmation Letter (CP575)",
    "irs_determination": "IRS Determination Letter (501(c)(3) Approval)",
    "financial_statement": "Financial Statement / Accounting",
    "appraisal": "Asset Appraisal / Valuation",
    "notice": "Beneficiary Notice / Communication",
    "insurance": "Insurance Policy / Rider",
    "deed": "Deed / Property Document",
    "asset_transfer": "Asset Transfer / Assignment",
    "bank_statement": "Bank / Investment Statement",
    "legal_opinion": "Legal Opinion / Attorney Letter",
    "court_order": "Court Order / Judgment",
    "other": "Other",
}

STORAGE_PROVIDERS = ["google_drive", "dropbox", "onedrive", "local_server", "cloud_url", "physical"]

ALLOWED_MIME_TYPES = {
    "application/pdf": "pdf",
    "image/jpeg": "jpg",
    "image/png": "png",
    "image/gif": "gif",
    "image/webp": "webp",
    "application/msword": "doc",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "application/vnd.ms-excel": "xls",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": "xlsx",
    "text/plain": "txt",
    "image/tiff": "tiff",
}

MAX_FILE_SIZE = 16 * 1024 * 1024  # 16MB BSON limit (what we can STORE)
UPLOAD_ACCEPT_LIMIT = 100 * 1024 * 1024  # accept uploads up to 100MB — we compress down before storing


def deep_compress_pdf(file_content: bytes, quality: int = 60, dpi_target: int = 100) -> bytes:
    """
    Deep-compress a PDF by recompressing embedded images (PyMuPDF rewrite_images).
    Handles scanned/image-heavy PDFs that the cheap garbage-collect pass can't shrink.
    Returns the (possibly unchanged) bytes — never raises.
    """
    try:
        import pymupdf
        doc = pymupdf.open(stream=file_content, filetype="pdf")
        doc.rewrite_images(dpi_threshold=120, dpi_target=dpi_target, quality=quality)
        out = doc.tobytes(garbage=4, deflate=True, clean=True)
        doc.close()
        return out
    except Exception as e:
        logger.warning(f"Deep PDF compression failed (proceeding with previous bytes): {e}")
        return file_content


def compress_pdf(file_content: bytes) -> tuple[bytes, bool]:
    """
    Compress a PDF using PyMuPDF.
    Returns (compressed_bytes, was_compressed).
    Only compresses if the result is smaller than the original.
    """
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(stream=file_content, filetype="pdf")

        # Apply optimizations: garbage collect, deflate, clean
        compressed = doc.tobytes(
            garbage=4,        # Full garbage collection
            deflate=True,      # Compress streams
            clean=True         # Clean unused objects
        )
        doc.close()

        # Only use compressed version if it's actually smaller
        if len(compressed) < len(file_content):
            logger.info(
                f"PDF compressed: {len(file_content) / (1024*1024):.1f}MB -> {len(compressed) / (1024*1024):.1f}MB"
            )
            return compressed, True
        return file_content, False
    except Exception as e:
        logger.warning(f"PDF compression failed (proceeding with original): {e}")
        return file_content, False


# --- Pydantic models for request validation ---


class DocumentCreate(BaseModel):
    """Validated payload for adding a document reference to the vault."""
    title: str
    category: str = "other"
    date: Optional[str] = None
    description: Optional[str] = None
    storage_provider: str = "google_drive"
    storage_url: Optional[str] = None
    storage_path: Optional[str] = None
    file_name: Optional[str] = None
    file_size: Optional[str] = None
    tags: List[str] = []
    expiration_date: Optional[str] = None
    needs_renewal: bool = False

    @field_validator("storage_provider")
    @classmethod
    def validate_storage_provider(cls, v: str) -> str:
        if v not in STORAGE_PROVIDERS:
            raise ValueError(f"Invalid storage provider. Must be one of: {', '.join(STORAGE_PROVIDERS)}")
        return v

    @field_validator("storage_url")
    @classmethod
    def validate_storage_url(cls, v: Optional[str]) -> Optional[str]:
        if v and not v.startswith("https://"):
            raise ValueError("storage_url must start with 'https://'")
        return v

    @field_validator("category")
    @classmethod
    def validate_category(cls, v: str) -> str:
        if v not in DOC_CATEGORIES:
            raise ValueError(f"Invalid category. Must be one of: {', '.join(DOC_CATEGORIES.keys())}")
        return v


class DocumentUpdate(BaseModel):
    """Validated payload for updating a vault document record. Only allowlisted fields are accepted."""
    title: Optional[str] = None
    category: Optional[str] = None
    date: Optional[str] = None
    description: Optional[str] = None
    tags: Optional[List[str]] = None
    expiration_date: Optional[str] = None
    needs_renewal: Optional[bool] = None

    @field_validator("category")
    @classmethod
    def validate_category(cls, v: Optional[str]) -> Optional[str]:
        if v is not None and v not in DOC_CATEGORIES:
            raise ValueError(f"Invalid category. Must be one of: {', '.join(DOC_CATEGORIES.keys())}")
        return v


@router.post("/trusts/{trust_id}/vault/documents")
async def add_document(trust_id: str, doc: DocumentCreate, user: dict = Depends(require_write_access)):
    """Add a document reference to the vault."""
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")

    now = datetime.now(timezone.utc).isoformat()
    record = {
        "doc_id": f"doc_{uuid.uuid4().hex[:12]}",
        "trust_id": trust_id,
        "user_id": user["user_id"],
        "title": doc.title,
        "category": doc.category,
        "category_label": DOC_CATEGORIES.get(doc.category, "Other"),
        "date": doc.date,
        "description": doc.description,
        "storage_provider": doc.storage_provider,
        "storage_url": doc.storage_url,
        "storage_path": doc.storage_path,
        "file_name": doc.file_name,
        "file_size": doc.file_size,
        "tags": doc.tags,
        "expiration_date": doc.expiration_date,
        "needs_renewal": doc.needs_renewal,
        "created_at": now,
        "updated_at": now,
    }
    await db.vault_documents.insert_one(record)
    try:
        await auto_update_onboarding(user["user_id"], trust_id)
    except Exception:
        pass
    return {"doc_id": record["doc_id"], "message": "Document added to vault"}


@router.post("/trusts/{trust_id}/vault/upload")
async def upload_document(
    trust_id: str,
    file: UploadFile = File(...),
    title: str = Form(...),
    category: str = Form("trust_instrument"),
    date: Optional[str] = Form(None),
    description: Optional[str] = Form(None),
    tags: Optional[str] = Form(""),
    expiration_date: Optional[str] = Form(None),
    needs_renewal: Optional[str] = Form("false"),
    user: dict = Depends(require_write_access),
):
    """Upload a file to the vault. Stores file content as BSON binary."""
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")

    # Validate MIME type
    content_type = file.content_type or "application/octet-stream"
    if content_type not in ALLOWED_MIME_TYPES and not content_type.startswith("image/"):
        # Accept any image type even if not in our explicit list
        if not content_type.startswith(("image/", "application/pdf", "application/msword", "application/vnd.", "text/")):
            raise HTTPException(
                status_code=400,
                detail=(
                    f"This file type ({content_type}) isn't supported. Supported types: PDF, images (JPG/PNG), Word, Excel, and text files. "
                    "To fix: (1) export or print your document to PDF (most apps: File → Save As PDF, or File → Print → Save as PDF) and upload that; "
                    "or (2) photograph paper documents and upload the photos."
                ),
            )

    # Read file content (up to UPLOAD_ACCEPT_LIMIT; FastAPI/Starlette streams it in)
    file_content = await file.read()

    is_pdf = content_type == "application/pdf" or file_content[:4] == b"%PDF"
    orig_size = file.size or len(file_content)

    # Hard gate: reject anything over 100MB before doing expensive work
    if len(file_content) > UPLOAD_ACCEPT_LIMIT:
        raise HTTPException(
            status_code=413,
            detail=(
                f"Your file is {len(file_content) / (1024*1024):.1f}MB. We accept uploads up to 100MB "
                "(PDFs are compressed automatically after upload, but there's a 100MB transfer limit). "
                "To fix: (1) compress the PDF at ilovepdf.com/compress_pdf first, then upload the smaller file; "
                "or (2) use 'Link External' on the Vault page to store a link to the file instead."
            ),
        )

    # Compression ladder for PDFs — try progressively deeper compression until it fits:
    #   pass 1: cheap garbage-collect (existing compress_pdf)
    #   pass 2: image recompression, quality 60 / ~100 DPI
    #   pass 3: aggressive, quality 40 / ~85 DPI
    if is_pdf and len(file_content) > MAX_FILE_SIZE:
        compressed, was_compressed = compress_pdf(file_content)
        if was_compressed:
            file_content = compressed
            logger.info(
                f"PDF compressed (pass 1): original {orig_size / (1024*1024):.1f}MB -> {len(file_content) / (1024*1024):.1f}MB"
            )

        if len(file_content) > MAX_FILE_SIZE:
            deep = deep_compress_pdf(file_content, quality=60, dpi_target=100)
            if len(deep) < len(file_content):
                file_content = deep
                logger.info(
                    f"PDF compressed (pass 2, images q60/100dpi): {orig_size / (1024*1024):.1f}MB -> {len(file_content) / (1024*1024):.1f}MB"
                )

        if len(file_content) > MAX_FILE_SIZE:
            deep = deep_compress_pdf(file_content, quality=40, dpi_target=85)
            if len(deep) < len(file_content):
                file_content = deep
                logger.info(
                    f"PDF compressed (pass 3, images q40/85dpi): {orig_size / (1024*1024):.1f}MB -> {len(file_content) / (1024*1024):.1f}MB"
                )

    # Size check (post-compression) — only reached if all passes left it over 16MB
    if len(file_content) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=413,
            detail=(
                f"Your file is {orig_size / (1024*1024):.1f}MB, and even after automatic compression it's "
                f"{len(file_content) / (1024*1024):.1f}MB — larger than the 16MB vault storage cap. "
                "This usually means the file is mostly scans or photos. To fix: (1) compress the PDF at "
                "ilovepdf.com/compress_pdf (or any PDF compressor), then upload the smaller file; "
                "or (2) use 'Link External' on the Vault page to store a link to the file instead."
            ),
        )

    # Parse tags
    tag_list = [t.strip() for t in (tags or "").split(",") if t.strip()]

    # Format file size for display
    size_bytes = len(file_content)
    if size_bytes < 1024:
        size_display = f"{size_bytes} B"
    elif size_bytes < 1024 * 1024:
        size_display = f"{size_bytes / 1024:.1f} KB"
    else:
        size_display = f"{size_bytes / (1024 * 1024):.1f} MB"

    now = datetime.now(timezone.utc).isoformat()
    doc_id = f"doc_{uuid.uuid4().hex[:12]}"

    # Doc-type inference (2026-10-29, council doc-recognition scaffold):
    # deterministic filename+title match, no LLM. The member's explicit
    # choice always wins — we only fill in when they left the default or
    # picked "other", and we tag the record so the override is auditable.
    inferred_category = None
    category_note = None
    doc_classified_via = None
    doc_classification_confidence = None
    doc_needs_review = None
    classification_reason = None

    try:
        from doc_type_inference import classify_upload
        classification = await classify_upload(
            file_content=file_content,
            file_name=file.filename or "",
            title=title or "",
            content_type=content_type,
        )
        inferred_category = classification.get("category")
        doc_classified_via = classification.get("via")
        doc_classification_confidence = classification.get("confidence")
        doc_needs_review = classification.get("needs_review")
        classification_reason = classification.get("reason")
    except Exception as inf_err:  # inference must never block an upload
        logger.warning(f"doc type classification failed (doc={doc_id}): {inf_err}")

    if inferred_category and category in ("", "other"):
        category_note = "auto-inferred at upload"
        category = inferred_category

    # Conversation-document content cache (2026-12-12, Jeff directive):
    # extract the document's text ONCE here so the Trust Assistant can discuss
    # its contents in chat (previously it only knew title/category and told
    # members "I don't have access to view files"). 20k-char cap keeps Mongo
    # records lean; chat injects a smaller per-turn slice. Extraction failure
    # NEVER fails an upload — soft log and leave the fields null.
    extracted_text = None
    extracted_text_at = None
    try:
        if len(file_content) <= 30 * 1024 * 1024:  # skip huge binaries
            from trust_doc_analyzer import extract_text
            _txt = extract_text(file_content, filename=file.filename or "")
            if _txt:
                extracted_text = _txt[:20000]
                extracted_text_at = now
    except Exception as e:
        logger.warning(f"extract_text caching failed for {file.filename}: {e}")

    record = {
        "doc_id": doc_id,
        "trust_id": trust_id,
        "user_id": user["user_id"],
        "title": title,
        "category": category,
        "category_label": DOC_CATEGORIES.get(category, "Other"),
        "doc_type_inferred": bool(inferred_category and category == inferred_category),
        "doc_classified_via": doc_classified_via,
        "doc_classification_confidence": doc_classification_confidence,
        "doc_needs_review": doc_needs_review,
        "date": date,
        "description": description,
        "storage_provider": "trustoffice",
        "storage_url": None,
        "storage_path": None,
        "file_name": file.filename or "document",
        "file_size": size_display,
        "file_size_bytes": size_bytes,
        "file_content_type": content_type,
        "file_content": file_content,  # BSON binary — stored directly
        "extracted_text": extracted_text,
        "extracted_text_at": extracted_text_at,
        "tags": tag_list,
        "expiration_date": expiration_date,
        "needs_renewal": needs_renewal.lower() == "true",
        "created_at": now,
        "updated_at": now,
    }

    await db.vault_documents.insert_one(record)

    # Update onboarding checklist (non-blocking — don't fail the upload if this errors)
    try:
        await auto_update_onboarding(user["user_id"], trust_id)
    except Exception:
        pass

    # Trigger trust document analysis if this is a trust instrument or amendment
    if category in ("trust_instrument", "amendment") and file_content:
        try:
            from trust_doc_analyzer import analyze_trust_document
            import asyncio
            asyncio.create_task(
                analyze_trust_document(
                    trust_id, user["user_id"], doc_id, file_content,
                    is_amendment=(category == "amendment"),
                    source_doc_category=category,
                )
            )
            logger.info(f"Triggered trust doc analysis for trust {trust_id}, doc {doc_id}")
        except Exception as e:
            logger.warning(f"Failed to trigger trust doc analysis: {e}")

    # Trigger EIN document analysis for ein_letter / irs_notice
    if category in ("ein_letter", "irs_notice") and file_content:
        try:
            from trust_doc_analyzer import analyze_trust_document
            import asyncio
            asyncio.create_task(
                analyze_trust_document(
                    trust_id, user["user_id"], doc_id, file_content,
                    is_amendment=False,
                    source_doc_category=category,
                )
            )
            logger.info(f"Triggered EIN doc analysis for trust {trust_id}, doc {doc_id}")
        except Exception as e:
            logger.warning(f"Failed to trigger EIN doc analysis: {e}")

    # Trigger bank statement analysis if this is a bank statement
    if category == "bank_statement" and file_content:
        try:
            from trust_doc_analyzer import analyze_bank_statement
            import asyncio

            # Create a bank_statements record linked to this vault document
            statement_id = f"bstmt_{uuid.uuid4().hex[:12]}"
            now_iso = datetime.now(timezone.utc).isoformat()
            await db.bank_statements.insert_one({
                "statement_id": statement_id,
                "trust_id": trust_id,
                "account_id": None,  # Trustee links it to an account after extraction
                "user_id": user["user_id"],
                "vault_document_id": doc_id,
                "bank_name": None,
                "account_last_four": None,
                "statement_period_start": None,
                "statement_period_end": None,
                "beginning_balance": None,
                "ending_balance": None,
                "total_deposits": None,
                "total_withdrawals": None,
                "extraction_status": "pending",
                "extraction_confidence": 0.0,
                "extraction_error": None,
                "needs_review": False,
                "created_at": now_iso,
                "updated_at": now_iso,
            })

            asyncio.create_task(
                analyze_bank_statement(
                    trust_id, user["user_id"], statement_id, file_content
                )
            )
            logger.info(f"Triggered bank statement analysis for trust {trust_id}, doc {doc_id}, statement {statement_id}")
        except Exception as e:
            logger.warning(f"Failed to trigger bank statement analysis: {e}")

    # Return without file_content or _id in the response
    # _id is added by MongoDB insert_one and is an ObjectId, which is not JSON serializable
    # FastAPI would throw 500 AFTER the file is already saved, causing the "error then success on refresh" bug
    response = {k: v for k, v in record.items() if k not in ("file_content", "_id")}
    response["message"] = "File uploaded to vault"
    # FE handshake: doc_category = the category the AI actually applied (None when
    # the member picked a specific category or no classification ran). The FE
    # confirm chip fires only when this is set; via/confidence/review ride along
    # so the FE can preselect the picker on low confidence.
    response["doc_category"] = (
        inferred_category if (inferred_category and category == inferred_category) else None
    )
    
    # Log vault upload for audit trail
    await log_audit_event(user["user_id"], "vault_upload", "vault_document", doc_id, {"trust_id": trust_id, "title": title, "category": category, "file_name": record.get("file_name", "")})
    
    return response


@router.get("/vault/documents/{doc_id}/download")
async def download_document(
    doc_id: str,
    request: Request,
    inline: bool = Query(False, description="Serve with Content-Disposition: inline for in-app preview"),
    user: dict = Depends(get_current_user),
    _stepup: None = Depends(require_2fa_stepup),
):
    """Download a file from the vault."""
    doc = await db.vault_documents.find_one({"doc_id": doc_id, "user_id": user["user_id"]}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found. It may have been deleted. Please refresh the vault and try again.")

    file_content = doc.get("file_content")
    if not file_content:
        # This is a reference-only doc (no uploaded file) — redirect to external URL
        storage_url = doc.get("storage_url")
        if storage_url:
            # Runtime validation: only redirect to HTTPS URLs (defense-in-depth for legacy records)
            if not storage_url.startswith("https://"):
                raise HTTPException(status_code=400, detail="Stored URL is not a valid HTTPS redirect")
            from fastapi.responses import RedirectResponse
            return RedirectResponse(url=storage_url)
        raise HTTPException(status_code=400, detail="No file content available for this document. If this is a reference-only document, please provide a storage URL.")

    content_type = doc.get("file_content_type", "application/octet-stream")
    filename = doc.get("file_name", "document")

    # Sanitize filename to prevent header injection — strip CR/LF and quotes
    safe_filename = re.sub(r'[\r\n"\\]', '', filename)
    # RFC 5987 encoded filename for non-ASCII / special characters
    encoded_filename = quote(safe_filename, safe='')

    # Log vault download for audit trail
    await log_audit_event(user["user_id"], "vault_download", "vault_document", doc_id, {"file_name": safe_filename, "trust_id": doc.get("trust_id", "")})

    # Security event logging + anomaly alerting (best-effort, never breaks download)
    try:
        ip = request.headers.get("X-Forwarded-For", "").split(",")[-1].strip() if request else None
        ua = request.headers.get("User-Agent") if request else None
        await record_security_event(
            user["user_id"], "vault_download",
            ip=ip, user_agent=ua, details={"doc_id": doc_id, "file_name": safe_filename},
        )
        await check_security_alert("vault_download", user_id=user["user_id"])
    except Exception as sec_exc:
        logger.warning(f"Security event logging for vault_download failed (non-fatal): {sec_exc}")

    disposition = "inline" if inline else "attachment"
    return Response(
        content=file_content,
        media_type=content_type,
        headers={
            "Content-Disposition": f"{disposition}; filename=\"{safe_filename}\"; filename*=UTF-8''{encoded_filename}"
        }
    )


@router.get("/trusts/{trust_id}/vault/documents")
async def list_documents(
    trust_id: str,
    category: Optional[str] = None,
    search: Optional[str] = None,
    provider: Optional[str] = None,
    user: dict = Depends(get_current_user),
):
    """List vault documents with filtering. Excludes file_content from responses."""
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")

    query = {"trust_id": trust_id}
    if category:
        query["category"] = category
    if provider:
        query["storage_provider"] = provider
    if search:
        escaped_search = re.escape(search)
        query["$or"] = [
            {"title": {"$regex": escaped_search, "$options": "i"}},
            {"description": {"$regex": escaped_search, "$options": "i"}},
            {"tags": {"$regex": escaped_search, "$options": "i"}},
        ]

    # Exclude file_content from list responses (it can be huge)
    docs = await db.vault_documents.find(query, {"_id": 0, "file_content": 0}).sort("date", -1).to_list(200)

    # Group by category
    by_category = {}
    for d in docs:
        cat = d.get("category", "other")
        if cat not in by_category:
            by_category[cat] = {"label": DOC_CATEGORIES.get(cat, "Other"), "documents": []}
        by_category[cat]["documents"].append(d)

    # Upcoming renewals
    renewals = [d for d in docs if d.get("needs_renewal") and d.get("expiration_date")]

    return {
        "trust_id": trust_id,
        "documents": docs,
        "by_category": by_category,
        "count": len(docs),
        "categories": DOC_CATEGORIES,
        "upcoming_renewals": renewals[:5],
    }


@router.patch("/vault/documents/{doc_id}")
async def update_document(doc_id: str, update: DocumentUpdate, user: dict = Depends(require_write_access)):
    """Update a vault document record."""
    doc = await db.vault_documents.find_one({"doc_id": doc_id, "user_id": user["user_id"]}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found. It may have been deleted. Please refresh the vault and try again.")

    update_data = {k: v for k, v in update.model_dump().items() if v is not None}
    update_data["updated_at"] = datetime.now(timezone.utc).isoformat()

    # Update category_label if category changed
    if "category" in update_data:
        update_data["category_label"] = DOC_CATEGORIES.get(update_data["category"], "Other")

    await db.vault_documents.update_one({"doc_id": doc_id}, {"$set": update_data})
    return {"message": "Document updated"}


@router.delete("/vault/documents/bulk")
async def bulk_delete_documents(
    body: BulkDeleteRequest,
    user: dict = Depends(require_write_access),
):
    """Bulk-delete ALL vault documents for the account (Leave path, Delta 1).

    Requires the typed confirmation string ("DELETE") in the body — any other
    value is rejected with 400 and nothing is deleted. Writes an audit event +
    security event (bulk destruction is a security-relevant action).
    """
    if body.confirm != BULK_DELETE_CONFIRM_PHRASE:
        raise HTTPException(status_code=400, detail="Confirmation text did not match. Nothing was deleted.")

    result = await db.vault_documents.delete_many({"user_id": user["user_id"]})
    deleted = result.deleted_count or 0

    await log_audit_event(user["user_id"], "vault_bulk_delete", "vault_document", "bulk", {
        "deleted": deleted, "confirm": "typed",
    })
    await record_security_event(user["user_id"], "vault_bulk_delete", details={
        "deleted_count": deleted, "confirm": "typed",
    })

    return {"deleted": deleted}


# NOTE: this {doc_id} route must stay AFTER the literal /vault/documents/bulk
# route so "bulk" is matched as a literal segment, not captured as a doc_id.
@router.delete("/vault/documents/{doc_id}")
async def delete_document(
    doc_id: str,
    request: Request = None,
    user: dict = Depends(require_write_access),
):
    """
    Remove a document from vault (and its file content).

    2026-10-23 council P0 — DELETE PROVENANCE: the pre-existing
    log_audit_event row is kept, and a fuller audit_logs row (actor,
    impersonation attribution, record type/id, timestamp, snapshot
    summary) is written BEFORE the delete commits.
    """
    from exec_hardening import audit_member_deletion

    doc = await db.vault_documents.find_one({"doc_id": doc_id, "user_id": user["user_id"]}, {"_id": 0})
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found. It may have been already deleted. Please refresh the vault and try again.")

    await audit_member_deletion(
        db,
        actor_user_id=user["user_id"],
        record_type="vault_documents",
        record_id=doc_id,
        record=doc,
        trust_id=doc.get("trust_id", ""),
        request=request,
        action="vault_delete",
    )

    await db.vault_documents.delete_one({"doc_id": doc_id, "user_id": user["user_id"]})

    # Log vault deletion for audit trail
    await log_audit_event(user["user_id"], "vault_delete", "vault_document", doc_id, {"title": doc.get("title", ""), "category": doc.get("category", ""), "trust_id": doc.get("trust_id", "")})

    return {"message": "Document removed from vault"}


@router.get("/trusts/{trust_id}/vault/summary")
async def vault_summary(trust_id: str, user: dict = Depends(get_current_user)):
    """Dashboard summary for Trust Document Vault."""
    trust = await db.trusts.find_one({"trust_id": trust_id, "user_id": user["user_id"]})
    if not trust:
        raise HTTPException(status_code=404, detail="Trust not found. Please refresh the page or check your trust selection.")

    total = await db.vault_documents.count_documents({"trust_id": trust_id, "user_id": user["user_id"]})

    by_category = []
    pipeline = [
        {"$match": {"trust_id": trust_id, "user_id": user["user_id"]}},
        {"$group": {"_id": "$category", "count": {"$sum": 1}}}
    ]
    async for doc in db.vault_documents.aggregate(pipeline):
        by_category.append({
            "category": doc["_id"],
            "label": DOC_CATEGORIES.get(doc["_id"], "Other"),
            "count": doc["count"],
        })

    missing_critical = []
    # Minutes are stored in the Minutes section of the app, not the vault.
    # Only flag categories that genuinely belong in the vault as critical.
    critical_cats = ["trust_instrument", "schedule_a", "tax_return"]
    present_cats = {c["category"] for c in by_category}
    for cat in critical_cats:
        if cat not in present_cats:
            missing_critical.append({
                "category": cat,
                "label": DOC_CATEGORIES[cat],
                "severity": "high",
                "message": f"No {DOC_CATEGORIES[cat]} found in vault",
            })

    return {
        "trust_id": trust_id,
        "total_documents": total,
        "by_category": by_category,
        "missing_critical": missing_critical,
        "is_complete": len(missing_critical) == 0,
    }