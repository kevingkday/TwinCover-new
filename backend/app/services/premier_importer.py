"""
Premier Group (premiergroup.ca) Carrier Knowledge & Fillable PDF Importer.

Deterministically crawls Premier's public sitemaps and product pages to ingest:
  1. Carrier & Product profiles (appetite, target risks, territorial notes, submission emails, underwriter contacts)
  2. Fillable PDF Applications -> `carrier_form_templates` (with AcroForm schema extraction, `is_shared=True`)
  3. Policy Wordings, Endorsements & Brochures -> `carrier_wordings` + ChromaDB `carrier_knowledge` RAG index

Safe to re-run: deduplicates by `source_url` and `sha256` hash so unchanged PDFs are never re-downloaded or duplicated.
"""

import asyncio
import hashlib
import html
import io
import json
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse

import httpx
from pypdf import PdfReader
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models.entities import (
    Carrier,
    CarrierFormTemplate,
    CarrierProduct,
    CarrierWording,
    User,
)
from app.services.pdf_esign_service import pdf_esign_service
from app.services.rag_service import rag_service

logger = logging.getLogger(__name__)

PREMIER_BASE = "https://premiergroup.ca"
USER_AGENT = "TwinCover-CarrierImporter/1.0 (+https://twincover.com)"


def _strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<script.*?</script>", " ", raw, flags=re.S | re.I)
    text = re.sub(r"<style.*?</style>", " ", text, flags=re.S | re.I)
    text = re.sub(r"<(br|p|div|li|tr|h[1-6])[^>]*>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def _slug_from_url(url: str) -> str:
    path = urlparse(url).path.strip("/")
    parts = [p for p in path.split("/") if p]
    return parts[-1] if parts else "unknown"


def _infer_specialty_line(name: str, category: str = "") -> str:
    hay = f"{name} {category}".lower()
    if any(k in hay for k in ["marine", "vessel", "boat", "yacht", "hull", "marina", "pleasurecraft", "cargo", "charter", "watercraft"]):
        return "marine"
    if any(k in hay for k in ["construct", "builder", "contractor", "wrap-up", "course of construction", "trades", "coc"]):
        return "construction"
    if any(k in hay for k in ["cyber", "tech", "privacy", "data breach", "media", "e&o", "errors & omissions", "professional liability", "d&o", "directors", "malpractice", "medical", "allied health"]) or re.search(r"\bai\b", hay):
        return "cyber_ai"
    if any(k in hay for k in ["environ", "pollution", "oil tank", "storage tank", "remediation", "hazmat"]):
        return "environmental"
    return "general_commercial"


def _extract_form_code(title: str) -> Optional[str]:
    m = re.search(r"Form\s*#?\s*([A-Z0-9][A-Z0-9.\-_/]{1,24})", title, re.I)
    if m:
        return m.group(1).strip(" .,-")
    return None


def _extract_pdf_text(pdf_bytes: bytes) -> Tuple[str, int]:
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        pages = []
        for idx, page in enumerate(reader.pages):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"## Page {idx + 1}\n{txt}")
        return "\n\n".join(pages), len(reader.pages)
    except Exception as exc:
        logger.warning(f"Failed to extract text from PDF: {exc}")
        return "", 0


def _parse_product_page(url: str, raw_html: str) -> Dict[str, Any]:
    text_html = html.unescape(raw_html)

    # Product title from <h1> or <title>
    h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", text_html, re.S | re.I)
    if h1_m:
        name = _strip_html(h1_m.group(1)).replace("\n", " ").strip()
    else:
        t_m = re.search(r"<title[^>]*>(.*?)</title>", text_html, re.S | re.I)
        name = _strip_html(t_m.group(1)).split("|")[0].split("-")[0].strip() if t_m else _slug_from_url(url).replace("-", " ").title()

    # Category from breadcrumb (avoid global header/sidebar /group/ links)
    bc_m = re.search(r'class=["\'][^"\']*breadcrumb[^"\']*["\'][^>]*>(.*?)</(?:ul|div|nav)>', text_html, re.S | re.I)
    cat_m = re.search(r'href=["\']https?://premiergroup\.ca/group/[^"\']+["\'][^>]*>(.*?)</a>', bc_m.group(1), re.S | re.I) if bc_m else None
    category = _strip_html(cat_m.group(1)).replace("\n", " ").strip() if cat_m else None

    # Submission / processing emails
    emails = sorted(
        set(
            e.lower()
            for e in re.findall(r"[a-zA-Z0-9._%+-]+@premiergroup\.ca", text_html, re.I)
            if not e.lower().startswith("info@") or "mailto:" in text_html.lower()
        )
    )

    # Parse #forms tab sections: Applications / Wordings / Documents
    applications: List[Dict[str, str]] = []
    wordings: List[Dict[str, str]] = []
    documents: List[Dict[str, str]] = []

    forms_m = re.search(r'id=["\']forms["\'][^>]*>(.*?)(?:<div[^>]+class=["\'][^"\']*tab-pane|$)', text_html, re.S | re.I)
    if forms_m:
        forms_block = forms_m.group(1)
        sections = re.split(r"(<h4[^>]*class=[\"'][^\"']*product-list-title[^\"']*[\"'][^>]*>.*?</h4>)", forms_block, flags=re.S | re.I)
        current_kind = None
        for part in sections:
            if re.match(r"<h4[^>]*product-list-title", part, re.I):
                hdr = _strip_html(part).lower()
                if "application" in hdr:
                    current_kind = "application"
                elif "wording" in hdr:
                    current_kind = "wording"
                elif "document" in hdr or "brochure" in hdr:
                    current_kind = "document"
                else:
                    current_kind = "other"
            elif current_kind:
                for a_m in re.finditer(r"<a[^>]+data-id=[\"']?\s*(\d+)\s*[\"']?[^>]*>(.*?)</a>", part, re.S | re.I):
                    pid = a_m.group(1).strip()
                    lbl = _strip_html(a_m.group(2)).replace("\n", " ").strip()
                    if not lbl:
                        continue
                    item = {"post_id": pid, "title": lbl}
                    if current_kind == "application":
                        applications.append(item)
                    elif current_kind == "wording":
                        wordings.append(item)
                    else:
                        documents.append(item)

    # Parse #target tab (Target & Features)
    overview_text = ""
    target_risks: List[str] = []
    excluded_territories: Optional[str] = None
    target_m = re.search(r'id=["\']target["\'][^>]*>(.*?)(?:<div[^>]+class=["\'][^"\']*tab-pane|$)', text_html, re.S | re.I)
    if target_m:
        target_html = target_m.group(1)
        overview_text = _strip_html(target_html)
        for li_m in re.finditer(r"<li[^>]*>(.*?)</li>", target_html, re.S | re.I):
            item_txt = _strip_html(li_m.group(1)).replace("\n", " ").strip()
            if item_txt and len(item_txt) <= 180:
                target_risks.append(item_txt)
        # Look for territorial restrictions like "Not available in ..." or "Available in ... only"
        terr_m = re.search(r"((?:not\s+available|available\s+only|only\s+available)[^\n.]{3,140})", overview_text, re.I)
        if terr_m:
            excluded_territories = terr_m.group(1).strip()

    # Parse #underwriters tab
    underwriters: List[Dict[str, Any]] = []
    uw_m = re.search(r'id=["\']underwriters["\'][^>]*>(.*?)(?:<div[^>]+class=["\'][^"\']*tab-pane|</div>\s*</div>\s*</div>|$)', text_html, re.S | re.I)
    if uw_m:
        uw_html = uw_m.group(1)
        # Track office headings if present (e.g., Vancouver, Toronto, London, Montreal)
        uw_parts = re.split(r"(<h[3-5][^>]*>.*?</h[3-5]>)", uw_html, flags=re.S | re.I)
        current_office = None
        seen_uw = set()
        for part in uw_parts:
            if re.match(r"<h[3-5]", part, re.I):
                office_lbl = _strip_html(part).replace("\n", " ").strip()
                if office_lbl and len(office_lbl) < 80:
                    current_office = office_lbl
            else:
                for a_m in re.finditer(r'href=["\']#staffContactModal["\'][^>]*data-id=\s*["\']?(\d+)["\']?[^>]*>(.*?)</a>', part, re.S | re.I):
                    pid = a_m.group(1).strip()
                    uw_name = _strip_html(a_m.group(2)).replace("\n", " ").strip()
                    if uw_name and uw_name not in seen_uw:
                        seen_uw.add(uw_name)
                        underwriters.append({
                            "name": uw_name,
                            "office": current_office,
                            "profile_url": f"{PREMIER_BASE}/?p={pid}",
                            "post_id": pid,
                        })

    return {
        "slug": _slug_from_url(url),
        "name": name,
        "category": category,
        "specialty_line": _infer_specialty_line(name, category or ""),
        "source_url": url,
        "overview_text": overview_text[:8000] if overview_text else None,
        "target_risks": target_risks[:40],
        "excluded_territories": excluded_territories,
        "submission_emails": emails,
        "underwriters": underwriters,
        "applications": applications,
        "wordings": wordings,
        "documents": documents,
    }


class PremierCarrierImporter:
    """Polite, incremental importer for Premier Group (premiergroup.ca)."""

    def __init__(self, delay_seconds: float = 0.15):
        self.delay_seconds = delay_seconds
        self._post_pdf_cache: Dict[str, Optional[str]] = {}
        self._pdf_bytes_cache: Dict[str, Optional[bytes]] = {}

    def _get_sitemap_urls(self, client: httpx.Client, sitemap_path: str) -> List[str]:
        url = f"{PREMIER_BASE}/{sitemap_path.lstrip('/')}"
        r = client.get(url)
        r.raise_for_status()
        locs = re.findall(r"<loc>([^<]+)</loc>", r.text)
        # Keep English, non-trashed detail pages
        root_slug = sitemap_path.replace("-sitemap.xml", "").strip("/")
        cleaned = []
        for u in locs:
            u = u.strip()
            if "/fr/" in u or "__trashed" in u or "/test-" in u:
                continue
            if u.rstrip("/") == f"{PREMIER_BASE}/{root_slug}":
                continue
            cleaned.append(u)
        return cleaned

    def _resolve_post_pdf_url(self, client: httpx.Client, post_id: str) -> Optional[str]:
        if post_id in self._post_pdf_cache:
            return self._post_pdf_cache[post_id]
        try:
            time.sleep(self.delay_seconds)
            r = client.get(f"{PREMIER_BASE}/?p={post_id}")
            if r.status_code != 200:
                self._post_pdf_cache[post_id] = None
                return None
            pdfs = re.findall(r'["\'](https?://[^"\']*\.pdf(?:\?[^"\']*)?)["\']', html.unescape(r.text), re.I)
            pdf_url = pdfs[0] if pdfs else None
            self._post_pdf_cache[post_id] = pdf_url
            return pdf_url
        except Exception as exc:
            logger.warning(f"Failed resolving post_id={post_id}: {exc}")
            self._post_pdf_cache[post_id] = None
            return None

    def _resolve_page_pdf_url(self, client: httpx.Client, page_url: str) -> Tuple[Optional[str], Optional[str]]:
        """Given an /applications/<slug>/ page, return (title, pdf_url)."""
        try:
            time.sleep(self.delay_seconds)
            r = client.get(page_url)
            if r.status_code != 200:
                return None, None
            t = html.unescape(r.text)
            h1_m = re.search(r"<h1[^>]*>(.*?)</h1>", t, re.S | re.I)
            title = _strip_html(h1_m.group(1)).replace("\n", " ").strip() if h1_m else _slug_from_url(page_url).replace("-", " ").title()
            pdfs = re.findall(r'["\'](https?://[^"\']*\.pdf(?:\?[^"\']*)?)["\']', t, re.I)
            return title, (pdfs[0] if pdfs else None)
        except Exception as exc:
            logger.warning(f"Failed fetching application page {page_url}: {exc}")
            return None, None

    def _download_pdf(self, client: httpx.Client, pdf_url: str) -> Optional[bytes]:
        if pdf_url in self._pdf_bytes_cache:
            return self._pdf_bytes_cache[pdf_url]
        try:
            time.sleep(self.delay_seconds)
            r = client.get(pdf_url)
            if r.status_code == 200 and r.content.startswith(b"%PDF"):
                self._pdf_bytes_cache[pdf_url] = r.content
                return r.content
        except Exception as exc:
            logger.warning(f"Failed downloading PDF {pdf_url}: {exc}")
        self._pdf_bytes_cache[pdf_url] = None
        return None

    def _save_application(
        self,
        db: Session,
        owner_user_id: int,
        carrier: Carrier,
        product: Optional[CarrierProduct],
        title: str,
        pdf_url: str,
        pdf_bytes: bytes,
    ) -> Tuple[CarrierFormTemplate, bool, int]:
        """Upsert a Premier application PDF into `carrier_form_templates`. Returns (tmpl, created, field_count)."""
        sha = hashlib.sha256(pdf_bytes).hexdigest()
        existing = (
            db.query(CarrierFormTemplate)
            .filter(
                CarrierFormTemplate.carrier_id == carrier.id,
                (CarrierFormTemplate.source_url == pdf_url) | (CarrierFormTemplate.sha256 == sha),
            )
            .first()
        )
        if existing:
            # Link to product if previously unlinked
            if product and existing.product_id is None:
                existing.product_id = product.id
                existing.specialty_line = product.specialty_line
                db.commit()
            fields = json.loads(existing.fields_schema_json or "[]")
            return existing, False, len(fields)

        orig_name = os.path.basename(unquote(urlparse(pdf_url).path)) or "premier_application.pdf"
        safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", orig_name)
        app_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, "carrier_forms", carrier.slug)
        os.makedirs(app_dir, exist_ok=True)
        file_path = os.path.join(app_dir, f"{sha[:10]}_{safe_name}")
        if not os.path.exists(file_path):
            with open(file_path, "wb") as f:
                f.write(pdf_bytes)

        fields_schema, _is_acro, legal_notice = pdf_esign_service.extract_acroform_fields(pdf_bytes)
        clean_title = title.strip() or os.path.splitext(orig_name)[0].replace("_", " ").replace("-", " ")
        spec_line = product.specialty_line if product else _infer_specialty_line(clean_title)

        tmpl = CarrierFormTemplate(
            user_id=owner_user_id,
            carrier_id=carrier.id,
            product_id=product.id if product else None,
            name=clean_title[:255],
            carrier_name=carrier.name,
            specialty_line=spec_line,
            filename=orig_name[:255],
            file_path=file_path,
            source_url=pdf_url[:500],
            sha256=sha,
            is_shared=True,
            fields_schema_json=json.dumps(fields_schema),
            legal_notice_text=legal_notice,
        )
        db.add(tmpl)
        db.commit()
        db.refresh(tmpl)
        return tmpl, True, len(fields_schema)

    def _save_wording(
        self,
        db: Session,
        carrier: Carrier,
        product: Optional[CarrierProduct],
        title: str,
        doc_type: str,
        pdf_url: str,
        pdf_bytes: bytes,
    ) -> Tuple[CarrierWording, bool]:
        """Upsert a Premier wording/endorsement/brochure PDF into `carrier_wordings`."""
        sha = hashlib.sha256(pdf_bytes).hexdigest()
        existing = (
            db.query(CarrierWording)
            .filter(
                CarrierWording.carrier_id == carrier.id,
                (CarrierWording.source_url == pdf_url) | (CarrierWording.sha256 == sha),
            )
            .first()
        )
        if existing:
            if product and existing.product_id is None:
                existing.product_id = product.id
                db.commit()
            return existing, False

        orig_name = os.path.basename(unquote(urlparse(pdf_url).path)) or "premier_wording.pdf"
        safe_name = re.sub(r"[^a-zA-Z0-9._-]", "_", orig_name)
        wording_dir = os.path.join(settings.EVIDENCE_VAULT_DIR, "carrier_wordings", carrier.slug)
        os.makedirs(wording_dir, exist_ok=True)
        file_path = os.path.join(wording_dir, f"{sha[:10]}_{safe_name}")
        if not os.path.exists(file_path):
            with open(file_path, "wb") as f:
                f.write(pdf_bytes)

        raw_text, page_count = _extract_pdf_text(pdf_bytes)
        form_code = _extract_form_code(title) or _extract_form_code(orig_name)
        inferred_type = doc_type
        if inferred_type == "wording" and "endorsement" in title.lower():
            inferred_type = "endorsement"

        wording = CarrierWording(
            carrier_id=carrier.id,
            product_id=product.id if product else None,
            form_code=form_code,
            title=title[:500],
            document_type=inferred_type,
            filename=orig_name[:255],
            file_path=file_path,
            source_url=pdf_url[:500],
            sha256=sha,
            page_count=page_count,
            raw_text=raw_text or None,
            indexed_in_rag=False,
        )
        db.add(wording)
        db.commit()
        db.refresh(wording)
        return wording, True

    async def sync(
        self,
        db: Session,
        limit_products: Optional[int] = None,
        include_unlinked_apps: bool = True,
        import_wordings: bool = True,
        index_rag: bool = True,
        use_ollama_embeddings: bool = False,
        progress_cb=None,
    ) -> Dict[str, Any]:
        """Run a full or partial Premier Group catalog sync into SQLite + ChromaDB."""
        owner = db.query(User).order_by(User.id.asc()).first()
        if not owner:
            raise RuntimeError("No user found in database. Run init_db() first.")

        carrier = db.query(Carrier).filter(Carrier.slug == "premier-group").first()
        if not carrier:
            carrier = Carrier(
                slug="premier-group",
                name="Premier Group",
                website=PREMIER_BASE,
                portal_url="https://premiergroup.ca/presto/",
                main_phone="604-669-5211 / 866-316-2622",
                notes="Premier Canada Assurance Managers Ltd. — Canadian MGA covering Commercial Property, Marine, Construction, Environmental, Professional & Specialty lines.",
            )
            db.add(carrier)
            db.commit()
            db.refresh(carrier)

        stats: Dict[str, Any] = {
            "carrier_id": carrier.id,
            "products_processed": 0,
            "products_created": 0,
            "applications_created": 0,
            "applications_existing": 0,
            "applications_fillable_acroform": 0,
            "applications_flat_pdf": 0,
            "wordings_created": 0,
            "wordings_existing": 0,
            "rag_chunks_indexed": 0,
            "errors": [],
        }

        with httpx.Client(
            follow_redirects=True,
            timeout=25.0,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            product_urls = self._get_sitemap_urls(client, "products-sitemap.xml")
            if limit_products is not None:
                product_urls = product_urls[:limit_products]

            if progress_cb:
                progress_cb(f"Found {len(product_urls)} English Premier product pages.")

            seen_app_urls = set()

            for idx, prod_url in enumerate(product_urls, start=1):
                try:
                    time.sleep(self.delay_seconds)
                    resp = client.get(prod_url)
                    if resp.status_code != 200:
                        stats["errors"].append(f"HTTP {resp.status_code} on {prod_url}")
                        continue

                    parsed = _parse_product_page(prod_url, resp.text)
                    product = (
                        db.query(CarrierProduct)
                        .filter(
                            CarrierProduct.carrier_id == carrier.id,
                            CarrierProduct.slug == parsed["slug"],
                        )
                        .first()
                    )
                    if not product:
                        product = CarrierProduct(
                            carrier_id=carrier.id,
                            slug=parsed["slug"],
                            name=parsed["name"][:255],
                            specialty_line=parsed["specialty_line"],
                            category=parsed["category"],
                            source_url=parsed["source_url"],
                            overview_text=parsed["overview_text"],
                            target_risks_json=json.dumps(parsed["target_risks"]),
                            excluded_territories=parsed["excluded_territories"],
                            submission_emails_json=json.dumps(parsed["submission_emails"]),
                            underwriters_json=json.dumps(parsed["underwriters"]),
                        )
                        db.add(product)
                        db.commit()
                        db.refresh(product)
                        stats["products_created"] += 1
                    else:
                        product.name = parsed["name"][:255]
                        product.specialty_line = parsed["specialty_line"]
                        product.category = parsed["category"]
                        product.overview_text = parsed["overview_text"]
                        product.target_risks_json = json.dumps(parsed["target_risks"])
                        product.excluded_territories = parsed["excluded_territories"]
                        product.submission_emails_json = json.dumps(parsed["submission_emails"])
                        product.underwriters_json = json.dumps(parsed["underwriters"])
                        db.commit()

                    stats["products_processed"] += 1

                    # Index product profile into ChromaDB
                    if index_rag:
                        chunks_added = await rag_service.index_carrier_product_profile(
                            carrier_id=carrier.id,
                            carrier_name=carrier.name,
                            product_id=product.id,
                            product_name=product.name,
                            overview_text=parsed["overview_text"] or "",
                            target_risks=parsed["target_risks"],
                            excluded_territories=parsed["excluded_territories"],
                            submission_emails=parsed["submission_emails"],
                            underwriters=parsed["underwriters"],
                            source_url=parsed["source_url"],
                            use_ollama_embeddings=use_ollama_embeddings,
                        )
                        stats["rag_chunks_indexed"] += chunks_added

                    # Ingest linked Applications
                    for app_item in parsed["applications"]:
                        pdf_url = self._resolve_post_pdf_url(client, app_item["post_id"])
                        if not pdf_url:
                            continue
                        seen_app_urls.add(pdf_url)
                        pdf_bytes = self._download_pdf(client, pdf_url)
                        if not pdf_bytes:
                            continue
                        _tmpl, created, field_cnt = self._save_application(
                            db=db,
                            owner_user_id=owner.id,
                            carrier=carrier,
                            product=product,
                            title=app_item["title"],
                            pdf_url=pdf_url,
                            pdf_bytes=pdf_bytes,
                        )
                        if created:
                            stats["applications_created"] += 1
                            if field_cnt > 0:
                                stats["applications_fillable_acroform"] += 1
                            else:
                                stats["applications_flat_pdf"] += 1
                        else:
                            stats["applications_existing"] += 1

                    # Ingest linked Wordings & Brochures
                    if import_wordings:
                        for w_item in parsed["wordings"]:
                            pdf_url = self._resolve_post_pdf_url(client, w_item["post_id"])
                            if not pdf_url:
                                continue
                            pdf_bytes = self._download_pdf(client, pdf_url)
                            if not pdf_bytes:
                                continue
                            wording, created = self._save_wording(
                                db=db,
                                carrier=carrier,
                                product=product,
                                title=w_item["title"],
                                doc_type="wording",
                                pdf_url=pdf_url,
                                pdf_bytes=pdf_bytes,
                            )
                            if created:
                                stats["wordings_created"] += 1
                            else:
                                stats["wordings_existing"] += 1

                            if index_rag and wording.raw_text and not wording.indexed_in_rag:
                                chunks_added = await rag_service.index_carrier_wording(
                                    carrier_id=carrier.id,
                                    carrier_name=carrier.name,
                                    wording_id=wording.id,
                                    title=wording.title,
                                    raw_text=wording.raw_text,
                                    form_code=wording.form_code,
                                    product_id=product.id,
                                    product_name=product.name,
                                    source_url=wording.source_url,
                                    use_ollama_embeddings=use_ollama_embeddings,
                                )
                                if chunks_added > 0:
                                    wording.indexed_in_rag = True
                                    db.commit()
                                    stats["rag_chunks_indexed"] += chunks_added

                        for d_item in parsed["documents"]:
                            pdf_url = self._resolve_post_pdf_url(client, d_item["post_id"])
                            if not pdf_url:
                                continue
                            pdf_bytes = self._download_pdf(client, pdf_url)
                            if not pdf_bytes:
                                continue
                            wording, created = self._save_wording(
                                db=db,
                                carrier=carrier,
                                product=product,
                                title=d_item["title"],
                                doc_type="brochure",
                                pdf_url=pdf_url,
                                pdf_bytes=pdf_bytes,
                            )
                            if created:
                                stats["wordings_created"] += 1
                            else:
                                stats["wordings_existing"] += 1

                            if index_rag and wording.raw_text and not wording.indexed_in_rag:
                                chunks_added = await rag_service.index_carrier_wording(
                                    carrier_id=carrier.id,
                                    carrier_name=carrier.name,
                                    wording_id=wording.id,
                                    title=wording.title,
                                    raw_text=wording.raw_text,
                                    form_code=wording.form_code,
                                    product_id=product.id,
                                    product_name=product.name,
                                    source_url=wording.source_url,
                                    use_ollama_embeddings=use_ollama_embeddings,
                                )
                                if chunks_added > 0:
                                    wording.indexed_in_rag = True
                                    db.commit()
                                    stats["rag_chunks_indexed"] += chunks_added

                    if progress_cb and (idx % 5 == 0 or idx == len(product_urls)):
                        progress_cb(
                            f"[{idx}/{len(product_urls)}] Products: {stats['products_processed']} | "
                            f"Apps: +{stats['applications_created']} | Wordings: +{stats['wordings_created']} | "
                            f"RAG chunks: {stats['rag_chunks_indexed']}"
                        )

                except Exception as exc:
                    msg = f"Error processing {prod_url}: {exc}"
                    logger.warning(msg)
                    stats["errors"].append(msg)

            # Sweep any remaining English applications from applications-sitemap.xml
            if include_unlinked_apps:
                app_pages = self._get_sitemap_urls(client, "applications-sitemap.xml")
                if progress_cb:
                    progress_cb(f"Sweeping {len(app_pages)} English application pages for any remaining forms...")
                for idx, app_page_url in enumerate(app_pages, start=1):
                    try:
                        title, pdf_url = self._resolve_page_pdf_url(client, app_page_url)
                        if not pdf_url or pdf_url in seen_app_urls:
                            continue
                        seen_app_urls.add(pdf_url)
                        pdf_bytes = self._download_pdf(client, pdf_url)
                        if not pdf_bytes:
                            continue
                        _tmpl, created, field_cnt = self._save_application(
                            db=db,
                            owner_user_id=owner.id,
                            carrier=carrier,
                            product=None,
                            title=title or _slug_from_url(app_page_url).replace("-", " ").title(),
                            pdf_url=pdf_url,
                            pdf_bytes=pdf_bytes,
                        )
                        if created:
                            stats["applications_created"] += 1
                            if field_cnt > 0:
                                stats["applications_fillable_acroform"] += 1
                            else:
                                stats["applications_flat_pdf"] += 1
                        else:
                            stats["applications_existing"] += 1
                        if progress_cb and (idx % 25 == 0 or idx == len(app_pages)):
                            progress_cb(
                                f"App sweep [{idx}/{len(app_pages)}]: +{stats['applications_created']} new apps total"
                            )
                    except Exception as exc:
                        stats["errors"].append(f"Error on app page {app_page_url}: {exc}")

        carrier.last_synced_at = datetime.now(timezone.utc)
        db.commit()
        return stats


premier_importer = PremierCarrierImporter()
