"""
Carrier-Agnostic Proposed Summary of Coverage & Instructions to Bind PDF Service.

Pipeline:
1. `quote_pdf_preprocessor.prepare_quote_extraction_bundle()`:
   - Layout-preserving PyMuPDF (`fitz`) extraction (preserves thin glyphs & Roman numerals).
   - Filters out marketing noise while keeping all Declarations, Schedules, and Subscription pages.
   - Deterministically inventories all referenced form/endorsement codes and builds a targeted
     wording digest from deep policy pages (`SUMMARY OF COVERAGES`, `SUBSCRIPTION FORM`, etc.).
2. `extract_proposal_data_from_quote()`:
   - Strict model-agnostic prompt (zero commission leakage, zero AI meta-commentary, strict
     Equipment Breakdown vs. Business Interruption separation, distinct term/ref fields).
   - Uses OpenAI `gpt-6.3-astra` (`reasoning: high`) when `OPENAI_API_KEY` is configured,
     falling back to local Ollama otherwise.
3. `quote_summary_validator.validate_and_reconcile_proposal()`:
   - Deterministic Python reconciliation gate (premium math, section separation, term sanity,
     Declarations form-code completeness audit, regex scrubber, canonical Named Insured).
4. `generate_proposal_pdf()`:
   - Hardened ReportLab PDF builder using wrapping `Paragraph` + `Table` flowables so
     metadata grids and section banners NEVER clip or truncate.
   - First-class `mode="review_draft"` vs `mode="bind_ready"`.
"""
import io
import json
import logging
import re
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional
from xml.sax.saxutils import escape as xml_escape

import httpx
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT, TA_RIGHT
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, Table, TableStyle

from app.core.config import settings
from app.services.ollama_client import ollama_client
from app.services.quote_pdf_preprocessor import (
    extract_pages_layout_preserving,
    prepare_quote_extraction_bundle,
)
from app.services.quote_summary_validator import (
    canonicalize_named_insured,
    fmt_currency,
    parse_currency,
    validate_and_reconcile_proposal,
)

logger = logging.getLogger(__name__)


def _wrap_text(c: canvas.Canvas, text: str, font_name: str, font_size: float, max_width: float) -> List[str]:
    text = str(text or "").strip()
    if not text:
        return []
    out: List[str] = []
    for para in text.splitlines():
        words = para.split()
        if not words:
            continue
        current = ""
        for w in words:
            candidate = f"{current} {w}".strip()
            if c.stringWidth(candidate, font_name, font_size) <= max_width:
                current = candidate
            else:
                if current:
                    out.append(current)
                current = w
        if current:
            out.append(current)
    return out


def _clean_json_response(raw_text: str) -> Dict[str, Any]:
    txt = (raw_text or "").strip()
    if not txt:
        return {}
    m = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, re.I)
    if m:
        txt = m.group(1).strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start != -1 and end != -1 and end > start:
        txt = txt[start : end + 1]
    try:
        parsed = json.loads(txt)
        return parsed if isinstance(parsed, dict) else {}
    except Exception as exc:
        logger.warning(f"Failed to parse proposal JSON from LLM: {exc}")
        return {}


def extract_text_from_pdf_bytes(pdf_bytes: bytes) -> str:
    """Layout-preserving page-tagged text extraction using PyMuPDF (`fitz`) with `pypdf` fallback."""
    pages = extract_pages_layout_preserving(pdf_bytes)
    return "\n\n".join(f"[{p['reference']}]\n{p['text']}" for p in pages if p.get("text"))


async def _call_openai_astra_json(
    system_prompt: str,
    user_prompt: str,
) -> Optional[str]:
    """
    Call OpenAI Responses API (`gpt-6.3-astra`, configurable reasoning effort) for
    E&O-critical commercial insurance quote extraction.
    """
    api_key = (settings.OPENAI_API_KEY or "").strip()
    if not api_key:
        return None

    model = (settings.OPENAI_PROPOSAL_MODEL or "gpt-6.3-astra").strip()
    effort = (settings.OPENAI_REASONING_EFFORT or "high").strip().lower()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: Dict[str, Any] = {
        "model": model,
        "instructions": system_prompt,
        "input": user_prompt,
        "text": {"format": {"type": "json_object"}},
    }
    if effort in {"low", "medium", "high", "xhigh", "max"}:
        payload["reasoning"] = {"effort": effort}

    async with httpx.AsyncClient(timeout=180.0) as client:
        resp = await client.post("https://api.openai.com/v1/responses", headers=headers, json=payload)
        if resp.status_code != 200:
            logger.error(f"OpenAI {model} returned HTTP {resp.status_code}: {resp.text[:500]}")
            raise RuntimeError(f"OpenAI {model} API error ({resp.status_code}): {resp.text[:240]}")
        body = resp.json()

    if isinstance(body.get("output_text"), str) and body["output_text"].strip():
        return body["output_text"].strip()

    parts: List[str] = []
    for item in body.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if isinstance(content, dict) and content.get("type") in {"output_text", "text"} and content.get("text"):
                parts.append(str(content["text"]))
    return "\n".join(parts).strip() or None


async def extract_proposal_data_from_quote(
    quote_text: str = "",
    client_name: Optional[str] = None,
    client_address: Optional[str] = None,
    brokerage_fee: float = 0.0,
    custom_instructions: Optional[str] = None,
    quote_filename: Optional[str] = None,
    quote_pdf_bytes: Optional[bytes] = None,
    progress_callback: Optional[Callable[[str, int, str], None]] = None,
) -> Dict[str, Any]:
    """
    Extract, validate, and reconcile a carrier-agnostic Proposed Summary of Coverage
    from ANY carrier's commercial insurance quote PDF.
    """
    def _emit(stage: str, pct: int, label: str) -> None:
        if progress_callback:
            try:
                progress_callback(stage, pct, label)
            except Exception:
                pass

    _emit("preprocessing", 15, "Slicing Cover Note pages & inventorying Cover Note form codes...")
    use_openai = bool((settings.OPENAI_API_KEY or "").strip())
    bundle = prepare_quote_extraction_bundle(
        pdf_bytes=quote_pdf_bytes,
        fallback_text=quote_text,
        max_decl_chars=45000 if use_openai else 18000,
        max_cover_note_pages=12,
    )

    declarations_text = bundle["declarations_text"]
    form_codes = bundle["form_codes"]
    sub_insurers = bundle["subscription_insurers"]

    form_code_summary = "\n".join(
        f"- {fc['code']}: {fc['title']}"
        for fc in form_codes
        if not fc.get("is_boilerplate") and fc.get("title")
    )

    system_prompt = (
        "You are a senior Canadian commercial insurance broker preparing a crisp, executive 3–5 page "
        "Proposed Summary of Coverage strictly from the carrier's Cover Note / Quote Summary.\n"
        "Return ONLY valid JSON matching this schema (no commentary, no markdown):\n"
        "{\n"
        '  "named_insured": "<exact canonical legal Named Insured as printed on the Cover Note>",\n'
        '  "mailing_address": "<exact full mailing address including street, suite, city, province, postal code>",\n'
        '  "occupancy": "<concise business operations / occupancy>",\n'
        '  "locations": ["<Location # and full address + construction class if shown>"],\n'
        '  "carrier_name": "<CONCISE primary Insurer / MGA name <= 60 chars, e.g. \'Cansure / SPG Canada\' — NEVER list all subscribing syndicates here>",\n'
        '  "quote_or_policy_ref": "<actual policy or quote number code, NEVER a date>",\n'
        '  "quotation_date": "<quotation date printed on the Cover Note if any>",\n'
        '  "policy_term_start": "<exact policy effective date — if only one date appears, use it as start>",\n'
        '  "policy_term_end": "<exact policy expiry date — calculate +1 year if only start date is printed>",\n'
        '  "coverage_sections": [\n'
        '    {\n'
        '      "section_title": "<exact coverage section title>",\n'
        '      "items": [\n'
        '        {"coverage": "<coverage description + valuation/co-ins qualifier>", "deductible": "<exact deductible or SIR, or —>", "limit": "<exact limit / aggregate>", "premium": "<exact premium on primary row ONLY, or Included>"}\n'
        '      ]\n'
        '    }\n'
        '  ],\n'
        '  "payment_summary": {\n'
        '    "policy_premium": "<exact total quoted policy premium>",\n'
        '    "underwriter_fee": "<exact policy / underwriter fee if any, else empty string>",\n'
        '    "minimum_retained_premium": "<exact minimum retained premium if shown, else empty string>",\n'
        '    "taxes": "<taxes if shown, else empty string>"\n'
        '  },\n'
        '  "conditions": ["<6 to 10 concise, high-signal bullets: valuation, co-insurance, warranties, retro dates, co-pays, and 1 single sentence summarizing subscribing insurers if multiple>"],\n'
        '  "notable_exclusions": ["<6 to 10 concise, high-signal bullets of material exclusions shown on the Cover Note>"],\n'
        '  "subjectivities": ["<ONLY the actual binding subjectivities stated on the Cover Note>"],\n'
        '  "recommended_coverages": ["<4 to 6 concise, high-signal coverage recommendations based on actual gaps/exclusions>"],\n'
        '  "broker_review_flags": [\n'
        '    {"severity": "high|warning|info", "code": "SHORT_CODE", "message": "<concise internal broker-only E&O note — keep total flags <= 8, prioritize high-impact E&O items>"}\n'
        '  ]\n'
        "}\n"
        "HARD CLIENT-SAFETY & 3–5 PAGE EXECUTIVE DISCIPLINE RULES:\n"
        "1. COVER NOTE FIDELITY ONLY: Summarize ONLY what is shown on the Cover Note. If an attached extension endorsement is listed by title on the Cover Note without sub-limits printed on the Cover Note, list it as ONE single row (`Included` / `Per endorsement wording`) — NEVER enumerate 30–50 sub-extension rows from the wording appendix.\n"
        "2. CONCISE PAGE 1 METADATA: Keep `carrier_name` <= 60 chars (primary Insurer/MGA only). If multiple subscribing insurers/syndicates appear, summarize them in ONE concise bullet in `conditions`.\n"
        "3. ZERO BROKER COMMISSION LEAKAGE: NEVER include broker commission percentages or dollar amounts anywhere in client-facing fields.\n"
        "4. ZERO AI META-COMMENTARY: NEVER write phrases like 'inferred from', 'not shown in the supplied text', 'not expressly printed', 'not stated in the supplied', 'based on the provided excerpt', 'supplied text', or 'provided document' in any client-facing field. Put ALL internal uncertainties or missing-data notes ONLY in `broker_review_flags`.\n"
        "5. STRICT SECTION SEPARATION: NEVER place Equipment Breakdown (BOILER.1 / Boiler & Machinery) under general 'Business Interruption Coverage'. Place it under 'EQUIPMENT BREAKDOWN COVERAGE' and explicitly note that any BI / Extra Expense inside it applies only to equipment breakdown losses.\n"
        "6. PACKAGE PREMIUMS VS SUB-LIMITS: Put a package premium ONLY on the primary coverage row and set all included sub-rows to 'Included'. NEVER repeat a package premium on every sub-row and NEVER mistake a dollar limit for a premium.\n"
        "7. HIGH-SIGNAL CONCISENESS: Keep `conditions`, `notable_exclusions`, and `recommended_coverages` to 6–10 crisp, client-readable bullets (no exhaustive legal paragraphs)."
    )

    extra_note = (
        f"\nBROKER'S EXTRA INSTRUCTIONS FOR THIS PROPOSAL:\n{custom_instructions.strip()}\n"
        if custom_instructions and custom_instructions.strip()
        else ""
    )

    parts_prompt = [
        f"ACCOUNT HINT: Named Insured = {client_name or 'Extract from Cover Note'}"
        + (f" | Address = {client_address}" if client_address else "")
        + (f" | Source Quote Filename = {quote_filename}" if quote_filename else "")
    ]
    if sub_insurers:
        parts_prompt.append("SUBSCRIBING INSURERS ON COVER NOTE (summarize in 1 concise bullet under conditions, NOT in carrier_name):\n" + ", ".join(sub_insurers))
    if form_code_summary:
        parts_prompt.append(
            "COVER NOTE FORM / ENDORSEMENT INVENTORY (Cover Note pages only):\n"
            + form_code_summary
        )
    if extra_note:
        parts_prompt.append(extra_note)
    parts_prompt.append(f"COVER NOTE / QUOTE SUMMARY PAGES:\n{declarations_text}")
    parts_prompt.append("Return the concise 3–5 page executive proposal JSON now:")

    user_prompt = "\n\n".join(parts_prompt)

    model_used = settings.LLM_MODEL
    page_cnt = len(bundle.get("included_pages") or []) or (bundle.get("page_count") or 0)
    total_cnt = bundle.get("page_count") or page_cnt
    code_cnt = len(form_codes or [])
    if use_openai:
        model_used = settings.OPENAI_PROPOSAL_MODEL or "gpt-6.3-astra"
        _emit(
            "extracting",
            32,
            f"Sliced {page_cnt} Cover Note page(s) (of {total_cnt}) & {code_cnt} form code(s). Extracting with {model_used}...",
        )
        raw_resp = await _call_openai_astra_json(system_prompt=system_prompt, user_prompt=user_prompt)
    else:
        _emit(
            "extracting",
            32,
            f"Sliced {page_cnt} Cover Note page(s) (of {total_cnt}) & {code_cnt} form code(s). Extracting with local AI...",
        )
        raw_resp = await ollama_client.generate(
            prompt=user_prompt,
            system=system_prompt,
            json_format=True,
            temperature=0.05,
            timeout=120.0,
            num_ctx=16384,
        )

    _emit("validating", 85, "Running deterministic E&O reconciliation, premium math & form-code audit...")
    data = _clean_json_response(raw_resp or "")

    # Normalize core structure before running the deterministic Python validation gate
    named_insured = canonicalize_named_insured(data.get("named_insured") or client_name)
    mailing_address = str(data.get("mailing_address") or client_address or "").strip()
    occupancy = str(data.get("occupancy") or "").strip()
    locations = data.get("locations") if isinstance(data.get("locations"), list) else []
    locations = [str(x).strip() for x in locations if str(x).strip()]
    if not locations and mailing_address:
        locations = [f"Location #1 | {mailing_address}"]

    raw_sections = data.get("coverage_sections") if isinstance(data.get("coverage_sections"), list) else []
    coverage_sections: List[Dict[str, Any]] = []
    for sec in raw_sections:
        if not isinstance(sec, dict):
            continue
        title = str(sec.get("section_title") or "COVERAGE SCHEDULE").strip().upper()
        raw_items = sec.get("items") if isinstance(sec.get("items"), list) else []
        items = []
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            cov = str(it.get("coverage") or "").strip()
            if not cov:
                continue
            items.append({
                "coverage": cov,
                "deductible": str(it.get("deductible") or "—").strip(),
                "limit": str(it.get("limit") or "Included").strip(),
                "premium": str(it.get("premium") or "Included").strip(),
            })
        if items:
            coverage_sections.append({"section_title": title, "items": items})

    pay = data.get("payment_summary") if isinstance(data.get("payment_summary"), dict) else {}
    prem_num = parse_currency(pay.get("policy_premium")) or 0.0
    uw_fee_num = parse_currency(pay.get("underwriter_fee")) or 0.0
    tax_num = parse_currency(pay.get("taxes")) or 0.0
    broker_fee_num = max(0.0, float(brokerage_fee or 0.0))
    total_num = prem_num + uw_fee_num + broker_fee_num + tax_num

    raw_flags = data.get("broker_review_flags") if isinstance(data.get("broker_review_flags"), list) else []
    parsed_flags: List[Dict[str, str]] = []
    for fl in raw_flags:
        if isinstance(fl, dict) and fl.get("message"):
            parsed_flags.append({
                "severity": str(fl.get("severity") or "info").lower(),
                "code": str(fl.get("code") or "BROKER_NOTE").upper(),
                "message": str(fl.get("message")).strip(),
            })

    normalized = {
        "named_insured": named_insured,
        "mailing_address": mailing_address,
        "occupancy": occupancy,
        "locations": locations,
        "carrier_name": str(data.get("carrier_name") or "Commercial Insurer").strip(),
        "quote_or_policy_ref": str(data.get("quote_or_policy_ref") or data.get("quote_reference") or "").strip(),
        "quote_reference": str(data.get("quote_or_policy_ref") or data.get("quote_reference") or "").strip(),
        "quotation_date": str(data.get("quotation_date") or "").strip(),
        "policy_term_start": str(data.get("policy_term_start") or data.get("effective_date") or "").strip(),
        "policy_term_end": str(data.get("policy_term_end") or data.get("expiry_date") or "").strip(),
        "effective_date": str(data.get("policy_term_start") or data.get("effective_date") or "").strip(),
        "expiry_date": str(data.get("policy_term_end") or data.get("expiry_date") or "").strip(),
        "coverage_sections": coverage_sections,
        "payment_summary": {
            "policy_premium": fmt_currency(prem_num) if prem_num > 0 else str(pay.get("policy_premium") or "Per Quote"),
            "underwriter_fee": fmt_currency(uw_fee_num) if uw_fee_num > 0 else "",
            "brokerage_fee": fmt_currency(broker_fee_num) if broker_fee_num > 0 else "",
            "taxes": fmt_currency(tax_num) if tax_num > 0 else "",
            "total_annual_cost": fmt_currency(total_num) if total_num > 0 else str(pay.get("policy_premium") or "Per Quote"),
            "minimum_retained_premium": str(pay.get("minimum_retained_premium") or "").strip(),
        },
        "conditions": [str(x).strip() for x in (data.get("conditions") or []) if str(x).strip()],
        "notable_exclusions": [str(x).strip() for x in (data.get("notable_exclusions") or []) if str(x).strip()],
        "subjectivities": [str(x).strip() for x in (data.get("subjectivities") or []) if str(x).strip()],
        "recommended_coverages": [str(x).strip() for x in (data.get("recommended_coverages") or []) if str(x).strip()],
        "broker_review_flags": parsed_flags,
        "model_used": model_used,
    }

    # Run mandatory deterministic Python validation & reconciliation gate
    validated = validate_and_reconcile_proposal(
        proposal_data=normalized,
        declarations_form_codes=form_codes,
        quote_filename=quote_filename,
    )
    validated["_cover_note_text"] = declarations_text
    validated["_declarations_form_codes"] = form_codes
    return validated


def generate_proposal_pdf(
    proposal_data: Dict[str, Any],
    agency_name: str = "Ocean Falls Insurance Services Limited",
    agency_subtitle: str = "Commercial Insurance & Risk Advisory  |  oceanfallsinsurance.com",
    broker_name: str = "Kevin Day",
    broker_email: str = "kevin@oceanfallsinsurance.com",
    quote_filename: Optional[str] = None,
    mode: Optional[str] = None,
    review_only: bool = False,
) -> bytes:
    """
    Render an executive, multi-page Proposed Summary of Coverage PDF using ReportLab
    wrapping `Paragraph` + `Table` flowables so metadata grids and section banners
    NEVER clip or truncate.

    Modes:
    - `review_draft` (or `review_only=True`): Shows `DRAFT FOR REVIEW ONLY` badge,
      omits Instructions to Bind / signature page, omits page Initials boxes, and shows
      a clean draft footer.
    - `bind_ready` (default when `review_only=False`): Clean final header, page Initials
      boxes, and dedicated fillable AcroForm `Instructions to Bind Coverage` final page.
    """
    effective_mode = (mode or ("review_draft" if review_only else "bind_ready")).strip().lower()
    is_review_draft = effective_mode == "review_draft"

    # Always run deterministic scrubber/reconciler defensively right before rendering
    safe_data = validate_and_reconcile_proposal(
        proposal_data=proposal_data,
        quote_filename=quote_filename,
    )

    buf = io.BytesIO()
    width, height = letter  # 612 x 792 pt
    c = canvas.Canvas(buf, pagesize=(width, height))

    # Canonical Named Insured used identically across every header, banner, and footer
    canonical_insured = canonicalize_named_insured(safe_data.get("named_insured"))
    c.setTitle(f"{agency_name} - Proposed Summary of Coverage - {canonical_insured}")
    c.setAuthor(agency_name)

    # Executive Color Palette
    NAVY = colors.HexColor("#0F172A")
    BRAND_BLUE = colors.HexColor("#1D4ED8")
    ACCENT_BLUE = colors.HexColor("#2563EB")
    SLATE = colors.HexColor("#475569")
    MUTED = colors.HexColor("#64748B")
    BORDER = colors.HexColor("#CBD5E1")
    LIGHT_BG = colors.HexColor("#F8FAFC")
    SOFT_BLUE_BG = colors.HexColor("#EFF6FF")
    SOFT_BLUE_BORDER = colors.HexColor("#BFDBFE")
    WARN_BG = colors.HexColor("#FEF2F2")
    WARN_BORDER = colors.HexColor("#FECACA")
    WARN_TEXT = colors.HexColor("#991B1B")
    FIELD_FILL = colors.HexColor("#FFFFFF")

    # Shared ReportLab Paragraph Styles (wrapping, zero clipping)
    style_meta_lbl = ParagraphStyle("meta_lbl", fontName="Helvetica-Bold", fontSize=6.8, leading=8.5, textColor=MUTED)
    style_meta_val_bold = ParagraphStyle("meta_val_b", fontName="Helvetica-Bold", fontSize=8.6, leading=11.0, textColor=NAVY)
    style_meta_val = ParagraphStyle("meta_val", fontName="Helvetica", fontSize=8.2, leading=10.5, textColor=SLATE)
    style_meta_loc = ParagraphStyle("meta_loc", fontName="Helvetica", fontSize=8.0, leading=10.2, textColor=BRAND_BLUE)
    style_sec_hdr = ParagraphStyle("sec_hdr", fontName="Helvetica-Bold", fontSize=7.6, leading=9.6, textColor=colors.white)
    style_sec_col_r = ParagraphStyle("sec_col_r", fontName="Helvetica-Bold", fontSize=7.2, leading=9.2, textColor=colors.white, alignment=TA_RIGHT)
    style_cell_cov = ParagraphStyle("cell_cov", fontName="Helvetica", fontSize=8.0, leading=10.2, textColor=NAVY, alignment=TA_LEFT)
    style_cell_r = ParagraphStyle("cell_r", fontName="Helvetica", fontSize=7.8, leading=10.0, textColor=SLATE, alignment=TA_RIGHT)
    style_cell_lim = ParagraphStyle("cell_lim", fontName="Helvetica-Bold", fontSize=7.9, leading=10.0, textColor=NAVY, alignment=TA_RIGHT)

    margin = 36
    content_w = width - 2 * margin  # 540 pt
    footer_y = 38
    page_num = 1

    def _draw_table(tbl: Table, top_y: float) -> float:
        """Measure and draw a ReportLab Table starting at `top_y`, returning new bottom y."""
        _w, h = tbl.wrapOn(c, content_w, height)
        tbl.drawOn(c, margin, top_y - h)
        return top_y - h

    def _draw_page_chrome(pnum: int, subtitle_right: str = "PROPOSED SUMMARY OF COVERAGE") -> float:
        c.setFillColor(NAVY)
        c.rect(0, height - 10, width, 10, stroke=0, fill=1)
        c.setFillColor(ACCENT_BLUE)
        c.rect(0, height - 13, width, 3, stroke=0, fill=1)

        # Top Header rendered as a 2-column wrapping Table so left/right titles NEVER collide
        right_sub_text = (
            f"<b>DRAFT FOR REVIEW ONLY</b>  |  {xml_escape(canonical_insured)}"
            if is_review_draft
            else f"Prepared for: {xml_escape(canonical_insured)}"
        )
        hdr_left = Paragraph(
            f"<font name='Helvetica-Bold' size='11' color='#0F172A'>{xml_escape(agency_name.upper())}</font><br/>"
            f"<font name='Helvetica' size='7.5' color='#64748B'>{xml_escape(agency_subtitle)}</font>",
            ParagraphStyle("hdr_l", leading=12.5),
        )
        hdr_right = Paragraph(
            f"<font name='Helvetica-Bold' size='10.5' color='#1D4ED8'>{xml_escape(subtitle_right)}</font><br/>"
            f"<font name='Helvetica' size='7.5' color='{'#991B1B' if is_review_draft else '#475569'}'>{right_sub_text}</font>",
            ParagraphStyle("hdr_r", leading=12.5, alignment=TA_RIGHT),
        )
        hdr_tbl = Table([[hdr_left, hdr_right]], colWidths=[content_w * 0.54, content_w * 0.46])
        hdr_tbl.setStyle(TableStyle([
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 0),
            ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ("TOPPADDING", (0, 0), (-1, -1), 0),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LINEBELOW", (0, 0), (-1, 0), 0.75, BORDER),
        ]))
        bottom_hdr = _draw_table(hdr_tbl, height - 22)

        # Footer (clean draft notice in review_draft; page Initials box only in bind_ready)
        c.setStrokeColor(BORDER)
        c.setLineWidth(0.6)
        line_right = width - margin if is_review_draft else width - margin - 54
        c.line(margin, footer_y + 12, line_right, footer_y + 12)
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 7.2)
        if is_review_draft:
            c.drawString(
                margin,
                footer_y,
                f"Draft for review only — no signature required until coverage options are finalized  |  {canonical_insured}  |  Page {pnum}",
            )
        else:
            c.drawString(
                margin,
                footer_y,
                f"{agency_name}  |  {canonical_insured}  |  Prepared by {broker_name} ({broker_email})  |  Page {pnum}",
            )
            c.setStrokeColor(SLATE)
            c.setLineWidth(0.7)
            c.rect(width - margin - 46, footer_y - 2, 46, 20, stroke=1, fill=0)
            c.setFillColor(MUTED)
            c.setFont("Helvetica", 6.8)
            c.drawCentredString(width - margin - 23, footer_y - 10, "Initials")

        return bottom_hdr - 10

    def _new_page(subtitle_right: str = "PROPOSED SUMMARY OF COVERAGE") -> float:
        nonlocal page_num
        c.showPage()
        page_num += 1
        return _draw_page_chrome(page_num, subtitle_right)

    # ── PAGE 1: Account & Policy Metadata Grid (Wrapping Table — Zero Clipping) ─
    y = _draw_page_chrome(page_num, "PROPOSED SUMMARY OF COVERAGE")

    eff = safe_data.get("policy_term_start") or safe_data.get("effective_date") or "TBD"
    exp = safe_data.get("policy_term_end") or safe_data.get("expiry_date") or "TBD"
    term_str = f"{eff} – {exp}" if (eff != "TBD" or exp != "TBD") else "TBD"
    carrier = safe_data.get("carrier_name") or "Commercial Insurer"
    qref = safe_data.get("quote_or_policy_ref") or safe_data.get("quote_reference") or "Per Quote"
    occ = safe_data.get("occupancy") or "Commercial Operations"
    addr = safe_data.get("mailing_address") or ""
    locs = safe_data.get("locations") or []

    insured_cell = [
        Paragraph("NAMED INSURED &amp; MAILING ADDRESS", style_meta_lbl),
        Paragraph(xml_escape(canonical_insured), style_meta_val_bold),
    ]
    if addr:
        insured_cell.append(Paragraph(xml_escape(addr), style_meta_val))

    term_cell = [
        Paragraph("PROPOSED POLICY TERM", style_meta_lbl),
        Paragraph(xml_escape(term_str), style_meta_val_bold),
    ]
    carrier_cell = [
        Paragraph("INSURER / MGA", style_meta_lbl),
        Paragraph(xml_escape(carrier), style_meta_val_bold),
    ]
    occ_cell = [
        Paragraph("OCCUPANCY / OPERATIONS", style_meta_lbl),
        Paragraph(xml_escape(occ), style_meta_val),
    ]
    ref_cell = [
        Paragraph("QUOTE / POLICY REF", style_meta_lbl),
        Paragraph(xml_escape(qref), style_meta_val_bold),
    ]

    meta_rows: List[List[Any]] = [
        [insured_cell, term_cell, carrier_cell],
        ["", occ_cell, ref_cell],
    ]
    meta_styles = [
        ("BACKGROUND", (0, 0), (-1, -1), LIGHT_BG),
        ("BOX", (0, 0), (-1, -1), 0.8, BORDER),
        ("SPAN", (0, 0), (0, 1)),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LEFTPADDING", (0, 0), (-1, -1), 10),
        ("RIGHTPADDING", (0, 0), (-1, -1), 8),
        ("TOPPADDING", (0, 0), (-1, -1), 6),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
    ]
    if locs:
        loc_flow = [Paragraph("LOCATION(S) OF RISK", style_meta_lbl)] + [
            Paragraph(xml_escape(loc), style_meta_loc) for loc in locs[:4]
        ]
        meta_rows.append([loc_flow, "", ""])
        meta_styles.extend([
            ("SPAN", (0, 2), (2, 2)),
            ("LINEABOVE", (0, 2), (2, 2), 0.5, colors.HexColor("#E2E8F0")),
        ])

    meta_tbl = Table(meta_rows, colWidths=[246, 154, 140])
    meta_tbl.setStyle(TableStyle(meta_styles))
    y = _draw_table(meta_tbl, y) - 10

    # Intro note
    c.setFillColor(SLATE)
    c.setFont("Helvetica-Oblique", 7.6)
    c.drawCentredString(
        width / 2,
        y,
        "Insurance is provided subject to the Declarations, Terms, Conditions, and Riders of the policy for which a specific limit is shown below.",
    )
    y -= 12

    # ── Dynamic Coverage Schedule Tables (Wrapping Banners — Zero Truncation) ──
    col_widths = [268, 92, 108, 72]  # sum = 540 pt

    def _build_section_banner(title_text: str) -> Table:
        banner_tbl = Table(
            [
                [Paragraph(xml_escape(title_text), style_sec_hdr), "", "", ""],
                [
                    Paragraph("COVERAGE / ENDORSEMENT", style_sec_hdr),
                    Paragraph("DEDUCTIBLE", style_sec_col_r),
                    Paragraph("LIMIT", style_sec_col_r),
                    Paragraph("PREMIUM", style_sec_col_r),
                ],
            ],
            colWidths=col_widths,
        )
        banner_tbl.setStyle(TableStyle([
            ("SPAN", (0, 0), (3, 0)),
            ("BACKGROUND", (0, 0), (3, 0), NAVY),
            ("BACKGROUND", (0, 1), (3, 1), colors.HexColor("#1E3A5F")),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (0, -1), 8),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (3, 0), 5),
            ("BOTTOMPADDING", (0, 0), (3, 0), 5),
            ("TOPPADDING", (0, 1), (3, 1), 3.5),
            ("BOTTOMPADDING", (0, 1), (3, 1), 3.5),
        ]))
        return banner_tbl

    def _build_coverage_row(it: Dict[str, Any], bg_color) -> Table:
        row_tbl = Table(
            [[
                Paragraph(xml_escape(str(it.get("coverage") or "")), style_cell_cov),
                Paragraph(xml_escape(str(it.get("deductible") or "—")), style_cell_r),
                Paragraph(xml_escape(str(it.get("limit") or "Included")), style_cell_lim),
                Paragraph(xml_escape(str(it.get("premium") or "Included")), style_cell_r),
            ]],
            colWidths=col_widths,
        )
        row_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), bg_color),
            ("BOX", (0, 0), (-1, -1), 0.45, colors.HexColor("#E2E8F0")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (0, 0), 8),
            ("LEFTPADDING", (1, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 6),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        return row_tbl

    sections = safe_data.get("coverage_sections") or []
    for sec in sections:
        sec_title = str(sec.get("section_title") or "COVERAGE SCHEDULE").upper()
        items = sec.get("items") or []
        if not items:
            continue

        banner_tbl = _build_section_banner(sec_title)
        _bw, banner_h = banner_tbl.wrapOn(c, content_w, height)
        first_row_tbl = _build_coverage_row(items[0], colors.white)
        _rw, first_row_h = first_row_tbl.wrapOn(c, content_w, height)

        if y - (banner_h + first_row_h) < footer_y + 28:
            y = _new_page("PROPOSED SUMMARY OF COVERAGE")

        y = _draw_table(banner_tbl, y)

        for r_idx, it in enumerate(items):
            bg_c = colors.white if r_idx % 2 == 0 else LIGHT_BG
            row_tbl = _build_coverage_row(it, bg_c)
            _w, row_h = row_tbl.wrapOn(c, content_w, height)

            if y - row_h < footer_y + 28:
                y = _new_page("PROPOSED SUMMARY OF COVERAGE")
                cont_banner = _build_section_banner(f"{sec_title} (CONT.)")
                y = _draw_table(cont_banner, y)

            y = _draw_table(row_tbl, y)

        y -= 10

    # ── Payment Summary Card ───────────────────────────────────────────────────
    pay = safe_data.get("payment_summary") or {}
    pay_rows = [("Annual Policy Premium", pay.get("policy_premium") or "Per Quote")]
    if pay.get("underwriter_fee"):
        pay_rows.append(("Underwriter / Policy Fee (100% Minimum & Retained)", pay["underwriter_fee"]))
    if pay.get("brokerage_fee"):
        pay_rows.append(("Brokerage Fee (100% Minimum & Retained)", pay["brokerage_fee"]))
    if pay.get("taxes"):
        pay_rows.append(("Applicable Taxes", pay["taxes"]))
    if pay.get("minimum_retained_premium"):
        pay_rows.append(("Minimum Retained Premium (Non-Refundable)", pay["minimum_retained_premium"]))

    pay_card_h = 46 + len(pay_rows) * 14
    if y - pay_card_h < footer_y + 28:
        y = _new_page("PROPOSED SUMMARY OF COVERAGE")

    pay_bottom = y - pay_card_h
    c.setFillColor(SOFT_BLUE_BG)
    c.setStrokeColor(ACCENT_BLUE)
    c.setLineWidth(1.0)
    c.roundRect(margin, pay_bottom, content_w, pay_card_h, 5, stroke=1, fill=1)

    py = y - 15
    c.setFillColor(BRAND_BLUE)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(margin + 12, py, "PAYMENT SUMMARY")
    py -= 14

    for label, val in pay_rows:
        c.setFillColor(SLATE)
        c.setFont("Helvetica", 8.3)
        c.drawString(margin + 12, py, label)
        c.setFillColor(NAVY)
        c.setFont("Helvetica-Bold", 8.5)
        c.drawRightString(width - margin - 12, py, str(val))
        py -= 14

    c.setStrokeColor(SOFT_BLUE_BORDER)
    c.setLineWidth(0.8)
    c.line(margin + 12, pay_bottom + 22, width - margin - 12, pay_bottom + 22)
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 9.8)
    c.drawString(margin + 12, pay_bottom + 8, "TOTAL ANNUAL PREMIUM & FEES")
    c.setFillColor(BRAND_BLUE)
    c.setFont("Helvetica-Bold", 10.8)
    c.drawRightString(
        width - margin - 12,
        pay_bottom + 8,
        str(pay.get("total_annual_cost") or pay.get("policy_premium") or "Per Quote"),
    )

    y = pay_bottom - 14

    # ── Conditions, Exclusions, Subjectivities, Recommendations ────────────────
    def _draw_bullet_card(title: str, items_list: List[str], accent=NAVY, bg=LIGHT_BG, bdr=BORDER):
        nonlocal y
        if not items_list:
            return
        wrapped_bullets: List[List[str]] = []
        total_lines = 0
        for item in items_list:
            lines = _wrap_text(c, item, "Helvetica", 7.9, content_w - 30)
            if lines:
                wrapped_bullets.append(lines)
                total_lines += len(lines)
        box_h = 24 + total_lines * 10.2 + len(wrapped_bullets) * 2
        if y - box_h < footer_y + 28:
            y = _new_page("TERMS, EXCLUSIONS & SUBJECTIVITIES")

        # If a single card is taller than a full page, split gracefully
        if box_h > (height - 150):
            # Render title + items sequentially across page breaks
            c.setFillColor(accent)
            c.setFont("Helvetica-Bold", 8.3)
            c.drawString(margin + 4, y - 10, title)
            y -= 20
            c.setFillColor(SLATE)
            c.setFont("Helvetica", 7.9)
            for lines in wrapped_bullets:
                need_h = len(lines) * 10.2 + 4
                if y - need_h < footer_y + 28:
                    y = _new_page("TERMS, EXCLUSIONS & SUBJECTIVITIES")
                    c.setFillColor(accent)
                    c.setFont("Helvetica-Bold", 8.3)
                    c.drawString(margin + 4, y - 10, f"{title} (CONT.)")
                    y -= 20
                    c.setFillColor(SLATE)
                    c.setFont("Helvetica", 7.9)
                c.drawString(margin + 8, y, "•")
                for ln in lines:
                    c.drawString(margin + 17, y, ln)
                    y -= 10.2
                y -= 2
            y -= 8
            return

        box_bottom = y - box_h
        c.setFillColor(bg)
        c.setStrokeColor(bdr)
        c.setLineWidth(0.75)
        c.roundRect(margin, box_bottom, content_w, box_h, 5, stroke=1, fill=1)

        by = y - 14
        c.setFillColor(accent)
        c.setFont("Helvetica-Bold", 8.2)
        c.drawString(margin + 12, by, title)
        by -= 13

        c.setFillColor(SLATE)
        c.setFont("Helvetica", 7.9)
        for lines in wrapped_bullets:
            c.drawString(margin + 12, by, "•")
            for ln in lines:
                c.drawString(margin + 21, by, ln)
                by -= 10.2
            by -= 2

        y = box_bottom - 10

    _draw_bullet_card("KEY POLICY CONDITIONS & WARRANTIES", safe_data.get("conditions") or [], accent=NAVY)
    _draw_bullet_card(
        "NOTABLE EXCLUSIONS",
        safe_data.get("notable_exclusions") or [],
        accent=WARN_TEXT,
        bg=colors.HexColor("#FFFBFB"),
        bdr=WARN_BORDER,
    )
    _draw_bullet_card(
        "SUBJECT TO (REQUIRED TO BIND COVERAGE)",
        safe_data.get("subjectivities") or [],
        accent=BRAND_BLUE,
        bg=SOFT_BLUE_BG,
        bdr=SOFT_BLUE_BORDER,
    )
    _draw_bullet_card(
        "RECOMMENDED ADDITIONAL COVERAGES TO CONSIDER",
        safe_data.get("recommended_coverages") or [],
        accent=NAVY,
    )

    # Review Draft mode stops cleanly before Instructions to Bind / Electronic Signature
    if is_review_draft:
        if quote_filename:
            c.setFillColor(MUTED)
            c.setFont("Helvetica-Oblique", 7.5)
            note_y = max(footer_y + 20, y - 4)
            c.drawString(
                margin,
                note_y,
                f"Prepared {datetime.now().strftime('%b %d, %Y')} from carrier quote: {quote_filename[:78]}",
            )
        c.save()
        return buf.getvalue()

    # ── FINAL PAGE (bind_ready ONLY): Instructions to Bind Coverage ────────────
    y = _new_page("INSTRUCTIONS TO BIND COVERAGE")

    c.setFillColor(BRAND_BLUE)
    c.setFont("Helvetica-Bold", 15)
    c.drawString(margin, y - 6, "Instructions to Bind Coverage")
    y -= 24

    bind_p1 = (
        f"This confirms that we have reviewed and accept the Proposed Summary of Coverage as presented by {agency_name}. "
        f"By signing below, we instruct {agency_name} to bind coverage with the underwriters ({carrier}) on our behalf effective {eff}. "
        "We understand that if the policy is cancelled, it may be subject to minimum and retained premiums by the insurer(s), and that "
        "applicable policy/brokerage fees are 100% minimum and retained."
    )
    bind_p2 = (
        "PERIOD OF VALIDITY & SUBJECTIVITIES: Quotations are not open-ended and insurers cannot guarantee terms indefinitely. "
        "Coverage is not bound until written confirmation is issued by the underwriter and all stated subjectivities are satisfied. "
        "Breach of any warranty or failure to meet a binding subjectivity may allow the insurer to void coverage or deny claims."
    )

    c.setFillColor(NAVY)
    c.setFont("Helvetica", 9.0)
    for ln in _wrap_text(c, bind_p1, "Helvetica", 9.0, content_w):
        c.drawString(margin, y, ln)
        y -= 13
    y -= 6
    c.setFillColor(SLATE)
    c.setFont("Helvetica", 8.5)
    for ln in _wrap_text(c, bind_p2, "Helvetica", 8.5, content_w):
        c.drawString(margin, y, ln)
        y -= 12

    y -= 10

    eo_p1 = (
        f"VALUATION DISCLAIMER: In assessing the type and amount of insurance necessary to satisfy your requirements, {agency_name}, "
        "its affiliates, agents, and brokers have relied solely upon information provided by you as to the type, use, and value of the "
        "property, contents, and operations insured. We have not conducted an independent valuation and recommend obtaining a professional "
        f"appraisal. {agency_name} shall not be held responsible if the limit placed is insufficient to fully cover a loss."
    )
    eo_p2 = (
        "DUTY OF DISCLOSURE: You must comply with your legal duty of full disclosure of all material facts relating to the risk "
        "(whether favourable or not) that would influence a prudent underwriter. Failure to disclose material facts may allow underwriters "
        "to void the policy from inception and deny claims."
    )
    eo_lines_1 = _wrap_text(c, eo_p1, "Helvetica", 8.1, content_w - 22)
    eo_lines_2 = _wrap_text(c, eo_p2, "Helvetica", 8.1, content_w - 22)
    eo_h = (len(eo_lines_1) + len(eo_lines_2)) * 11 + 24
    eo_bottom = y - eo_h

    c.setFillColor(WARN_BG)
    c.setStrokeColor(WARN_BORDER)
    c.setLineWidth(0.85)
    c.roundRect(margin, eo_bottom, content_w, eo_h, 5, stroke=1, fill=1)

    ey = y - 14
    c.setFillColor(WARN_TEXT)
    c.setFont("Helvetica", 8.1)
    for ln in eo_lines_1:
        c.drawString(margin + 11, ey, ln)
        ey -= 11
    ey -= 5
    for ln in eo_lines_2:
        c.drawString(margin + 11, ey, ln)
        ey -= 11

    y = eo_bottom - 20

    # Summary strip before signature
    c.setFillColor(SOFT_BLUE_BG)
    c.setStrokeColor(SOFT_BLUE_BORDER)
    c.setLineWidth(0.75)
    c.roundRect(margin, y - 34, content_w, 34, 5, stroke=1, fill=1)
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(margin + 12, y - 14, f"Named Insured: {canonical_insured[:55]}")
    c.setFillColor(SLATE)
    c.setFont("Helvetica", 8.2)
    c.drawString(margin + 12, y - 26, f"Carrier: {carrier}   |   Term: {term_str}")
    c.setFillColor(BRAND_BLUE)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawRightString(
        width - margin - 12,
        y - 21,
        f"Total: {pay.get('total_annual_cost') or pay.get('policy_premium') or 'Per Quote'}",
    )

    y -= 50

    # Native Fillable AcroForm Signature Block
    sig_card_h = 152
    sig_card_bottom = y - sig_card_h
    c.setFillColor(LIGHT_BG)
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.85)
    c.roundRect(margin, sig_card_bottom, content_w, sig_card_h, 6, stroke=1, fill=1)

    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 9.0)
    c.drawString(margin + 14, y - 18, "AUTHORIZED BINDING INSTRUCTION & ELECTRONIC SIGNATURE")

    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.3)
    c.drawString(margin + 14, y - 34, "SIGNATURE OF APPLICANT (ON BEHALF OF NAMED INSURED)")
    c.acroForm.textfield(
        name="Signature_of_Applicant",
        tooltip="Signature of Applicant",
        x=margin + 14,
        y=y - 84,
        width=285,
        height=46,
        value="",
        fontName="Helvetica",
        fontSize=10,
        borderWidth=0.9,
        borderColor=ACCENT_BLUE,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.3)
    c.drawString(margin + 316, y - 34, "DATE SIGNED")
    c.acroForm.textfield(
        name="Date",
        tooltip="Date Signed",
        x=margin + 316,
        y=y - 60,
        width=210,
        height=22,
        value="",
        fontName="Helvetica",
        fontSize=9.5,
        borderWidth=0.6,
        borderColor=BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.3)
    c.drawString(margin + 14, y - 100, "PLEASE PRINT NAME")
    c.acroForm.textfield(
        name="Printed_Name",
        tooltip="Please print name here",
        x=margin + 14,
        y=y - 124,
        width=250,
        height=20,
        value="",
        fontName="Helvetica",
        fontSize=9,
        borderWidth=0.6,
        borderColor=BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.3)
    c.drawString(margin + 278, y - 100, "POSITION / TITLE")
    c.acroForm.textfield(
        name="Position",
        tooltip="Position",
        x=margin + 278,
        y=y - 124,
        width=248,
        height=20,
        value="",
        fontName="Helvetica",
        fontSize=9,
        borderWidth=0.6,
        borderColor=BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.0)
    c.drawString(margin + 14, sig_card_bottom + 18, "OPTIONAL CLIENT NOTES / SPECIAL BINDING INSTRUCTIONS")
    c.acroForm.textfield(
        name="Binding_Notes",
        tooltip="Optional Binding Notes",
        x=margin + 14,
        y=sig_card_bottom + 4,
        width=content_w - 28,
        height=13,
        value="",
        fontName="Helvetica",
        fontSize=8.3,
        borderWidth=0.5,
        borderColor=BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    if quote_filename:
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 7.2)
        c.drawString(
            margin,
            sig_card_bottom - 14,
            f"Prepared {datetime.now().strftime('%b %d, %Y')} from carrier quote: {quote_filename[:75]}",
        )

    c.save()
    return buf.getvalue()


async def repair_proposal_data_from_audit(
    cover_note_text: str,
    current_proposal_data: Dict[str, Any],
    critical_issues: List[Dict[str, Any]],
    declarations_form_codes: Optional[List[Dict[str, Any]]] = None,
    brokerage_fee: float = 0.0,
    quote_filename: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Single-pass targeted patch call to Agent 1 using Agent 2's exact `critical_issues`
    and `patch_instructions`. Preserves all already-accurate sections while fixing ONLY
    the flagged E&O defects, then re-runs the deterministic validation gate.
    """
    clean_current = {
        k: v for k, v in (current_proposal_data or {}).items()
        if not k.startswith("_")
    }
    system_prompt = (
        "You are a senior Canadian commercial insurance broker applying a surgical E&O patch "
        "to a Proposed Summary of Coverage JSON.\n"
        "An independent E&O auditor compared your previous rendered PDF against the carrier's "
        "original Cover Note and flagged specific critical/major defects below.\n"
        "RULES:\n"
        "1. Fix EVERY flagged defect in `CRITICAL_ISSUES_TO_FIX` strictly using the exact facts "
        "in the original Cover Note.\n"
        "2. Preserve all already-accurate sections, rows, limits, deductibles, premiums, and bullets.\n"
        "3. Keep `carrier_name` concise (<= 60 chars), keep Cover Note fidelity only (no 40-row "
        "wording-appendix expansion), keep zero broker commission leakage, and zero AI meta-commentary.\n"
        "4. Return ONLY the complete, corrected JSON object matching the exact same schema."
    )
    user_prompt = (
        f"=== CRITICAL_ISSUES_TO_FIX ===\n{json.dumps(critical_issues, ensure_ascii=False, indent=2)}\n\n"
        f"=== CURRENT_PROPOSAL_JSON ===\n{json.dumps(clean_current, ensure_ascii=False)[:24000]}\n\n"
        f"=== ORIGINAL_COVER_NOTE_TEXT ===\n{(cover_note_text or '')[:35000]}\n\n"
        "Return the complete, patched JSON object now:"
    )

    use_openai = bool((settings.OPENAI_API_KEY or "").strip())
    if use_openai:
        raw_resp = await _call_openai_astra_json(system_prompt=system_prompt, user_prompt=user_prompt)
    else:
        raw_resp = await ollama_client.generate(
            prompt=user_prompt,
            system=system_prompt,
            json_format=True,
            temperature=0.05,
            timeout=120.0,
            num_ctx=16384,
        )

    patched = _clean_json_response(raw_resp or "")
    if not patched or not patched.get("coverage_sections"):
        # Safety net: never wipe out a valid proposal if patch output is malformed
        logger.warning("Targeted repair returned empty/invalid JSON; keeping prior validated proposal.")
        return current_proposal_data

    # Preserve brokerage fee and model metadata
    pay = dict(patched.get("payment_summary") or {})
    broker_fee_num = max(0.0, float(brokerage_fee or 0.0))
    if broker_fee_num > 0 and not pay.get("brokerage_fee"):
        pay["brokerage_fee"] = fmt_currency(broker_fee_num)
    patched["payment_summary"] = pay
    patched["model_used"] = current_proposal_data.get("model_used") or settings.OPENAI_PROPOSAL_MODEL

    return validate_and_reconcile_proposal(
        proposal_data=patched,
        declarations_form_codes=declarations_form_codes,
        quote_filename=quote_filename,
    )


async def build_audited_proposal_package(
    quote_text: str = "",
    client_name: Optional[str] = None,
    client_address: Optional[str] = None,
    brokerage_fee: float = 0.0,
    custom_instructions: Optional[str] = None,
    quote_filename: Optional[str] = None,
    quote_pdf_bytes: Optional[bytes] = None,
    agency_name: str = "Ocean Falls Insurance Services Limited",
    broker_name: str = "Kevin Day",
    broker_email: str = "kevin@oceanfallsinsurance.com",
    mode: str = "review_draft",
    progress_callback: Optional[Callable[[str, int, str], None]] = None,
) -> Dict[str, Any]:
    """
    Full Maker-Checker proposal pipeline:
      1. Cover-Note-only slicing & Agent 1 extraction + deterministic validation.
      2. Initial ReportLab PDF rendering.
      3. Agent 2 independent side-by-side E&O audit (Cover Note vs. rendered PDF).
      4. Single-pass targeted auto-repair loop (strictly capped at `PROPOSAL_AUDIT_MAX_REPAIR_PASSES`),
         re-validation, PDF re-render, and post-repair verification audit.
    Never blocks delivery on Agent 2 API timeout/refusal.
    """
    from app.services.proposal_audit_service import (
        audit_rendered_proposal_with_astra,
        enrich_audit_issues,
        recompute_audit_resolution_state,
    )

    def _emit(stage: str, pct: int, label: str) -> None:
        if progress_callback:
            try:
                progress_callback(stage, pct, label)
            except Exception:
                pass

    effective_mode = (mode or "review_draft").strip().lower()
    if effective_mode not in ("review_draft", "bind_ready"):
        effective_mode = "review_draft"
    is_review_draft = effective_mode == "review_draft"

    # Stages 1-3: Preprocess -> Extract (Agent 1) -> Deterministic Validate
    proposal_data = await extract_proposal_data_from_quote(
        quote_text=quote_text,
        client_name=client_name,
        client_address=client_address,
        brokerage_fee=brokerage_fee,
        custom_instructions=custom_instructions,
        quote_filename=quote_filename,
        quote_pdf_bytes=quote_pdf_bytes,
        progress_callback=progress_callback,
    )
    cover_note_text = str(proposal_data.pop("_cover_note_text", "") or quote_text or "")
    form_codes = proposal_data.pop("_declarations_form_codes", None)

    # Stage 4: Render initial PDF
    _emit("rendering", 72, "Rendering executive Proposed Summary of Coverage PDF...")
    pdf_bytes = generate_proposal_pdf(
        proposal_data=proposal_data,
        agency_name=agency_name,
        broker_name=broker_name,
        broker_email=broker_email,
        quote_filename=quote_filename,
        review_only=is_review_draft,
        mode=effective_mode,
    )

    # Stage 5: Independent Agent 2 Side-by-Side E&O Audit
    max_repairs = max(0, int(getattr(settings, "PROPOSAL_AUDIT_MAX_REPAIR_PASSES", 1)))
    audit_enabled = bool(getattr(settings, "PROPOSAL_AUDIT_ENABLED", True))

    _emit("auditing", 82, "Auditing rendered PDF side-by-side against original Cover Note (Agent 2)...")
    initial_audit = await audit_rendered_proposal_with_astra(
        cover_note_text=cover_note_text,
        rendered_pdf_bytes=pdf_bytes,
        proposal_data=proposal_data,
        mode=effective_mode,
        quote_filename=quote_filename,
        use_llm=audit_enabled,
    )

    repair_passes_run = 0
    auto_fixed_issues: List[Dict[str, Any]] = []
    final_audit = dict(initial_audit)

    # Stage 6: Single-Pass Auto-Repair Loop (runs ONLY if audit failed and not an API error)
    if (
        not initial_audit.get("passed", True)
        and initial_audit.get("audit_status") != "error"
        and initial_audit.get("critical_issues")
        and max_repairs > 0
    ):
        while repair_passes_run < max_repairs:
            repair_passes_run += 1
            issues_to_fix = list(final_audit.get("critical_issues") or [])
            if not issues_to_fix:
                break

            _emit(
                "repairing",
                90,
                f"Auto-repairing {len(issues_to_fix)} E&O item(s) flagged by auditor (pass {repair_passes_run}/{max_repairs})...",
            )
            try:
                proposal_data = await repair_proposal_data_from_audit(
                    cover_note_text=cover_note_text,
                    current_proposal_data=proposal_data,
                    critical_issues=issues_to_fix,
                    declarations_form_codes=form_codes,
                    brokerage_fee=brokerage_fee,
                    quote_filename=quote_filename,
                )
                pdf_bytes = generate_proposal_pdf(
                    proposal_data=proposal_data,
                    agency_name=agency_name,
                    broker_name=broker_name,
                    broker_email=broker_email,
                    quote_filename=quote_filename,
                    review_only=is_review_draft,
                    mode=effective_mode,
                )
            except Exception as repair_exc:
                logger.warning("Proposal auto-repair pass %d failed gracefully: %s", repair_passes_run, repair_exc)
                break

            _emit("auditing", 95, "Verifying repaired PDF against Cover Note...")
            post_audit = await audit_rendered_proposal_with_astra(
                cover_note_text=cover_note_text,
                rendered_pdf_bytes=pdf_bytes,
                proposal_data=proposal_data,
                mode=effective_mode,
                quote_filename=quote_filename,
                use_llm=audit_enabled,
            )

            remaining_codes = {str(i.get("code") or "") for i in (post_audit.get("critical_issues") or [])}
            for prev_iss in issues_to_fix:
                if str(prev_iss.get("code") or "") not in remaining_codes:
                    auto_fixed_issues.append(prev_iss)

            final_audit = dict(post_audit)
            if final_audit.get("passed") or final_audit.get("audit_status") == "error":
                break

    # Finalize structured audit record for broker UI & DB persistence
    remaining_issues = list(final_audit.get("critical_issues") or [])
    raw_status = final_audit.get("audit_status") or "completed"
    if raw_status == "error":
        resolved_status = "error"
        # Surface non-blocking broker warning flag when Agent 2 errored/refused
        flags = list(proposal_data.get("broker_review_flags") or [])
        if not any(f.get("code") == "AUDIT_AGENT_UNAVAILABLE" for f in flags):
            flags.append({
                "severity": "warning",
                "code": "AUDIT_AGENT_UNAVAILABLE",
                "message": final_audit.get("summary") or "AI side-by-side audit was unavailable; review PDF manually before sending.",
            })
        proposal_data["broker_review_flags"] = flags
    elif raw_status == "deterministic_only":
        resolved_status = "verified_clean" if not remaining_issues else "needs_review"
    elif not remaining_issues and auto_fixed_issues:
        resolved_status = "auto_fixed"
    elif not remaining_issues:
        resolved_status = "verified_clean"
    else:
        resolved_status = "needs_review"

    # Deduplicate broker_review_flags against remaining_issues codes so the same finding isn't repeated twice
    remaining_codes_upper = {str(i.get("code") or "").upper() for i in remaining_issues if i.get("code")}
    if remaining_codes_upper and proposal_data.get("broker_review_flags"):
        proposal_data["broker_review_flags"] = [
            f for f in proposal_data["broker_review_flags"]
            if str(f.get("code") or "").upper() not in remaining_codes_upper
        ]

    proposal_audit = recompute_audit_resolution_state({
        "audit_status": resolved_status,
        "engine": final_audit.get("model_used") or "deterministic",
        "page_count": final_audit.get("page_count") or 0,
        "passed": len(remaining_issues) == 0 and resolved_status != "error",
        "repair_passes_run": repair_passes_run,
        "checklist": final_audit.get("checklist") or {},
        "auto_fixed_issues": enrich_audit_issues(auto_fixed_issues, default_status="fixed"),
        "remaining_issues": enrich_audit_issues(remaining_issues, default_status="open"),
        "advisory_notes": (final_audit.get("advisory_notes") or [])[:5],
        "summary": final_audit.get("summary") or "",
        "error": final_audit.get("error"),
    })

    return {
        "proposal_data": proposal_data,
        "pdf_bytes": pdf_bytes,
        "proposal_audit": proposal_audit,
        "cover_note_text": cover_note_text,
    }
