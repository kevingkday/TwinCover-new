import json
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.entities import (
    Carrier,
    CarrierFormTemplate,
    CarrierProduct,
    CarrierWording,
    User,
)
from app.schemas.schemas import (
    CarrierCoverageQueryRequest,
    CarrierCoverageQueryResponse,
    CarrierProductDetail,
    CarrierProductSummary,
    CarrierResponse,
    CarrierWordingResponse,
)
from app.services.rag_service import rag_service

router = APIRouter(prefix="/carriers", tags=["Carrier Knowledge Base"])


def _safe_json_list(raw: Optional[str]) -> List[Any]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, list) else []
    except Exception:
        return []


def _serialize_wording(w: CarrierWording) -> Dict[str, Any]:
    return {
        "id": w.id,
        "carrier_id": w.carrier_id,
        "product_id": w.product_id,
        "form_code": w.form_code,
        "title": w.title,
        "document_type": w.document_type,
        "filename": w.filename,
        "source_url": w.source_url,
        "page_count": w.page_count,
        "indexed_in_rag": bool(w.indexed_in_rag),
        "created_at": w.created_at,
        "updated_at": w.updated_at,
    }


def _serialize_form_template(t: CarrierFormTemplate) -> Dict[str, Any]:
    fields = _safe_json_list(t.fields_schema_json)
    return {
        "id": t.id,
        "user_id": t.user_id,
        "carrier_id": t.carrier_id,
        "product_id": t.product_id,
        "name": t.name,
        "carrier_name": t.carrier_name,
        "specialty_line": t.specialty_line,
        "filename": t.filename,
        "source_url": t.source_url,
        "is_shared": bool(t.is_shared),
        "field_count": len(fields),
        "is_acroform": any(isinstance(f, dict) and f.get("rect") is not None for f in fields),
        "created_at": t.created_at,
        "updated_at": t.updated_at,
    }


def _serialize_product_summary(
    p: CarrierProduct,
    db: Session,
    carrier_name: Optional[str] = None,
) -> Dict[str, Any]:
    app_count = (
        db.query(CarrierFormTemplate)
        .filter(CarrierFormTemplate.product_id == p.id)
        .count()
    )
    wording_count = (
        db.query(CarrierWording)
        .filter(CarrierWording.product_id == p.id)
        .count()
    )
    return {
        "id": p.id,
        "carrier_id": p.carrier_id,
        "carrier_name": carrier_name or (p.carrier.name if p.carrier else None),
        "slug": p.slug,
        "name": p.name,
        "specialty_line": p.specialty_line,
        "category": p.category,
        "source_url": p.source_url,
        "overview_text": p.overview_text,
        "target_risks": _safe_json_list(p.target_risks_json),
        "excluded_territories": p.excluded_territories,
        "submission_emails": _safe_json_list(p.submission_emails_json),
        "underwriters": _safe_json_list(p.underwriters_json),
        "application_count": app_count,
        "wording_count": wording_count,
        "updated_at": p.updated_at,
    }


@router.get("", response_model=List[CarrierResponse])
def list_carriers(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List all carriers/MGAs in the Carrier Knowledge Base with resource counts."""
    carriers = db.query(Carrier).order_by(Carrier.name.asc()).all()
    results = []
    for c in carriers:
        product_count = db.query(CarrierProduct).filter(CarrierProduct.carrier_id == c.id).count()
        app_count = db.query(CarrierFormTemplate).filter(CarrierFormTemplate.carrier_id == c.id).count()
        wording_count = db.query(CarrierWording).filter(CarrierWording.carrier_id == c.id).count()
        results.append({
            "id": c.id,
            "slug": c.slug,
            "name": c.name,
            "website": c.website,
            "portal_url": c.portal_url,
            "main_phone": c.main_phone,
            "notes": c.notes,
            "product_count": product_count,
            "application_count": app_count,
            "wording_count": wording_count,
            "last_synced_at": c.last_synced_at,
            "created_at": c.created_at,
            "updated_at": c.updated_at,
        })
    return results


@router.get("/products", response_model=List[CarrierProductSummary])
def search_carrier_products(
    carrier_id: Optional[int] = Query(None),
    specialty_line: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Search carrier products/risk classes across all carriers or filtered by carrier/specialty."""
    query = db.query(CarrierProduct)
    if carrier_id is not None:
        query = query.filter(CarrierProduct.carrier_id == carrier_id)
    if specialty_line:
        query = query.filter(CarrierProduct.specialty_line == specialty_line.strip())
    if q:
        term = f"%{q.strip()}%"
        query = query.filter(
            or_(
                CarrierProduct.name.ilike(term),
                CarrierProduct.overview_text.ilike(term),
                CarrierProduct.target_risks_json.ilike(term),
                CarrierProduct.category.ilike(term),
            )
        )
    products = query.order_by(CarrierProduct.name.asc()).all()
    return [_serialize_product_summary(p, db) for p in products]


@router.get("/{carrier_id}/products", response_model=List[CarrierProductSummary])
def list_carrier_products(
    carrier_id: int,
    specialty_line: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """List products/risk classes for a specific carrier."""
    carrier = db.query(Carrier).filter(Carrier.id == carrier_id).first()
    if not carrier:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Carrier not found.")
    return search_carrier_products(
        carrier_id=carrier_id,
        specialty_line=specialty_line,
        q=q,
        db=db,
        current_user=current_user,
    )


@router.get("/products/{product_id}", response_model=CarrierProductDetail)
def get_carrier_product_detail(
    product_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Return full details for a carrier product including applications, wordings, emails, and underwriters."""
    product = db.query(CarrierProduct).filter(CarrierProduct.id == product_id).first()
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Carrier product not found.")

    summary = _serialize_product_summary(product, db)
    apps = (
        db.query(CarrierFormTemplate)
        .filter(CarrierFormTemplate.product_id == product.id)
        .order_by(CarrierFormTemplate.name.asc())
        .all()
    )
    wordings = (
        db.query(CarrierWording)
        .filter(CarrierWording.product_id == product.id)
        .order_by(CarrierWording.form_code.asc(), CarrierWording.title.asc())
        .all()
    )
    summary["applications"] = [_serialize_form_template(a) for a in apps]
    summary["wordings"] = [_serialize_wording(w) for w in wordings]
    return summary


@router.get("/wordings/{wording_id}/pdf")
def download_carrier_wording_pdf(
    wording_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Download a stored carrier wording/endorsement PDF."""
    wording = db.query(CarrierWording).filter(CarrierWording.id == wording_id).first()
    if not wording or not os.path.exists(wording.file_path):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Carrier wording PDF not found.")
    return FileResponse(
        path=wording.file_path,
        media_type="application/pdf",
        filename=wording.filename,
    )


@router.post("/query", response_model=CarrierCoverageQueryResponse)
async def query_carrier_coverage(
    payload: CarrierCoverageQueryRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Ask coverage, appetite, or underwriter questions grounded in the Carrier Knowledge Base
    (policy wordings, endorsements, and product profiles). Strictly isolated from client data.
    """
    q = (payload.question or "").strip()
    if not q:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Question is required.")

    result = await rag_service.query_carrier_knowledge(
        question=q,
        carrier_id=payload.carrier_id,
        product_id=payload.product_id,
        top_k=payload.top_k,
    )
    return result
