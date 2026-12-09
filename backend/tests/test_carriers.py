import asyncio
import json
import os
import tempfile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_db
from app.models.entities import (
    Carrier,
    CarrierFormTemplate,
    CarrierProduct,
    CarrierWording,
    User,
)
from app.services.ollama_client import ollama_client
from app.services.premier_importer import _parse_product_page
from app.services.rag_service import rag_service
from main import app

TEST_DB_URL = "sqlite:///./test_carriers.db"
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
    orig_chroma_dir = rag_service.persist_directory
    orig_chroma_client = rag_service._client

    tmp_chroma = tempfile.mkdtemp(prefix="twincover_test_carrier_chroma_")
    rag_service.persist_directory = tmp_chroma
    rag_service._client = None

    async def _fast_generate(*args, **kwargs):
        return "Premier General Commercial Property covers sewer back-up via Form #GPSBU (Sewer Back-Up Endorsement). Send submissions to newbizcommercial@premiergroup.ca."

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
        rag_service.persist_directory = orig_chroma_dir
        rag_service._client = orig_chroma_client
        if prev_override is not None:
            app.dependency_overrides[get_db] = prev_override
        else:
            app.dependency_overrides.pop(get_db, None)


def _register_and_headers(client: TestClient, email: str, password: str = "TestPass123!"):
    resp = client.post(
        "/api/auth/register",
        json={"email": email, "password": password, "full_name": "Broker Tester", "agency_name": "Ocean Falls"},
    )
    assert resp.status_code == 201, resp.text
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_premier_product_page_parser():
    sample_html = """
    <html><body>
      <h1>General Commercial Property</h1>
      <a href="https://premiergroup.ca/group/general-commercial-property/">General Commercial Property</a>
      <a href="mailto:&#110;&#101;&#119;bizcommercial&#64;premiergroup.ca">New Biz</a>
      <div class="tab-content">
        <div class="tab-pane active" id="forms">
          <h4 class="product-list-title">Applications relating to this product</h4>
          <ul class="unstyled product-app-list">
            <li><a href="#modal_101" data-id="101" class="dl">Commercial Property Application</a></li>
          </ul>
          <h4 class="product-list-title">Wordings relating to this product</h4>
          <ul class="unstyled product-app-list">
            <li><a href="#modal_7160" data-id="7160" class="dl">Form #GPCBF001 - General Property Coverage Broad Form</a></li>
          </ul>
        </div>
        <div class="tab-pane" id="target">
          <p>Not available in New Brunswick.</p>
          <ul><li>Habitational</li><li>Office occupancies</li></ul>
        </div>
        <div class="tab-pane" id="underwriters">
          <h4>Vancouver</h4>
          <ul><li><a href="#staffContactModal" data-id="4162">Catherine Hall</a></li></ul>
        </div>
      </div>
    </body></html>
    """
    parsed = _parse_product_page("https://premiergroup.ca/products/general-commercial-property/", sample_html)
    assert parsed["name"] == "General Commercial Property"
    assert parsed["slug"] == "general-commercial-property"
    assert "newbizcommercial@premiergroup.ca" in parsed["submission_emails"]
    assert len(parsed["applications"]) == 1
    assert parsed["applications"][0]["post_id"] == "101"
    assert len(parsed["wordings"]) == 1
    assert parsed["wordings"][0]["post_id"] == "7160"
    assert "Habitational" in parsed["target_risks"]
    assert "New Brunswick" in (parsed["excluded_territories"] or "")
    assert parsed["underwriters"][0]["name"] == "Catherine Hall"
    assert parsed["underwriters"][0]["office"] == "Vancouver"


def test_carrier_knowledge_endpoints_and_shared_templates(client: TestClient):
    h1 = _register_and_headers(client, "broker1@oceanfalls.com")
    h2 = _register_and_headers(client, "broker2@oceanfalls.com")

    db = TestingSessionLocal()
    try:
        owner = db.query(User).filter(User.email == "broker1@oceanfalls.com").first()
        carrier = Carrier(
            slug="premier-group",
            name="Premier Group",
            website="https://premiergroup.ca",
            portal_url="https://premiergroup.ca/presto/",
            main_phone="604-669-5211",
        )
        db.add(carrier)
        db.commit()
        db.refresh(carrier)

        product = CarrierProduct(
            carrier_id=carrier.id,
            slug="general-commercial-property",
            name="General Commercial Property",
            specialty_line="general_commercial",
            category="Commercial Property",
            source_url="https://premiergroup.ca/products/general-commercial-property/",
            overview_text="Broad form commercial property coverage for Canadian risks.",
            target_risks_json=json.dumps(["Habitational", "Office", "Mercantile"]),
            excluded_territories="Not available in New Brunswick",
            submission_emails_json=json.dumps(["newbizcommercial@premiergroup.ca"]),
            underwriters_json=json.dumps([{"name": "Catherine Hall", "office": "Vancouver"}]),
        )
        db.add(product)
        db.commit()
        db.refresh(product)

        tmpl = CarrierFormTemplate(
            user_id=owner.id,
            carrier_id=carrier.id,
            product_id=product.id,
            name="Commercial Property Application",
            carrier_name="Premier Group",
            specialty_line="general_commercial",
            filename="Premier_Comm_Property.pdf",
            file_path="dummy.pdf",
            is_shared=True,
            fields_schema_json=json.dumps([{"name": "Named_Insured", "label": "Named Insured", "rect": [10, 10, 100, 25]}]),
        )
        wording = CarrierWording(
            carrier_id=carrier.id,
            product_id=product.id,
            form_code="GPSBU",
            title="Form #GPSBU - General Property - Sewer Back-Up Endorsement",
            document_type="endorsement",
            filename="PCFGPSBU.pdf",
            file_path="dummy_wording.pdf",
            page_count=2,
            raw_text="## Sewer Back-Up Endorsement (Form #GPSBU)\nCovers direct physical loss caused by sewer back-up subject to sublimit.",
            indexed_in_rag=True,
        )
        db.add_all([tmpl, wording])
        db.commit()
        db.refresh(wording)

        asyncio.run(
            rag_service.index_carrier_wording(
                carrier_id=carrier.id,
                carrier_name=carrier.name,
                wording_id=wording.id,
                title=wording.title,
                raw_text=wording.raw_text,
                form_code=wording.form_code,
                product_id=product.id,
                product_name=product.name,
                use_ollama_embeddings=False,
            )
        )
        carrier_id = carrier.id
        product_id = product.id
    finally:
        db.close()

    # 1. List carriers
    r_carriers = client.get("/api/carriers", headers=h2)
    assert r_carriers.status_code == 200
    carriers = r_carriers.json()
    assert len(carriers) == 1
    assert carriers[0]["name"] == "Premier Group"
    assert carriers[0]["product_count"] == 1
    assert carriers[0]["application_count"] == 1
    assert carriers[0]["wording_count"] == 1

    # 2. Search products
    r_prods = client.get("/api/carriers/products?q=Property", headers=h2)
    assert r_prods.status_code == 200
    assert len(r_prods.json()) == 1
    assert r_prods.json()[0]["submission_emails"] == ["newbizcommercial@premiergroup.ca"]

    # 3. Product detail includes applications and wordings
    r_detail = client.get(f"/api/carriers/products/{product_id}", headers=h2)
    assert r_detail.status_code == 200
    detail = r_detail.json()
    assert len(detail["applications"]) == 1
    assert len(detail["wordings"]) == 1
    assert detail["wordings"][0]["form_code"] == "GPSBU"

    # 4. Second broker sees shared Premier template in /api/esign/templates
    r_tmpls = client.get("/api/esign/templates?carrier_name=Premier&q=Property", headers=h2)
    assert r_tmpls.status_code == 200
    tmpls = r_tmpls.json()
    assert len(tmpls) == 1
    assert tmpls[0]["is_shared"] is True
    assert tmpls[0]["field_count"] == 1

    # 5. Coverage Q&A against carrier_knowledge RAG
    r_qa = client.post(
        "/api/carriers/query",
        headers=h2,
        json={"question": "Is sewer back-up covered under Premier Commercial Property?", "carrier_id": carrier_id},
    )
    assert r_qa.status_code == 200
    qa = r_qa.json()
    assert "GPSBU" in qa["answer"]
    assert len(qa["citations"]) >= 1
    assert qa["citations"][0]["form_code"] == "GPSBU"
