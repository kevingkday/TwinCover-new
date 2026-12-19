import base64
import hashlib
import json
import logging
import os
import re
import shutil
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.models.entities import (
    Client,
    EvidenceArtifact,
    ExtractedFields,
    InboundEmail,
    Policy,
    Submission,
    SubmissionJob,
    User,
)
from app.schemas.schemas import IntakeWebhookPayload
from app.services.job_queue import job_queue
from app.services.multimodal_extractor import SPECIALTY_LINE_TEMPLATES

logger = logging.getLogger(__name__)

GENERIC_EMAIL_DOMAINS = {
    "gmail.com",
    "googlemail.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "msn.com",
    "yahoo.com",
    "ymail.com",
    "icloud.com",
    "me.com",
    "mac.com",
    "proton.me",
    "protonmail.com",
    "aol.com",
    "shaw.ca",
    "telus.net",
    "rogers.com",
    "bell.net",
}

VALID_ATTACHMENT_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".doc",
    ".xlsx",
    ".xls",
    ".csv",
    ".png",
    ".jpg",
    ".jpeg",
    ".webp",
    ".txt",
}

EMAIL_REGEX = re.compile(r"([a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,})")


def _as_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Ensure datetimes returned from SQLite (naive UTC) always carry explicit UTC tzinfo."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)
SIGNATURE_LOGO_REGEX = re.compile(r"^(image\d{3}|outlook-[a-z0-9_-]+)\.(png|jpe?g|gif)$", re.I)
COMPANY_ENTITY_REGEX = re.compile(
    r"([A-Z0-9][A-Za-z0-9&'.,\- ]{2,80}?\b(?:Inc\.?|Ltd\.?|Limited|LLC|L\.L\.C\.|Corp\.?|Corporation|LLP|LP|Co\.|Company))",
)


def _extract_company_from_subject(subject: Optional[str]) -> Optional[str]:
    """Extract an insured/company name from a subject line when a legal entity suffix is present."""
    if not subject:
        return None
    cleaned = re.sub(r"^(?:(?:re|fwd|fw)\s*:\s*)+", "", subject.strip(), flags=re.I)
    # Split on common email prefixes like "RUSH - Broker of Record: <Insured> - <Ref>"
    segments = [seg.strip() for seg in re.split(r"[:|—–]", cleaned) if seg.strip()]
    for seg in reversed(segments):
        m = COMPANY_ENTITY_REGEX.search(seg)
        if m:
            candidate = m.group(1).strip(" -–—:,")
            if len(candidate) >= 4:
                return candidate
    m = COMPANY_ENTITY_REGEX.search(cleaned)
    if m:
        candidate = m.group(1).strip(" -–—:,")
        if len(candidate) >= 4:
            return candidate
    return None


def detect_intake_artifact_type(filename: str, content_type: Optional[str] = None) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    ct = (content_type or "").lower()
    if ext in {".jpg", ".jpeg", ".png", ".webp", ".heic", ".bmp", ".gif"} or ct.startswith("image/"):
        return "photo"
    if ext == ".pdf" or ct == "application/pdf":
        return "pdf"
    if ext in {".xlsx", ".xls", ".csv", ".tsv"} or "spreadsheet" in ct or "csv" in ct:
        return "spreadsheet"
    return "text_note"


def extract_domain(email_address: Optional[str]) -> Optional[str]:
    if not email_address or "@" not in email_address:
        return None
    return email_address.strip().lower().split("@")[-1].strip("> ")


def _normalize_thread_subject(subject: Optional[str]) -> str:
    """Normalize an email subject for thread grouping by stripping Re:/Fwd:/FW: prefixes."""
    if not subject:
        return "(no subject)"
    s = re.sub(r"^(?:(?:re|fwd|fw|aw)\s*:\s*)+", "", subject.strip(), flags=re.I)
    s = re.sub(r"\s+", " ", s).strip().lower()
    return s or "(no subject)"


def _compute_thread_key(submission_id: int, subject: Optional[str]) -> str:
    """Deterministic per-deal thread identifier used to consolidate artifacts and RAG chunks."""
    norm = _normalize_thread_subject(subject)
    return hashlib.sha1(f"sub:{submission_id}:{norm}".encode("utf-8")).hexdigest()[:12]


def clean_email_body(body_text: Optional[str]) -> str:
    """
    Trim trailing quoted reply chains, forwarded headers, and boilerplate email signatures
    so only the newest message delta is extracted for UI snippets and update logs.
    """
    if not body_text:
        return ""
    raw = body_text.replace("\r\n", "\n").replace("\r", "\n").strip()
    lines = raw.split("\n")
    cleaned_lines: List[str] = []

    for idx, line in enumerate(lines):
        stripped = line.strip()
        # Trim classic signature delimiter
        if stripped in {"--", "-- ", "___", "____"} and idx > 0:
            break
        # Trim mobile footers & confidentiality blocks
        if re.match(r"^(Sent from my (iPhone|iPad|Android|Galaxy)|Get Outlook for )", stripped, re.I):
            break
        if re.match(r"^(CONFIDENTIALITY NOTICE|This e-?mail and any attachments are confidential)", stripped, re.I):
            break
        # Trim quoted reply / forward chains ONLY if we already have meaningful content above
        if cleaned_lines:
            if (
                re.match(r"^On .+ wrote:\s*$", stripped)
                or re.match(r"^-{2,}\s*(?:Original Message|Forwarded message)\s*-{2,}$", stripped, re.I)
                or re.match(r"^Begin forwarded message:\s*$", stripped, re.I)
                or stripped.startswith(">")
            ):
                break
            # Gmail wrapped "On Wed, Dec 9, 2026 at 12:04 PM ... \n wrote:"
            if re.match(r"^On\s+(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun|[A-Z][a-z]{2,8}\s+\d)", stripped) and idx + 1 < len(lines) and "wrote:" in lines[idx + 1]:
                break
            # Outlook inline quote header: "From: ..." followed shortly by "Sent:" or "Date:"
            if re.match(r"^From:\s+.+", stripped, re.I):
                lookahead = "\n".join(lines[idx + 1 : idx + 4])
                if re.search(r"^(?:Sent|Date):\s+", lookahead, re.I | re.M):
                    break
        if stripped.startswith(">"):
            continue
        cleaned_lines.append(line)

    result = "\n".join(cleaned_lines).strip()
    return result if result else raw[:4000]


def extract_candidate_senders(
    from_address: str,
    body_text: str,
    to_addresses: List[str],
    cc_addresses: List[str],
    producer_email: str,
) -> List[str]:
    """
    Collect candidate external emails from `from_address`, forwarded headers (`From`/`To`/`Cc`)
    and reply attributions inside `body_text`, and non-intake `to`/`cc` addresses.
    """
    candidates: List[str] = []
    producer_lower = (producer_email or "").strip().lower()
    producer_domain = extract_domain(producer_lower)
    intake_domain = settings.INTAKE_EMAIL_DOMAIN.lower()

    def _add(addr: str):
        e = (addr or "").strip().lower().strip("<>.,;:'\"")
        if not e or "@" not in e:
            return
        dom = extract_domain(e)
        if e == producer_lower or e.endswith(f"@{intake_domain}"):
            return
        if producer_domain and producer_domain not in GENERIC_EMAIL_DOMAINS and dom == producer_domain:
            return
        if e not in candidates:
            candidates.append(e)

    _add(from_address)

    # Unfold soft line wraps around angle-bracketed emails (common in Gmail plain-text forwards)
    unfolded_body = re.sub(r"<\s*\r?\n\s*", "<", body_text or "")
    unfolded_body = re.sub(r"\s*\r?\n\s*>", ">", unfolded_body)

    # 1. Forwarded headers inside body (From / Sender / Reply-To / To / Cc)
    for match in re.finditer(r"(?im)^\s*(?:From|Sender|Reply-To|To|Cc)\s*:\s*(.+)$", unfolded_body):
        for found_email in EMAIL_REGEX.findall(match.group(1)):
            _add(found_email)

    # 2. Envelope To / CC recipients (critical for BCC workflows where producer sends to client + BCCs intake)
    for addr in list(to_addresses or []) + list(cc_addresses or []):
        for found_email in EMAIL_REGEX.findall(addr):
            _add(found_email)

    # 3. Quoted reply attribution lines & signature email addresses anywhere in body
    for found_email in EMAIL_REGEX.findall(unfolded_body):
        _add(found_email)

    return candidates


def _extract_name_for_email(
    target_email: str,
    body_text: str,
    fallback_from_email: str,
    fallback_from_name: Optional[str],
) -> Optional[str]:
    """Extract the display name paired with `target_email` in forwarded headers or reply quotes."""
    if not target_email:
        return None
    target_low = target_email.strip().lower()
    if target_low == (fallback_from_email or "").strip().lower() and fallback_from_name:
        return fallback_from_name.strip()

    unfolded = re.sub(r"<\s*\r?\n\s*", "<", body_text or "")
    unfolded = re.sub(r"\s*\r?\n\s*>", ">", unfolded)
    escaped = re.escape(target_low)

    # Match "Aidan Northcott <aidan.northcott@terrasense.ca>" on header or quote lines
    m = re.search(
        rf"(?:(?:From|To|Cc|Sender|Reply-To)\s*:\s*|at\s+\d{{1,2}}:\d{{2}}\s*(?:AM|PM)\s+)?([A-Z][A-Za-z.'\-]+(?:\s+[A-Z][A-Za-z.'\-]+){{0,3}})\s*<{escaped}>",
        unfolded,
        re.I,
    )
    if m:
        name = m.group(1).strip(" \"',")
        if name and not re.match(r"^(?:From|To|Cc|Date|Subject|On|At|Sent)$", name, re.I):
            return name
    return None


def _extract_company_from_domain_in_body(domain: str, body_text: str) -> Optional[str]:
    """If the domain stem appears with proper branding or legal suffix in body (e.g. 'TerraSense Inc.'), use it."""
    if not domain or domain in GENERIC_EMAIL_DOMAINS:
        return None
    stem = domain.split(".")[0].replace("-", " ").replace("_", " ").strip()
    if len(stem) < 3:
        return None
    # Look for exact branded casing + optional legal suffix in body
    m = re.search(
        rf"\b({re.escape(stem)}(?:\s+[A-Z][A-Za-z0-9&'\-]+){{0,3}}\s+(?:Inc\.?|Ltd\.?|Limited|LLC|Corp\.?|Corporation|LLP|LP))\b",
        body_text or "",
        re.I,
    )
    if m:
        return m.group(1).strip()
    m2 = re.search(rf"\b({re.escape(stem)})\b", body_text or "", re.I)
    if m2:
        raw_match = m2.group(1)
        # Keep mixed-case branding like "TerraSense" if not all-lowercase
        if any(ch.isupper() for ch in raw_match):
            return raw_match
    return " ".join(w.capitalize() for w in stem.split())


def infer_prospect_info(email_row: InboundEmail) -> Tuple[str, str, Optional[str]]:
    """Infer a sensible default (client_name, contact_email, contact_name) for '+ New Submission'."""
    to_addrs = json.loads(email_row.to_addresses_json or "[]")
    cc_addrs = json.loads(email_row.cc_addresses_json or "[]")
    producer_email = email_row.user.email if email_row.user else ""
    body_text = email_row.body_text or ""

    candidates = extract_candidate_senders(
        email_row.from_address,
        body_text,
        to_addrs,
        cc_addrs,
        producer_email,
    )
    contact_email = candidates[0] if candidates else ""
    contact_name = _extract_name_for_email(
        contact_email,
        body_text,
        email_row.from_address,
        email_row.from_name,
    )
    domain = extract_domain(contact_email)

    subject_company = _extract_company_from_subject(email_row.subject)
    if subject_company:
        company_name = subject_company
    elif domain and domain not in GENERIC_EMAIL_DOMAINS:
        company_name = _extract_company_from_domain_in_body(domain, body_text) or "New Commercial Prospect"
    elif contact_name:
        company_name = contact_name
    else:
        subj = re.sub(r"^(?:(?:re|fwd|fw)\s*:\s*)+", "", email_row.subject or "", flags=re.I).strip()
        company_name = subj[:60] if subj else "New Commercial Prospect"

    return company_name, contact_email, contact_name


class EmailIntakeService:
    """
    Universal Forward & BCC Email Intake Service.
    Handles webhook ingestion, deduplication, deterministic tenant-scoped auto-matching,
    Immutable Evidence Vault archiving, and background AI extraction.
    """

    def _stage_attachments(
        self,
        email_id: int,
        attachments: List[Any],
    ) -> List[Dict[str, Any]]:
        """Persist raw attachment binaries into staging until ingested into a deal's Evidence Vault."""
        staged_meta: List[Dict[str, Any]] = []
        if not attachments:
            return staged_meta

        stage_dir = os.path.join(settings.INTAKE_STAGING_DIR, f"email_{email_id}")
        os.makedirs(stage_dir, exist_ok=True)

        for idx, att in enumerate(attachments):
            filename = os.path.basename(att.filename or f"attachment_{idx}.bin")
            ext = os.path.splitext(filename)[1].lower()
            content_type = att.content_type or "application/octet-stream"
            raw_bytes = b""
            if att.content_base64:
                try:
                    raw_bytes = base64.b64decode(att.content_base64)
                except Exception as exc:
                    logger.warning(f"Failed to base64-decode attachment {filename}: {exc}")
                    continue

            if not raw_bytes:
                continue

            # Skip common Outlook/Gmail inline signature logo images under 60KB
            if SIGNATURE_LOGO_REGEX.match(filename) and len(raw_bytes) < 60 * 1024:
                continue

            # Keep valid document/image attachments (or anything >=10KB)
            if ext and ext not in VALID_ATTACHMENT_EXTENSIONS and len(raw_bytes) < 10240:
                continue

            safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", filename)
            staged_path = os.path.join(stage_dir, f"{idx}_{safe_name}")
            with open(staged_path, "wb") as f:
                f.write(raw_bytes)

            staged_meta.append({
                "filename": filename,
                "content_type": content_type,
                "size": len(raw_bytes),
                "sha256_hash": hashlib.sha256(raw_bytes).hexdigest(),
                "staged_path": staged_path,
                "artifact_type": detect_intake_artifact_type(filename, content_type),
                "artifact_id": None,
            })

        return staged_meta

    def compute_ranked_suggestions(
        self,
        db: Session,
        user: User,
        from_address: str,
        subject: str,
        body_text: str,
        to_addresses: List[str],
        cc_addresses: List[str],
    ) -> List[Dict[str, Any]]:
        """Rank candidate active submissions for this broker when an email needs review."""
        submissions = (
            db.query(Submission)
            .filter(Submission.broker_id == user.id)
            .order_by(Submission.updated_at.desc())
            .all()
        )
        if not submissions:
            return []

        clients_by_id = {
            c.id: c for c in db.query(Client).filter(Client.user_id == user.id).all()
        }
        candidate_emails = extract_candidate_senders(
            from_address, body_text, to_addresses, cc_addresses, user.email
        )
        producer_domain = extract_domain(user.email)
        candidate_domains = {
            d for d in (extract_domain(e) for e in candidate_emails)
            if d and d not in GENERIC_EMAIL_DOMAINS and d != producer_domain
        }
        searchable_text = f"{subject or ''}\n{body_text or ''}".lower()

        scored: List[Dict[str, Any]] = []
        for sub in submissions:
            client_obj = clients_by_id.get(sub.client_id)
            if not client_obj:
                continue
            score = 0.0
            reasons: List[str] = []

            client_email = (client_obj.email or "").strip().lower()
            client_domain = extract_domain(client_email)

            if client_email and client_email in candidate_emails:
                score += 0.90
                reasons.append(f"Contact email match ({client_email})")
            elif client_domain and client_domain in candidate_domains:
                score += 0.80
                reasons.append(f"Domain match (@{client_domain})")

            if client_obj.name and len(client_obj.name) >= 3 and client_obj.name.lower() in searchable_text:
                score += 0.70
                reasons.append(f"Client name in subject/body ({client_obj.name})")

            if sub.title and len(sub.title) >= 4 and sub.title.lower() in searchable_text:
                score += 0.50
                reasons.append("Submission title mentioned")

            if score > 0:
                scored.append({
                    "submission_id": sub.id,
                    "title": sub.title,
                    "client_name": client_obj.name,
                    "score": round(min(score, 0.99), 2),
                    "reason": "; ".join(reasons),
                })

        scored.sort(key=lambda x: x["score"], reverse=True)
        return scored[:5]

    def match_inbound_email(
        self,
        db: Session,
        user: User,
        payload: IntakeWebhookPayload,
    ) -> Tuple[Optional[Submission], str, str, float, List[Dict[str, Any]]]:
        """
        Deterministic 5-step auto-matching waterfall strictly scoped to `user.id`:
        1. Explicit `+deal-{submission_id}` tag -> auto_matched (1.0)
        2. `In-Reply-To` / `References` matches a previously filed `inbound_emails.message_id` -> auto_matched (0.98)
        3. Sender or forwarded sender email/domain (excl. generic & producer domains) uniquely matches 1 active deal -> auto_matched (0.92)
        4. Policy number or exact client company name in subject/headers uniquely matches 1 active deal -> auto_matched (0.88)
        5. Ambiguous (2+ deals) or unknown prospect -> needs_review with ranked suggestions.
        """
        # Step 1: Explicit +deal-{submission_id} tag
        if payload.deal_submission_id is not None:
            direct_sub = (
                db.query(Submission)
                .filter(
                    Submission.id == payload.deal_submission_id,
                    Submission.broker_id == user.id,
                )
                .first()
            )
            if direct_sub:
                return (
                    direct_sub,
                    "auto_matched",
                    f"Matched via file reference (+f{direct_sub.id})",
                    1.0,
                    [],
                )

        # Step 2: In-Reply-To / References thread matching
        thread_ids: List[str] = []
        if payload.in_reply_to:
            thread_ids.append(payload.in_reply_to.strip())
        if payload.references:
            for ref in payload.references:
                if ref and ref.strip() not in thread_ids:
                    thread_ids.append(ref.strip())

        if thread_ids:
            prior_email = (
                db.query(InboundEmail)
                .filter(
                    InboundEmail.user_id == user.id,
                    InboundEmail.submission_id.isnot(None),
                    InboundEmail.message_id.in_(thread_ids),
                )
                .order_by(InboundEmail.created_at.desc())
                .first()
            )
            if prior_email and prior_email.submission_id:
                thread_sub = (
                    db.query(Submission)
                    .filter(
                        Submission.id == prior_email.submission_id,
                        Submission.broker_id == user.id,
                    )
                    .first()
                )
                if thread_sub:
                    return (
                        thread_sub,
                        "auto_matched",
                        f"Matched via reply thread (In-Reply-To {prior_email.message_id})",
                        0.98,
                        [],
                    )

        # Load broker's clients & active submissions
        broker_clients = db.query(Client).filter(Client.user_id == user.id).all()
        broker_subs = (
            db.query(Submission)
            .filter(Submission.broker_id == user.id)
            .order_by(Submission.updated_at.desc())
            .all()
        )
        active_subs = [s for s in broker_subs if s.status != "bound"] or broker_subs
        subs_by_client: Dict[int, List[Submission]] = {}
        for s in active_subs:
            subs_by_client.setdefault(s.client_id, []).append(s)

        # Step 3: Sender or forwarded sender email/domain matching
        candidate_emails = extract_candidate_senders(
            payload.from_address,
            payload.body_text or "",
            payload.to_addresses,
            payload.cc_addresses,
            user.email,
        )
        producer_domain = extract_domain(user.email)
        candidate_domains = {
            d for d in (extract_domain(e) for e in candidate_emails)
            if d and d not in GENERIC_EMAIL_DOMAINS and d != producer_domain
        }

        matched_subs_step3: List[Submission] = []
        matched_reason_step3 = ""
        for client_obj in broker_clients:
            c_email = (client_obj.email or "").strip().lower()
            c_domain = extract_domain(c_email)
            is_match = False
            reason = ""
            if c_email and c_email in candidate_emails:
                is_match = True
                reason = f"Matched via sender email ({c_email})"
            elif c_domain and c_domain in candidate_domains:
                is_match = True
                reason = f"Matched via corporate domain (@{c_domain})"
            if is_match:
                for s in subs_by_client.get(client_obj.id, []):
                    if s not in matched_subs_step3:
                        matched_subs_step3.append(s)
                        matched_reason_step3 = reason

        if len(matched_subs_step3) == 1:
            return (
                matched_subs_step3[0],
                "auto_matched",
                matched_reason_step3,
                0.92,
                [],
            )

        # Step 4: Policy number or exact client company name in subject/headers
        header_and_subject = " ".join(
            [
                payload.subject or "",
                payload.from_name or "",
                " ".join(payload.to_addresses or []),
                " ".join(payload.cc_addresses or []),
            ]
        ).lower()

        matched_subs_step4: List[Submission] = []
        matched_reason_step4 = ""

        # 4a. Check policy numbers belonging to this broker's clients
        client_ids = [c.id for c in broker_clients]
        if client_ids:
            policy_rows = (
                db.query(Policy, ExtractedFields)
                .join(ExtractedFields, ExtractedFields.policy_id == Policy.id)
                .filter(Policy.client_id.in_(client_ids))
                .all()
            )
            for pol, ef in policy_rows:
                pnum = (ef.policy_number or "").strip()
                if len(pnum) >= 4 and pnum.lower() in header_and_subject:
                    for s in subs_by_client.get(pol.client_id, []):
                        if s not in matched_subs_step4:
                            matched_subs_step4.append(s)
                            matched_reason_step4 = f"Matched via policy number ({pnum})"

        # 4b. Check exact client company name in subject/headers
        if not matched_subs_step4:
            for client_obj in broker_clients:
                cname = (client_obj.name or "").strip()
                if len(cname) >= 3 and cname.lower() in header_and_subject:
                    for s in subs_by_client.get(client_obj.id, []):
                        if s not in matched_subs_step4:
                            matched_subs_step4.append(s)
                            matched_reason_step4 = f"Matched via client name ({cname})"

        if len(matched_subs_step4) == 1:
            return (
                matched_subs_step4[0],
                "auto_matched",
                matched_reason_step4,
                0.88,
                [],
            )

        # Step 5: Ambiguous (2+ candidates) or unknown prospect -> needs_review
        suggestions = self.compute_ranked_suggestions(
            db=db,
            user=user,
            from_address=payload.from_address,
            subject=payload.subject,
            body_text=payload.body_text or "",
            to_addresses=payload.to_addresses,
            cc_addresses=payload.cc_addresses,
        )
        if len(matched_subs_step3) >= 2 or len(matched_subs_step4) >= 2:
            review_reason = "Multiple active submissions matched; please confirm target deal."
        else:
            review_reason = "No existing active submission matched; assign to a deal or create a new submission."

        return (None, "needs_review", review_reason, 0.0, suggestions)

    def ingest_email_to_submission(
        self,
        db: Session,
        email_row: InboundEmail,
        submission: Submission,
        user: User,
        enqueue_job: bool = True,
    ) -> Tuple[List[int], Optional[SubmissionJob]]:
        """
        Save the raw email thread as an immutable `email_thread` EvidenceArtifact
        and promote every valid attachment into the submission's Evidence Vault,
        then enqueue a `submission_jobs` extraction job.
        """
        vault_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, f"sub_{submission.id}")
        os.makedirs(vault_dir, exist_ok=True)

        created_artifact_ids: List[int] = []
        attachments_meta: List[Dict[str, Any]] = json.loads(email_row.attachments_meta_json or "[]")
        linked_attachment_refs: List[Dict[str, Any]] = []

        # 1. Promote staged attachments into the Immutable Evidence Vault (deduplicated by SHA-256 per deal)
        existing_sub_artifacts = (
            db.query(EvidenceArtifact)
            .filter(EvidenceArtifact.submission_id == submission.id)
            .all()
        )
        existing_att_by_sha: Dict[str, EvidenceArtifact] = {}
        for ea in existing_sub_artifacts:
            if ea.artifact_type == "email_thread":
                continue
            try:
                ea_meta = json.loads(ea.metadata_json or "{}")
            except Exception:
                ea_meta = {}
            sha_val = ea_meta.get("sha256_hash")
            if sha_val:
                existing_att_by_sha[sha_val] = ea

        for att in attachments_meta:
            staged_path = att.get("staged_path")
            if not staged_path or not os.path.exists(staged_path):
                continue
            orig_filename = att.get("filename") or os.path.basename(staged_path)
            with open(staged_path, "rb") as f:
                file_bytes = f.read()
            file_sha = hashlib.sha256(file_bytes).hexdigest()
            art_type = att.get("artifact_type") or detect_intake_artifact_type(orig_filename, att.get("content_type"))

            if file_sha in existing_att_by_sha:
                dup_art = existing_att_by_sha[file_sha]
                att["artifact_id"] = dup_art.id
                att["deduplicated"] = True
                linked_attachment_refs.append({
                    "artifact_id": dup_art.id,
                    "artifact_key": f"art_{dup_art.id}",
                    "filename": orig_filename,
                    "artifact_type": dup_art.artifact_type,
                    "size": len(file_bytes),
                })
                continue

            safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", orig_filename)
            dest_path = os.path.join(vault_dir, f"immutable_{uuid.uuid4().hex[:10]}_{safe_name}")
            shutil.copy2(staged_path, dest_path)

            att_meta = {
                "original_filename": orig_filename,
                "content_type": att.get("content_type") or "application/octet-stream",
                "file_size": len(file_bytes),
                "sha256_hash": file_sha,
                "is_immutable": True,
                "source": "email_intake",
                "inbound_email_id": email_row.id,
                "email_subject": email_row.subject,
                "email_from": email_row.from_address,
            }
            att_art = EvidenceArtifact(
                submission_id=submission.id,
                client_id=submission.client_id,
                broker_id=user.id,
                artifact_type=art_type,
                file_path=dest_path,
                metadata_json=json.dumps(att_meta),
            )
            db.add(att_art)
            db.commit()
            db.refresh(att_art)

            existing_att_by_sha[file_sha] = att_art
            att["artifact_id"] = att_art.id
            created_artifact_ids.append(att_art.id)
            linked_attachment_refs.append({
                "artifact_id": att_art.id,
                "artifact_key": f"art_{att_art.id}",
                "filename": orig_filename,
                "artifact_type": art_type,
                "size": len(file_bytes),
            })

        email_row.attachments_meta_json = json.dumps(attachments_meta)

        # 2. Consolidate into 1 canonical `email_thread` EvidenceArtifact per thread per deal
        #    (keeps only the most recent email's full text for RAG/tokens + a compact per-turn updates_log)
        received_dt = _as_utc(email_row.received_at) if isinstance(email_row.received_at, datetime) else None
        received_iso = (
            received_dt.isoformat()
            if received_dt is not None
            else str(email_row.received_at or datetime.now(timezone.utc).isoformat())
        )
        received_short = received_iso[:16].replace("T", " ")
        to_list = json.loads(email_row.to_addresses_json or "[]")
        cc_list = json.loads(email_row.cc_addresses_json or "[]")

        norm_subject = _normalize_thread_subject(email_row.subject)
        thread_key = _compute_thread_key(submission.id, email_row.subject)

        # Find an existing canonical thread artifact on this deal (by thread_key, in_reply_to, or normalized subject)
        existing_thread_art: Optional[EvidenceArtifact] = None
        existing_thread_meta: Dict[str, Any] = {}
        for ea in existing_sub_artifacts:
            if ea.artifact_type != "email_thread":
                continue
            try:
                ea_meta = json.loads(ea.metadata_json or "{}")
            except Exception:
                ea_meta = {}
            ea_msg_ids = set(ea_meta.get("message_ids") or [])
            if ea_meta.get("message_id"):
                ea_msg_ids.add(ea_meta["message_id"])
            if (
                ea_meta.get("thread_key") == thread_key
                or (email_row.in_reply_to and email_row.in_reply_to in ea_msg_ids)
                or _normalize_thread_subject(ea_meta.get("subject")) == norm_subject
            ):
                existing_thread_art = ea
                existing_thread_meta = ea_meta
                if ea_meta.get("thread_key"):
                    thread_key = ea_meta["thread_key"]
                break

        raw_email_document = (
            f"From: {email_row.from_name + ' ' if email_row.from_name else ''}<{email_row.from_address}>\n"
            f"To: {', '.join(to_list)}\n"
            + (f"Cc: {', '.join(cc_list)}\n" if cc_list else "")
            + f"Date: {received_iso}\n"
            + f"Subject: {email_row.subject}\n"
            + f"Message-ID: {email_row.message_id}\n"
            + "---\n\n"
            + (email_row.body_text or "")
        )
        raw_bytes = raw_email_document.encode("utf-8")
        raw_sha256 = hashlib.sha256(raw_bytes).hexdigest()
        safe_subj = re.sub(r"[^a-zA-Z0-9_-]", "_", (email_row.subject or "email")[:40]).strip("_") or "email"
        email_file_path = os.path.join(
            vault_dir, f"thread_{thread_key}_{safe_subj}.txt"
        )
        with open(email_file_path, "wb") as f:
            f.write(raw_bytes)

        # Remove superseded per-email txt file if we consolidated onto a new canonical thread path
        if (
            existing_thread_art
            and existing_thread_art.file_path
            and existing_thread_art.file_path != email_file_path
            and os.path.exists(existing_thread_art.file_path)
        ):
            try:
                os.remove(existing_thread_art.file_path)
            except OSError:
                pass

        citation_ref = f"Email Thread: {email_row.subject or '(No Subject)'} (Latest {received_short})"
        cleaned_delta = clean_email_body(email_row.body_text) or (email_row.cleaned_body_text or "").strip()
        latest_full_text = (email_row.body_text or cleaned_delta or "").strip()

        # Build compact per-turn updates_log (records what changed without storing duplicate full bodies)
        prior_updates_log: List[Dict[str, Any]] = list(existing_thread_meta.get("updates_log") or [])
        if existing_thread_art and not prior_updates_log and existing_thread_meta.get("inbound_email_id"):
            prior_updates_log.append({
                "inbound_email_id": existing_thread_meta.get("inbound_email_id"),
                "message_id": existing_thread_meta.get("message_id"),
                "from_address": existing_thread_meta.get("from_address"),
                "from_name": existing_thread_meta.get("from_name"),
                "subject": existing_thread_meta.get("subject"),
                "received_at": existing_thread_meta.get("received_at"),
                "sha256_hash": existing_thread_meta.get("sha256_hash"),
                "delta_summary": "",
                "uw_updates": [],
            })

        if not any(u.get("message_id") == email_row.message_id for u in prior_updates_log):
            prior_updates_log.append({
                "inbound_email_id": email_row.id,
                "message_id": email_row.message_id,
                "from_address": email_row.from_address,
                "from_name": email_row.from_name,
                "subject": email_row.subject,
                "received_at": received_iso,
                "sha256_hash": raw_sha256,
                "delta_summary": cleaned_delta[:350],
                "attachments": [ref.get("filename") for ref in linked_attachment_refs if ref.get("filename")],
            })

        # Merge linked attachments across turns (deduplicated by artifact_id)
        merged_atts_by_id: Dict[int, Dict[str, Any]] = {}
        for ref in (existing_thread_meta.get("linked_attachments") or []) + linked_attachment_refs:
            aid = ref.get("artifact_id")
            if aid is not None:
                merged_atts_by_id[aid] = ref
        merged_linked_attachments = list(merged_atts_by_id.values())

        merged_message_ids = sorted(
            set(existing_thread_meta.get("message_ids") or [])
            | ({existing_thread_meta["message_id"]} if existing_thread_meta.get("message_id") else set())
            | {email_row.message_id}
        )

        # Use the most recent email's full body for RAG/synthesis (it already contains the thread history)
        rag_text = latest_full_text if latest_full_text else cleaned_delta

        email_transcript = {
            "artifact_type": "email_thread",
            "thread_key": thread_key,
            "filename": f"Email Thread — {email_row.subject or '(No Subject)'}",
            "reference": citation_ref,
            "from_address": email_row.from_address,
            "from_name": email_row.from_name,
            "to_addresses": to_list,
            "cc_addresses": cc_list,
            "subject": email_row.subject,
            "received_at": received_iso,
            "text": rag_text,
            "latest_delta": cleaned_delta,
            "raw_body": email_row.body_text or "",
            "message_count": len(prior_updates_log),
            "updates_log": prior_updates_log,
            "linked_attachments": merged_linked_attachments,
            "segments": [
                {
                    "reference": citation_ref,
                    "text": rag_text[:4000] if rag_text else f"Email from {email_row.from_address}: {email_row.subject}",
                }
            ],
            "engine": "Universal Email Intake (Consolidated Thread)",
        }

        email_meta = {
            "original_filename": f"Email Thread: {email_row.subject or '(No Subject)'}",
            "content_type": "message/rfc822",
            "file_size": len(raw_bytes),
            "sha256_hash": raw_sha256,
            "is_immutable": True,
            "source": "email_intake",
            "thread_key": thread_key,
            "normalized_subject": norm_subject,
            "inbound_email_id": email_row.id,
            "message_id": email_row.message_id,
            "message_ids": merged_message_ids,
            "message_count": len(prior_updates_log),
            "updates_log": prior_updates_log,
            "from_address": email_row.from_address,
            "from_name": email_row.from_name,
            "subject": email_row.subject,
            "received_at": received_iso,
            "linked_attachments": merged_linked_attachments,
        }

        if existing_thread_art:
            existing_thread_art.file_path = email_file_path
            existing_thread_art.raw_text_or_transcript = json.dumps(email_transcript)
            existing_thread_art.metadata_json = json.dumps(email_meta)
            db.commit()
            db.refresh(existing_thread_art)
            email_art = existing_thread_art
        else:
            email_art = EvidenceArtifact(
                submission_id=submission.id,
                client_id=submission.client_id,
                broker_id=user.id,
                artifact_type="email_thread",
                file_path=email_file_path,
                raw_text_or_transcript=json.dumps(email_transcript),
                metadata_json=json.dumps(email_meta),
            )
            db.add(email_art)
            db.commit()
            db.refresh(email_art)

        created_artifact_ids.insert(0, email_art.id)

        email_row.submission_id = submission.id
        email_row.client_id = submission.client_id
        db.commit()
        db.refresh(email_row)

        job = None
        if enqueue_job:
            job = job_queue.create_job(
                db=db,
                submission_id=submission.id,
                client_id=submission.client_id,
                broker_id=user.id,
                job_type="email_intake_extraction",
                artifact_ids=created_artifact_ids,
                extra_payload={"inbound_email_id": email_row.id},
            )

        return created_artifact_ids, job

    def serialize_inbound_email(
        self,
        db: Session,
        email_row: InboundEmail,
        user: User,
    ) -> Dict[str, Any]:
        to_list = json.loads(email_row.to_addresses_json or "[]")
        cc_list = json.loads(email_row.cc_addresses_json or "[]")
        att_list = json.loads(email_row.attachments_meta_json or "[]")
        safe_atts = [
            {
                "filename": a.get("filename"),
                "content_type": a.get("content_type"),
                "size": a.get("size", 0),
                "artifact_type": a.get("artifact_type"),
                "artifact_id": a.get("artifact_id"),
            }
            for a in att_list
        ]

        sub_title = None
        client_name = None
        uw_updates: List[Dict[str, Any]] = []
        if email_row.submission_id:
            sub = db.query(Submission).filter(Submission.id == email_row.submission_id).first()
            if sub:
                sub_title = sub.title
                # Find all EvidenceArtifact keys (email body + attachments) linked to this inbound email
                linked_art_keys = set()
                for a in att_list:
                    if a.get("artifact_id"):
                        linked_art_keys.add(f"art_{a['artifact_id']}")
                sub_arts = (
                    db.query(EvidenceArtifact)
                    .filter(EvidenceArtifact.submission_id == sub.id)
                    .all()
                )
                for art in sub_arts:
                    try:
                        ameta = json.loads(art.metadata_json or "{}")
                        if ameta.get("inbound_email_id") == email_row.id:
                            linked_art_keys.add(f"art_{art.id}")
                    except Exception:
                        pass

                if linked_art_keys:
                    # 1. Inspect Source-Cited Risk Profile fields citing any artifact from this email
                    try:
                        profile = json.loads(sub.extracted_risk_profile_json or "{}")
                        if isinstance(profile, dict):
                            for fkey, fdata in profile.items():
                                if not isinstance(fdata, dict):
                                    continue
                                cites = fdata.get("citations") or []
                                matched_cite = None
                                for c_item in cites:
                                    cid = str(c_item.get("artifact_id") or "").strip()
                                    if cid in linked_art_keys:
                                        matched_cite = c_item
                                        break
                                if matched_cite:
                                    val_str = str(fdata.get("value") or "").strip()
                                    if val_str and val_str.lower() not in {"not explicitly stated", "not stated", "unknown", "n/a"}:
                                        uw_updates.append({
                                            "category": "risk_profile",
                                            "field_key": fkey,
                                            "field_label": fkey.replace("_", " ").title(),
                                            "value": val_str[:220],
                                            "artifact_key": matched_cite.get("artifact_id"),
                                            "excerpt": (matched_cite.get("excerpt") or "")[:180] or None,
                                        })
                    except Exception:
                        pass

                    # 2. Inspect Missing Info Checklist items resolved by this email
                    try:
                        checklist = json.loads(sub.missing_info_checklist_json or "[]")
                        if isinstance(checklist, list):
                            for item in checklist:
                                if not isinstance(item, dict) or not item.get("resolved"):
                                    continue
                                ev_sum = str(item.get("evidence_summary") or "")
                                matched_key = next((k for k in linked_art_keys if k in ev_sum), None)
                                if matched_key:
                                    uw_updates.append({
                                        "category": "checklist",
                                        "field_key": str(item.get("id") or "checklist"),
                                        "field_label": f"Checklist Resolved: {item.get('item') or 'Item'}",
                                        "value": ev_sum[:220] or "Verified from email",
                                        "artifact_key": matched_key,
                                        "excerpt": None,
                                    })
                    except Exception:
                        pass
        if email_row.client_id:
            c = db.query(Client).filter(Client.id == email_row.client_id).first()
            if c:
                client_name = c.name

        suggestions: List[Dict[str, Any]] = []
        if email_row.match_status == "needs_review":
            suggestions = self.compute_ranked_suggestions(
                db=db,
                user=user,
                from_address=email_row.from_address,
                subject=email_row.subject,
                body_text=email_row.body_text or "",
                to_addresses=to_list,
                cc_addresses=cc_list,
            )

        cleaned = (email_row.cleaned_body_text or email_row.body_text or "").strip()
        snippet = re.sub(r"\s+", " ", cleaned)[:220]
        inferred_company, inferred_email, inferred_contact = infer_prospect_info(email_row)

        return {
            "id": email_row.id,
            "user_id": email_row.user_id,
            "submission_id": email_row.submission_id,
            "submission_title": sub_title,
            "client_id": email_row.client_id,
            "client_name": client_name,
            "message_id": email_row.message_id,
            "in_reply_to": email_row.in_reply_to,
            "from_address": email_row.from_address,
            "from_name": email_row.from_name,
            "to_addresses": to_list,
            "cc_addresses": cc_list,
            "subject": email_row.subject,
            "body_text": email_row.body_text,
            "cleaned_body_text": cleaned,
            "snippet": snippet,
            "attachments_meta": safe_atts,
            "attachment_count": len(safe_atts),
            "match_status": email_row.match_status,
            "match_reason": email_row.match_reason,
            "match_confidence": email_row.match_confidence,
            "suggested_submission_ids": [s["submission_id"] for s in suggestions],
            "suggested_submissions": suggestions,
            "uw_updates": uw_updates,
            "inferred_client_name": inferred_company,
            "inferred_contact_email": inferred_email,
            "inferred_contact_name": inferred_contact,
            "received_at": _as_utc(email_row.received_at),
            "created_at": _as_utc(email_row.created_at),
        }

    def process_inbound_email(
        self,
        db: Session,
        payload: IntakeWebhookPayload,
    ) -> Tuple[InboundEmail, bool, Optional[SubmissionJob]]:
        """
        Process an incoming webhook email:
        - Resolve user by `intake_alias`.
        - Deduplicate by `message_id`.
        - Run deterministic 5-step matching waterfall.
        - Persist `InboundEmail`, stage attachments, and if auto-matched, archive into
          Evidence Vault and enqueue background extraction.
        Returns: `(email_row, is_duplicate, created_job)`.
        """
        existing = (
            db.query(InboundEmail)
            .filter(InboundEmail.message_id == payload.message_id)
            .first()
        )
        if existing:
            return existing, True, None

        user = (
            db.query(User)
            .filter(User.intake_alias == payload.intake_alias.strip().lower())
            .first()
        )
        if not user:
            raise ValueError(f"Unknown intake alias: {payload.intake_alias}")

        cleaned = clean_email_body(payload.body_text)
        matched_sub, match_status, match_reason, confidence, _suggestions = self.match_inbound_email(
            db=db,
            user=user,
            payload=payload,
        )

        email_row = InboundEmail(
            user_id=user.id,
            submission_id=matched_sub.id if matched_sub else None,
            client_id=matched_sub.client_id if matched_sub else None,
            message_id=payload.message_id.strip(),
            in_reply_to=payload.in_reply_to.strip() if payload.in_reply_to else None,
            from_address=payload.from_address.strip().lower(),
            from_name=(payload.from_name or "").strip() or None,
            to_addresses_json=json.dumps(payload.to_addresses or []),
            cc_addresses_json=json.dumps(payload.cc_addresses or []),
            subject=(payload.subject or "").strip() or "(No Subject)",
            body_text=payload.body_text or "",
            cleaned_body_text=cleaned,
            attachments_meta_json="[]",
            match_status=match_status,
            match_reason=match_reason,
            match_confidence=confidence,
            received_at=_as_utc(payload.received_at) or datetime.now(timezone.utc),
        )
        db.add(email_row)
        db.commit()
        db.refresh(email_row)

        staged_meta = self._stage_attachments(email_row.id, payload.attachments or [])
        email_row.attachments_meta_json = json.dumps(staged_meta)
        db.commit()
        db.refresh(email_row)

        job: Optional[SubmissionJob] = None
        if matched_sub and match_status == "auto_matched":
            _, job = self.ingest_email_to_submission(
                db=db,
                email_row=email_row,
                submission=matched_sub,
                user=user,
                enqueue_job=True,
            )

        return email_row, False, job


email_intake_service = EmailIntakeService()
