import base64
import io
import pytest
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfReader
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.models.entities import EvidenceArtifact
from app.services.ollama_client import ollama_client
from main import app

TEST_DB_URL = "sqlite:///./test_esign.db"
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

    orig_generate = ollama_client.generate
    orig_embed = ollama_client.get_embedding

    async def _fast_generate(*args, **kwargs):
        return '{"Domestic_Revenue_Last": "750,000", "Manual_Payroll": "180,000"}'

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


def _make_sample_acroform_pdf() -> bytes:
    """Generate a realistic fillable AcroForm renewal PDF (like SPG Canada)."""
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(50, 740, "SPG Canada - RENEWAL APPLICATION")
    c.setFont("Helvetica", 10)
    c.drawString(50, 700, "Named Insured:")
    c.acroForm.textfield(
        name="Named_Insured",
        tooltip="Named Insured",
        x=150,
        y=692,
        width=280,
        height=20,
        value="MarjanDaVinci Laser & Cosmetics Inc.",
    )
    c.drawString(50, 660, "Last Complete Year Domestic Revenue:")
    c.acroForm.textfield(
        name="Domestic_Revenue_Last",
        tooltip="Last Complete Financial Year Domestic Revenue",
        x=250,
        y=652,
        width=140,
        height=20,
    )
    c.drawString(50, 620, "Manual Payroll (At Premises):")
    c.acroForm.textfield(
        name="Manual_Payroll",
        tooltip="Annual Payroll Manual Work At Premises",
        x=250,
        y=612,
        width=140,
        height=20,
    )
    c.drawString(50, 580, "Aware of any claims or circumstances?")
    c.acroForm.checkbox(
        name="Claims_Awareness_No",
        tooltip="Aware of any claims No",
        x=260,
        y=576,
        size=14,
        checked=False,
    )
    c.drawString(50, 220, "NOTICE TO APPLICANT: I CERTIFY THAT ALL STATEMENTS MADE IN THIS APPLICATION ARE COMPLETE AND ACCURATE.")
    c.drawString(50, 150, "Signature of Applicant:")
    c.acroForm.textfield(
        name="Signature_of_Applicant",
        tooltip="Signature of Applicant",
        x=170,
        y=140,
        width=200,
        height=28,
    )
    c.drawString(390, 150, "Position:")
    c.acroForm.textfield(
        name="Position",
        tooltip="Position",
        x=440,
        y=142,
        width=130,
        height=20,
        value="Medical Director",
    )
    c.drawString(50, 110, "Please print name here:")
    c.acroForm.textfield(
        name="Printed_Name",
        tooltip="Please print name here",
        x=170,
        y=102,
        width=200,
        height=20,
        value="Dr. Vahid Sahiholnasab",
    )
    c.drawString(390, 110, "Date:")
    c.acroForm.textfield(
        name="Date",
        tooltip="Date",
        x=440,
        y=102,
        width=130,
        height=20,
    )
    c.save()
    return buf.getvalue()


def _make_sample_signature_png_data_url() -> str:
    img = Image.new("RGBA", (120, 40), (255, 255, 255, 0))
    for x in range(15, 105):
        img.putpixel((x, 20), (15, 23, 42, 255))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def test_full_native_renewal_fill_and_sign_lifecycle(client: TestClient):
    # 1. Register broker + create client & submission
    reg = client.post(
        "/api/auth/register",
        json={
            "email": "esign_broker@northstarbrokerage.ca",
            "password": "TwinCover2026!",
            "full_name": "Kevin Day",
            "agency_name": "Ocean Falls Insurance Services",
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    c_resp = client.post(
        "/api/clients/",
        json={
            "name": "MarjanDaVinci Laser & Cosmetics Inc.",
            "primary_contact": "Dr. Vahid Sahiholnasab",
            "email": "clinic@marjandavinci.ca",
        },
        headers=headers,
    )
    assert c_resp.status_code == 201
    c_id = c_resp.json()["id"]

    sub_resp = client.post(
        "/api/submissions/",
        json={
            "client_id": c_id,
            "title": "MarjanDaVinci — SPG Professional Lines Renewal",
            "specialty_line": "general_commercial",
        },
        headers=headers,
    )
    assert sub_resp.status_code == 201
    sub_id = sub_resp.json()["id"]

    # 2. Broker uploads blank AcroForm PDF + prior PDF -> extracts fields & pre-fills
    blank_pdf_bytes = _make_sample_acroform_pdf()
    prior_pdf_bytes = _make_sample_acroform_pdf()
    create_resp = client.post(
        f"/api/esign/submissions/{sub_id}/requests",
        files={
            "blank_pdf": ("SPG_Renewal_2026.pdf", blank_pdf_bytes, "application/pdf"),
            "prior_pdf": ("Cansure_Renewal_2025.pdf", prior_pdf_bytes, "application/pdf"),
        },
        headers=headers,
    )
    assert create_resp.status_code == 201
    req_data = create_resp.json()
    assert req_data["is_acroform"] is True
    assert req_data["signer_name"] == "Dr. Vahid Sahiholnasab"
    assert req_data["signer_position"] == "Medical Director"
    fields_by_name = {f["name"]: f for f in req_data["fields"]}
    assert fields_by_name["Named_Insured"]["value"] == "MarjanDaVinci Laser & Cosmetics Inc."
    assert fields_by_name["Domestic_Revenue_Last"]["value"] == "750,000"
    assert fields_by_name["Claims_Awareness_No"]["requires_confirmation"] is True

    token = req_data["token"]
    req_id = req_data["id"]

    # 3. Broker activates link
    upd = client.put(
        f"/api/esign/requests/{req_id}",
        json={"status": "sent"},
        headers=headers,
    )
    assert upd.status_code == 200
    assert upd.json()["status"] == "sent"

    # 4. Insured opens public zero-login link (no Authorization header!)
    pub_get = client.get(f"/api/esign/public/{token}")
    assert pub_get.status_code == 200
    pub_data = pub_get.json()
    assert pub_data["status"] == "viewed"
    assert pub_data["agency_name"] == "Ocean Falls Insurance Services"
    assert "NOTICE TO APPLICANT" in (pub_data["legal_notice_text"] or "")

    # 4a. Public blank PDF streams cleanly for the client's direct in-PDF editor
    pub_blank = client.get(f"/api/esign/public/{token}/blank.pdf")
    assert pub_blank.status_code == 200
    assert pub_blank.content.startswith(b"%PDF")

    # 4b. Live filled PDF preview (both broker GET and public POST) stamps values onto official PDF
    broker_prev = client.get(f"/api/esign/requests/{req_id}/preview.pdf", headers=headers)
    assert broker_prev.status_code == 200
    assert broker_prev.headers["content-type"] == "application/pdf"
    broker_prev_text = PdfReader(io.BytesIO(broker_prev.content)).pages[0].extract_text() or ""
    assert "750,000" in broker_prev_text

    pub_prev = client.post(
        f"/api/esign/public/{token}/preview.pdf",
        json={"values": {"Domestic_Revenue_Last": "812,500", "Manual_Payroll": "190,000"}},
    )
    assert pub_prev.status_code == 200
    pub_prev_text = PdfReader(io.BytesIO(pub_prev.content)).pages[0].extract_text() or ""
    assert "812,500" in pub_prev_text
    assert "190,000" in pub_prev_text

    # 5. Insured submits confirmed values + drawn PNG signature
    submit_resp = client.post(
        f"/api/esign/public/{token}/submit",
        json={
            "values": {
                "Named_Insured": "MarjanDaVinci Laser & Cosmetics Inc.",
                "Domestic_Revenue_Last": "750,000",
                "Manual_Payroll": "185,000",
                "Claims_Awareness_No": True,
                "Position": "Medical Director",
                "Printed_Name": "Dr. Vahid Sahiholnasab",
                "Date": "Dec 3, 2026",
            },
            "signer_name": "Dr. Vahid Sahiholnasab",
            "signer_position": "Medical Director",
            "signer_email": "clinic@marjandavinci.ca",
            "signed_date": "Dec 3, 2026",
            "signature_data_url": _make_sample_signature_png_data_url(),
            "consent_accepted": True,
        },
    )
    assert submit_resp.status_code == 200
    sub_res = submit_resp.json()
    assert sub_res["status"] == "signed"
    assert len(sub_res["signed_sha256"]) == 64
    assert sub_res["signed_artifact_id"] is not None

    # 6. Verify replay submission is blocked (409 Conflict)
    replay = client.post(
        f"/api/esign/public/{token}/submit",
        json={
            "values": {},
            "signer_name": "Dr. Vahid Sahiholnasab",
            "typed_signature": "Dr. Vahid Sahiholnasab",
            "consent_accepted": True,
        },
    )
    assert replay.status_code == 409

    # 7. Download signed PDF -> verify 2 pages (flattened application + Audit Certificate) & EvidenceArtifact
    dl = client.get(f"/api/esign/public/{token}/signed.pdf")
    assert dl.status_code == 200
    signed_reader = PdfReader(io.BytesIO(dl.content))
    assert len(signed_reader.pages) == 2
    cert_text = signed_reader.pages[1].extract_text() or ""
    assert "ELECTRONIC SIGNATURE & E&O AUDIT CERTIFICATE" in cert_text
    assert "Dr. Vahid Sahiholnasab" in cert_text

    db = TestingSessionLocal()
    try:
        art = db.query(EvidenceArtifact).filter(EvidenceArtifact.id == sub_res["signed_artifact_id"]).first()
        assert art is not None
        assert art.artifact_type == "pdf"
        assert art.submission_id == sub_id
    finally:
        db.close()

    # 8. Uploading a blank PDF next year (NO prior PDF) auto-fills from saved DB history
    req2 = client.post(
        f"/api/esign/submissions/{sub_id}/requests",
        files={"blank_pdf": ("SPG_Renewal_2027.pdf", blank_pdf_bytes, "application/pdf")},
        headers=headers,
    ).json()
    req2_fields = {f["name"]: f for f in req2["fields"]}
    assert req2_fields["Domestic_Revenue_Last"]["value"] == "750,000"
    assert req2_fields["Manual_Payroll"]["value"] == "185,000"
    assert req2_fields["Domestic_Revenue_Last"]["source_hint"] == "Saved from prior application"

    # 9. Voiding a new request makes public link return 410 Gone
    v_resp = client.post(f"/api/esign/requests/{req2['id']}/void", headers=headers)
    assert v_resp.status_code == 200
    assert v_resp.json()["status"] == "voided"
    gone = client.get(f"/api/esign/public/{req2['token']}")
    assert gone.status_code == 410


def test_carrier_form_library_direct_pdf_save_and_signudoc_export(client: TestClient):
    """Test reusable Carrier Form Library, direct in-PDF save -> DB sync, and SignuDoc exports."""
    reg = client.post(
        "/api/auth/register",
        json={
            "email": "library_broker@northstarbrokerage.ca",
            "password": "TwinCover2026!",
            "full_name": "Kevin Day",
            "agency_name": "Ocean Falls Insurance Services",
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    c_resp = client.post(
        "/api/clients/",
        json={
            "name": "Pacific Laser Aesthetics Ltd.",
            "primary_contact": "Dr. Elena Vance",
            "email": "elena@pacificlaser.ca",
        },
        headers=headers,
    )
    assert c_resp.status_code == 201
    c_id = c_resp.json()["id"]

    sub_resp = client.post(
        "/api/submissions/",
        json={
            "client_id": c_id,
            "title": "Pacific Laser — SPG Renewal",
            "specialty_line": "general_commercial",
        },
        headers=headers,
    )
    assert sub_resp.status_code == 201
    sub_id = sub_resp.json()["id"]

    # 1. Save a fillable carrier PDF into the Carrier Form Library
    blank_pdf_bytes = _make_sample_acroform_pdf()
    tmpl_resp = client.post(
        "/api/esign/templates",
        files={"pdf_file": ("SPG_Renewal_Template.pdf", blank_pdf_bytes, "application/pdf")},
        data={
            "name": "SPG Canada Renewal Application",
            "carrier_name": "SPG Canada",
            "specialty_line": "general_commercial",
        },
        headers=headers,
    )
    assert tmpl_resp.status_code == 201
    tmpl = tmpl_resp.json()
    assert tmpl["name"] == "SPG Canada Renewal Application"
    assert tmpl["carrier_name"] == "SPG Canada"
    assert tmpl["is_acroform"] is True
    assert tmpl["field_count"] >= 4
    tmpl_id = tmpl["id"]

    # 2. List templates
    list_resp = client.get("/api/esign/templates", headers=headers)
    assert list_resp.status_code == 200
    assert any(t["id"] == tmpl_id for t in list_resp.json())

    # 3. Open the saved template on this deal (no file upload needed)
    req_resp = client.post(
        f"/api/esign/submissions/{sub_id}/requests",
        data={"template_id": str(tmpl_id)},
        headers=headers,
    )
    assert req_resp.status_code == 201
    req = req_resp.json()
    req_id = req["id"]
    assert req["is_acroform"] is True

    # 4. Fetch blank PDF for the direct in-PDF pdfjs-dist canvas editor
    blank_get = client.get(f"/api/esign/requests/{req_id}/blank.pdf", headers=headers)
    assert blank_get.status_code == 200
    assert blank_get.content.startswith(b"%PDF")

    # 5. Save values typed directly into the PDF & sync to DB + Evidence Vault
    save_resp = client.post(
        f"/api/esign/requests/{req_id}/save-pdf",
        json={
            "values": {
                "Named_Insured": "Pacific Laser Aesthetics Ltd.",
                "Domestic_Revenue_Last": "925,000",
                "Manual_Payroll": "210,000",
                "Claims_Awareness_No": True,
                "Position": "Clinic Director",
                "Printed_Name": "Dr. Elena Vance",
            },
            "signer_name": "Dr. Elena Vance",
            "signer_email": "elena@pacificlaser.ca",
            "signer_position": "Clinic Director",
            "save_to_vault": True,
        },
        headers=headers,
    )
    assert save_resp.status_code == 200
    save_data = save_resp.json()
    assert save_data["status"] == "saved"
    assert len(save_data["sha256"]) == 64
    assert save_data["artifact_id"] is not None
    assert save_data["request"]["filled_values"]["Domestic_Revenue_Last"] == "925,000"

    db = TestingSessionLocal()
    try:
        art = db.query(EvidenceArtifact).filter(EvidenceArtifact.id == save_data["artifact_id"]).first()
        assert art is not None
        assert art.submission_id == sub_id
        assert "925,000" in (art.raw_text_or_transcript or "")
    finally:
        db.close()

    # 6. Download completed PDF for SignuDoc (flattened) AND editable AcroForm
    signudoc_pdf = client.get(f"/api/esign/requests/{req_id}/completed.pdf?mode=signudoc", headers=headers)
    assert signudoc_pdf.status_code == 200
    assert signudoc_pdf.headers["content-type"] == "application/pdf"
    signudoc_text = PdfReader(io.BytesIO(signudoc_pdf.content)).pages[0].extract_text() or ""
    assert "925,000" in signudoc_text
    assert "210,000" in signudoc_text

    fillable_pdf = client.get(f"/api/esign/requests/{req_id}/completed.pdf?mode=fillable", headers=headers)
    assert fillable_pdf.status_code == 200
    fillable_reader = PdfReader(io.BytesIO(fillable_pdf.content))
    acro_fields = fillable_reader.get_fields() or {}
    assert str(acro_fields["Domestic_Revenue_Last"].get("/V", "")) == "925,000"
    assert str(acro_fields["Manual_Payroll"].get("/V", "")) == "210,000"

    # 7. Next renewal from the same Carrier Form Template auto-fills saved DB values
    req_next = client.post(
        f"/api/esign/submissions/{sub_id}/requests",
        data={"template_id": str(tmpl_id)},
        headers=headers,
    )
    assert req_next.status_code == 201
    next_fields = {f["name"]: f for f in req_next.json()["fields"]}
    assert next_fields["Domestic_Revenue_Last"]["value"] == "925,000"
    assert next_fields["Manual_Payroll"]["value"] == "210,000"
    assert next_fields["Domestic_Revenue_Last"]["source_hint"] == "Saved from prior application"

    # 8. SignuDoc API push returns clean configuration error when env vars are unset
    push_resp = client.post(f"/api/esign/requests/{req_id}/send-signudoc", headers=headers)
    assert push_resp.status_code == 400
    assert "SIGNUDOC_API_URL" in push_resp.json()["detail"]

    # 9. Delete template from Carrier Form Library
    del_resp = client.delete(f"/api/esign/templates/{tmpl_id}", headers=headers)
    assert del_resp.status_code == 204
    list_after = client.get("/api/esign/templates", headers=headers)
    assert all(t["id"] != tmpl_id for t in list_after.json())


def test_generate_proposal_from_any_quote_artifact(client: TestClient):
    """Verify generating an Ocean Falls Proposed Summary of Coverage & Instructions to Bind from a quote artifact."""
    reg = client.post(
        "/api/auth/register",
        json={
            "email": "proposal_broker@northstarbrokerage.ca",
            "password": "TwinCover2026!",
            "full_name": "Kevin Day",
            "agency_name": "Ocean Falls Insurance Services Limited",
        },
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    broker_id = reg.json()["user"]["id"]

    c_resp = client.post(
        "/api/clients/",
        json={
            "name": "MarjanDaVinci Laser & Cosmetics Inc.",
            "primary_contact": "Dr. Vahid Sahiholnasab",
            "email": "drsahih@marjandavinci.com",
        },
        headers=headers,
    )
    assert c_resp.status_code == 201
    c_id = c_resp.json()["id"]

    sub_resp = client.post(
        "/api/submissions/",
        json={
            "client_id": c_id,
            "title": "MarjanDaVinci — SPG Renewal",
            "specialty_line": "general_commercial",
        },
        headers=headers,
    )
    assert sub_resp.status_code == 201
    sub_id = sub_resp.json()["id"]

    # Seed a mock carrier quote EvidenceArtifact in DB
    db = TestingSessionLocal()
    try:
        art = EvidenceArtifact(
            submission_id=sub_id,
            client_id=c_id,
            broker_id=broker_id,
            artifact_type="pdf",
            file_path="",
            raw_text_or_transcript='{"segments": [{"reference": "Page 1", "text": "INSURANCE QUOTATION SUMMARY Total Quoted Premium $9,385 Cansure Policy Fee $250 Equipment $198,000 Deductible $5,000"}]}',
            metadata_json='{"original_filename": "Quote_2_Cansure.pdf"}',
        )
        db.add(art)
        db.commit()
        db.refresh(art)
        art_id = art.id
    finally:
        db.close()

    # Override ollama_client.generate to return structured proposal JSON
    orig_gen = ollama_client.generate

    async def _mock_proposal_gen(*args, **kwargs):
        return (
            '{"named_insured": "MarjanDaVinci Laser & Cosmetics Inc.",'
            '"carrier_name": "Cansure / SPG Canada",'
            '"effective_date": "Jan 11, 2026",'
            '"expiry_date": "Jan 11, 2027",'
            '"coverage_sections": [{"section_title": "PROPERTY COVERAGE", "items": [{"coverage": "Equipment (ACV)", "deductible": "$5,000", "limit": "$198,000", "premium": "$624"}]}],'
            '"payment_summary": {"policy_premium": "$9,385", "underwriter_fee": "$250", "minimum_retained_premium": "$1,877"},'
            '"conditions": ["90% Co-Insurance"],'
            '"notable_exclusions": ["Terrorism Exclusion"],'
            '"subjectivities": ["Signed Instructions to Bind"]}'
        )

    ollama_client.generate = _mock_proposal_gen
    try:
        resp = client.post(
            f"/api/esign/submissions/{sub_id}/generate-proposal",
            json={"quote_artifact_id": art_id, "brokerage_fee": 580},
            headers=headers,
        )
    finally:
        ollama_client.generate = orig_gen

    assert resp.status_code == 201
    data = resp.json()
    assert data["is_acroform"] is True
    assert "Proposed Summary of Coverage" in data["title"]
    field_types = {f["name"]: f["field_type"] for f in data["fields"]}
    assert field_types.get("Signature_of_Applicant") == "signature"

    # Verify generated blank PDF streams and contains extracted quote numbers + total with brokerage fee ($10,215)
    pdf_dl = client.get(f"/api/esign/requests/{data['id']}/blank.pdf", headers=headers)
    assert pdf_dl.status_code == 200
    reader = PdfReader(io.BytesIO(pdf_dl.content))
    full_text = "\n".join(p.extract_text() or "" for p in reader.pages)
    assert "$198,000" in full_text
    assert "$10,215" in full_text
    assert "Instructions to Bind Coverage" in full_text

