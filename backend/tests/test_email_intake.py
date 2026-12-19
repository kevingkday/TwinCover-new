import base64
import json
import os
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.core.database import Base, get_db
from app.models.entities import EvidenceArtifact, SubmissionJob
from app.services.ollama_client import ollama_client
from main import app

TEST_DB_URL = "sqlite:///./test_email_intake.db"
test_engine = create_engine(TEST_DB_URL, connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


@pytest.fixture(scope="module")
def client():
    prev_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)

    # Stub Ollama network calls so unit tests exercise deterministic fallback quickly
    orig_generate = ollama_client.generate
    orig_embed = ollama_client.get_embedding

    async def _fast_generate(*args, **kwargs):
        return None

    async def _fast_embed(*args, **kwargs):
        return None

    ollama_client.generate = _fast_generate
    ollama_client.get_embedding = _fast_embed
    try:
        with TestClient(app) as tc:
            yield tc
    finally:
        ollama_client.generate = orig_generate
        ollama_client.get_embedding = orig_embed
        if prev_override is not None:
            app.dependency_overrides[get_db] = prev_override
        else:
            app.dependency_overrides.pop(get_db, None)


def _register_broker_and_deal(client: TestClient, suffix: str):
    email = f"producer_{suffix}@northstarbrokerage.ca"
    reg = client.post(
        "/api/auth/register",
        json={
            "email": email,
            "password": "TwinCover2026!",
            "full_name": f"Producer {suffix}",
            "agency_name": "Northstar Commercial Advisors",
        },
    )
    assert reg.status_code == 201
    data = reg.json()
    token = data["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    user = data["user"]
    assert user["intake_alias"]
    assert settings.INTAKE_EMAIL_DOMAIN == "twincover.com"
    assert user["intake_email"] == f"{user['intake_alias']}@twincover.com"

    # Verify GET /api/auth/me exposes intake_email
    me = client.get("/api/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["intake_email"] == f"{user['intake_alias']}@twincover.com"

    # Create a commercial client + submission
    c_resp = client.post(
        "/api/clients/",
        json={
            "name": f"Cascade Cold Storage {suffix}",
            "account_number": f"CCS-{suffix}",
            "primary_contact": "Jordan Reid",
            "email": f"jreid@cascadecold-{suffix}.ca",
        },
        headers=headers,
    )
    assert c_resp.status_code == 201
    client_obj = c_resp.json()

    sub_resp = client.post(
        "/api/submissions/",
        json={
            "client_id": client_obj["id"],
            "title": f"Cascade Cold Storage {suffix} — Property & CGL",
            "specialty_line": "general_commercial",
        },
        headers=headers,
    )
    assert sub_resp.status_code == 201
    sub = sub_resp.json()
    assert sub["deal_intake_email"] == f"{user['intake_alias']}+f{sub['id']}@twincover.com"

    return user, headers, client_obj, sub


def test_reserved_alias_protection_and_apex_domain(client: TestClient):
    from app.core.security import RESERVED_INTAKE_ALIASES

    for reserved_prefix in ("kevin", "admin", "support", "broker"):
        reg = client.post(
            "/api/auth/register",
            json={
                "email": f"{reserved_prefix}@agency-reserved-test.ca",
                "password": "TwinCover2026!",
                "full_name": f"Test {reserved_prefix}",
                "agency_name": "Reserved Check Brokerage",
            },
        )
        assert reg.status_code == 201
        user = reg.json()["user"]
        alias = user["intake_alias"]
        assert alias not in RESERVED_INTAKE_ALIASES
        assert not alias.startswith(f"{reserved_prefix}-")
        assert alias.startswith("producer-")
        assert user["intake_email"] == f"{alias}@twincover.com"


def test_webhook_secret_enforcement_and_deduplication(client: TestClient):
    user, headers, _client_obj, sub = _register_broker_and_deal(client, "sec1")
    sample_pdf_b64 = base64.b64encode(b"%PDF-1.4 Test Schedule of Values $5,000,000 CAD").decode("ascii")

    payload = {
        "intake_alias": user["intake_alias"],
        "deal_submission_id": sub["id"],
        "message_id": "<msg-dedup-001@cascadecold.ca>",
        "from_address": "jreid@cascadecold-sec1.ca",
        "from_name": "Jordan Reid",
        "to_addresses": [sub["deal_intake_email"]],
        "cc_addresses": [],
        "subject": "Updated SOV & Sprinkler Certificate",
        "body_text": "Hi Producer,\n\nAttached is our updated $5M SOV and sprinkler cert.\n\n--\nSent from my iPhone",
        "attachments": [
            {
                "filename": "Cascade_SOV_2026.pdf",
                "content_type": "application/pdf",
                "size": 45,
                "content_base64": sample_pdf_b64,
            }
        ],
    }

    # 1. Missing/invalid secret must return 401
    bad_resp = client.post("/api/intake/webhook", json=payload, headers={"X-TwinCover-Intake-Secret": "wrong-secret"})
    assert bad_resp.status_code == 401

    no_secret_resp = client.post("/api/intake/webhook", json=payload)
    assert no_secret_resp.status_code == 401

    # 2. Valid secret succeeds and auto-matches via +deal-{id}
    ok_resp = client.post(
        "/api/intake/webhook",
        json=payload,
        headers={"X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET},
    )
    assert ok_resp.status_code == 200
    body = ok_resp.json()
    assert body["duplicate"] is False
    assert body["email"]["match_status"] == "auto_matched"
    assert body["email"]["submission_id"] == sub["id"]
    assert body["email"]["match_confidence"] == 1.0
    assert body["job_id"] is not None
    # Cleaned body strips signature footer
    assert "Sent from my iPhone" not in body["email"]["cleaned_body_text"]

    # 3. Duplicate Message-ID returns duplicate=True and creates no new records
    dup_resp = client.post(
        "/api/intake/webhook",
        json=payload,
        headers={"X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET},
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["duplicate"] is True
    assert dup_resp.json()["job_id"] is None


def test_auto_matching_reply_thread_domain_and_needs_review(client: TestClient):
    user, headers, client_obj, sub = _register_broker_and_deal(client, "match2")
    secret_headers = {"X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET}

    # 1. Seed initial email matched by corporate domain (different employee at same corporate domain)
    domain_payload = {
        "intake_alias": user["intake_alias"],
        "message_id": "<msg-domain-001@cascadecold-match2.ca>",
        "from_address": "cfo@cascadecold-match2.ca",
        "from_name": "Alex CFO",
        "to_addresses": [user["intake_email"]],
        "subject": "Loss Run Confirmation",
        "body_text": "We have been 5-year claims-free with zero losses.",
        "attachments": [],
    }
    resp1 = client.post("/api/intake/webhook", json=domain_payload, headers=secret_headers)
    assert resp1.status_code == 200
    assert resp1.json()["email"]["match_status"] == "auto_matched"
    assert resp1.json()["email"]["submission_id"] == sub["id"]

    # 2. Reply from an unrelated Gmail address referencing In-Reply-To -> matches same deal via thread
    reply_payload = {
        "intake_alias": user["intake_alias"],
        "message_id": "<msg-reply-002@gmail.com>",
        "in_reply_to": "<msg-domain-001@cascadecold-match2.ca>",
        "from_address": "contractor.helper@gmail.com",
        "from_name": "Site Engineer",
        "to_addresses": [user["intake_email"]],
        "subject": "Re: Loss Run Confirmation",
        "body_text": "Also confirming 200A electrical service and wet-pipe sprinkler riser.",
        "attachments": [],
    }
    resp2 = client.post("/api/intake/webhook", json=reply_payload, headers=secret_headers)
    assert resp2.status_code == 200
    assert resp2.json()["email"]["match_status"] == "auto_matched"
    assert resp2.json()["email"]["submission_id"] == sub["id"]
    assert "reply thread" in (resp2.json()["email"]["match_reason"] or "").lower()

    # 3. Unknown prospect from Gmail -> routes to needs_review
    unknown_payload = {
        "intake_alias": user["intake_alias"],
        "message_id": "<msg-unknown-003@gmail.com>",
        "from_address": "newprospect99@gmail.com",
        "from_name": "Sam Prospect",
        "to_addresses": [user["intake_email"]],
        "subject": "Need commercial quote for our bakery",
        "body_text": "Looking for $2M CGL and $500k contents coverage.",
        "attachments": [],
    }
    resp3 = client.post("/api/intake/webhook", json=unknown_payload, headers=secret_headers)
    assert resp3.status_code == 200
    assert resp3.json()["email"]["match_status"] == "needs_review"
    assert resp3.json()["email"]["submission_id"] is None

    # Verify Intake Inbox lists the needs_review email and the 2 auto_filed emails
    inbox = client.get("/api/intake/inbox", headers=headers)
    assert inbox.status_code == 200
    inbox_data = inbox.json()
    assert inbox_data["needs_review_count"] == 1
    assert len(inbox_data["auto_filed"]) == 2


def test_manual_assign_create_submission_and_archive(client: TestClient):
    user, headers, _client_obj, sub = _register_broker_and_deal(client, "assign3")
    secret_headers = {"X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET}
    pdf_b64 = base64.b64encode(b"%PDF-1.4 Commercial Bakery Loss Runs 2026").decode("ascii")

    # Send 3 unmatched emails
    def _send_unmatched(msg_id, from_addr, subject, with_pdf=True):
        payload = {
            "intake_alias": user["intake_alias"],
            "message_id": msg_id,
            "from_address": from_addr,
            "from_name": "Prospect Contact",
            "to_addresses": [user["intake_email"]],
            "subject": subject,
            "body_text": "Please find attached our current policy declarations and loss runs.",
            "attachments": (
                [
                    {
                        "filename": "Loss_Runs_2026.pdf",
                        "content_type": "application/pdf",
                        "size": 38,
                        "content_base64": pdf_b64,
                    }
                ]
                if with_pdf
                else []
            ),
        }
        r = client.post("/api/intake/webhook", json=payload, headers=secret_headers)
        assert r.status_code == 200
        assert r.json()["email"]["match_status"] == "needs_review"
        return r.json()["email"]["id"]

    em_assign_id = _send_unmatched("<msg-manual-1@unknown.io>", "owner@unknown-one.io", "Assign Me Deal")
    em_create_id = _send_unmatched("<msg-manual-2@northbakery.ca>", "maya@northbakery.ca", "North Bakery Commercial Quote")
    em_archive_id = _send_unmatched("<msg-manual-3@newsletter.io>", "promo@newsletter.io", "Weekly Marketing Blast", with_pdf=False)

    # 1. Manual Assign -> archives email_thread + PDF into evidence_artifacts and enqueues job
    assign_resp = client.post(
        f"/api/intake/{em_assign_id}/assign",
        json={"submission_id": sub["id"], "run_sync": False},
        headers=headers,
    )
    assert assign_resp.status_code == 200
    assign_data = assign_resp.json()
    assert assign_data["status"] == "assigned"
    assert assign_data["job_id"] is not None
    assert len(assign_data["artifact_ids"]) == 2

    db = TestingSessionLocal()
    try:
        arts = (
            db.query(EvidenceArtifact)
            .filter(EvidenceArtifact.id.in_(assign_data["artifact_ids"]))
            .all()
        )
        art_types = {a.artifact_type for a in arts}
        assert "email_thread" in art_types
        assert "pdf" in art_types
        job = db.query(SubmissionJob).filter(SubmissionJob.id == assign_data["job_id"]).first()
        assert job is not None
        assert job.submission_id == sub["id"]
    finally:
        db.close()

    # 2. + New Submission -> creates Client + Submission, archives email_thread + PDF, enqueues job
    create_resp = client.post(
        f"/api/intake/{em_create_id}/create-submission",
        json={"specialty_line": "general_commercial", "run_sync": False},
        headers=headers,
    )
    assert create_resp.status_code == 201
    create_data = create_resp.json()
    assert create_data["client_name"] == "Northbakery"
    assert create_data["submission_id"] is not None
    assert create_data["job_id"] is not None
    assert len(create_data["artifact_ids"]) == 2

    # 3. Archive -> dismisses unwanted email from needs_review
    arch_resp = client.post(f"/api/intake/{em_archive_id}/archive", headers=headers)
    assert arch_resp.status_code == 200
    assert arch_resp.json()["status"] == "archived"

    inbox_after = client.get("/api/intake/inbox", headers=headers).json()
    assert inbox_after["needs_review_count"] == 0
    assert len(inbox_after["auto_filed"]) == 2


def test_subject_company_inference_logo_filtering_and_custom_override(client: TestClient):
    user, headers, _client_obj, _sub = _register_broker_and_deal(client, "infer4")
    secret_headers = {"X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET}
    small_logo_b64 = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 15000).decode("ascii")
    pdf_b64 = base64.b64encode(b"%PDF-1.4 Broker of Record Letter").decode("ascii")

    resp = client.post(
        "/api/intake/webhook",
        json={
            "intake_alias": user["intake_alias"],
            "message_id": "<msg-bor-infer-001@spgcanada.ca>",
            "from_address": "underwriter@spgcanada.ca",
            "from_name": "SPG Underwriter",
            "to_addresses": [user["intake_email"]],
            "subject": "Fwd: RUSH - Broker of Record: MarjanDaVinci Laser & Cosmetics Inc. - CS630092",
            "body_text": "Please review attached BOR letter.",
            "attachments": [
                {
                    "filename": "image001.png",
                    "content_type": "image/png",
                    "size": 15008,
                    "content_base64": small_logo_b64,
                },
                {
                    "filename": "BOR_Letter.pdf",
                    "content_type": "application/pdf",
                    "size": 31,
                    "content_base64": pdf_b64,
                },
            ],
        },
        headers=secret_headers,
    )
    assert resp.status_code == 200
    em = resp.json()["email"]
    assert em["match_status"] == "needs_review"
    assert em["inferred_client_name"] == "MarjanDaVinci Laser & Cosmetics Inc."
    # Outlook signature logo image001.png (<60KB) should be filtered out, leaving only the PDF
    att_names = [a["filename"] for a in em["attachments_meta"]]
    assert "image001.png" not in att_names
    assert "BOR_Letter.pdf" in att_names

    # Producer confirms/edits client name and specialty line inline
    create_resp = client.post(
        f"/api/intake/{em['id']}/create-submission",
        json={
            "client_name": "MarjanDaVinci Laser & Cosmetics Inc.",
            "specialty_line": "general_commercial",
            "run_sync": False,
        },
        headers=headers,
    )
    assert create_resp.status_code == 201
    assert create_resp.json()["client_name"] == "MarjanDaVinci Laser & Cosmetics Inc."
    assert len(create_resp.json()["artifact_ids"]) == 2  # email_thread + BOR_Letter.pdf


def test_email_thread_consolidation_and_attachment_dedup(client: TestClient):
    """
    Multiple replies on the same email thread should consolidate into 1 canonical `email_thread`
    EvidenceArtifact (latest email body + compact per-turn updates_log) and deduplicate identical
    re-attached PDFs by SHA-256 so RAG and synthesis never ingest duplicate thread copies.
    """
    user, _headers, _client_obj, sub = _register_broker_and_deal(client, "threadcons")
    secret_headers = {"X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET}
    same_pdf_b64 = base64.b64encode(b"%PDF-1.4 Identical SOV Attachment Content").decode("ascii")

    # Turn 1: Initial email with SOV PDF
    r1 = client.post(
        "/api/intake/webhook",
        json={
            "intake_alias": user["intake_alias"],
            "deal_submission_id": sub["id"],
            "message_id": "<thread-turn-1@client.ca>",
            "from_address": "owner@client.ca",
            "from_name": "Vahid",
            "to_addresses": [sub["deal_intake_email"]],
            "subject": "Fwd: Statement of Values",
            "body_text": "Initial SOV values: Equipment $560,000, Stock $50,000.",
            "attachments": [
                {
                    "filename": "SOV.pdf",
                    "content_type": "application/pdf",
                    "size": 41,
                    "content_base64": same_pdf_b64,
                }
            ],
        },
        headers=secret_headers,
    )
    assert r1.status_code == 200

    # Turn 2: Reply on same thread (Re: Statement of Values) re-attaching the exact same PDF
    r2 = client.post(
        "/api/intake/webhook",
        json={
            "intake_alias": user["intake_alias"],
            "deal_submission_id": sub["id"],
            "message_id": "<thread-turn-2@client.ca>",
            "in_reply_to": "<thread-turn-1@client.ca>",
            "from_address": "owner@client.ca",
            "from_name": "Vahid",
            "to_addresses": [sub["deal_intake_email"]],
            "subject": "Re: Statement of Values",
            "body_text": (
                "Confirmed — please update Equipment to $600,000.\n\n"
                "On Dec 4, 2026 at 2:00 PM Kevin wrote:\n"
                "Initial SOV values: Equipment $560,000, Stock $50,000."
            ),
            "attachments": [
                {
                    "filename": "SOV.pdf",
                    "content_type": "application/pdf",
                    "size": 41,
                    "content_base64": same_pdf_b64,
                }
            ],
        },
        headers=secret_headers,
    )
    assert r2.status_code == 200

    db = TestingSessionLocal()
    try:
        arts = db.query(EvidenceArtifact).filter(EvidenceArtifact.submission_id == sub["id"]).all()
        thread_arts = [a for a in arts if a.artifact_type == "email_thread"]
        pdf_arts = [a for a in arts if a.artifact_type == "pdf"]

        # Exactly 1 consolidated thread artifact + 1 deduplicated PDF attachment
        assert len(thread_arts) == 1
        assert len(pdf_arts) == 1

        meta = json.loads(thread_arts[0].metadata_json or "{}")
        raw = json.loads(thread_arts[0].raw_text_or_transcript or "{}")
        assert meta["message_count"] == 2
        assert len(meta["updates_log"]) == 2
        assert "update Equipment to $600,000" in meta["updates_log"][1]["delta_summary"]
        assert "On Dec 4, 2026" not in meta["updates_log"][1]["delta_summary"]
        assert "update Equipment to $600,000" in raw["text"]
    finally:
        db.close()


def test_draft_contextual_email_reply_endpoints(client: TestClient):
    """Verify contextual AI reply drafting for both InboundEmail and consolidated email_thread artifacts."""
    user, headers, _client_obj, sub = _register_broker_and_deal(client, "draftreply")
    secret_headers = {"X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET}

    wh = client.post(
        "/api/intake/webhook",
        json={
            "intake_alias": user["intake_alias"],
            "deal_submission_id": sub["id"],
            "message_id": "<draft-reply-1@insured.ca>",
            "from_address": "drsahih@marjandavinci.com",
            "from_name": "Vahid Sahih",
            "to_addresses": [sub["deal_intake_email"]],
            "subject": "Equipment List Confirmation",
            "body_text": "Regarding those older machines, they are not part of Marjan DaVinci.",
            "attachments": [],
        },
        headers=secret_headers,
    )
    assert wh.status_code == 200
    email_id = wh.json()["email"]["id"]

    # 1. Draft reply from Intake Inbox email_id
    r1 = client.post(
        f"/api/intake/{email_id}/draft-reply",
        json={"instruction": "Confirm $198,000 total and thank Vahid", "tone": "concise"},
        headers=headers,
    )
    assert r1.status_code == 200
    d1 = r1.json()
    assert d1["to_address"] == "drsahih@marjandavinci.com"
    assert d1["cc_address"] == sub["deal_intake_email"]
    assert d1["subject"] == "Re: Equipment List Confirmation"
    assert len(d1["body"]) > 10
    assert len(d1["grounded_sources"]) >= 1

    # 2. Draft reply from consolidated Evidence Vault email_thread artifact
    db = TestingSessionLocal()
    try:
        art = (
            db.query(EvidenceArtifact)
            .filter(
                EvidenceArtifact.submission_id == sub["id"],
                EvidenceArtifact.artifact_type == "email_thread",
            )
            .first()
        )
        assert art is not None
        art_id = art.id
    finally:
        db.close()

    r2 = client.post(
        f"/api/intake/artifacts/{art_id}/draft-reply",
        json={"tone": "professional"},
        headers=headers,
    )
    assert r2.status_code == 200
    d2 = r2.json()
    assert d2["to_address"] == "drsahih@marjandavinci.com"
    assert d2["cc_address"] == sub["deal_intake_email"]
    assert d2["subject"] == "Re: Equipment List Confirmation"
    assert len(d2["body"]) > 10


def test_forwarded_broker_reply_infers_external_prospect(client: TestClient):
    """When a broker forwards their own reply to a prospect, infer the prospect (not the broker!)."""
    user, headers, _client_obj, _sub = _register_broker_and_deal(client, "fwdpros")
    secret_headers = {"X-TwinCover-Intake-Secret": settings.INTAKE_WEBHOOK_SECRET}

    body = (
        "---------- Forwarded message ---------\n"
        f"From: Producer fwdpros <{user['email']}>\n"
        "Date: Fri, Dec 18, 2026 at 6:48 PM\n"
        "Subject: Re: $8.6M in federal funding\n"
        "To: Aidan Northcott <aidan.northcott@terrasense.ca>\n\n"
        "Hi Aidan,\nAny time Monday works.\n\n"
        "On Fri, Dec 18, 2026 at 2:11 PM Aidan Northcott <\n"
        "aidan.northcott@terrasense.ca> wrote:\n"
        "> Thanks for reaching out. We are working through our renewal.\n"
    )
    wh = client.post(
        "/api/intake/webhook",
        json={
            "intake_alias": user["intake_alias"],
            "message_id": "<fwd-prospect-1@broker.ca>",
            "from_address": user["email"],
            "from_name": "Producer fwdpros",
            "to_addresses": [user["intake_email"]],
            "subject": "Fwd: $8.6M in federal funding",
            "body_text": body,
            "attachments": [],
        },
        headers=secret_headers,
    )
    assert wh.status_code == 200
    em = wh.json()["email"]
    assert em["match_status"] == "needs_review"
    assert em["inferred_client_name"] == "Terrasense"
    assert em["inferred_contact_email"] == "aidan.northcott@terrasense.ca"
    assert em["inferred_contact_name"] == "Aidan Northcott"




