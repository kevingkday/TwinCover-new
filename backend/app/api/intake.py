import hmac
import json
import logging
import uuid
from typing import Any, Dict, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user, format_intake_email
from app.models.entities import Client, InboundEmail, Submission, User
from app.schemas.schemas import (
    InboundEmailResponse,
    IntakeAssignRequest,
    IntakeCreateSubmissionRequest,
    IntakeInboxResponse,
    IntakeWebhookPayload,
)
from app.services.email_intake_service import email_intake_service, infer_prospect_info
from app.services.job_queue import job_queue
from app.services.multimodal_extractor import SPECIALTY_LINE_TEMPLATES

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/intake", tags=["Universal Email Intake"])

VALID_SPECIALTIES = {
    "construction",
    "cyber_ai",
    "marine",
    "environmental",
    "general_commercial",
}


def _verify_intake_secret(secret_header: Optional[str]) -> None:
    expected = settings.INTAKE_WEBHOOK_SECRET or ""
    provided = secret_header or ""
    if not expected or not hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8")):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid intake webhook secret.",
        )


@router.post("/webhook", status_code=status.HTTP_200_OK)
async def receive_intake_webhook(
    payload: IntakeWebhookPayload,
    background_tasks: BackgroundTasks,
    x_twincover_intake_secret: Optional[str] = Header(None, alias="X-TwinCover-Intake-Secret"),
    db: Session = Depends(get_db),
) -> Dict[str, Any]:
    """
    Secured webhook called by the Cloudflare Email Worker (`workers/email-intake`)
    whenever a producer forwards or BCCs an email to `{intake_alias}@{INTAKE_EMAIL_DOMAIN}`.
    """
    _verify_intake_secret(x_twincover_intake_secret)

    try:
        email_row, is_duplicate, job = email_intake_service.process_inbound_email(db=db, payload=payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))

    if job and not is_duplicate:
        session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db.get_bind())
        background_tasks.add_task(job_queue.execute_job, job.id, session_factory)

    user = db.query(User).filter(User.id == email_row.user_id).first()
    serialized = email_intake_service.serialize_inbound_email(db, email_row, user)
    return {
        "status": "duplicate" if is_duplicate else "processed",
        "duplicate": is_duplicate,
        "job_id": job.id if job else None,
        "email": serialized,
    }


@router.get("/inbox", response_model=IntakeInboxResponse)
def get_intake_inbox(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List `needs_review` and recent `auto_matched`/`assigned` emails for the authenticated producer."""
    needs_review_rows = (
        db.query(InboundEmail)
        .filter(
            InboundEmail.user_id == current_user.id,
            InboundEmail.match_status == "needs_review",
        )
        .order_by(InboundEmail.received_at.desc())
        .limit(50)
        .all()
    )
    auto_filed_rows = (
        db.query(InboundEmail)
        .filter(
            InboundEmail.user_id == current_user.id,
            InboundEmail.match_status.in_(["auto_matched", "assigned"]),
        )
        .order_by(InboundEmail.received_at.desc())
        .limit(50)
        .all()
    )

    return IntakeInboxResponse(
        intake_alias=current_user.intake_alias,
        intake_email=format_intake_email(current_user.intake_alias),
        needs_review_count=len(needs_review_rows),
        needs_review=[
            email_intake_service.serialize_inbound_email(db, row, current_user)
            for row in needs_review_rows
        ],
        auto_filed=[
            email_intake_service.serialize_inbound_email(db, row, current_user)
            for row in auto_filed_rows
        ],
    )


@router.post("/{email_id}/assign")
async def assign_inbound_email(
    email_id: int,
    payload: IntakeAssignRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Manually assign an unmatched inbound email to an existing submission and trigger Evidence Vault + AI extraction."""
    email_row = (
        db.query(InboundEmail)
        .filter(InboundEmail.id == email_id, InboundEmail.user_id == current_user.id)
        .first()
    )
    if not email_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inbound email not found.")

    submission = (
        db.query(Submission)
        .filter(Submission.id == payload.submission_id, Submission.broker_id == current_user.id)
        .first()
    )
    if not submission:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Target submission not found.")

    email_row.match_status = "assigned"
    email_row.match_reason = f"Manually assigned to submission #{submission.id}"
    email_row.match_confidence = 1.0
    db.commit()

    artifact_ids, job = email_intake_service.ingest_email_to_submission(
        db=db,
        email_row=email_row,
        submission=submission,
        user=current_user,
        enqueue_job=True,
    )

    if job:
        session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db.get_bind())
        if payload.run_sync:
            await job_queue.execute_job(job.id, session_factory=session_factory)
            db.refresh(job)
        else:
            background_tasks.add_task(job_queue.execute_job, job.id, session_factory)

    return {
        "status": "assigned",
        "submission_id": submission.id,
        "artifact_ids": artifact_ids,
        "job_id": job.id if job else None,
        "email": email_intake_service.serialize_inbound_email(db, email_row, current_user),
    }


@router.post("/{email_id}/create-submission", status_code=status.HTTP_201_CREATED)
async def create_submission_from_email(
    email_id: int,
    payload: IntakeCreateSubmissionRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Create a new Client + Submission pre-filled from the inbound email's detected
    company name and contact email, attach the email + files to the Evidence Vault, and run extraction.
    """
    email_row = (
        db.query(InboundEmail)
        .filter(InboundEmail.id == email_id, InboundEmail.user_id == current_user.id)
        .first()
    )
    if not email_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inbound email not found.")

    inferred_company, inferred_email, inferred_contact = infer_prospect_info(email_row)
    company_name = (payload.client_name or "").strip() or inferred_company
    contact_email = (payload.contact_email or "").strip() or inferred_email
    contact_name = (payload.contact_name or "").strip() or inferred_contact
    spec_line = payload.specialty_line if payload.specialty_line in VALID_SPECIALTIES else "general_commercial"

    # Reuse existing client if exact name exists for this broker, otherwise create
    client_obj = (
        db.query(Client)
        .filter(Client.user_id == current_user.id, Client.name.ilike(company_name))
        .first()
    )
    if not client_obj:
        acct_prefix = "".join(c for c in company_name.upper() if c.isalnum())[:3] or "COM"
        acct_num = f"{acct_prefix}-{uuid.uuid4().hex[:5].upper()}"
        client_obj = Client(
            user_id=current_user.id,
            name=company_name,
            account_number=acct_num,
            primary_contact=contact_name,
            email=contact_email,
            notes=f"Created from inbound email: {email_row.subject}",
            status="active",
        )
        db.add(client_obj)
        db.commit()
        db.refresh(client_obj)

    sub_title = (payload.title or "").strip() or f"{company_name} — {email_row.subject[:80]}"
    spec_tmpl = SPECIALTY_LINE_TEMPLATES.get(spec_line, SPECIALTY_LINE_TEMPLATES["general_commercial"])
    initial_checklist = [
        {
            "id": item["id"],
            "item": item["item"],
            "severity": item["severity"],
            "specialty_line": spec_line,
            "resolved": False,
            "status": "missing",
            "evidence_summary": None,
            "photo_prompt": item.get("photo_prompt"),
            "reason": item["reason"],
            "sub_items": [
                {
                    "id": s["id"],
                    "label": s["label"],
                    "captured": False,
                    "matched_evidence": None,
                    "prompt": s.get("prompt"),
                }
                for s in item.get("sub_items", [])
            ] or None,
        }
        for item in spec_tmpl["checklist"]
    ]

    submission = Submission(
        client_id=client_obj.id,
        broker_id=current_user.id,
        title=sub_title,
        specialty_line=spec_line,
        status="field_capture",
        structured_risk_profile="[]",
        missing_info_checklist=json.dumps(initial_checklist),
    )
    db.add(submission)
    db.commit()
    db.refresh(submission)

    email_row.match_status = "assigned"
    email_row.match_reason = f"Created new submission #{submission.id} from Intake Inbox"
    email_row.match_confidence = 1.0
    db.commit()

    artifact_ids, job = email_intake_service.ingest_email_to_submission(
        db=db,
        email_row=email_row,
        submission=submission,
        user=current_user,
        enqueue_job=True,
    )

    if job:
        session_factory = sessionmaker(autocommit=False, autoflush=False, bind=db.get_bind())
        if payload.run_sync:
            await job_queue.execute_job(job.id, session_factory=session_factory)
            db.refresh(job)
        else:
            background_tasks.add_task(job_queue.execute_job, job.id, session_factory)

    return {
        "status": "created",
        "client_id": client_obj.id,
        "client_name": client_obj.name,
        "submission_id": submission.id,
        "submission_title": submission.title,
        "artifact_ids": artifact_ids,
        "job_id": job.id if job else None,
        "email": email_intake_service.serialize_inbound_email(db, email_row, current_user),
    }


@router.post("/{email_id}/archive")
def archive_inbound_email(
    email_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Dismiss an unwanted or non-client email from the Intake Inbox."""
    email_row = (
        db.query(InboundEmail)
        .filter(InboundEmail.id == email_id, InboundEmail.user_id == current_user.id)
        .first()
    )
    if not email_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inbound email not found.")

    email_row.match_status = "archived"
    email_row.match_reason = "Dismissed by producer"
    db.commit()
    db.refresh(email_row)

    return {
        "status": "archived",
        "email_id": email_row.id,
    }
