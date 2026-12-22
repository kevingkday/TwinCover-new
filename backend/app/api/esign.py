import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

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
from sqlalchemy import or_
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.database import SessionLocal, get_db
from app.core.security import get_current_user
from app.models.entities import (
    CarrierFormTemplate,
    Client,
    EvidenceArtifact,
    SignatureRequest,
    Submission,
    User,
)
from app.schemas.schemas import (
    CarrierFormTemplateResponse,
    GenerateProposalFromQuoteRequest,
    ProposalAuditActionRequest,
    PublicSignaturePageResponse,
    PublicSignatureSubmitRequest,
    RegenerateProposalPdfRequest,
    SaveCompletedPdfRequest,
    SignatureRequestResponse,
    SignatureRequestUpdate,
)
from app.services.job_queue import job_queue
from app.services.notification_service import notification_service
from app.services.pdf_esign_service import pdf_esign_service
from app.services.proposal_pdf_service import (
    build_audited_proposal_package,
    extract_proposal_data_from_quote,
    extract_text_from_pdf_bytes,
    generate_proposal_pdf,
    repair_proposal_data_from_audit,
)
from app.services.proposal_audit_service import (
    enrich_audit_issues,
    inspect_rendered_proposal_pdf,
    recompute_audit_resolution_state,
)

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
    try:
        review_flags = json.loads(req.broker_review_flags_json) if req.broker_review_flags_json else []
    except Exception:
        review_flags = []

    proposal_metadata = None
    if getattr(req, "proposal_data_json", None):
        try:
            pdata = json.loads(req.proposal_data_json)
            if isinstance(pdata, dict):
                proposal_metadata = {
                    "named_insured": pdata.get("named_insured") or "",
                    "policy_term_start": pdata.get("policy_term_start") or pdata.get("effective_date") or "",
                    "policy_term_end": pdata.get("policy_term_end") or pdata.get("expiry_date") or "",
                    "carrier_name": pdata.get("carrier_name") or "",
                    "quote_or_policy_ref": pdata.get("quote_or_policy_ref") or pdata.get("quote_reference") or "",
                    "mode": pdata.get("_mode") or ("review_draft" if "REVIEW_DRAFT" in (req.blank_pdf_filename or "").upper() else "bind_ready"),
                    "quote_filename": pdata.get("_quote_filename") or "",
                }
        except Exception:
            proposal_metadata = None

    proposal_audit = None
    if getattr(req, "proposal_audit_json", None):
        try:
            raw_audit = json.loads(req.proposal_audit_json)
            if isinstance(raw_audit, dict):
                proposal_audit = recompute_audit_resolution_state(raw_audit)
        except Exception:
            proposal_audit = None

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
        "broker_review_flags": review_flags,
        "proposal_metadata": proposal_metadata,
        "proposal_audit": proposal_audit,
        "legal_notice_text": req.legal_notice_text,
        "status": req.status,
        "sign_path": f"/sign/{req.token}",
        "signed_artifact_id": req.signed_artifact_id,
        "signed_sha256": req.signed_sha256,
        "viewed_at": _ensure_utc(req.viewed_at),
        "signed_at": _ensure_utc(req.signed_at),
        "expires_at": _ensure_utc(req.expires_at),
        "created_at": _ensure_utc(req.created_at),
        "updated_at": _ensure_utc(req.updated_at),
    }


def _serialize_template(tmpl: CarrierFormTemplate) -> Dict[str, Any]:
    fields = json.loads(tmpl.fields_schema_json or "[]")
    return {
        "id": tmpl.id,
        "user_id": tmpl.user_id,
        "carrier_id": tmpl.carrier_id,
        "product_id": tmpl.product_id,
        "name": tmpl.name,
        "carrier_name": tmpl.carrier_name,
        "specialty_line": tmpl.specialty_line,
        "filename": tmpl.filename,
        "source_url": tmpl.source_url,
        "is_shared": bool(tmpl.is_shared),
        "field_count": len(fields),
        "is_acroform": any(f.get("rect") is not None for f in fields),
        "created_at": tmpl.created_at,
        "updated_at": tmpl.updated_at,
    }


# ==============================================================================
# Broker Signature Email Notifications (`/api/esign/notifications/*`)
# ==============================================================================

@router.get("/notifications/status")
def get_notification_status(
    current_user: User = Depends(get_current_user),
):
    """Return whether outbound broker email notifications (Resend or SMTP) are configured."""
    info = notification_service.get_transport_status()
    info["broker_email"] = current_user.email
    return info


@router.post("/notifications/test")
def send_test_notification(
    current_user: User = Depends(get_current_user),
):
    """Send a test notification email to the signed-in broker to verify Resend/SMTP settings."""
    result = notification_service.send_email(
        to_email=current_user.email,
        subject="TwinCover — Broker Email Notifications Active",
        text_body=(
            f"Hi {current_user.full_name or 'there'},\n\n"
            f"Your TwinCover broker email notifications are working. "
            f"Whenever a client electronically signs a Renewal Application or Statement of Values, "
            f"you will automatically receive an alert here with the sealed PDF attached.\n"
        ),
    )
    if not result.get("sent"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=result.get("reason") or "Failed to send test notification.",
        )
    return {"status": "sent", "to": current_user.email, **result}


# ==============================================================================
# Reusable Carrier Fillable PDF Library (`/api/esign/templates`)
# ==============================================================================

@router.get("/templates", response_model=List[CarrierFormTemplateResponse])
def list_carrier_form_templates(
    carrier_id: Optional[int] = None,
    product_id: Optional[int] = None,
    carrier_name: Optional[str] = None,
    specialty_line: Optional[str] = None,
    q: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List reusable fillable carrier PDF forms saved by this broker or shared across the node."""
    query = db.query(CarrierFormTemplate).filter(
        or_(
            CarrierFormTemplate.user_id == current_user.id,
            CarrierFormTemplate.is_shared == True,
        )
    )
    if carrier_id is not None:
        query = query.filter(CarrierFormTemplate.carrier_id == carrier_id)
    if product_id is not None:
        query = query.filter(CarrierFormTemplate.product_id == product_id)
    if carrier_name:
        query = query.filter(CarrierFormTemplate.carrier_name.ilike(f"%{carrier_name.strip()}%"))
    if specialty_line:
        query = query.filter(CarrierFormTemplate.specialty_line == specialty_line.strip())
    if q:
        term = f"%{q.strip()}%"
        query = query.filter(
            or_(
                CarrierFormTemplate.name.ilike(term),
                CarrierFormTemplate.carrier_name.ilike(term),
                CarrierFormTemplate.filename.ilike(term),
            )
        )
    rows = query.order_by(CarrierFormTemplate.carrier_name.asc(), CarrierFormTemplate.name.asc()).all()
    return [_serialize_template(r) for r in rows]


@router.post("/templates", response_model=CarrierFormTemplateResponse, status_code=status.HTTP_201_CREATED)
async def upload_carrier_form_template(
    pdf_file: UploadFile = File(...),
    name: Optional[str] = Form(None),
    carrier_name: Optional[str] = Form(None),
    specialty_line: str = Form("general_commercial"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Save a blank fillable carrier PDF into the broker's reusable Carrier Form Library."""
    pdf_bytes = await pdf_file.read()
    if not pdf_bytes or not pdf_bytes.startswith(b"%PDF"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please upload a valid PDF file.")

    orig_name = os.path.basename(pdf_file.filename or "carrier_form.pdf")
    safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", orig_name)
    lib_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, "carrier_forms", f"user_{current_user.id}")
    os.makedirs(lib_dir, exist_ok=True)
    file_path = os.path.join(lib_dir, f"tmpl_{uuid.uuid4().hex[:10]}_{safe_name}")
    with open(file_path, "wb") as f:
        f.write(pdf_bytes)

    fields_schema, _is_acro, legal_notice = pdf_esign_service.extract_acroform_fields(pdf_bytes)
    tmpl = CarrierFormTemplate(
        user_id=current_user.id,
        name=(name or "").strip() or os.path.splitext(orig_name)[0].replace("_", " "),
        carrier_name=(carrier_name or "").strip() or None,
        specialty_line=(specialty_line or "general_commercial").strip(),
        filename=orig_name,
        file_path=file_path,
        fields_schema_json=json.dumps(fields_schema),
        legal_notice_text=legal_notice,
    )
    db.add(tmpl)
    db.commit()
    db.refresh(tmpl)
    return _serialize_template(tmpl)


@router.delete("/templates/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_carrier_form_template(
    template_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Delete a saved carrier form template."""
    tmpl = (
        db.query(CarrierFormTemplate)
        .filter(CarrierFormTemplate.id == template_id, CarrierFormTemplate.user_id == current_user.id)
        .first()
    )
    if not tmpl:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Carrier form template not found.")
    db.delete(tmpl)
    db.commit()
    return None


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
    blank_pdf: Optional[UploadFile] = File(None),
    prior_pdf: Optional[UploadFile] = File(None),
    template_id: Optional[int] = Form(None),
    save_as_template: bool = Form(False),
    template_name: Optional[str] = Form(None),
    carrier_name: Optional[str] = Form(None),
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
    Create a fillable carrier PDF session on a submission — either from a saved Carrier Form Template
    (`template_id`) or a newly uploaded blank PDF (optionally saving it to the Carrier Form Library).
    Automatically pre-fills from Client profile + previously saved DB values for this client.
    """
    sub = (
        db.query(Submission)
        .filter(Submission.id == submission_id, Submission.broker_id == current_user.id)
        .first()
    )
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    client_obj = db.query(Client).filter(Client.id == sub.client_id).first()
    esign_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, f"sub_{sub.id}", "esign")
    os.makedirs(esign_dir, exist_ok=True)

    blank_bytes = b""
    orig_blank_name = "renewal_application.pdf"
    if template_id is not None:
        tmpl = (
            db.query(CarrierFormTemplate)
            .filter(
                CarrierFormTemplate.id == template_id,
                or_(
                    CarrierFormTemplate.user_id == current_user.id,
                    CarrierFormTemplate.is_shared == True,
                ),
            )
            .first()
        )
        if not tmpl or not os.path.exists(tmpl.file_path):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Carrier form template not found.")
        with open(tmpl.file_path, "rb") as f:
            blank_bytes = f.read()
        orig_blank_name = tmpl.filename
        if not title:
            title = f"{tmpl.name} — {client_obj.name if client_obj else sub.title}"
    elif blank_pdf is not None:
        blank_bytes = await blank_pdf.read()
        orig_blank_name = os.path.basename(blank_pdf.filename or "renewal_application.pdf")
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please either select a saved Carrier Form Template or upload a blank PDF.",
        )

    if not blank_bytes or not blank_bytes.startswith(b"%PDF"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please upload a valid PDF file for the blank renewal form.",
        )

    safe_blank = re.sub(r"[^a-zA-Z0-9._-]", "_", orig_blank_name)
    blank_path = os.path.join(esign_dir, f"blank_{uuid.uuid4().hex[:10]}_{safe_blank}")
    with open(blank_path, "wb") as f:
        f.write(blank_bytes)

    # Optionally save newly uploaded blank PDF into the broker's reusable Carrier Form Library
    if save_as_template and template_id is None:
        lib_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, "carrier_forms", f"user_{current_user.id}")
        os.makedirs(lib_dir, exist_ok=True)
        lib_path = os.path.join(lib_dir, f"tmpl_{uuid.uuid4().hex[:10]}_{safe_blank}")
        with open(lib_path, "wb") as f:
            f.write(blank_bytes)
        t_fields, _t_acro, t_notice = pdf_esign_service.extract_acroform_fields(blank_bytes)
        db.add(
            CarrierFormTemplate(
                user_id=current_user.id,
                name=(template_name or "").strip() or os.path.splitext(orig_blank_name)[0].replace("_", " "),
                carrier_name=(carrier_name or "").strip() or None,
                specialty_line=sub.specialty_line or "general_commercial",
                filename=orig_blank_name,
                file_path=lib_path,
                fields_schema_json=json.dumps(t_fields),
                legal_notice_text=t_notice,
            )
        )
        db.commit()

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


_PROPOSAL_JOBS: Dict[str, Dict[str, Any]] = {}


def _prune_proposal_jobs() -> None:
    if len(_PROPOSAL_JOBS) > 100:
        oldest_keys = list(_PROPOSAL_JOBS.keys())[:-100]
        for k in oldest_keys:
            _PROPOSAL_JOBS.pop(k, None)


@router.post(
    "/submissions/{submission_id}/generate-proposal-async",
    status_code=status.HTTP_202_ACCEPTED,
)
async def start_generate_proposal_job(
    submission_id: int,
    payload: GenerateProposalFromQuoteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Launch Proposed Summary of Coverage generation asynchronously in the background
    so long-running LLM reasoning on 100+ page quotes never hits Cloudflare's 100s
    HTTP proxy timeout (524). Poll `GET /api/esign/proposal-jobs/{job_id}` until done.
    """
    sub = (
        db.query(Submission)
        .filter(Submission.id == submission_id, Submission.broker_id == current_user.id)
        .first()
    )
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    art = (
        db.query(EvidenceArtifact)
        .filter(
            EvidenceArtifact.id == payload.quote_artifact_id,
            EvidenceArtifact.submission_id == sub.id,
            EvidenceArtifact.broker_id == current_user.id,
        )
        .first()
    )
    if not art:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected quote document not found on this deal.")

    _prune_proposal_jobs()
    job_id = f"prop_{uuid.uuid4().hex[:14]}"
    broker_id = current_user.id
    _PROPOSAL_JOBS[job_id] = {
        "job_id": job_id,
        "broker_id": broker_id,
        "submission_id": submission_id,
        "status": "running",
        "stage": "preprocessing",
        "progress": 8,
        "stage_label": "Loading carrier quote PDF from Evidence Vault...",
        "request": None,
        "error": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    def _update_progress(stage: str, pct: int, label: str) -> None:
        job_rec = _PROPOSAL_JOBS.get(job_id)
        if job_rec:
            job_rec["stage"] = stage
            job_rec["progress"] = pct
            job_rec["stage_label"] = label

    async def _runner() -> None:
        bg_db = SessionLocal()
        try:
            bg_user = bg_db.query(User).filter(User.id == broker_id).first()
            if not bg_user:
                raise RuntimeError("Broker account not found.")
            result = await _execute_generate_proposal(
                submission_id=submission_id,
                payload=payload,
                db=bg_db,
                current_user=bg_user,
                progress_callback=_update_progress,
            )
            _PROPOSAL_JOBS[job_id]["status"] = "completed"
            _PROPOSAL_JOBS[job_id]["stage"] = "completed"
            _PROPOSAL_JOBS[job_id]["progress"] = 100
            _PROPOSAL_JOBS[job_id]["stage_label"] = "Proposed Summary of Coverage ready!"
            _PROPOSAL_JOBS[job_id]["request"] = result
        except HTTPException as he:
            _PROPOSAL_JOBS[job_id]["status"] = "failed"
            _PROPOSAL_JOBS[job_id]["stage"] = "failed"
            _PROPOSAL_JOBS[job_id]["error"] = str(he.detail)
        except Exception as exc:
            logger.exception("Async proposal job %s failed", job_id)
            _PROPOSAL_JOBS[job_id]["status"] = "failed"
            _PROPOSAL_JOBS[job_id]["stage"] = "failed"
            _PROPOSAL_JOBS[job_id]["error"] = str(exc) or "Proposal generation failed."
        finally:
            bg_db.close()

    asyncio.create_task(_runner())
    return {
        "job_id": job_id,
        "status": "running",
        "stage": "preprocessing",
        "progress": 8,
        "stage_label": "Loading carrier quote PDF from Evidence Vault...",
    }


@router.get("/proposal-jobs/{job_id}")
def get_generate_proposal_job_status(
    job_id: str,
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Poll status of an async Proposed Summary of Coverage generation job."""
    job = _PROPOSAL_JOBS.get(job_id)
    if not job or job.get("broker_id") != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal job not found.")
    return {
        "job_id": job["job_id"],
        "status": job["status"],
        "stage": job.get("stage", "running"),
        "progress": job.get("progress", 0),
        "stage_label": job.get("stage_label", ""),
        "request": job["request"],
        "error": job["error"],
    }


@router.post(
    "/submissions/{submission_id}/generate-proposal",
    response_model=SignatureRequestResponse,
    status_code=status.HTTP_201_CREATED,
)
async def generate_proposal_from_quote_artifact(
    submission_id: int,
    payload: GenerateProposalFromQuoteRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Generate an executive Ocean Falls-branded Proposed Summary of Coverage & Instructions to Bind
    fillable PDF directly from ANY selected carrier quote PDF in the deal's Evidence Vault, and
    open it as a signable request ready for review, PDF editing, and Client Sign Link delivery.
    """
    return await _execute_generate_proposal(
        submission_id=submission_id,
        payload=payload,
        db=db,
        current_user=current_user,
    )


async def _execute_generate_proposal(
    submission_id: int,
    payload: GenerateProposalFromQuoteRequest,
    db: Session,
    current_user: User,
    progress_callback: Optional[Callable[[str, int, str], None]] = None,
):
    sub = (
        db.query(Submission)
        .filter(Submission.id == submission_id, Submission.broker_id == current_user.id)
        .first()
    )
    if not sub:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Submission not found.")

    art = (
        db.query(EvidenceArtifact)
        .filter(
            EvidenceArtifact.id == payload.quote_artifact_id,
            EvidenceArtifact.submission_id == sub.id,
            EvidenceArtifact.broker_id == current_user.id,
        )
        .first()
    )
    if not art:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Selected quote document not found on this deal.")

    quote_text = ""
    meta = json.loads(art.metadata_json or "{}")
    quote_filename = meta.get("original_filename") or os.path.basename(art.file_path or "carrier_quote.pdf")

    if art.raw_text_or_transcript:
        try:
            raw_obj = json.loads(art.raw_text_or_transcript)
            segs = raw_obj.get("segments") or raw_obj.get("pages") or []
            if segs:
                quote_text = "\n\n".join(
                    f"[{s.get('reference') or f'Page {i + 1}'}]\n{s.get('text') or ''}"
                    for i, s in enumerate(segs)
                    if s.get("text")
                )
            elif raw_obj.get("text"):
                quote_text = str(raw_obj["text"])
        except Exception:
            quote_text = str(art.raw_text_or_transcript)

    quote_pdf_bytes: Optional[bytes] = None
    if art.file_path and os.path.exists(art.file_path):
        try:
            with open(art.file_path, "rb") as f:
                quote_pdf_bytes = f.read()
        except Exception as e:
            logger.warning("Could not read quote PDF bytes from %s: %s", art.file_path, e)

    if len(quote_text.strip()) < 100 and quote_pdf_bytes:
        quote_text = extract_text_from_pdf_bytes(quote_pdf_bytes)

    if not quote_text.strip() and not quote_pdf_bytes:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not extract readable text from the selected quote PDF.",
        )

    client_obj = db.query(Client).filter(Client.id == sub.client_id).first()

    agency_name = (current_user.agency_name or "").strip()
    if not agency_name or agency_name.lower() == "twincover commercial advisors":
        agency_name = "Ocean Falls Insurance Services Limited"

    raw_mode = (payload.mode or "").strip().lower()
    if raw_mode in ("review_draft", "bind_ready"):
        effective_mode = raw_mode
    else:
        effective_mode = "review_draft" if payload.review_only else "bind_ready"
    is_review_draft = effective_mode == "review_draft"

    audited_pkg = await build_audited_proposal_package(
        quote_text=quote_text,
        client_name=client_obj.name if client_obj else None,
        client_address=getattr(client_obj, "address", None) if client_obj else None,
        brokerage_fee=payload.brokerage_fee or 0.0,
        custom_instructions=payload.custom_instructions,
        quote_filename=quote_filename,
        quote_pdf_bytes=quote_pdf_bytes,
        agency_name=agency_name,
        broker_name=current_user.full_name or "Kevin Day",
        broker_email=current_user.email or "kevin@oceanfallsinsurance.com",
        mode=effective_mode,
        progress_callback=progress_callback,
    )
    proposal_data = audited_pkg["proposal_data"]
    proposal_pdf_bytes = audited_pkg["pdf_bytes"]
    proposal_audit = audited_pkg["proposal_audit"]
    cover_note_text_saved = audited_pkg.get("cover_note_text") or ""

    esign_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, f"sub_{sub.id}", "esign")
    os.makedirs(esign_dir, exist_ok=True)
    safe_client = re.sub(r"[^a-zA-Z0-9._-]", "_", (client_obj.name if client_obj else "Client"))[:40]
    suffix = "_REVIEW_DRAFT" if is_review_draft else ""
    out_filename = f"Proposed_Summary_of_Coverage_{safe_client}{suffix}.pdf"
    blank_path = os.path.join(esign_dir, f"proposal_{uuid.uuid4().hex[:10]}_{out_filename}")
    with open(blank_path, "wb") as f:
        f.write(proposal_pdf_bytes)

    fields_schema, _is_acro, legal_notice = pdf_esign_service.extract_acroform_fields(proposal_pdf_bytes)

    signer_name = (client_obj.primary_contact if client_obj else None) or None
    signer_email = (client_obj.email if client_obj else None) or None
    signer_position = None
    prior_req = (
        db.query(SignatureRequest)
        .filter(
            SignatureRequest.client_id == sub.client_id,
            SignatureRequest.broker_id == current_user.id,
        )
        .order_by(SignatureRequest.updated_at.desc())
        .first()
    )
    if prior_req:
        if not signer_name and prior_req.signer_name:
            signer_name = prior_req.signer_name
        if not signer_email and prior_req.signer_email:
            signer_email = prior_req.signer_email
        if prior_req.signer_position:
            signer_position = prior_req.signer_position

    for f_item in fields_schema:
        low = f"{f_item.get('name', '')} {f_item.get('label', '')}".lower()
        if signer_name and ("print name" in low or "printed_name" in low):
            f_item["value"] = signer_name
            f_item["source_hint"] = "From client profile"
        elif signer_position and "position" in low:
            f_item["value"] = signer_position
            f_item["source_hint"] = "Saved from prior form"

    req_title = (
        (payload.title or "").strip()
        or f"Proposed Summary of Coverage{' (Review Draft)' if is_review_draft else ''} — {client_obj.name if client_obj else sub.title}"
    )
    broker_note = (
        f"Draft for review only — prepared from {proposal_data.get('carrier_name') or 'the carrier quote'}. No signature required until coverage options are finalized."
        if is_review_draft
        else f"Please review your Proposed Summary of Coverage prepared from {proposal_data.get('carrier_name') or 'the carrier quote'}. "
        "To instruct us to bind coverage, please review the limits, deductibles, conditions, and subjectivities, then sign and date the Instructions to Bind on the final page."
    )

    broker_review_flags = proposal_data.get("broker_review_flags") or []
    persisted_proposal = dict(proposal_data)
    persisted_proposal["_mode"] = effective_mode
    persisted_proposal["_quote_filename"] = quote_filename
    persisted_proposal["_cover_note_text"] = cover_note_text_saved[:35000]

    req = SignatureRequest(
        token=secrets.token_urlsafe(32),
        submission_id=sub.id,
        client_id=sub.client_id,
        broker_id=current_user.id,
        title=req_title[:250],
        signer_name=signer_name,
        signer_email=signer_email,
        signer_position=signer_position,
        broker_note=broker_note,
        blank_pdf_path=blank_path,
        blank_pdf_filename=out_filename,
        fields_schema_json=json.dumps(fields_schema),
        broker_review_flags_json=json.dumps(broker_review_flags),
        proposal_data_json=json.dumps(persisted_proposal),
        proposal_audit_json=json.dumps(proposal_audit),
        legal_notice_text=legal_notice,
        status="draft",
        expires_at=datetime.now(timezone.utc) + timedelta(days=14),
    )
    db.add(req)
    db.commit()
    db.refresh(req)

    return _serialize_request(req, db)


@router.post("/requests/{request_id}/regenerate-proposal", response_model=SignatureRequestResponse)
def regenerate_proposal_pdf_without_llm(
    request_id: int,
    payload: RegenerateProposalPdfRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Instantly re-render a Proposed Summary of Coverage PDF with broker-edited metadata
    (Named Insured, Policy Term Start/End, Insurer/MGA, Quote Ref, or Draft vs. Bind-Ready mode)
    WITHOUT re-running the LLM.
    """
    from app.services.quote_summary_validator import validate_and_reconcile_proposal

    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal request not found.")
    if req.status == "signed":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot regenerate a signed document.")
    if not getattr(req, "proposal_data_json", None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="This document was not generated from a proposal payload and cannot be regenerated directly.",
        )

    pdata = json.loads(req.proposal_data_json)
    quote_filename = pdata.get("_quote_filename") or ""
    prev_mode = pdata.get("_mode") or "review_draft"

    if payload.named_insured is not None and payload.named_insured.strip():
        pdata["named_insured"] = payload.named_insured.strip()
    if payload.policy_term_start is not None:
        pdata["policy_term_start"] = payload.policy_term_start.strip()
        pdata["effective_date"] = payload.policy_term_start.strip()
    if payload.policy_term_end is not None:
        pdata["policy_term_end"] = payload.policy_term_end.strip()
        pdata["expiry_date"] = payload.policy_term_end.strip()
    if payload.carrier_name is not None and payload.carrier_name.strip():
        pdata["carrier_name"] = payload.carrier_name.strip()
    if payload.quote_or_policy_ref is not None:
        pdata["quote_or_policy_ref"] = payload.quote_or_policy_ref.strip()
        pdata["quote_reference"] = payload.quote_or_policy_ref.strip()

    # Clear prior term-verification flags if broker explicitly provided both dates
    if pdata.get("policy_term_start") and pdata.get("policy_term_end"):
        pdata["broker_review_flags"] = [
            f for f in (pdata.get("broker_review_flags") or [])
            if f.get("code") not in ("VERIFY_POLICY_TERM_DATES", "POLICY_TERM_IN_PAST")
        ]

    validated = validate_and_reconcile_proposal(
        proposal_data=pdata,
        quote_filename=quote_filename or None,
    )

    raw_mode = (payload.mode or prev_mode or "review_draft").strip().lower()
    effective_mode = raw_mode if raw_mode in ("review_draft", "bind_ready") else "review_draft"
    is_review_draft = effective_mode == "review_draft"

    agency_name = (current_user.agency_name or "").strip()
    if not agency_name or agency_name.lower() == "twincover commercial advisors":
        agency_name = "Ocean Falls Insurance Services Limited"

    proposal_pdf_bytes = generate_proposal_pdf(
        proposal_data=validated,
        agency_name=agency_name,
        broker_name=current_user.full_name or "Kevin Day",
        broker_email=current_user.email or "kevin@oceanfallsinsurance.com",
        quote_filename=quote_filename or None,
        review_only=is_review_draft,
        mode=effective_mode,
    )

    esign_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, f"sub_{req.submission_id}", "esign")
    os.makedirs(esign_dir, exist_ok=True)
    safe_client = re.sub(r"[^a-zA-Z0-9._-]", "_", (validated.get("named_insured") or "Client"))[:40]
    suffix = "_REVIEW_DRAFT" if is_review_draft else ""
    out_filename = f"Proposed_Summary_of_Coverage_{safe_client}{suffix}.pdf"
    new_path = os.path.join(esign_dir, f"proposal_{uuid.uuid4().hex[:10]}_{out_filename}")
    with open(new_path, "wb") as f:
        f.write(proposal_pdf_bytes)

    fields_schema, _is_acro, legal_notice = pdf_esign_service.extract_acroform_fields(proposal_pdf_bytes)
    for f_item in fields_schema:
        low = f"{f_item.get('name', '')} {f_item.get('label', '')}".lower()
        if req.signer_name and ("print name" in low or "printed_name" in low):
            f_item["value"] = req.signer_name
        elif req.signer_position and "position" in low:
            f_item["value"] = req.signer_position

    persisted = dict(validated)
    persisted["_mode"] = effective_mode
    persisted["_quote_filename"] = quote_filename
    cover_note_saved = pdata.get("_cover_note_text") or ""
    persisted["_cover_note_text"] = cover_note_saved

    # Re-run fast deterministic PDF audit (<50ms, no LLM call) so audit badge stays accurate
    from app.services.proposal_audit_service import inspect_rendered_proposal_pdf
    det_check = inspect_rendered_proposal_pdf(
        rendered_pdf_bytes=proposal_pdf_bytes,
        cover_note_text=cover_note_saved,
        proposal_data=validated,
        mode=effective_mode,
    )
    prev_audit = {}
    if getattr(req, "proposal_audit_json", None):
        try:
            prev_audit = json.loads(req.proposal_audit_json) or {}
        except Exception:
            prev_audit = {}
    det_issues = det_check["deterministic_issues"]
    updated_audit = {
        "audit_status": "verified_clean" if not det_issues else "needs_review",
        "engine": prev_audit.get("engine") or "deterministic",
        "page_count": det_check["page_count"],
        "passed": len(det_issues) == 0,
        "repair_passes_run": prev_audit.get("repair_passes_run", 0),
        "checklist": {
            **(prev_audit.get("checklist") or {}),
            "header_term_and_cleanliness": det_check["header_clean"],
        },
        "auto_fixed_issues": prev_audit.get("auto_fixed_issues") or [],
        "remaining_issues": det_issues,
        "advisory_notes": prev_audit.get("advisory_notes") or [],
        "summary": (
            f"Re-verified deterministically after broker header edit ({det_check['page_count']} page(s))."
            if not det_issues
            else f"Deterministic PDF check found {len(det_issues)} item(s) after header edit."
        ),
        "error": None,
    }

    req.blank_pdf_path = new_path
    req.blank_pdf_filename = out_filename
    req.fields_schema_json = json.dumps(fields_schema)
    req.broker_review_flags_json = json.dumps(validated.get("broker_review_flags") or [])
    req.proposal_data_json = json.dumps(persisted)
    req.proposal_audit_json = json.dumps(updated_audit)
    req.legal_notice_text = legal_notice
    req.title = f"Proposed Summary of Coverage{' (Review Draft)' if is_review_draft else ''} — {validated.get('named_insured') or 'Client'}"[:250]
    db.commit()
    db.refresh(req)

    return _serialize_request(req, db)


@router.post("/requests/{request_id}/audit-actions", response_model=SignatureRequestResponse)
async def apply_proposal_audit_actions(
    request_id: int,
    payload: ProposalAuditActionRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Interactive broker triage on E&O Audit findings (persisted to `proposal_audit_json`):
    - `dismiss`: Mark selected issue_ids (or all open items if issue_ids is empty) as `"dismissed"`
      with optional `broker_note`. Instant (<50ms, no LLM call).
    - `reopen`: Flip dismissed issue_ids back to `"open"`. Instant (<50ms, no LLM call).
    - `apply_fixes`: Run a single targeted Agent 1 patch pass for ONLY the broker-selected issue_ids,
      re-validate, re-render the ReportLab PDF, and mark those items `"fixed"`.
    """
    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal request not found.")
    if req.status == "signed":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Cannot modify audit status on a signed document.")
    if not getattr(req, "proposal_audit_json", None):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No E&O audit record found on this document.")

    action = (payload.action or "").strip().lower()
    if action not in ("dismiss", "reopen", "apply_fixes"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid audit action. Use dismiss, reopen, or apply_fixes.")

    audit = recompute_audit_resolution_state(json.loads(req.proposal_audit_json))
    remaining = audit.get("remaining_issues") or []
    now_iso = datetime.now(timezone.utc).isoformat()
    actor = (current_user.full_name or current_user.email or "Broker").strip()
    target_ids = set(payload.issue_ids or [])
    per_notes = payload.per_issue_notes or {}

    if action == "dismiss":
        for item in remaining:
            if (not target_ids and item.get("resolution_status") == "open") or (item.get("id") in target_ids):
                item["resolution_status"] = "dismissed"
                note = (per_notes.get(item["id"]) or payload.broker_note or "").strip() or None
                if note:
                    item["broker_note"] = note
                item["resolved_at"] = now_iso
                item["resolved_by"] = actor
        audit["remaining_issues"] = remaining
        audit = recompute_audit_resolution_state(audit)
        req.proposal_audit_json = json.dumps(audit)
        db.commit()
        db.refresh(req)
        return _serialize_request(req, db)

    if action == "reopen":
        if not target_ids:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select at least one issue_id to reopen.")
        for item in remaining:
            if item.get("id") in target_ids:
                item["resolution_status"] = "open"
                item["resolved_at"] = None
                item["resolved_by"] = None
        audit["remaining_issues"] = remaining
        audit = recompute_audit_resolution_state(audit)
        req.proposal_audit_json = json.dumps(audit)
        db.commit()
        db.refresh(req)
        return _serialize_request(req, db)

    # action == "apply_fixes"
    if not target_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Select at least one audit issue to fix.")
    if not getattr(req, "proposal_data_json", None):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing saved proposal data required to apply fixes.")

    selected_issues = [
        dict(item)
        for item in remaining
        if item.get("id") in target_ids and item.get("resolution_status") != "dismissed"
    ]
    if not selected_issues:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No open/selected issues found to fix.")

    extra_instr = (payload.broker_instructions or "").strip()
    for iss in selected_issues:
        note = (per_notes.get(iss["id"]) or payload.broker_note or "").strip()
        if note:
            iss["patch_instruction"] = f"{iss.get('patch_instruction', '')} Broker guidance: {note}".strip()
        if extra_instr:
            iss["patch_instruction"] = f"{iss.get('patch_instruction', '')} {extra_instr}".strip()

    pdata = json.loads(req.proposal_data_json)
    quote_filename = pdata.get("_quote_filename") or ""
    cover_note_saved = pdata.get("_cover_note_text") or ""
    effective_mode = (pdata.get("_mode") or ("review_draft" if "REVIEW_DRAFT" in (req.blank_pdf_filename or "").upper() else "bind_ready")).strip().lower()
    is_review_draft = effective_mode == "review_draft"

    pay = pdata.get("payment_summary") or {}
    broker_fee_val = 0.0
    if pay.get("brokerage_fee"):
        from app.services.quote_summary_validator import parse_currency
        broker_fee_val = parse_currency(pay.get("brokerage_fee")) or 0.0

    patched_data = await repair_proposal_data_from_audit(
        cover_note_text=cover_note_saved,
        current_proposal_data=pdata,
        critical_issues=selected_issues,
        brokerage_fee=broker_fee_val,
        quote_filename=quote_filename or None,
    )

    agency_name = (current_user.agency_name or "").strip()
    if not agency_name or agency_name.lower() == "twincover commercial advisors":
        agency_name = "Ocean Falls Insurance Services Limited"

    proposal_pdf_bytes = generate_proposal_pdf(
        proposal_data=patched_data,
        agency_name=agency_name,
        broker_name=current_user.full_name or "Kevin Day",
        broker_email=current_user.email or "kevin@oceanfallsinsurance.com",
        quote_filename=quote_filename or None,
        review_only=is_review_draft,
        mode=effective_mode,
    )

    esign_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, f"sub_{req.submission_id}", "esign")
    os.makedirs(esign_dir, exist_ok=True)
    safe_client = re.sub(r"[^a-zA-Z0-9._-]", "_", (patched_data.get("named_insured") or "Client"))[:40]
    suffix = "_REVIEW_DRAFT" if is_review_draft else ""
    out_filename = f"Proposed_Summary_of_Coverage_{safe_client}{suffix}.pdf"
    new_path = os.path.join(esign_dir, f"proposal_{uuid.uuid4().hex[:10]}_{out_filename}")
    with open(new_path, "wb") as f:
        f.write(proposal_pdf_bytes)

    fields_schema, _is_acro, legal_notice = pdf_esign_service.extract_acroform_fields(proposal_pdf_bytes)
    for f_item in fields_schema:
        low = f"{f_item.get('name', '')} {f_item.get('label', '')}".lower()
        if req.signer_name and ("print name" in low or "printed_name" in low):
            f_item["value"] = req.signer_name
        elif req.signer_position and "position" in low:
            f_item["value"] = req.signer_position

    # Mark ONLY the selected issues as "fixed"; leave dismissed and unselected items untouched
    for item in remaining:
        if item.get("id") in target_ids and item.get("resolution_status") != "dismissed":
            item["resolution_status"] = "fixed"
            note = (per_notes.get(item["id"]) or payload.broker_note or "").strip() or None
            if note:
                item["broker_note"] = note
            item["resolved_at"] = now_iso
            item["resolved_by"] = actor

    det_after = inspect_rendered_proposal_pdf(
        rendered_pdf_bytes=proposal_pdf_bytes,
        cover_note_text=cover_note_saved,
        proposal_data=patched_data,
        mode=effective_mode,
    )
    audit["page_count"] = det_after["page_count"]
    audit["remaining_issues"] = remaining
    audit = recompute_audit_resolution_state(audit)

    persisted = dict(patched_data)
    persisted["_mode"] = effective_mode
    persisted["_quote_filename"] = quote_filename
    persisted["_cover_note_text"] = cover_note_saved

    req.blank_pdf_path = new_path
    req.blank_pdf_filename = out_filename
    req.fields_schema_json = json.dumps(fields_schema)
    req.broker_review_flags_json = json.dumps(patched_data.get("broker_review_flags") or [])
    req.proposal_data_json = json.dumps(persisted)
    req.proposal_audit_json = json.dumps(audit)
    req.legal_notice_text = legal_notice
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


@router.get("/requests/{request_id}/blank.pdf")
def get_broker_blank_pdf(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Stream the original blank carrier PDF for the interactive in-PDF canvas editor."""
    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req or not req.blank_pdf_path or not os.path.exists(req.blank_pdf_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blank PDF not found.")
    return FileResponse(
        path=req.blank_pdf_path,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{req.blank_pdf_filename}"',
            "Cache-Control": "no-store, max-age=0",
        },
    )


@router.post("/requests/{request_id}/save-pdf")
def save_completed_pdf_and_sync_db(
    request_id: int,
    payload: SaveCompletedPdfRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Save values typed directly onto the PDF into TwinCover's database (for automatic future
    renewal pre-fill) AND generate the completed carrier PDF (saved to Evidence Vault & ready
    for SignuDoc signature handoff).
    """
    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signature request not found.")
    if not req.blank_pdf_path or not os.path.exists(req.blank_pdf_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blank PDF file missing.")

    fields_schema = json.loads(req.fields_schema_json or "[]")
    vals = payload.values or {}
    for f in fields_schema:
        if f["name"] in vals:
            f["value"] = vals[f["name"]]

    if payload.title is not None and payload.title.strip():
        req.title = payload.title.strip()
    if payload.signer_name is not None:
        req.signer_name = payload.signer_name.strip() or None
    if payload.signer_email is not None:
        req.signer_email = payload.signer_email.strip() or None
    if payload.signer_position is not None:
        req.signer_position = payload.signer_position.strip() or None

    req.fields_schema_json = json.dumps(fields_schema)
    req.filled_values_json = json.dumps(vals)
    db.commit()

    with open(req.blank_pdf_path, "rb") as f:
        blank_bytes = f.read()
    is_acroform = any(f.get("rect") is not None for f in fields_schema)

    completed_bytes = pdf_esign_service.render_filled_preview_pdf(
        blank_pdf_bytes=blank_bytes,
        fields_schema=fields_schema,
        is_acroform=is_acroform,
        current_values=vals,
        signer_name=req.signer_name,
        signer_position=req.signer_position,
        signed_date=payload.signed_date,
    )
    completed_sha256 = hashlib.sha256(completed_bytes).hexdigest()

    artifact_id = req.signed_artifact_id
    if payload.save_to_vault:
        vault_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, f"sub_{req.submission_id}")
        os.makedirs(vault_dir, exist_ok=True)
        base_name = re.sub(r"[^a-zA-Z0-9._-]", "_", os.path.splitext(req.blank_pdf_filename)[0])
        completed_filename = f"{base_name}_COMPLETED.pdf"
        dest_path = os.path.join(vault_dir, f"immutable_{uuid.uuid4().hex[:10]}_{completed_filename}")
        with open(dest_path, "wb") as f:
            f.write(completed_bytes)

        summary_lines = [f"Completed Carrier Form: {req.title}"]
        for f_item in fields_schema:
            v = vals.get(f_item["name"], f_item.get("value"))
            if v not in (None, "", False):
                summary_lines.append(f"{f_item['label']}: {v}")

        art = EvidenceArtifact(
            submission_id=req.submission_id,
            client_id=req.client_id,
            broker_id=current_user.id,
            artifact_type="pdf",
            file_path=dest_path,
            raw_text_or_transcript=json.dumps({
                "artifact_type": "pdf",
                "filename": completed_filename,
                "document_type": "application",
                "document_type_label": "Completed Carrier Form (Ready for SignuDoc)",
                "text": "\n".join(summary_lines),
                "segments": [
                    {
                        "reference": completed_filename,
                        "text": "\n".join(summary_lines)[:3000],
                    }
                ],
                "engine": "TwinCover Direct PDF Form Editor",
            }),
            metadata_json=json.dumps({
                "original_filename": completed_filename,
                "content_type": "application/pdf",
                "file_size": len(completed_bytes),
                "sha256_hash": completed_sha256,
                "is_immutable": True,
                "source": "direct_pdf_editor",
                "signature_request_id": req.id,
            }),
        )
        db.add(art)
        db.commit()
        db.refresh(art)
        artifact_id = art.id
        req.signed_artifact_id = art.id
        db.commit()

    db.refresh(req)
    return {
        "status": "saved",
        "sha256": completed_sha256,
        "artifact_id": artifact_id,
        "request": _serialize_request(req, db),
    }


@router.get("/requests/{request_id}/completed.pdf")
def download_completed_pdf_for_signudoc(
    request_id: int,
    mode: str = "signudoc",
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Download the completed carrier PDF ready for SignuDoc (`mode=signudoc`, clean flattened text
    leaving signature box open) or editable AcroForm (`mode=fillable`).
    """
    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req or not req.blank_pdf_path or not os.path.exists(req.blank_pdf_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file not found.")

    with open(req.blank_pdf_path, "rb") as f:
        blank_bytes = f.read()
    fields_schema = json.loads(req.fields_schema_json or "[]")
    is_acroform = any(f.get("rect") is not None for f in fields_schema)
    saved_vals = json.loads(req.filled_values_json or "{}") if req.filled_values_json else {
        f["name"]: f.get("value", "") for f in fields_schema
    }

    if mode == "fillable":
        pdf_bytes = pdf_esign_service.fill_native_acroform_pdf(
            blank_pdf_bytes=blank_bytes,
            fields_schema=fields_schema,
            current_values=saved_vals,
            signer_name=req.signer_name,
            signer_position=req.signer_position,
        )
        suffix = "FILLABLE"
    else:
        pdf_bytes = pdf_esign_service.render_filled_preview_pdf(
            blank_pdf_bytes=blank_bytes,
            fields_schema=fields_schema,
            is_acroform=is_acroform,
            current_values=saved_vals,
            signer_name=req.signer_name,
            signer_position=req.signer_position,
        )
        suffix = "FOR_SIGNUDOC"

    base = os.path.splitext(req.blank_pdf_filename)[0]
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{base}_{suffix}.pdf"'},
    )


@router.post("/requests/{request_id}/send-signudoc")
async def send_completed_pdf_to_signudoc(
    request_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Push the completed carrier PDF straight to a self-hosted SignuDoc instance via its REST API
    (`SIGNUDOC_API_URL` + `SIGNUDOC_API_KEY` in `backend/.env`).
    """
    if not settings.SIGNUDOC_API_URL or not settings.SIGNUDOC_API_KEY:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="SignuDoc API is not configured yet. Add SIGNUDOC_API_URL and SIGNUDOC_API_KEY to backend/.env (or use 'Download PDF for SignuDoc' to upload manually).",
        )

    req = (
        db.query(SignatureRequest)
        .filter(SignatureRequest.id == request_id, SignatureRequest.broker_id == current_user.id)
        .first()
    )
    if not req or not req.blank_pdf_path or not os.path.exists(req.blank_pdf_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Signature request PDF not found.")
    if not req.signer_email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please enter the signer's email address before sending to SignuDoc.")

    with open(req.blank_pdf_path, "rb") as f:
        blank_bytes = f.read()
    fields_schema = json.loads(req.fields_schema_json or "[]")
    is_acroform = any(f.get("rect") is not None for f in fields_schema)
    saved_vals = json.loads(req.filled_values_json or "{}") if req.filled_values_json else {
        f["name"]: f.get("value", "") for f in fields_schema
    }
    completed_bytes = pdf_esign_service.render_filled_preview_pdf(
        blank_pdf_bytes=blank_bytes,
        fields_schema=fields_schema,
        is_acroform=is_acroform,
        current_values=saved_vals,
        signer_name=req.signer_name,
        signer_position=req.signer_position,
    )

    import base64 as _b64
    import httpx as _httpx

    base_url = settings.SIGNUDOC_API_URL.rstrip("/")
    headers = {
        "Authorization": f"Bearer {settings.SIGNUDOC_API_KEY}",
        "Content-Type": "application/json",
    }
    envelope_payload = {
        "title": req.title,
        "message": req.broker_note or "Please review and sign your completed renewal application.",
        "document": {
            "filename": f"{os.path.splitext(req.blank_pdf_filename)[0]}_COMPLETED.pdf",
            "contentBase64": _b64.b64encode(completed_bytes).decode("ascii"),
        },
        "signers": [
            {
                "name": req.signer_name or "Applicant",
                "email": req.signer_email,
                "role": "Applicant",
            }
        ],
        "metadata": {
            "twincover_request_id": str(req.id),
            "twincover_submission_id": str(req.submission_id),
        },
    }
    try:
        async with _httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(f"{base_url}/api/v1/envelopes", headers=headers, json=envelope_payload)
        if resp.status_code >= 400:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=f"SignuDoc API returned {resp.status_code}: {resp.text[:240]}",
            )
        signudoc_data = resp.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Could not reach SignuDoc at {base_url}: {exc}",
        )

    req.status = "sent"
    db.commit()
    return {
        "status": "sent_to_signudoc",
        "signudoc_response": signudoc_data,
        "request": _serialize_request(req, db),
    }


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


@router.get("/public/{token}/blank.pdf")
def get_public_blank_pdf(token: str, db: Session = Depends(get_db)):
    """Stream the original blank carrier PDF for the client's direct in-PDF interactive editor."""
    req = _get_valid_public_request(token, db)
    if not req.blank_pdf_path or not os.path.exists(req.blank_pdf_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Blank PDF not found.")
    return FileResponse(
        path=req.blank_pdf_path,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'inline; filename="{req.blank_pdf_filename}"',
            "Cache-Control": "no-store, max-age=0",
        },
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

    # Update SignatureRequest record (sync client edits back into both fields_schema_json and filled_values_json)
    submitted_vals = payload.values or {}
    for f_item in fields_schema:
        if f_item["name"] in submitted_vals:
            f_item["value"] = submitted_vals[f_item["name"]]
    req.fields_schema_json = json.dumps(fields_schema)
    req.signer_name = payload.signer_name.strip()
    if payload.signer_position is not None:
        req.signer_position = payload.signer_position.strip() or req.signer_position
    if payload.signer_email is not None:
        req.signer_email = payload.signer_email.strip() or req.signer_email
    req.filled_values_json = json.dumps(submitted_vals)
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

    # Notify broker automatically by email with the sealed signed PDF attached
    broker_obj = db.query(User).filter(User.id == req.broker_id).first()
    client_obj_notify = db.query(Client).filter(Client.id == req.client_id).first()
    if broker_obj and broker_obj.email:
        background_tasks.add_task(
            notification_service.notify_broker_document_signed,
            broker_email=broker_obj.email,
            broker_name=broker_obj.full_name or "",
            document_title=req.title,
            client_name=client_obj_notify.name if client_obj_notify else "Commercial Account",
            signer_name=req.signer_name or "Client Signer",
            signer_position=req.signer_position,
            signer_email=req.signer_email,
            signed_at_iso=now_utc.isoformat(),
            signed_sha256=final_sha256,
            signed_pdf_path=signed_path,
            signed_pdf_filename=signed_filename,
        )

    return {
        "status": "signed",
        "token": req.token,
        "signed_at": now_utc.isoformat(),
        "signed_sha256": final_sha256,
        "signed_artifact_id": art.id,
        "download_url": f"/api/esign/public/{req.token}/signed.pdf",
    }
