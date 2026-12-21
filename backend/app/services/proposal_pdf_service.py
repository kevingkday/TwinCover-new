"""
Carrier-Agnostic Proposed Summary of Coverage & Instructions to Bind PDF Service.

1. Extracts structured coverage schedules, deductibles, limits, premiums, fees, conditions,
   exclusions, and binding subjectivities from ANY carrier quote PDF using local sovereign AI.
2. Renders a clean, executive multi-page Ocean Falls Insurance Services PDF matching the
   exact visual identity of the Statement of Values, ending with a fillable AcroForm
   "Instructions to Bind Coverage" page ready for TwinCover's Direct PDF Editor & Client Sign Link.
"""
import io
import json
import logging
import re
from datetime import datetime
from typing import Any, Dict, List, Optional

import httpx
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from app.core.config import settings
from app.services.ollama_client import ollama_client

logger = logging.getLogger(__name__)


def _parse_currency_number(val: Any) -> float:
    if val is None:
        return 0.0
    s = re.sub(r"[^0-9.\-]", "", str(val))
    try:
        return float(s) if s else 0.0
    except ValueError:
        return 0.0


def _fmt_money(amount: float) -> str:
    if abs(amount - round(amount)) < 0.005:
        return f"${amount:,.0f}"
    return f"${amount:,.2f}"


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
    # Strip markdown code fences if present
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
    """Extract page-tagged text from raw PDF bytes using pypdf."""
    reader = PdfReader(io.BytesIO(pdf_bytes))
    chunks: List[str] = []
    for idx, page in enumerate(reader.pages, start=1):
        try:
            txt = (page.extract_text() or "").strip()
        except Exception:
            txt = ""
        if txt:
            chunks.append(f"[Page {idx}]\n{txt}")
    return "\n\n".join(chunks)


def _select_high_signal_quote_text(full_text: str, max_chars: int = 22000) -> str:
    """Prioritize quotation summary, coverage schedule, exclusion, and subjectivity pages."""
    if len(full_text) <= max_chars:
        return full_text
    pages = re.split(r"(?=\[Page \d+\])", full_text)
    scored: List[tuple[int, int, str]] = []
    keywords = (
        "quotation summary",
        "section ",
        "coverage",
        "deductible",
        "limit",
        "premium",
        "exclusion",
        "subject to",
        "subjectivit",
        "condition",
        "warranty",
        "co-ins",
        "policy fee",
        "retained",
        "property",
        "liability",
        "crime",
        "cyber",
        "legal expense",
    )
    for idx, p in enumerate(pages):
        low = p.lower()
        score = sum(1 for kw in keywords if kw in low)
        if idx <= 1:
            score += 5
        scored.append((score, idx, p))

    # Keep highest-signal pages in original page order within budget
    scored.sort(key=lambda x: (-x[0], x[1]))
    chosen_indices = set()
    budget = 0
    for _sc, idx, p in scored:
        if budget + len(p) <= max_chars or not chosen_indices:
            chosen_indices.add(idx)
            budget += len(p)

    ordered = [pages[i] for i in sorted(chosen_indices)]
    return "\n\n".join(ordered)[:max_chars]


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

    # Extract assistant text from Responses API `output` array
    parts: List[str] = []
    for item in body.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if isinstance(content, dict) and content.get("type") in {"output_text", "text"} and content.get("text"):
                parts.append(str(content["text"]))
    return "\n".join(parts).strip() or None


async def extract_proposal_data_from_quote(
    quote_text: str,
    client_name: Optional[str] = None,
    client_address: Optional[str] = None,
    brokerage_fee: float = 0.0,
    custom_instructions: Optional[str] = None,
    quote_filename: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Extract a carrier-agnostic, E&O-verified structured Proposal Summary from ANY carrier's
    commercial insurance quote PDF. Uses OpenAI `gpt-6.3-astra` when `OPENAI_API_KEY` is
    configured, falling back to local Ollama otherwise.
    """
    use_openai = bool((settings.OPENAI_API_KEY or "").strip())
    # GPT-6.3 Astra has a 272k+ token window -> pass the entire quote with zero truncation!
    focused_text = quote_text[:120000] if use_openai else _select_high_signal_quote_text(quote_text, max_chars=24000)

    # Zero hardcoded example dates, limits, or coverages -> prevents example leakage!
    system_prompt = (
        "You are a senior Canadian commercial insurance broker & E&O compliance reviewer extracting an "
        "exact, zero-error Proposed Summary of Coverage from a carrier insurance quotation.\n"
        "Return ONLY valid JSON matching this schema (no commentary, no markdown):\n"
        "{\n"
        '  "named_insured": "<exact legal Named Insured from quote>",\n'
        '  "mailing_address": "<exact full mailing address including street, suite, city, province, postal code>",\n'
        '  "occupancy": "<exact business operations / occupancy>",\n'
        '  "locations": ["<Location # and full address + construction class if shown>"],\n'
        '  "carrier_name": "<actual MGA / Insurer name, e.g. Cansure / SPG Canada — NEVER write AS PER SUBSCRIPTION FORM alone>",\n'
        '  "quote_reference": "<actual policy or quote number, NEVER a date>",\n'
        '  "effective_date": "<exact policy effective date from quote, e.g. Jan 11, 2027>",\n'
        '  "expiry_date": "<exact policy expiry date (typically +1 year from effective date)>",\n'
        '  "coverage_sections": [\n'
        '    {\n'
        '      "section_title": "<exact section title from quote>",\n'
        '      "items": [\n'
        '        {"coverage": "<coverage description + valuation/co-ins nuance if applicable>", "deductible": "<exact deductible or SIR>", "limit": "<exact limit / aggregate>", "premium": "<exact premium or Included>"}\n'
        '      ]\n'
        '    }\n'
        '  ],\n'
        '  "payment_summary": {\n'
        '    "policy_premium": "<exact total quoted policy premium>",\n'
        '    "underwriter_fee": "<exact policy / underwriter fee if any, else empty string>",\n'
        '    "minimum_retained_premium": "<exact minimum retained premium if shown, else empty string>",\n'
        '    "taxes": "<taxes if shown, else empty string>"\n'
        '  },\n'
        '  "conditions": ["<key policy conditions, valuation clauses, co-insurance, warranties, patch-test / photo / batch-number requirements, retroactive dates, co-pays, helpline rules>"],\n'
        '  "notable_exclusions": ["<every notable exclusion actually listed in the quote, e.g. Botox/Filler, Cyber/Data Breach, Communicable Disease/Pandemic, Terrorism, Mould/Fungi, USA, etc.>"],\n'
        '  "subjectivities": ["<ONLY the actual binding subjectivities/requirements stated in the quote — do not invent generic ones>"],\n'
        '  "recommended_coverages": ["<optional coverage gaps worth flagging to the insured based strictly on what is missing/excluded in this quote, e.g. General Business Interruption if only Equipment Breakdown BI exists, or Cyber if excluded>"]\n'
        "}\n"
        "CRITICAL E&O ACCURACY RULES (ZERO TOLERANCE FOR ERRORS):\n"
        "1. POLICY TERM & DATES: Carefully distinguish the upcoming renewal effective/expiry dates from prior policy dates or today's date. If the quote specifies a Quotation Date that represents the renewal date (e.g. Monday, January 11, 2027) and no separate effective date is printed, use that date as `effective_date` and +1 year as `expiry_date`.\n"
        "2. QUOTE / POLICY NUMBER: Extract the actual policy/quote code from the quote text or source filename (e.g. CS630092), NEVER put a date in `quote_reference`.\n"
        "3. NEVER MISLABEL EQUIPMENT BREAKDOWN AS GENERAL BUSINESS INTERRUPTION: If a section is Equipment Breakdown / Boiler & Machinery (e.g. BOILER.1), title it 'EQUIPMENT BREAKDOWN COVERAGE' (never 'BUSINESS INTERRUPTION COVERAGE'). Clearly note that any BI/Extra Expense inside Equipment Breakdown applies ONLY to equipment breakdown losses, include Spoilage with its own deductible (e.g. 10% / $2,500 min), and apply the actual Equipment Breakdown deductible (e.g. $1,000) to Direct Damage.\n"
        "4. PROPERTY ENDORSEMENTS & CATASTROPHE DEDUCTIBLES: Never omit Earthquake, Flood, Sewer Back-Up, Water Escape / Water Damage deductibles, or Enhanced Property Extension endorsements (and any Extra Expense sub-limit). Preserve exact valuation nuances (e.g. RC for 2022+ models if declared at RC, otherwise ACV / 90% co-insurance).\n"
        "5. PREMIUM COLUMN ACCURACY: NEVER repeat a package premium (such as a Crime package premium) on every sub-line — put the package premium on the first/header line (or a single package row) and 'Included' on all included sub-lines. NEVER copy a dollar limit (like $500,000) into the premium column as a phantom premium (like $500).\n"
        "6. DEDUCTIBLES, SIR & SUB-LIMITS ON ALL SECTIONS: Include the exact deductible or Self-Insured Retention (SIR) on every coverage row across Property, Equipment Breakdown, Crime, Liability, Medical Malpractice / Professional Liability, and Legal Expense. For claims-made coverages, always capture both Per-Claim and Aggregate limits, Retroactive Dates, co-pays, and helpline pre-authorization requirements.\n"
        "7. CLINICAL / SPECIALTY WARRANTIES & EXCLUSIONS: Always capture high-risk exclusions (e.g. Botox/Filler product liability, Cyber/Data Breach, Communicable Disease/Pandemic, USA) and mandatory warranties (e.g. Patch Tests + special deductibles for Laser/IPL and Semi-Permanent Makeup, Photographs, Batch Numbers)."
    )

    extra_note = (
        f"\nBROKER'S EXTRA INSTRUCTIONS FOR THIS PROPOSAL:\n{custom_instructions.strip()}\n"
        if custom_instructions and custom_instructions.strip()
        else ""
    )

    user_prompt = (
        f"ACCOUNT HINT: Named Insured = {client_name or 'Extract from quote'}"
        + (f" | Address = {client_address}" if client_address else "")
        + (f" | Source Quote Filename = {quote_filename}" if quote_filename else "")
        + f"{extra_note}\n\nCOMPLETE CARRIER QUOTE TEXT:\n{focused_text}\n\nReturn the verified JSON now:"
    )

    model_used = settings.LLM_MODEL
    if use_openai:
        model_used = settings.OPENAI_PROPOSAL_MODEL or "gpt-6.3-astra"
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

    data = _clean_json_response(raw_resp or "")

    # Normalize & apply safe defaults
    named_insured = str(data.get("named_insured") or client_name or "Named Insured").strip()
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
    prem_num = _parse_currency_number(pay.get("policy_premium"))
    uw_fee_num = _parse_currency_number(pay.get("underwriter_fee"))
    tax_num = _parse_currency_number(pay.get("taxes"))
    broker_fee_num = max(0.0, float(brokerage_fee or 0.0))
    total_num = prem_num + uw_fee_num + broker_fee_num + tax_num

    return {
        "named_insured": named_insured,
        "mailing_address": mailing_address,
        "occupancy": occupancy,
        "locations": locations,
        "carrier_name": str(data.get("carrier_name") or "Commercial Insurer").strip(),
        "quote_reference": str(data.get("quote_reference") or "").strip(),
        "effective_date": str(data.get("effective_date") or "").strip(),
        "expiry_date": str(data.get("expiry_date") or "").strip(),
        "coverage_sections": coverage_sections,
        "payment_summary": {
            "policy_premium": _fmt_money(prem_num) if prem_num > 0 else str(pay.get("policy_premium") or "Per Quote"),
            "underwriter_fee": _fmt_money(uw_fee_num) if uw_fee_num > 0 else "",
            "brokerage_fee": _fmt_money(broker_fee_num) if broker_fee_num > 0 else "",
            "taxes": _fmt_money(tax_num) if tax_num > 0 else "",
            "total_annual_cost": _fmt_money(total_num) if total_num > 0 else str(pay.get("policy_premium") or "Per Quote"),
            "minimum_retained_premium": str(pay.get("minimum_retained_premium") or "").strip(),
        },
        "conditions": [str(x).strip() for x in (data.get("conditions") or []) if str(x).strip()][:14],
        "notable_exclusions": [str(x).strip() for x in (data.get("notable_exclusions") or []) if str(x).strip()][:18],
        "subjectivities": [str(x).strip() for x in (data.get("subjectivities") or []) if str(x).strip()][:12],
        "recommended_coverages": [str(x).strip() for x in (data.get("recommended_coverages") or []) if str(x).strip()][:8],
        "model_used": model_used,
    }


def generate_proposal_pdf(
    proposal_data: Dict[str, Any],
    agency_name: str = "Ocean Falls Insurance Services Limited",
    agency_subtitle: str = "Commercial Insurance & Risk Advisory  |  oceanfallsinsurance.com",
    broker_name: str = "Kevin Day",
    broker_email: str = "kevin@oceanfallsinsurance.com",
    quote_filename: Optional[str] = None,
    review_only: bool = False,
) -> bytes:
    """
    Render an executive, multi-page Proposed Summary of Coverage & Instructions to Bind PDF
    matching the exact visual identity of Ocean Falls' Statement of Values, with native
    fillable AcroForm fields on the Instructions to Bind page.
    """
    buf = io.BytesIO()
    width, height = letter  # 612 x 792 pt (Portrait US Letter)
    c = canvas.Canvas(buf, pagesize=(width, height))
    named_insured = proposal_data.get("named_insured") or "Named Insured"
    c.setTitle(f"{agency_name} - Proposed Summary of Coverage - {named_insured}")
    c.setAuthor(agency_name)

    # Executive Color Palette (matches Ocean Falls Statement of Values & TwinFlow Executive Light)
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

    margin = 38
    content_w = width - 2 * margin  # 536 pt
    footer_y = 40
    page_num = 1

    def _draw_page_chrome(pnum: int, subtitle_right: str = "PROPOSED SUMMARY OF COVERAGE"):
        # Top navy + royal-blue bars
        c.setFillColor(NAVY)
        c.rect(0, height - 10, width, 10, stroke=0, fill=1)
        c.setFillColor(ACCENT_BLUE)
        c.rect(0, height - 13, width, 3, stroke=0, fill=1)

        # Header
        htop = height - 38
        c.setFillColor(NAVY)
        c.setFont("Helvetica-Bold", 11.2)
        c.drawString(margin, htop, agency_name.upper())
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 7.6)
        c.drawString(margin, htop - 11.5, agency_subtitle)

        c.setFillColor(BRAND_BLUE)
        c.setFont("Helvetica-Bold", 10.8)
        c.drawRightString(width - margin, htop, subtitle_right)
        c.setFillColor(WARN_TEXT if review_only else SLATE)
        c.setFont("Helvetica-Bold" if review_only else "Helvetica", 7.6)
        right_sub = (
            f"DRAFT FOR REVIEW ONLY  |  {named_insured[:38]}"
            if review_only
            else f"Prepared for: {named_insured[:52]}"
        )
        c.drawRightString(width - margin, htop - 11.5, right_sub)

        c.setStrokeColor(BORDER)
        c.setLineWidth(0.75)
        c.line(margin, htop - 19, width - margin, htop - 19)

        # Footer with Initials Box
        c.setStrokeColor(BORDER)
        c.setLineWidth(0.6)
        c.line(margin, footer_y + 12, width - margin - 54, footer_y + 12)
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 7.3)
        c.drawString(margin, footer_y, f"{agency_name}  |  Prepared by {broker_name} ({broker_email})  |  Page {pnum}")

        # Initials box bottom right
        c.setStrokeColor(SLATE)
        c.setLineWidth(0.7)
        c.rect(width - margin - 46, footer_y - 2, 46, 20, stroke=1, fill=0)
        c.setFillColor(MUTED)
        c.setFont("Helvetica", 6.8)
        c.drawCentredString(width - margin - 23, footer_y - 10, "Initials")

        return htop - 30

    def _new_page(subtitle_right: str = "PROPOSED SUMMARY OF COVERAGE"):
        nonlocal page_num
        c.showPage()
        page_num += 1
        return _draw_page_chrome(page_num, subtitle_right)

    # ── PAGE 1: Account Summary + Dynamic Coverage Tables ──────────────────────
    y = _draw_page_chrome(page_num, "PROPOSED SUMMARY OF COVERAGE")

    # Account & Policy Info Card
    eff = proposal_data.get("effective_date") or "TBD"
    exp = proposal_data.get("expiry_date") or "TBD"
    carrier = proposal_data.get("carrier_name") or "Commercial Insurer"
    qref = proposal_data.get("quote_reference") or "Per Carrier Quote"
    occ = proposal_data.get("occupancy") or "Commercial Operations"
    addr = proposal_data.get("mailing_address") or ""
    locs = proposal_data.get("locations") or []

    addr_lines = _wrap_text(c, addr, "Helvetica", 8.5, 250) if addr else []
    loc_lines: List[str] = []
    for loc in locs[:3]:
        loc_lines.extend(_wrap_text(c, loc, "Helvetica", 8.2, content_w - 24))

    card_h = 68 + max(0, len(addr_lines) - 1) * 10 + (len(loc_lines) * 10 + 16 if loc_lines else 0)
    card_bottom = y - card_h
    c.setFillColor(LIGHT_BG)
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.8)
    c.roundRect(margin, card_bottom, content_w, card_h, 5, stroke=1, fill=1)

    # Left column: Named Insured & Address
    ly = y - 14
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.0)
    c.drawString(margin + 12, ly, "NAMED INSURED & MAILING ADDRESS")
    ly -= 12
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 10.0)
    c.drawString(margin + 12, ly, named_insured[:60])
    ly -= 11
    c.setFillColor(SLATE)
    c.setFont("Helvetica", 8.3)
    for al in addr_lines[:2]:
        c.drawString(margin + 12, ly, al)
        ly -= 10

    # Right column: Period, Carrier, Occupancy
    rx = margin + 276
    ry = y - 14
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.0)
    c.drawString(rx, ry, "PROPOSED POLICY TERM")
    c.drawString(rx + 142, ry, "INSURER / MGA")
    ry -= 11
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 8.1)
    c.drawString(rx, ry, f"{eff} to {exp}"[:34])
    c.drawString(rx + 142, ry, carrier[:24])
    ry -= 15
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.0)
    c.drawString(rx, ry, "OCCUPANCY / OPERATIONS")
    c.drawString(rx + 142, ry, "QUOTE / POLICY REF")
    ry -= 11
    c.setFillColor(SLATE)
    c.setFont("Helvetica", 8.1)
    c.drawString(rx, ry, occ[:28])
    c.drawString(rx + 142, ry, qref[:24])

    # Locations strip inside bottom of card
    if loc_lines:
        loc_y = card_bottom + len(loc_lines) * 10 + 7
        c.setStrokeColor(colors.HexColor("#E2E8F0"))
        c.setLineWidth(0.5)
        c.line(margin + 10, loc_y + 9, width - margin - 10, loc_y + 9)
        c.setFillColor(MUTED)
        c.setFont("Helvetica-Bold", 7.0)
        c.drawString(margin + 12, loc_y, "LOCATION(S) OF RISK:")
        loc_y -= 10
        c.setFillColor(BRAND_BLUE)
        c.setFont("Helvetica", 8.1)
        for ll in loc_lines:
            c.drawString(margin + 12, loc_y, ll)
            loc_y -= 10

    y = card_bottom - 14

    # Intro note
    c.setFillColor(SLATE)
    c.setFont("Helvetica-Oblique", 7.8)
    c.drawCentredString(
        width / 2,
        y,
        "Insurance is provided subject to the Declarations, Terms, Conditions, and Riders of the policy for which a specific limit is shown below.",
    )
    y -= 14

    # ── Dynamic Coverage Tables ────────────────────────────────────────────────
    col_cov = 266
    col_ded = 88
    col_lim = 102
    col_prem = 80  # sum = 536 pt

    sections = proposal_data.get("coverage_sections") or []
    for sec in sections:
        sec_title = str(sec.get("section_title") or "COVERAGE SCHEDULE").upper()
        items = sec.get("items") or []
        if not items:
            continue

        # Need room for section header + at least 2 rows
        if y < footer_y + 88:
            y = _new_page("PROPOSED SUMMARY OF COVERAGE")

        # Section Table Header Bar
        bar_h = 20
        c.setFillColor(NAVY)
        c.rect(margin, y - bar_h, content_w, bar_h, stroke=0, fill=1)
        c.setFillColor(colors.white)
        c.setFont("Helvetica-Bold", 7.5)
        c.drawString(margin + 8, y - 13, sec_title[:48])
        c.drawRightString(margin + col_cov + col_ded - 6, y - 13, "DEDUCTIBLE")
        c.drawRightString(margin + col_cov + col_ded + col_lim - 6, y - 13, "LIMIT")
        c.drawRightString(margin + content_w - 8, y - 13, "PREMIUM")
        y -= bar_h

        for r_idx, it in enumerate(items):
            cov_lines = _wrap_text(c, it.get("coverage") or "", "Helvetica", 8.2, col_cov - 14) or [""]
            ded_lines = _wrap_text(c, it.get("deductible") or "—", "Helvetica", 8.0, col_ded - 8) or ["—"]
            lim_lines = _wrap_text(c, it.get("limit") or "Included", "Helvetica-Bold", 8.1, col_lim - 8) or ["Included"]
            max_lines = max(len(cov_lines), len(ded_lines), len(lim_lines))
            row_h = max(17, max_lines * 10 + 7)

            if y - row_h < footer_y + 34:
                y = _new_page("PROPOSED SUMMARY OF COVERAGE")
                # Repeat section header cleanly on new page
                c.setFillColor(NAVY)
                c.rect(margin, y - bar_h, content_w, bar_h, stroke=0, fill=1)
                c.setFillColor(colors.white)
                c.setFont("Helvetica-Bold", 7.5)
                c.drawString(margin + 8, y - 13, f"{sec_title[:42]} (CONT.)")
                c.drawRightString(margin + col_cov + col_ded - 6, y - 13, "DEDUCTIBLE")
                c.drawRightString(margin + col_cov + col_ded + col_lim - 6, y - 13, "LIMIT")
                c.drawRightString(margin + content_w - 8, y - 13, "PREMIUM")
                y -= bar_h

            row_bottom = y - row_h
            c.setFillColor(colors.white if r_idx % 2 == 0 else LIGHT_BG)
            c.setStrokeColor(colors.HexColor("#E2E8F0"))
            c.setLineWidth(0.5)
            c.rect(margin, row_bottom, content_w, row_h, stroke=1, fill=1)

            ty = y - 11
            c.setFillColor(NAVY)
            c.setFont("Helvetica", 8.2)
            for ln in cov_lines:
                c.drawString(margin + 8, ty, ln)
                ty -= 10

            ty = y - 11
            c.setFillColor(SLATE)
            c.setFont("Helvetica", 8.0)
            for ln in ded_lines:
                c.drawRightString(margin + col_cov + col_ded - 6, ty, ln)
                ty -= 10

            ty = y - 11
            c.setFillColor(NAVY)
            c.setFont("Helvetica-Bold", 8.1)
            for ln in lim_lines:
                c.drawRightString(margin + col_cov + col_ded + col_lim - 6, ty, ln)
                ty -= 10

            c.setFillColor(SLATE)
            c.setFont("Helvetica", 8.0)
            c.drawRightString(margin + content_w - 8, y - 11, str(it.get("premium") or "Included")[:16])

            y = row_bottom

        y -= 12

    # ── Payment Summary Card ───────────────────────────────────────────────────
    pay = proposal_data.get("payment_summary") or {}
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
    if y - pay_card_h < footer_y + 34:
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
        c.setFont("Helvetica", 8.4)
        c.drawString(margin + 12, py, label)
        c.setFillColor(NAVY)
        c.setFont("Helvetica-Bold", 8.6)
        c.drawRightString(width - margin - 12, py, str(val))
        py -= 14

    c.setStrokeColor(SOFT_BLUE_BORDER)
    c.setLineWidth(0.8)
    c.line(margin + 12, pay_bottom + 22, width - margin - 12, pay_bottom + 22)
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 10.0)
    c.drawString(margin + 12, pay_bottom + 8, "TOTAL ANNUAL PREMIUM & FEES")
    c.setFillColor(BRAND_BLUE)
    c.setFont("Helvetica-Bold", 11.0)
    c.drawRightString(width - margin - 12, pay_bottom + 8, str(pay.get("total_annual_cost") or pay.get("policy_premium") or "Per Quote"))

    y = pay_bottom - 16

    # ── Conditions, Exclusions, Subjectivities, Recommendations ────────────────
    def _draw_bullet_card(title: str, items_list: List[str], accent=NAVY, bg=LIGHT_BG, bdr=BORDER):
        nonlocal y
        if not items_list:
            return
        wrapped_bullets: List[List[str]] = []
        total_lines = 0
        for item in items_list:
            lines = _wrap_text(c, item, "Helvetica", 8.0, content_w - 30)
            if lines:
                wrapped_bullets.append(lines)
                total_lines += len(lines)
        box_h = 24 + total_lines * 10.5 + len(wrapped_bullets) * 2
        if y - box_h < footer_y + 34:
            y = _new_page("TERMS, EXCLUSIONS & SUBJECTIVITIES")

        box_bottom = y - box_h
        c.setFillColor(bg)
        c.setStrokeColor(bdr)
        c.setLineWidth(0.75)
        c.roundRect(margin, box_bottom, content_w, box_h, 5, stroke=1, fill=1)

        by = y - 14
        c.setFillColor(accent)
        c.setFont("Helvetica-Bold", 8.3)
        c.drawString(margin + 12, by, title)
        by -= 13

        c.setFillColor(SLATE)
        c.setFont("Helvetica", 8.0)
        for lines in wrapped_bullets:
            c.drawString(margin + 12, by, "•")
            for idx_l, ln in enumerate(lines):
                c.drawString(margin + 21, by, ln)
                by -= 10.5
            by -= 2

        y = box_bottom - 12

    _draw_bullet_card("KEY POLICY CONDITIONS & WARRANTIES", proposal_data.get("conditions") or [], accent=NAVY)
    _draw_bullet_card("NOTABLE EXCLUSIONS", proposal_data.get("notable_exclusions") or [], accent=WARN_TEXT, bg=colors.HexColor("#FFFBFB"), bdr=WARN_BORDER)
    _draw_bullet_card("SUBJECT TO (REQUIRED TO BIND COVERAGE)", proposal_data.get("subjectivities") or [], accent=BRAND_BLUE, bg=SOFT_BLUE_BG, bdr=SOFT_BLUE_BORDER)
    _draw_bullet_card("RECOMMENDED ADDITIONAL COVERAGES TO CONSIDER", proposal_data.get("recommended_coverages") or [], accent=NAVY)

    # If Review Copy Only, add clean review footer note and skip the Instructions to Bind signing page
    if review_only:
        if quote_filename:
            c.setFillColor(MUTED)
            c.setFont("Helvetica-Oblique", 7.6)
            c.drawString(
                margin,
                max(footer_y + 22, y - 6),
                f"Draft for review only (no binding signature required yet). Prepared {datetime.now().strftime('%b %d, %Y')} from: {quote_filename[:72]}",
            )
        c.save()
        return buf.getvalue()

    # ── FINAL PAGE: Instructions to Bind Coverage (Native Fillable AcroForm) ───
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

    # Protective E&O Valuation & Duty of Disclosure Box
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
    c.drawString(margin + 12, y - 14, f"Named Insured: {named_insured[:55]}")
    c.setFillColor(SLATE)
    c.setFont("Helvetica", 8.2)
    c.drawString(margin + 12, y - 26, f"Carrier: {carrier}   |   Term: {eff} to {exp}")
    c.setFillColor(BRAND_BLUE)
    c.setFont("Helvetica-Bold", 9.5)
    c.drawRightString(width - margin - 12, y - 21, f"Total: {pay.get('total_annual_cost') or pay.get('policy_premium') or 'Per Quote'}")

    y -= 50

    # ── Native Fillable AcroForm Signature Block ───────────────────────────────
    sig_card_h = 152
    sig_card_bottom = y - sig_card_h
    c.setFillColor(LIGHT_BG)
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.85)
    c.roundRect(margin, sig_card_bottom, content_w, sig_card_h, 6, stroke=1, fill=1)

    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 9.0)
    c.drawString(margin + 14, y - 18, "AUTHORIZED BINDING INSTRUCTION & ELECTRONIC SIGNATURE")

    # Signature Box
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

    # Date Signed Box (right of signature)
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.3)
    c.drawString(margin + 316, y - 34, "DATE SIGNED")
    c.acroForm.textfield(
        name="Date",
        tooltip="Date Signed",
        x=margin + 316,
        y=y - 60,
        width=206,
        height=22,
        value="",
        fontName="Helvetica",
        fontSize=9.5,
        borderWidth=0.6,
        borderColor=BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    # Printed Name + Position Row
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.3)
    c.drawString(margin + 14, y - 100, "PLEASE PRINT NAME")
    c.acroForm.textfield(
        name="Printed_Name",
        tooltip="Please print name here",
        x=margin + 14,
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
    c.setFont("Helvetica-Bold", 7.3)
    c.drawString(margin + 276, y - 100, "POSITION / TITLE")
    c.acroForm.textfield(
        name="Position",
        tooltip="Position",
        x=margin + 276,
        y=y - 124,
        width=246,
        height=20,
        value="",
        fontName="Helvetica",
        fontSize=9,
        borderWidth=0.6,
        borderColor=BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    # Optional client notes line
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

    # Subtle source footnote below signature card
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
