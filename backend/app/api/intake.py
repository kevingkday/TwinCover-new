import hmac
import json
import logging
import mimetypes
import os
import uuid
from typing import Any, Dict, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, status
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user, format_intake_email, format_deal_intake_email
from app.models.entities import Client, EvidenceArtifact, InboundEmail, Submission, User
from app.schemas.schemas import (
    DraftEmailReplyRequest,
    DraftEmailReplyResponse,
    InboundEmailResponse,
    IntakeAssignRequest,
    IntakeCreateSubmissionRequest,
    IntakeInboxResponse,
    IntakeWebhookPayload,
)
from app.services.email_intake_service import email_intake_service, infer_prospect_info, extract_candidate_senders
from app.services.job_queue import job_queue
from app.services.multimodal_extractor import SPECIALTY_LINE_TEMPLATES
from app.services.ollama_client import ollama_client
from app.services.rag_service import rag_service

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


@router.get("/{email_id}/attachments/{attachment_index}")
def stream_inbound_email_attachment(
    email_id: int,
    attachment_index: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Stream an attachment from an InboundEmail (either its promoted EvidenceArtifact or staged file)
    inline so the producer can preview PDFs/images directly inside the Intake Inbox drawer.
    """
    email_row = (
        db.query(InboundEmail)
        .filter(InboundEmail.id == email_id, InboundEmail.user_id == current_user.id)
        .first()
    )
    if not email_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inbound email not found.")

    att_list = json.loads(email_row.attachments_meta_json or "[]")
    if attachment_index < 0 or attachment_index >= len(att_list):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attachment not found.")

    att = att_list[attachment_index]
    filename = att.get("filename") or f"attachment_{attachment_index}"
    content_type = att.get("content_type") or mimetypes.guess_type(filename)[0] or "application/octet-stream"

    file_path = None
    if att.get("artifact_id"):
        art = (
            db.query(EvidenceArtifact)
            .filter(
                EvidenceArtifact.id == att["artifact_id"],
                EvidenceArtifact.broker_id == current_user.id,
            )
            .first()
        )
        if art and art.file_path and os.path.exists(art.file_path):
            file_path = art.file_path

    if not file_path and att.get("staged_path") and os.path.exists(att["staged_path"]):
        file_path = att["staged_path"]

    if not file_path:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Attachment file is no longer on disk.")

    safe_disp = filename.replace('"', "'")
    return FileResponse(
        path=file_path,
        media_type=content_type,
        headers={
            "Content-Disposition": f'inline; filename="{safe_disp}"',
            "Cache-Control": "no-store, max-age=0",
        },
    )


async def _retrieve_client_rag_snippets(client_id: Optional[int], query_text: str, top_k: int = 4) -> tuple[list[str], list[str]]:
    """Retrieve top relevant RAG chunks from client_{client_id} ChromaDB collection without invoking a second LLM call."""
    if not client_id or not query_text.strip():
        return [], []
    try:
        collection = rag_service.client.get_collection(name=f"client_{client_id}")
        count = collection.count()
        if count == 0:
            return [], []
        k = min(top_k, count)
        q_embed = await ollama_client.get_embedding(query_text[:1200])
        if q_embed:
            res = collection.query(query_embeddings=[q_embed], n_results=k)
        else:
            res = collection.query(query_texts=[query_text[:1200]], n_results=k)
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        blocks: list[str] = []
        sources: list[str] = []
        for idx, doc in enumerate(docs):
            meta = metas[idx] if idx < len(metas) else {}
            fname = meta.get("filename") or meta.get("source") or f"Document #{idx + 1}"
            sec = meta.get("section") or meta.get("page") or ""
            label = f"{fname} ({sec})" if sec else str(fname)
            if label not in sources:
                sources.append(label)
            blocks.append(f"[Source: {label}]\n{str(doc)[:700]}")
        return blocks, sources
    except Exception as exc:
        logger.debug(f"RAG snippet retrieval skipped for client_{client_id}: {exc}")
        return [], []


async def _generate_contextual_email_reply(
    db: Session,
    current_user: User,
    subject: str,
    thread_text: str,
    latest_from_address: str,
    latest_from_name: Optional[str],
    to_addresses: list[str],
    cc_addresses: list[str],
    submission: Optional[Submission],
    client_obj: Optional[Client],
    payload: DraftEmailReplyRequest,
) -> DraftEmailReplyResponse:
    """
    Generate a concise, broker-ready email reply grounded in the email thread, deal Risk Profile,
    open Checklist items, and client-isolated RAG — with smart To/CC (auto-CC'ing the file intake address).
    """
    producer_email = (current_user.email or "").strip().lower()
    intake_domain = (settings.INTAKE_EMAIL_DOMAIN or "twincover.com").lower()

    # 1. Pick smart default recipient (never reply to ourselves or @twincover.com)
    to_address = (payload.recipient_override or "").strip()
    to_name = None
    if not to_address:
        from_low = (latest_from_address or "").strip().lower()
        if from_low and from_low != producer_email and not from_low.endswith(f"@{intake_domain}"):
            to_address = latest_from_address.strip()
            to_name = (latest_from_name or "").strip() or None
        else:
            candidates = extract_candidate_senders(
                latest_from_address, thread_text, to_addresses, cc_addresses, producer_email
            )
            if candidates:
                to_address = candidates[0]
            elif client_obj and client_obj.email:
                to_address = client_obj.email.strip()
                to_name = client_obj.primary_contact or None

    # 2. Auto-CC file-specific intake address so sent replies file straight back into TwinCover
    cc_address = (
        format_deal_intake_email(current_user.intake_alias, submission.id)
        if submission
        else format_intake_email(current_user.intake_alias)
    )

    # 3. Ensure clean "Re: ..." subject
    clean_subj = (subject or "Insurance Renewal").strip()
    reply_subject = clean_subj if clean_subj.lower().startswith("re:") else f"Re: {clean_subj}"

    # 4. Assemble grounded deal context (Risk Profile + Open Checklist + Client-Isolated RAG)
    grounded_sources: list[str] = [f"Email Thread: {clean_subj[:60]}"]
    context_sections: list[str] = []

    if client_obj:
        context_sections.append(
            f"CLIENT ACCOUNT: {client_obj.name}"
            + (f" | Primary Contact: {client_obj.primary_contact}" if client_obj.primary_contact else "")
            + (f" | Email: {client_obj.email}" if client_obj.email else "")
        )

    if submission:
        try:
            profile = json.loads(submission.extracted_risk_profile_json or "{}")
            filled_profile = []
            if isinstance(profile, dict):
                for k, v in profile.items():
                    if isinstance(v, dict):
                        val = str(v.get("value") or "").strip()
                        if val and val.lower() not in {"not explicitly stated", "not stated", "unknown", "n/a"}:
                            filled_profile.append(f"- {k.replace('_', ' ').title()}: {val}")
            if filled_profile:
                context_sections.append("VERIFIED RISK PROFILE FACTS:\n" + "\n".join(filled_profile[:14]))
                grounded_sources.append("Source-Cited Risk Profile")
        except Exception:
            pass

        try:
            checklist = json.loads(submission.missing_info_checklist_json or "[]")
            open_items = [
                f"- {item.get('item')}"
                for item in checklist
                if isinstance(item, dict) and not item.get("resolved") and item.get("item")
            ]
            if open_items:
                context_sections.append("STILL-OPEN UNDERWRITING ITEMS:\n" + "\n".join(open_items[:8]))
        except Exception:
            pass

    rag_query = f"{clean_subj}\n{payload.instruction or ''}\n{thread_text[-1200:]}"
    rag_blocks, rag_sources = await _retrieve_client_rag_snippets(
        client_obj.id if client_obj else (submission.client_id if submission else None),
        rag_query,
        top_k=4,
    )
    if rag_blocks:
        context_sections.append("CLIENT POLICY & VAULT EXCERPTS (RAG):\n" + "\n\n".join(rag_blocks))
        for src in rag_sources:
            if src not in grounded_sources:
                grounded_sources.append(src)

    broker_first = (current_user.full_name or "Kevin").split()[0]
    agency = current_user.agency_name or "Ocean Falls Insurance Services"
    tone_guidance = {
        "concise": "Keep the reply very brief (3-5 sentences max), direct, and scannable.",
        "warm": "Keep the reply warm, reassuring, and relationship-focused while remaining concise.",
        "professional": "Keep the reply crisp, natural, polite, and commercially sharp (like an experienced Canadian commercial insurance broker).",
    }.get((payload.tone or "professional").lower(), "Keep the reply crisp, natural, and professional.")

    broker_instruction_block = (
        f"\nBROKER'S SPECIFIC DIRECTION FOR THIS REPLY (FOLLOW CAREFULLY):\n{payload.instruction.strip()}\n"
        if payload.instruction and payload.instruction.strip()
        else "\nBROKER'S DIRECTION: Draft the most helpful, accurate next-step reply based on the latest email and verified deal context.\n"
    )

    system_prompt = (
        "You are an expert Canadian commercial insurance broker drafting an email reply on behalf of "
        f"{current_user.full_name or broker_first} at {agency}.\n"
        "STRICT RULES:\n"
        "1. Output ONLY the plain-text email body (greeting, body, sign-off). Do NOT include 'Subject:', 'To:', 'CC:', or markdown code fences.\n"
        "2. Ground every figure, limit, deductible, or equipment/property detail strictly in the provided email thread and deal context. Never invent numbers or make binding coverage promises.\n"
        "3. Use natural human phrasing — no robotic filler ('I hope this email finds you well').\n"
        f"4. {tone_guidance}\n"
        f"5. Sign off simply with:\nThanks,\n\n{broker_first}\n{agency}"
    )

    user_prompt = (
        f"REPLYING TO: {to_name + ' ' if to_name else ''}<{to_address or 'Recipient'}>\n"
        f"SUBJECT: {clean_subj}\n"
        f"{broker_instruction_block}\n"
        f"EMAIL THREAD CONTENT:\n{(thread_text or '(No body text)')[-3500:]}\n\n"
        + ("\n\n".join(context_sections) if context_sections else "")
        + "\n\nWrite the plain-text email reply body now:"
    )

    body = ""
    model_used = getattr(settings, "OLLAMA_PRIMARY_MODEL", None) or getattr(settings, "OLLAMA_FALLBACK_MODEL", "local")
    try:
        generated = await ollama_client.generate(
            prompt=user_prompt,
            system=system_prompt,
            temperature=0.25,
            timeout=60.0,
        )
        body = (generated or "").strip()
        # Strip accidental Subject: header if model included one
        if body.lower().startswith("subject:"):
            parts = body.split("\n", 1)
            body = parts[1].strip() if len(parts) > 1 else body
    except Exception as exc:
        logger.warning(f"Local LLM draft-reply generation failed, using clean template fallback: {exc}")
        model_used = "fallback"

    if not body:
        greet_name = (to_name or "").split()[0] if to_name else "there"
        note_line = (
            f"{payload.instruction.strip()}\n\n"
            if payload.instruction and payload.instruction.strip()
            else "Thank you for the update — we have noted this on your file and will follow up shortly with the next steps.\n\n"
        )
        body = f"Hi {greet_name},\n\n{note_line}Thanks,\n\n{broker_first}\n{agency}"

    return DraftEmailReplyResponse(
        to_address=to_address,
        to_name=to_name,
        cc_address=cc_address,
        subject=reply_subject,
        body=body,
        grounded_sources=grounded_sources[:6],
        model_used=model_used,
    )


@router.post("/{email_id}/draft-reply", response_model=DraftEmailReplyResponse)
async def draft_reply_for_inbound_email(
    email_id: int,
    payload: DraftEmailReplyRequest = DraftEmailReplyRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Generate a contextual AI email reply for an InboundEmail in the Universal Intake Inbox."""
    email_row = (
        db.query(InboundEmail)
        .filter(InboundEmail.id == email_id, InboundEmail.user_id == current_user.id)
        .first()
    )
    if not email_row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Inbound email not found.")

    submission = (
        db.query(Submission)
        .filter(Submission.id == email_row.submission_id, Submission.broker_id == current_user.id)
        .first()
        if email_row.submission_id
        else None
    )
    client_obj = (
        db.query(Client).filter(Client.id == (email_row.client_id or (submission.client_id if submission else None))).first()
        if (email_row.client_id or submission)
        else None
    )

    to_list = json.loads(email_row.to_addresses_json or "[]")
    cc_list = json.loads(email_row.cc_addresses_json or "[]")
    thread_text = (email_row.cleaned_body_text or email_row.body_text or "").strip()

    return await _generate_contextual_email_reply(
        db=db,
        current_user=current_user,
        subject=email_row.subject or "(No Subject)",
        thread_text=thread_text,
        latest_from_address=email_row.from_address,
        latest_from_name=email_row.from_name,
        to_addresses=to_list,
        cc_addresses=cc_list,
        submission=submission,
        client_obj=client_obj,
        payload=payload,
    )


@router.post("/artifacts/{artifact_id}/draft-reply", response_model=DraftEmailReplyResponse)
async def draft_reply_for_vault_email_artifact(
    artifact_id: int,
    payload: DraftEmailReplyRequest = DraftEmailReplyRequest(),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Generate a contextual AI email reply for a consolidated `email_thread` EvidenceArtifact in the Evidence Vault."""
    art = (
        db.query(EvidenceArtifact)
        .filter(EvidenceArtifact.id == artifact_id, EvidenceArtifact.broker_id == current_user.id)
        .first()
    )
    if not art or art.artifact_type != "email_thread":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email thread artifact not found.")

    submission = (
        db.query(Submission)
        .filter(Submission.id == art.submission_id, Submission.broker_id == current_user.id)
        .first()
    )
    client_obj = db.query(Client).filter(Client.id == art.client_id).first() if art.client_id else None

    meta = json.loads(art.metadata_json or "{}")
    raw = json.loads(art.raw_text_or_transcript or "{}") if isinstance(art.raw_text_or_transcript, str) else {}
    subject = meta.get("subject") or raw.get("subject") or meta.get("original_filename") or "Insurance Renewal"
    from_addr = meta.get("from_address") or raw.get("from_address") or ""
    from_name = meta.get("from_name") or raw.get("from_name")
    to_list = raw.get("to_addresses") or []
    cc_list = raw.get("cc_addresses") or []
    thread_text = (raw.get("text") or raw.get("raw_body") or "").strip()

    return await _generate_contextual_email_reply(
        db=db,
        current_user=current_user,
        subject=subject,
        thread_text=thread_text,
        latest_from_address=from_addr,
        latest_from_name=from_name,
        to_addresses=to_list,
        cc_addresses=cc_list,
        submission=submission,
        client_obj=client_obj,
        payload=payload,
    )
