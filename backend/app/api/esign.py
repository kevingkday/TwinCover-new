import hashlib
import json
import logging
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, Response
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.entities import (
    Client,
    EvidenceArtifact,
    SignatureRequest,
    Submission,
    User,
)
from app.schemas.schemas import (
    PublicSignaturePageResponse,
    PublicSignatureSubmitRequest,
    SignatureRequestResponse,
    SignatureRequestUpdate,
)
from app.services.job_queue import job_queue
from app.services.pdf_esign_service import pdf_esign_service

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/esign", tags=["Native Renewal Fill & Sign"])


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _serialize_request(req: SignatureRequest, db: Session) -> Dict[str, Any]:
    client_obj = db.query(Client).filter(Client.id == req.client_id).first()
    fields_raw = json.loads(req.fields_schema_json or "[]")
    is_acroform = any(f.get("rect") is not None for f in fields_raw)
    filled_vals = json.loads(req.filled_values_json) if req.filled_values_json else None

    return {
        "id": req.id,
        "token": req.token,
        "submission_id": req.submission_id,
        "client_id": req.client_id,
        "broker_id": req.broker_id,
        "client_name": client_obj.name if client_obj else "Commercial Account",
        "title": req.title,
        "signer_name": req.signer_name,
        "signer_email": req.signer_email,
        "signer_position": req.signer_position,
        "broker_note": req.broker_note,
        "blank_pdf_filename": req.blank_pdf_filename,
        "has_prior_pdf": bool(req.prior_pdf_path),
        "is_acroform": is_acroform,
        "fields": fields_raw,
        "filled_values": filled_vals,
        "legal_notice_text": req.legal_notice_text,
        "status": req.status,
        "sign_path": f"/sign/{req.token}",
        "signed_artifact_id": req.signed_artifact_id,
        "signed_sha256": req.signed_sha256,
        "viewed_at": req.viewed_at,
        "signed_at": req.signed_at,
        "expires_at": req.expires_at,
        "created_at": req.created_at,
        "updated_at": req.updated_at,
    }


@router.get("/submissions/{submission_id}/requests", response_model=List[SignatureRequestResponse])
def list_submission_signature_requests(
    submission_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List all Renewal Fill & Sign requests for a submission."""
    sub = (
        db.query(Submission)
        .filter(Submission.id == submission_id, Submission.broker_id == current_user.id)
        .first()
    )
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    rows = (
        db.query(SignatureRequest)
        .filter(
            SignatureRequest.submission_id == submission_id,
            SignatureRequest.broker_id == current_user.id,
        )
        .order_by(SignatureRequest.created_at.desc())
        .all()
    )
    return [_serialize_request(r, db) for r in rows]


@router.post(
    "/submissions/{submission_id}/requests",
    response_model=SignatureRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_signature_request(
    submission_id: int,
    blank_pdf: UploadFile = File(...),
    prior_pdf: Optional[UploadFile] = File(None),
    prior_artifact_id: Optional[int] = Form(None),
    title: Optional[str] = Form(None),
    signer_name: Optional[str] = Form(None),
    signer_email: Optional[str] = Form(None),
    signer_position: Optional[str] = Form(None),
    broker_note: Optional[str] = Form(None),
    auto_send: bool = Form(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Upload a blank carrier renewal PDF (plus optional prior-year PDF or Evidence Vault PDF),
    extract all fillable AcroForm fields, pre-fill via client profile + local qwen2.5vl:7b,
    and create a shareable client Fill & Sign request.
    """
    sub = (
        db.query(Submission)
        .filter(Submission.id == submission_id, Submission.broker_id == current_user.id)
        .first()
    )
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    client_obj = db.query(Client).filter(Client.id == sub.client_id).first()
    blank_bytes = await blank_pdf.read()
    if not blank_bytes or not blank_bytes.startswith(b"%PDF"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please upload a valid PDF file for the blank renewal form.",
        )

    esign_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, f"sub_{sub.id}", "esign")
    os.makedirs(esign_dir, exist_ok=True)

    orig_blank_name = os.path.basename(blank_pdf.filename or "renewal_application.pdf")
    safe_blank = re.sub(r"[^a-zA-Z0-9._-]", "_", orig_blank_name)
    blank_path = os.path.join(esign_dir, f"blank_{uuid.uuid4().hex[:10]}_{safe_blank}")
    with open(blank_path, "wb") as f:
        f.write(blank_bytes)

    prior_bytes: Optional[bytes] = None
    prior_path: Optional[str] = None
    if prior_pdf and prior_pdf.filename:
        raw_prior = await prior_pdf.read()
        if raw_prior:
            prior_bytes = raw_prior
            safe_prior = re.sub(r"[^a-zA-Z0-9._-]", "_", os.path.basename(prior_pdf.filename))
            prior_path = os.path.join(esign_dir, f"prior_{uuid.uuid4().hex[:10]}_{safe_prior}")
            with open(prior_path, "wb") as f:
                f.write(prior_bytes)
    elif prior_artifact_id:
        prior_art = (
            db.query(EvidenceArtifact)
            .filter(
                EvidenceArtifact.id == prior_artifact_id,
                EvidenceArtifact.submission_id == sub.id,
                EvidenceArtifact.broker_id == current_user.id,
            )
            .first()
        )
        if prior_art and prior_art.file_path and os.path.exists(prior_art.file_path):
            with open(prior_art.file_path, "rb") as f:
                prior_bytes = f.read()
            prior_path = prior_art.file_path

    # 1. Extract AcroForm fields & legal notice from the blank PDF
    fields_schema, _is_acroform, legal_notice = pdf_esign_service.extract_acroform_fields(blank_bytes)

    # 2. Collect saved values from this client's most recent signed/saved applications in DB
    prior_saved_values: Dict[str, Any] = {}
    prior_reqs = (
        db.query(SignatureRequest)
        .filter(
            SignatureRequest.client_id == sub.client_id,
            SignatureRequest.broker_id == current_user.id,
            SignatureRequest.status.in_(["signed", "sent", "viewed", "draft"]),
        )
        .order_by(SignatureRequest.signed_at.desc(), SignatureRequest.updated_at.desc())
        .limit(5)
        .all()
    )
    for pr in prior_reqs:
        try:
            pr_fields = json.loads(pr.fields_schema_json or "[]")
            pr_filled = json.loads(pr.filled_values_json or "{}") if pr.filled_values_json else {}
            for pf in pr_fields:
                lbl = pf.get("label") or pf.get("name")
                val = pr_filled.get(pf.get("name"), pf.get("value"))
                if lbl and val not in (None, "", False) and lbl not in prior_saved_values:
                    prior_saved_values[lbl] = val
        except Exception:
            pass

    # 3. Pre-fill from Client profile + saved DB history (+ optional digital prior PDF)
    fields_schema = await pdf_esign_service.prefill_fields(
        fields=fields_schema,
        client_obj=client_obj,
        prior_pdf_bytes=prior_bytes,
        prior_saved_values=prior_saved_values,
    )

    # 3. Infer default signer_name / signer_position / signer_email from pre-filled fields or client record
    inferred_name = (signer_name or "").strip() or None
    inferred_position = (signer_position or "").strip() or None
    inferred_email = (signer_email or "").strip() or (client_obj.email if client_obj else None)

    for f in fields_schema:
        low = f"{f['name']} {f['label']}".lower()
        val = str(f.get("value") or "").strip()
        if not inferred_name and val and any(k in low for k in ("print name", "printed name", "applicant name")):
            inferred_name = val
        if not inferred_position and val and "position" in low:
            inferred_position = val
    if not inferred_name and client_obj and client_obj.primary_contact:
        inferred_name = client_obj.primary_contact

    default_title = (
        (title or "").strip()
        or f"{os.path.splitext(orig_blank_name)[0].replace('_', ' ')} — {client_obj.name if client_obj else sub.title}"
    )
    default_note = (
        (broker_note or "").strip()
        or "We have pre-filled your renewal application with your prior-year information to save you time. Please review each figure, confirm the declaration questions, sign at the bottom, and click Submit."
    )

    req = SignatureRequest(
        token=secrets.token_urlsafe(32),
        submission_id=sub.id,
        client_id=sub.client_id,
        broker_id=current_user.id,
        title=default_title[:250],
        signer_name=inferred_name,
        signer_email=inferred_email,
        signer_position=inferred_position,
        broker_note=default_note,
        blank_pdf_path=blank_path,
        blank_pdf_filename=orig_blank_name,
        prior_pdf_path=prior_path,
        fields_schema_json=json.dumps(fields_schema),
        legal_notice_text=legal_notice,
        status="sent" if auto_send else "draft",
        expires_at=datetime.now(timezone.utc) + timedelta(days=14),
    )
    db.add(req)
    db.commit()
    db.refresh(req)

    return _serialize_request(req, db)


@router.put("/requests/{request_id}", response_model=SignatureRequestResponse)
def update_signature_request(
    request_id: int,
    payload: SignatureRequestUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Update pre-filled field values, signer details, broker note, or activate link (`status='sent'`)."""
    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signature request not found.")
    if req.status == "signed":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot edit a signed document.")

    if payload.title is not None:
        req.title = payload.title.strip()
    if payload.signer_name is not None:
        req.signer_name = payload.signer_name.strip() or None
    if payload.signer_email is not None:
        req.signer_email = payload.signer_email.strip() or None
    if payload.signer_position is not None:
        req.signer_position = payload.signer_position.strip() or None
    if payload.broker_note is not None:
        req.broker_note = payload.broker_note.strip() or None
    if payload.fields is not None:
        # Preserve internal widget_rects when broker edits values
        existing_map = {
            f["name"]: f for f in json.loads(req.fields_schema_json or "[]")
        }
        merged_fields = []
        for f_in in payload.fields:
            fd = f_in.model_dump()
            prev = existing_map.get(fd["name"])
            if prev and "widget_rects" in prev:
                fd["widget_rects"] = prev["widget_rects"]
            merged_fields.append(fd)
        req.fields_schema_json = json.dumps(merged_fields)
    if payload.status in ("draft", "sent"):
        req.status = payload.status

    db.commit()
    db.refresh(req)
    return _serialize_request(req, db)


@router.post("/requests/{request_id}/void", response_model=SignatureRequestResponse)
def void_signature_request(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Void an unsigned client signing link."""
    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signature request not found.")
    if req.status == "signed":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot void a signed document.")
    req.status = "voided"
    db.commit()
    db.refresh(req)
    return _serialize_request(req, db)


@router.get("/requests/{request_id}/preview.pdf")
def preview_broker_filled_pdf(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Render a live pre-filled copy of the official carrier PDF for broker review or export (e.g. SignuDoc)."""
    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signature request not found.")
    if req.status == "signed" and req.signed_pdf_path and os.path.exists(req.signed_pdf_path):
        base = os.path.splitext(req.blank_pdf_filename)[0]
        return FileResponse(
            path=req.signed_pdf_path,
            filename=f"{base}_SIGNED.pdf",
            media_type="application/pdf",
        )
    if not req.blank_pdf_path or not os.path.exists(req.blank_pdf_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file not found.")

    with open(req.blank_pdf_path, "rb") as f:
        blank_bytes = f.read()
    fields_schema = json.loads(req.fields_schema_json or "[]")
    is_acroform = any(f.get("rect") is not None for f in fields_schema)
    saved_vals = {f["name"]: f.get("value", "") for f in fields_schema}

    preview_bytes = pdf_esign_service.render_filled_preview_pdf(
        blank_pdf_bytes=blank_bytes,
        fields_schema=fields_schema,
        is_acroform=is_acroform,
        current_values=saved_vals,
        signer_name=req.signer_name,
        signer_position=req.signer_position,
    )
    base = os.path.splitext(req.blank_pdf_filename)[0]
    return Response(
        content=preview_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{base}_PREFILLED.pdf"'},
    )


@router.get("/requests/{request_id}/download")
def download_signature_request_pdf(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Download the final signed PDF + Audit Certificate (or blank PDF if not yet signed)."""
    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signature request not found.")

    if req.status == "signed" and req.signed_pdf_path and os.path.exists(req.signed_pdf_path):
        base = os.path.splitext(req.blank_pdf_filename)[0]
        return FileResponse(
            path=req.signed_pdf_path,
            filename=f"{base}_SIGNED.pdf",
            media_type="application/pdf",
        )
    if req.blank_pdf_path and os.path.exists(req.blank_pdf_path):
        return FileResponse(
            path=req.blank_pdf_path,
            filename=req.blank_pdf_filename,
            media_type="application/pdf",
        )
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file not found.")


# ==============================================================================
# Public Zero-Login Client Signing Endpoints (`/api/esign/public/{token}`)
# ==============================================================================

def _get_valid_public_request(token: str, db: Session) -> SignatureRequest:
    req = db.query(SignatureRequest).filter(SignatureRequest.token == token).first()
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signing link not found or invalid.")
    if req.status == "voided":
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="This signing link has been cancelled by your broker.")
    exp = _ensure_utc(req.expires_at)
    if req.status != "signed" and exp and exp < datetime.now(timezone.utc):
        req.status = "expired"
        db.commit()
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="This signing link has expired. Please request a fresh link from your broker.")
    return req


@router.get("/public/{token}", response_model=PublicSignaturePageResponse)
def get_public_signature_page(token: str, db: Session = Depends(get_db)):
    """Public token-authenticated endpoint for the insured's mobile/desktop signing page."""
    req = _get_valid_public_request(token, db)
    if req.status in ("draft", "sent"):
        req.status = "viewed"
    if req.viewed_at is None:
        req.viewed_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(req)

    client_obj = db.query(Client).filter(Client.id == req.client_id).first()
    broker_obj = db.query(User).filter(User.id == req.broker_id).first()
    fields_raw = json.loads(req.fields_schema_json or "[]")

    return PublicSignaturePageResponse(
        token=req.token,
        title=req.title,
        agency_name=broker_obj.agency_name if broker_obj else "TwinCover Commercial Advisors",
        broker_name=broker_obj.full_name if broker_obj else "Commercial Broker",
        broker_email=broker_obj.email if broker_obj else "",
        client_name=client_obj.name if client_obj else "Named Insured",
        signer_name=req.signer_name,
        signer_email=req.signer_email,
        signer_position=req.signer_position,
        broker_note=req.broker_note,
        blank_pdf_filename=req.blank_pdf_filename,
        fields=fields_raw,
        legal_notice_text=req.legal_notice_text,
        status=req.status,
        signed_at=req.signed_at,
        signed_sha256=req.signed_sha256,
        expires_at=req.expires_at,
    )


@router.get("/public/{token}/preview.pdf")
def preview_public_pdf(token: str, db: Session = Depends(get_db)):
    """Stream the official carrier PDF inline with all saved pre-filled values stamped live."""
    req = _get_valid_public_request(token, db)
    if req.status == "signed" and req.signed_pdf_path and os.path.exists(req.signed_pdf_path):
        return FileResponse(
            path=req.signed_pdf_path,
            media_type="application/pdf",
            headers={"Content-Disposition": f'inline; filename="{req.blank_pdf_filename}"'},
        )
    if not req.blank_pdf_path or not os.path.exists(req.blank_pdf_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF preview not available.")

    with open(req.blank_pdf_path, "rb") as f:
        blank_bytes = f.read()
    fields_schema = json.loads(req.fields_schema_json or "[]")
    is_acroform = any(f.get("rect") is not None for f in fields_schema)
    saved_vals = {f["name"]: f.get("value", "") for f in fields_schema}
    preview_bytes = pdf_esign_service.render_filled_preview_pdf(
        blank_pdf_bytes=blank_bytes,
        fields_schema=fields_schema,
        is_acroform=is_acroform,
        current_values=saved_vals,
        signer_name=req.signer_name,
        signer_position=req.signer_position,
    )
    return Response(
        content=preview_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{req.blank_pdf_filename}"'},
    )


@router.post("/public/{token}/preview.pdf")
def preview_public_pdf_live(
    token: str,
    payload: Dict[str, Any],
    db: Session = Depends(get_db),
):
    """Render a live preview of the official carrier PDF reflecting the client's current unsaved edits."""
    req = _get_valid_public_request(token, db)
    if not req.blank_pdf_path or not os.path.exists(req.blank_pdf_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF preview not available.")

    with open(req.blank_pdf_path, "rb") as f:
        blank_bytes = f.read()
    fields_schema = json.loads(req.fields_schema_json or "[]")
    is_acroform = any(f.get("rect") is not None for f in fields_schema)
    preview_bytes = pdf_esign_service.render_filled_preview_pdf(
        blank_pdf_bytes=blank_bytes,
        fields_schema=fields_schema,
        is_acroform=is_acroform,
        current_values=payload.get("values") or {},
        signer_name=payload.get("signer_name") or req.signer_name,
        signer_position=payload.get("signer_position") or req.signer_position,
        signed_date=payload.get("signed_date"),
    )
    return Response(
        content=preview_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'inline; filename="{req.blank_pdf_filename}"'},
    )


@router.get("/public/{token}/signed.pdf")
def download_public_signed_pdf(token: str, db: Session = Depends(get_db)):
    """Allow the client to download their completed, sealed PDF + Audit Certificate."""
    req = _get_valid_public_request(token, db)
    if req.status != "signed" or not req.signed_pdf_path or not os.path.exists(req.signed_pdf_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signed PDF is not available yet.")
    base = os.path.splitext(req.blank_pdf_filename)[0]
    return FileResponse(
        path=req.signed_pdf_path,
        filename=f"{base}_SIGNED.pdf",
        media_type="application/pdf",
    )


@router.post("/public/{token}/submit")
async def submit_public_signature(
    token: str,
    payload: PublicSignatureSubmitRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Validate client confirmation & signature, generate flattened official PDF + E&O Audit Certificate,
    archive immutably into the deal's Evidence Vault, and trigger AI extraction.
    """
    req = _get_valid_public_request(token, db)
    if req.status == "signed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This document has already been signed.")
    if not payload.consent_accepted:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You must accept the applicant declaration to sign.")
    if not (payload.signer_name or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Printed signer name is required.")
    if not payload.signature_data_url and not (payload.typed_signature or "").strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please draw or type your signature.")

    with open(req.blank_pdf_path, "rb") as f:
        blank_bytes = f.read()

    fields_schema = json.loads(req.fields_schema_json or "[]")
    is_acroform = any(f.get("rect") is not None for f in fields_schema)
    client_obj = db.query(Client).filter(Client.id == req.client_id).first()
    broker_obj = db.query(User).filter(User.id == req.broker_id).first()

    now_utc = datetime.now(timezone.utc)
    signed_date = (payload.signed_date or "").strip() or now_utc.strftime("%b %d, %Y")
    signer_ip = (
        request.headers.get("CF-Connecting-IP")
        or (request.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
        or (request.client.host if request.client else "unknown")
    )
    signer_ua = request.headers.get("User-Agent") or "unknown"

    audit_meta = {
        "request_id": req.id,
        "token": req.token,
        "title": req.title,
        "blank_pdf_filename": req.blank_pdf_filename,
        "client_name": client_obj.name if client_obj else "Commercial Account",
        "agency_name": broker_obj.agency_name if broker_obj else "TwinCover Commercial Advisors",
        "broker_name": broker_obj.full_name if broker_obj else "Broker",
        "broker_email": broker_obj.email if broker_obj else "",
        "created_at": req.created_at.isoformat() if req.created_at else now_utc.isoformat(),
        "viewed_at": req.viewed_at.isoformat() if req.viewed_at else now_utc.isoformat(),
        "signed_at": now_utc.isoformat(),
        "signer_ip": signer_ip,
        "signer_user_agent": signer_ua,
        "legal_notice_text": req.legal_notice_text,
    }

    final_pdf_bytes, final_sha256 = pdf_esign_service.render_signed_pdf_with_audit_certificate(
        blank_pdf_bytes=blank_bytes,
        fields_schema=fields_schema,
        is_acroform=is_acroform,
        submitted_values=payload.values or {},
        signer_name=payload.signer_name.strip(),
        signer_position=(payload.signer_position or req.signer_position or "").strip() or None,
        signer_email=(payload.signer_email or req.signer_email or "").strip() or None,
        signed_date=signed_date,
        signature_data_url=payload.signature_data_url,
        typed_signature=payload.typed_signature,
        audit_meta=audit_meta,
    )

    vault_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, f"sub_{req.submission_id}")
    os.makedirs(vault_dir, exist_ok=True)
    base_name = re.sub(r"[^a-zA-Z0-9._-]", "_", os.path.splitext(req.blank_pdf_filename)[0])
    signed_filename = f"{base_name}_SIGNED.pdf"
    signed_path = os.path.join(vault_dir, f"immutable_{uuid.uuid4().hex[:10]}_{signed_filename}")
    with open(signed_path, "wb") as f:
        f.write(final_pdf_bytes)

    # Archive into Immutable Evidence Vault (`evidence_artifacts`)
    summary_lines = [
        f"Electronically Signed Renewal Application: {req.title}",
        f"Signed By: {payload.signer_name.strip()}" + (f" ({payload.signer_position.strip()})" if payload.signer_position else ""),
        f"Signed UTC: {now_utc.isoformat()} | SHA-256: {final_sha256}",
    ]
    for f_item in fields_schema:
        val = (payload.values or {}).get(f_item["name"], f_item.get("value"))
        if val not in (None, "", False):
            summary_lines.append(f"{f_item['label']}: {val}")

    art_meta = {
        "original_filename": signed_filename,
        "content_type": "application/pdf",
        "file_size": len(final_pdf_bytes),
        "sha256_hash": final_sha256,
        "is_immutable": True,
        "source": "client_esign",
        "signature_request_id": req.id,
        "signer_name": payload.signer_name.strip(),
        "signer_email": (payload.signer_email or req.signer_email or "").strip() or None,
        "signed_at": now_utc.isoformat(),
    }
    art = EvidenceArtifact(
        submission_id=req.submission_id,
        client_id=req.client_id,
        broker_id=req.broker_id,
        artifact_type="pdf",
        file_path=signed_path,
        raw_text_or_transcript=json.dumps({
            "artifact_type": "pdf",
            "filename": signed_filename,
            "document_type": "application",
            "document_type_label": "Signed Renewal Application + E&O Audit Certificate",
            "text": "\n".join(summary_lines),
            "segments": [
                {
                    "reference": f"{signed_filename} (Signed {signed_date})",
                    "text": "\n".join(summary_lines)[:3000],
                }
            ],
            "engine": "TwinCover Sovereign E-Sign",
        }),
        metadata_json=json.dumps(art_meta),
    )
    db.add(art)
    db.commit()
    db.refresh(art)

    # Update SignatureRequest record
    req.signer_name = payload.signer_name.strip()
    if payload.signer_position is not None:
        req.signer_position = payload.signer_position.strip() or req.signer_position
    if payload.signer_email is not None:
        req.signer_email = payload.signer_email.strip() or req.signer_email
    req.filled_values_json = json.dumps(payload.values or {})
    req.status = "signed"
    req.signed_pdf_path = signed_path
    req.signed_artifact_id = art.id
    req.signed_sha256 = final_sha256
    req.signer_ip = signer_ip
    req.signer_user_agent = signer_ua[:500]
    req.signed_at = now_utc
    db.commit()
    db.refresh(req)

    # Enqueue background extraction job to update Risk Profile, Checklist & ChromaDB
    job = job_queue.create_job(
        db=db,
        submission_id=req.submission_id,
        client_id=req.client_id,
        broker_id=req.broker_id,
        job_type="email_intake_extraction",
        artifact_ids=[art.id],
        extra_payload={"signature_request_id": req.id},
    )
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db.get_bind())
    background_tasks.add_task(job_queue.execute_job, job.id, session_factory)

    return {
        "status": "signed",
        "token": req.token,
        "signed_at": now_utc.isoformat(),
        "signed_sha256": final_sha256,
        "signed_artifact_id": art.id,
        "download_url": f"/api/esign/public/{req.token}/signed.pdf",
    }
