"""
Regression test suite for TwinCover's Universal Cover-Note-Only Proposed Summary of Coverage pipeline:
  1. Wording Boundary Slicer (50-page multi-carrier quote: 5 Cover Note pages + 1 marketing letter
     + 44 wording appendix pages -> ONLY the 5 Cover Note pages reach the LLM & form-code auditor).
  2. No Wording-Fragment Leakage (appendix-only codes & raw scraped fragments like `S.P.F NO.6 — $1,000`
     or `C77218 — where provided` never leak into `conditions` or coverage tables).
  3. Compact Proposal Length & Metadata (`carrier_name <= 80` chars with subscribing insurers moved to
     1 bullet in `conditions`; 1-year `policy_term` auto-calculated from single date instead of `TBD`
     with `VERIFY_POLICY_TERM_DATES` flag; bullet caps <= 10; rendered draft PDF stays crisp <= 4 pages).
  4. Universal Math, Equipment Breakdown separation, Redaction & Layout integrity (`review_draft` vs.
     `bind_ready`, unclipped headers, Roman numeral `Section I`, identical canonical Named Insured).
"""

from __future__ import annotations

import io
import json
import re
import sys
from datetime import date
from pathlib import Path

import pymupdf as fitz
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas as rl_canvas

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.quote_pdf_preprocessor import (
    discover_declarations_form_codes,
    normalize_extracted_text,
    prepare_quote_extraction_bundle,
)
from app.services.quote_summary_validator import (
    validate_and_reconcile_proposal,
)
from app.services.proposal_pdf_service import generate_proposal_pdf


SAMPLE_COVER_NOTE_TEXT = """
COMMERCIAL INSURANCE QUOTATION — DECLARATIONS
Quote / Policy Reference: Q-884120
Quotation Date: December 18, 2026
Named Insured: Northstar Commercial Clinics Ltd.
Effective Date: January 11, 2027   Expiry Date: January 11, 2028
Broker's Commission: 15% ($1,407.75)

SECTION 1 - PROPERTY COVERAGES
  CGE070.7 - Enhanced Property Extension Endorsement
  C20198.6 - Earthquake Shock Endorsement (15% / $100,000 min)
  C20001.4 - Broad Form Property Wording

SECTION 2 - EQUIPMENT BREAKDOWN
  BOILER.1 - Equipment Breakdown Coverage (Comprehensive Form)

SECTION 4 - PROFESSIONAL LIABILITY & CGL
  Section I - Non Owned Automobile  Limit: $2,000,000  Included
  PLM008.1 - Laser / IPL Treatment Endorsement (Mandatory Patch Test, $5,000 Deductible)
  PLM009.1 - Semi-Permanent Makeup Endorsement (Mandatory Patch Test, $2,500 Deductible)
  PLM010.1 - Photographs Requirement Endorsement
  PLM012.1 - Batch Numbers Endorsement
  S.P.F. No. 6  $1,000
  C77218  where provided
"""


def _build_synthetic_50_page_quote_pdf() -> bytes:
    """
    Create a generic 50-page commercial insurance quote PDF:
      - Pages 1–5: Cover Note / Quote Summary / Coverage Schedules / Subjectivities / Subscription Form
      - Page 6: Standalone Marketing Insert (Dear Policyholder / Wildfire Defense Program)
      - Pages 7–50 (44 pages): Boilerplate policy wordings (`STATUTORY CONDITIONS`,
        `INSURING AGREEMENT`, `SUMMARY OF COVERAGES` 40-row appendix with appendix-only codes).
    """
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=letter)

    # Page 1: Cover Note / Declarations
    y = 740
    for line in SAMPLE_COVER_NOTE_TEXT.strip().splitlines()[:10]:
        c.setFont("Helvetica", 9.5)
        c.drawString(40, y, line)
        y -= 16
    c.showPage()

    # Page 2: Property & Equipment Breakdown Schedule
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, 740, "QUOTATION SUMMARY — SECTION 1 & SECTION 2")
    c.setFont("Helvetica", 9.5)
    c.drawString(40, 718, "C20001.4 - Broad Form Property Wording   Limit: $771,750   Deductible: $2,500   Premium: $3,466")
    c.drawString(40, 700, "CGE070.7 - Enhanced Property Extension Endorsement   Included")
    c.drawString(40, 682, "C20198.6 - Earthquake Shock Endorsement   15% / $100,000 min   Included")
    c.drawString(40, 664, "BOILER.1 - Equipment Breakdown Coverage   Limit: $771,750   Deductible: $1,000   Premium: $455")
    c.showPage()

    # Page 3: Liability Schedule
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, 740, "QUOTATION SUMMARY — SECTION 4 PROFESSIONAL LIABILITY & CGL")
    c.setFont("Helvetica", 9.5)
    c.drawString(40, 718, "Section I - Non Owned Automobile   Limit: $2,000,000   Included")
    c.drawString(40, 700, "PLM008.1 - Laser / IPL Treatment Endorsement   Deductible: $5,000")
    c.drawString(40, 682, "PLM009.1 - Semi-Permanent Makeup Endorsement   Deductible: $2,500")
    c.drawString(40, 664, "PLM010.1 - Photographs Requirement Endorsement")
    c.drawString(40, 646, "PLM012.1 - Batch Numbers Endorsement")
    c.showPage()

    # Page 4: Subjectivities & Total Premium
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, 740, "QUOTATION SUMMARY — SUBJECTIVITIES & TOTAL QUOTED PREMIUM")
    c.setFont("Helvetica", 9.5)
    c.drawString(40, 718, "Total Quoted Premium: $9,385   Policy Fee: $250   Minimum Retained: $1,877")
    c.drawString(40, 700, "Subject to: Written confirmation to bind prior to effective date.")
    c.showPage()

    # Page 5: Subscription Form (part of Cover Note)
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, 740, "SUBSCRIPTION FORM — SUBSCRIBING INSURERS")
    c.setFont("Helvetica", 9.5)
    c.drawString(40, 718, "Alpha Insurance Company of Canada   60%")
    c.drawString(40, 700, "Beta Specialty Underwriters Ltd.   40%")
    c.showPage()

    # Page 6: Standalone Marketing Insert (no limits/premiums/form codes -> skipped)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, 740, "WILDFIRE DEFENSE PROGRAM — ENROLL TODAY")
    c.setFont("Helvetica", 10)
    c.drawString(40, 715, "Dear Policyholder, thank you for choosing our wildfire defense program.")
    c.drawString(40, 695, "Learn more at www.example-insurer.ca/wildfire. Optional marketing flyer.")
    c.showPage()

    # Page 7: Start of Boilerplate Policy Wordings (STATUTORY CONDITIONS)
    c.setFont("Helvetica-Bold", 12)
    c.drawString(40, 740, "STATUTORY CONDITIONS")
    c.setFont("Helvetica", 9)
    c.drawString(40, 715, "NMA9999 - Appendix Only Clause That Must Never Leak Into Cover Note Summary")
    c.drawString(40, 698, "1. Misrepresentation. If a person applying for insurance falsely describes the property...")
    c.drawString(40, 50, "Page 1 of 36")
    c.showPage()

    # Pages 8–50: Remaining 43 wording appendix pages (INSURING AGREEMENT + 40-row extension schedule)
    for idx in range(8, 51):
        c.setFont("Helvetica-Bold", 11)
        if idx == 8:
            c.drawString(40, 740, "INSURING AGREEMENT — COMMERCIAL PROPERTY WORDING")
        elif idx == 9:
            c.drawString(40, 740, "SUMMARY OF COVERAGES — EXTENSION APPENDIX")
        else:
            c.drawString(40, 740, f"GENERAL POLICY CONDITIONS — APPENDIX PAGE {idx}")
        c.setFont("Helvetica", 9)
        c.drawString(40, 715, f"LMA99{idx:02d} - Boilerplate Wording Exclusion #{idx} (Appendix Only)")
        c.drawString(40, 698, "We will not pay for loss or damage caused directly or indirectly by any excluded peril.")
        c.drawString(40, 50, f"Page {idx - 6} of 44")
        c.showPage()

    c.save()
    return buf.getvalue()


def test_wording_boundary_slicer_stops_before_wordings_and_skips_marketing():
    """
    Section 4.1 & 4.2: Feed a 50-page quote (5 Cover Note pages + 1 marketing letter +
    44 pages of STATUTORY CONDITIONS / INSURING AGREEMENT / wordings) and assert ONLY
    the 5 Cover Note pages are passed to the LLM and form-code auditor, and appendix-only
    codes (NMA9999, LMA99xx) never leak.
    """
    pdf_bytes = _build_synthetic_50_page_quote_pdf()
    bundle = prepare_quote_extraction_bundle(pdf_bytes=pdf_bytes)

    assert bundle["page_count"] == 50
    assert bundle["included_pages"] == [1, 2, 3, 4, 5]
    assert 6 in bundle["skipped_marketing_pages"]
    assert bundle["wording_boundary_page"] == 7
    assert bundle["wording_digest"] == ""

    # Roman numeral Section I preserved on Cover Note
    assert "Section I - Non Owned Automobile" in bundle["declarations_text"]

    # Cover Note form codes discovered; appendix-only codes strictly excluded
    codes = {d["code"] for d in bundle["form_codes"]}
    assert {"CGE070.7", "C20198.6", "BOILER.1", "PLM008.1", "PLM009.1", "PLM010.1", "PLM012.1"}.issubset(codes)
    assert "NMA9999" not in codes
    assert not any(c.startswith("LMA99") for c in codes)
    assert "NMA9999" not in bundle["declarations_text"]
    assert "STATUTORY CONDITIONS" not in bundle["declarations_text"]


def test_no_raw_wording_fragment_leakage_into_conditions():
    """
    Section 4.2: Raw scraped fragments (`S.P.F. No. 6 — $1,000`, `C77218 — where provided`)
    and appendix-only codes must NEVER be appended into `conditions`.
    """
    discovered = discover_declarations_form_codes([{"page": 1, "text": SAMPLE_COVER_NOTE_TEXT}])

    llm_proposal = {
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "carrier_name": "Summit Commercial MGA",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "quotation_date": "Dec 18, 2026",
        "quote_or_policy_ref": "Monday, January 11, 2027",
        "payment_summary": {
            "policy_premium": "$5,000",
            "underwriter_fee": "$250",
            "brokerage_fee": "$0",
            "total_annual_cost": "$5,250",
        },
        "coverage_sections": [
            {
                "section_title": "SECTION 1 - PROPERTY",
                "items": [
                    {"coverage": "Enhanced Property Extension (CGE070.7)", "limit": "Per endorsement wording", "deductible": "$2,500", "premium": "$5,000"},
                    {"coverage": "Earthquake (C20198.6)", "limit": "$771,750", "deductible": "15% / $100,000 min", "premium": "Included"},
                ],
            }
        ],
        "conditions": [
            "PLM008.1 Laser / IPL Mandatory Patch Test ($5,000 deductible).",
            "PLM009.1 Semi-Permanent Makeup Mandatory Patch Test ($2,500 deductible).",
        ],
        "notable_exclusions": ["Cyber and Data Exclusion."],
    }

    validated = validate_and_reconcile_proposal(
        llm_proposal,
        declarations_form_codes=discovered,
        quote_filename="Quote_2_Q884120_Northstar.pdf",
        reference_today=date(2026, 12, 21),
    )

    serialized = json.dumps(validated)
    # Clean descriptive Cover Note endorsements survive
    assert "PLM010.1" in serialized
    assert "PLM012.1" in serialized
    # Raw scraped fragments NEVER get appended to conditions
    cond_blob = "\n".join(validated["conditions"]).lower()
    assert "where provided" not in cond_blob
    assert "s.p.f" not in cond_blob
    assert "c77218" not in cond_blob
    # Date string in quote_or_policy_ref stripped & recovered from filename
    assert validated["quote_or_policy_ref"] == "Q884120"


def test_compact_metadata_carrier_length_and_single_date_term_calculation():
    """
    Section 4.3:
      - `carrier_name` stays concise (<= 80 chars) and moves multi-insurer subscription list
        into ONE concise bullet under `conditions`.
      - When only a single effective/quotation date is present, calculates a 1-year term
        cleanly instead of `TBD` and raises `VERIFY_POLICY_TERM_DATES`.
      - Bullet lists are capped to concise high-signal counts (<= 10) and rendered PDF stays compact.
    """
    long_carrier = (
        "Summit MGA (Canada) Inc. – Alpha Insurance Company of Canada, Beta Insurance Company Ltd., "
        "Gamma Specialty SE, Delta Insurance Company of Canada, Epsilon Insurance Company and "
        "Lloyd's Underwriters led by Syndicate 2987, Syndicate 1200, Syndicate 1729 and Syndicate 2015"
    )
    raw = {
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "carrier_name": long_carrier,
        "quotation_date": "Jan 11, 2027",
        "policy_term_start": "",  # missing explicit start/end -> should infer 1-year from quotation_date
        "policy_term_end": "",
        "quote_or_policy_ref": "Q-884120",
        "payment_summary": {
            "policy_premium": "$9,385",
            "underwriter_fee": "$250",
            "brokerage_fee": "$0",
            "total_annual_cost": "$9,635",
        },
        "coverage_sections": [
            {
                "section_title": "SECTION 1 - PROPERTY COVERAGES",
                "items": [
                    {"coverage": "Contents of Every Description (RC, 90% Co-Ins)", "limit": "$771,750", "deductible": "$1,000", "premium": "$9,385"},
                    {"coverage": "Enhanced Property Extension Endorsement", "limit": "Per endorsement wording", "deductible": "—", "premium": "Included"},
                ],
            }
        ],
        "conditions": [f"Policy condition #{i}: Maintain fire alarms and disclose material changes." for i in range(1, 20)],
        "notable_exclusions": [f"Material exclusion #{i}: Standard commercial exclusion." for i in range(1, 20)],
        "recommended_coverages": [f"Recommended coverage #{i}: Consider additional protection." for i in range(1, 15)],
    }

    validated = validate_and_reconcile_proposal(raw, reference_today=date(2026, 12, 21))

    # Concise Page 1 Insurer / MGA <= 80 chars, full subscription moved to 1 bullet in conditions
    assert len(validated["carrier_name"]) <= 80
    assert validated["carrier_name"] == "Summit MGA (Canada) Inc."
    assert any("Subscribing Insurers / Security:" in c for c in validated["conditions"])

    # 1-year policy term calculated cleanly instead of TBD + 1 high-priority verification flag
    assert validated["policy_term_start"] == "Jan 11, 2027"
    assert validated["policy_term_end"] == "Jan 11, 2028"
    assert any(f["code"] == "VERIFY_POLICY_TERM_DATES" for f in validated["broker_review_flags"])

    # Concise bullet caps enforced
    assert len(validated["conditions"]) <= 10
    assert len(validated["notable_exclusions"]) <= 10
    assert len(validated["recommended_coverages"]) <= 8

    # Rendered review draft PDF stays crisp & compact (<= 4 pages)
    pdf_bytes = generate_proposal_pdf(proposal_data=validated, mode="review_draft")
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    assert len(doc) <= 4
    page1_txt = re.sub(r"\s+", " ", normalize_extracted_text(doc[0].get_text("text", sort=True)))
    assert "Jan 11, 2027" in page1_txt and "Jan 11, 2028" in page1_txt
    assert "TBD" not in page1_txt
    doc.close()


def test_math_reconciliation_catches_repeated_crime_and_phantom_liability_premiums():
    """Section 4.4: Repeated package premiums and phantom truncated-limit premiums are repaired."""
    raw_proposal = {
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "carrier_name": "Summit Commercial MGA",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "quotation_date": "Dec 18, 2026",
        "quote_or_policy_ref": "Q-884120",
        "payment_summary": {
            "policy_premium": "$9,385",
            "underwriter_fee": "$250",
            "brokerage_fee": "$0",
            "total_annual_cost": "$9,999",
        },
        "coverage_sections": [
            {
                "section_title": "SECTION 1 - COMMERCIAL PROPERTY COVERAGES",
                "items": [
                    {"coverage": "Contents of Every Description", "limit": "$771,750", "deductible": "$2,500", "premium": "$3,466"},
                ],
            },
            {
                "section_title": "SECTION 2 - CRIME COVERAGE",
                "items": [
                    {"coverage": "Employee Dishonesty", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Money & Securities (Inside)", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Money & Securities (Outside)", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Depositors Forgery", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Computer Fraud", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                ],
            },
            {
                "section_title": "SECTION 3 - EQUIPMENT BREAKDOWN COVERAGE",
                "items": [
                    {"coverage": "Direct Damage (BOILER.1)", "limit": "$771,750", "deductible": "$1,000", "premium": "$455"},
                ],
            },
            {
                "section_title": "SECTION 4 - PROFESSIONAL LIABILITY & CGL",
                "items": [
                    {"coverage": "Section A - Medical Malpractice / E&O", "limit": "$2,000,000", "deductible": "$1,000 SIR", "premium": "$5,239"},
                    {"coverage": "Sudden & Accidental Pollution", "limit": "$500,000", "deductible": "$1,000 SIR", "premium": "$500"},
                    {"coverage": "Forest Fire Fighting Expenses", "limit": "$500,000", "deductible": "$1,000 SIR", "premium": "$500"},
                ],
            },
            {
                "section_title": "SECTION 5 - LEGAL EXPENSE",
                "items": [
                    {"coverage": "Legal Expense Coverage", "limit": "$25,000 / $100,000 Agg", "deductible": "$500", "premium": "$100"},
                ],
            },
        ],
    }

    validated = validate_and_reconcile_proposal(raw_proposal, reference_today=date(2026, 12, 21))

    crime_items = validated["coverage_sections"][1]["items"]
    assert crime_items[0]["premium"] == "$125"
    assert all(it["premium"] == "Included" for it in crime_items[1:])

    liab_items = validated["coverage_sections"][3]["items"]
    assert liab_items[0]["premium"] == "$5,239"
    assert liab_items[1]["premium"] == "Included"
    assert liab_items[2]["premium"] == "Included"

    ps = validated["payment_summary"]
    assert ps["policy_premium"] == "$9,385"
    assert ps["underwriter_fee"] == "$250"
    assert ps["total_annual_cost"] == "$9,635"


def test_equipment_breakdown_never_under_general_business_interruption():
    """Section 4.4: BOILER.1 / Equipment Breakdown must be reclassified out of Business Interruption."""
    raw_proposal = {
        "named_insured": "Acme Clinic Inc.",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "payment_summary": {"policy_premium": "$455", "total_annual_cost": "$455"},
        "coverage_sections": [
            {
                "section_title": "SECTION 2 - BUSINESS INTERRUPTION COVERAGE",
                "items": [
                    {"coverage": "Direct Damage (BOILER.1)", "limit": "$771,750", "deductible": "$1,000", "premium": "$455"},
                    {"coverage": "Expediting Expenses", "limit": "$100,000", "deductible": "Not separately stated", "premium": "Included"},
                    {"coverage": "Business Interruption / Extra Expense", "limit": "$100,000", "deductible": "24 hours", "premium": "Included"},
                    {"coverage": "Data Restoration", "limit": "$50,000", "deductible": "Not separately stated", "premium": "Included"},
                ],
            }
        ],
    }

    validated = validate_and_reconcile_proposal(raw_proposal, reference_today=date(2026, 12, 21))
    sec = validated["coverage_sections"][0]
    assert "EQUIPMENT BREAKDOWN" in sec["section_title"].upper()
    assert "BUSINESS INTERRUPTION" not in sec["section_title"].upper()
    assert "equipment breakdown losses only" in sec["items"][2]["coverage"].lower()
    assert sec["items"][1]["deductible"] == "—"


def test_scrubber_blocks_ai_meta_commentary_and_broker_commission():
    """Section 4.4: AI meta-commentary and broker commission lines are scrubbed from client payload."""
    raw_proposal = {
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "policy_term_start": "Jan 11, 2026",
        "policy_term_end": "Jan 11, 2027",
        "quotation_date": "Dec 18, 2026",
        "quote_or_policy_ref": "Q-884120",
        "payment_summary": {"policy_premium": "$1,000", "total_annual_cost": "$1,000"},
        "coverage_sections": [
            {
                "section_title": "SECTION 1 - PROPERTY",
                "items": [
                    {"coverage": "Contents (inferred from the supplied text)", "limit": "$100,000", "deductible": "Not separately stated", "premium": "$1,000"},
                    {"coverage": "Broker Commission 15%", "limit": "—", "deductible": "—", "premium": "$150"},
                ],
            }
        ],
        "conditions": [
            "Retroactive date Jan 11, 2024 (not expressly printed in the supplied quotation).",
            "Broker's Commission: 15% ($150.00) retained by brokerage.",
        ],
        "notable_exclusions": [
            "Cyber exclusion applies; exact wording not shown in the supplied text.",
        ],
        "subjectivities": [
            "Signed confirmation to bind based on the provided excerpt.",
        ],
    }

    validated = validate_and_reconcile_proposal(raw_proposal, reference_today=date(2026, 12, 21))
    client_only_payload = {k: v for k, v in validated.items() if k != "broker_review_flags"}
    blob = json.dumps(client_only_payload).lower()

    for forbidden in ("commission", "supplied text", "supplied quotation", "inferred from", "provided excerpt", "not separately stated"):
        assert forbidden not in blob, f"Forbidden string leaked into client payload: {forbidden}"

    assert any(f.get("code") == "POLICY_TERM_IN_PAST" and f.get("severity") == "high" for f in validated["broker_review_flags"])


def test_pdf_layout_text_integrity_review_draft_and_bind_ready():
    """Section 4.4: Real ReportLab PDF round-trip in both `review_draft` and `bind_ready` modes."""
    proposal = validate_and_reconcile_proposal(
        {
            "named_insured": "Northstar Commercial Clinics Ltd.",
            "mailing_address": "1110 - 6388 No. 3 Road, Richmond, BC V6Y 2B3",
            "carrier_name": "Summit Commercial MGA",
            "occupancy": "Medical Spa & Cosmetic Clinic",
            "policy_term_start": "Jan 11, 2027",
            "policy_term_end": "Jan 11, 2028",
            "quotation_date": "Dec 18, 2026",
            "quote_or_policy_ref": "Q-884120",
            "payment_summary": {"policy_premium": "$9,385", "underwriter_fee": "$250", "brokerage_fee": "$0", "total_annual_cost": "$9,635"},
            "coverage_sections": [
                {
                    "section_title": "SECTION 1 - PROPERTY AND BUSINESS INTERRUPTION COVERAGES",
                    "items": [
                        {"coverage": "Contents of Every Description (RC, 90% Co-Insurance)", "limit": "$771,750", "deductible": "$2,500", "premium": "$3,466"},
                        {"coverage": "Enhanced Property Extension Endorsement (CGE070.7)", "limit": "Per endorsement wording", "deductible": "$2,500", "premium": "Included"},
                    ],
                },
                {
                    "section_title": "SECTION 4 - PROFESSIONAL LIABILITY COVERAGES (CONT.)",
                    "items": [
                        {"coverage": "Section A - Medical Malpractice / E&O (Retro Jan 11, 2024)", "limit": "$2,000,000", "deductible": "$1,000 SIR", "premium": "$5,239"},
                        {"coverage": "Section I - Non Owned Automobile", "limit": "$2,000,000", "deductible": "$1,000 SIR", "premium": "Included"},
                    ],
                },
            ],
            "conditions": ["PLM008.1 Laser / IPL Mandatory Patch Test ($5,000 deductible)."],
            "notable_exclusions": ["Cyber and Data Breach Exclusion."],
            "subjectivities": ["Written confirmation to bind prior to January 11, 2027."],
            "recommended_coverages": ["Standalone Cyber Liability ($1,000,000)."],
            "broker_review_flags": [{"severity": "high", "code": "SENTINEL", "message": "INTERNAL_FLAG_MUST_NEVER_PRINT_ON_PDF"}],
        },
        reference_today=date(2026, 12, 21),
    )

    # 1. Review Draft
    draft_bytes = generate_proposal_pdf(proposal_data=proposal, mode="review_draft")
    draft_doc = fitz.open(stream=draft_bytes, filetype="pdf")
    draft_pages = [normalize_extracted_text(p.get_text("text", sort=True)) for p in draft_doc]
    draft_norm = re.sub(r"\s+", " ", "\n".join(draft_pages))

    assert "Jan 11, 2027" in draft_norm and "Jan 11, 2028" in draft_norm
    assert "SECTION 1 - PROPERTY AND BUSINESS INTERRUPTION COVERAGES" in draft_norm
    assert "SECTION 4 - PROFESSIONAL LIABILITY COVERAGES (CONT.)" in draft_norm
    assert "Section I - Non Owned Automobile" in draft_norm
    for page_txt in draft_pages:
        assert "Northstar Commercial Clinics Ltd." in re.sub(r"\s+", " ", page_txt)
    assert "DRAFT FOR REVIEW ONLY" in draft_norm
    assert "INSTRUCTIONS TO BIND COVERAGE" not in draft_norm.upper()
    assert "Initials" not in draft_norm
    assert "commission" not in draft_norm.lower()
    assert "supplied text" not in draft_norm.lower()
    assert "INTERNAL_FLAG_MUST_NEVER_PRINT_ON_PDF" not in draft_norm

    # 2. Bind Ready
    bind_bytes = generate_proposal_pdf(proposal_data=proposal, mode="bind_ready")
    bind_doc = fitz.open(stream=bind_bytes, filetype="pdf")
    bind_pages = [normalize_extracted_text(p.get_text("text", sort=True)) for p in bind_doc]
    bind_norm = re.sub(r"\s+", " ", "\n".join(bind_pages))

    assert "DRAFT FOR REVIEW ONLY" not in bind_norm
    assert "INSTRUCTIONS TO BIND COVERAGE" in bind_norm.upper()
    assert "Initials" in bind_norm
    assert len(bind_pages) >= len(draft_pages) + 1
    widget_names = [w.field_name for p in bind_doc for w in (p.widgets() or [])]
    assert "Signature_of_Applicant" in widget_names
    assert "Printed_Name" in widget_names


# ==============================================================================
# Task 5: Independent "Agent 2" Side-by-Side E&O Auditor & Single-Pass Auto-Repair
# ==============================================================================


def test_agent2_clean_pass_triggers_zero_repairs(monkeypatch):
    """Task 5.1: Clean Cover Note + clean rendered PDF -> Agent 2 passes -> 0 repair passes."""
    import asyncio
    from app.core.config import settings
    from app.services import proposal_audit_service, proposal_pdf_service

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-mock")
    monkeypatch.setattr(settings, "PROPOSAL_AUDIT_ENABLED", True)
    monkeypatch.setattr(settings, "PROPOSAL_AUDIT_MAX_REPAIR_PASSES", 1)

    clean_agent1_json = json.dumps({
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "mailing_address": "1110 - 6388 No. 3 Road, Richmond, BC V6Y 2B3",
        "occupancy": "Medical Spa",
        "carrier_name": "Summit Commercial MGA",
        "quote_or_policy_ref": "Q-884120",
        "quotation_date": "Dec 18, 2026",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "coverage_sections": [
            {
                "section_title": "SECTION 1 - PROPERTY COVERAGES",
                "items": [
                    {"coverage": "Contents of Every Description", "limit": "$771,750", "deductible": "$2,500", "premium": "$3,466"},
                ],
            }
        ],
        "payment_summary": {"policy_premium": "$3,466", "underwriter_fee": "$250"},
        "conditions": ["90% co-insurance applies."],
        "notable_exclusions": ["Cyber exclusion applies."],
        "subjectivities": ["Written confirmation to bind."],
        "recommended_coverages": ["Standalone Cyber Liability."],
        "broker_review_flags": [],
    })

    agent1_calls = []
    agent2_calls = []

    async def _fake_agent1(system_prompt: str, user_prompt: str):
        agent1_calls.append(user_prompt)
        return clean_agent1_json

    async def _fake_agent2(system_prompt: str, user_prompt: str):
        agent2_calls.append(user_prompt)
        return {
            "_model": "gpt-6.3-astra",
            "passed": True,
            "checklist": {
                "math_and_fees_exact": True,
                "limits_deductibles_exact": True,
                "sections_properly_separated": True,
                "endorsements_warranties_exclusions_complete": True,
                "header_term_and_cleanliness": True,
            },
            "critical_issues": [],
            "advisory_notes": [],
            "summary": "All Cover Note figures verified exact in rendered PDF.",
        }

    monkeypatch.setattr(proposal_pdf_service, "_call_openai_astra_json", _fake_agent1)
    monkeypatch.setattr(proposal_audit_service, "_call_openai_audit_strict", _fake_agent2)

    pkg = asyncio.run(
        proposal_pdf_service.build_audited_proposal_package(
            quote_text=SAMPLE_COVER_NOTE_TEXT,
            client_name="Northstar Commercial Clinics Ltd.",
            mode="review_draft",
        )
    )

    assert len(agent1_calls) == 1  # No repair pass triggered
    assert len(agent2_calls) == 1
    audit = pkg["proposal_audit"]
    assert audit["passed"] is True
    assert audit["audit_status"] == "verified_clean"
    assert audit["repair_passes_run"] == 0
    assert audit["auto_fixed_issues"] == []
    assert audit["remaining_issues"] == []


def test_agent2_catch_and_single_pass_auto_repair(monkeypatch):
    """
    Task 5.2: Agent 1 initially omits endorsement PLM010.1 and misstates Laser deductible ($2,500 vs $5,000)
    -> Agent 2 flags both -> Agent 1 runs 1 targeted patch pass -> final PDF contains fixed endorsement & deductible.
    """
    import asyncio
    from app.core.config import settings
    from app.services import proposal_audit_service, proposal_pdf_service

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-mock")
    monkeypatch.setattr(settings, "PROPOSAL_AUDIT_ENABLED", True)
    monkeypatch.setattr(settings, "PROPOSAL_AUDIT_MAX_REPAIR_PASSES", 1)

    initial_bad_json = json.dumps({
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "carrier_name": "Summit Commercial MGA",
        "quote_or_policy_ref": "Q-884120",
        "quotation_date": "Dec 18, 2026",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "coverage_sections": [
            {
                "section_title": "SECTION 4 - PROFESSIONAL LIABILITY",
                "items": [
                    {"coverage": "PLM008.1 Laser / IPL Treatment", "limit": "$2,000,000", "deductible": "$2,500", "premium": "$5,239"},
                ],
            }
        ],
        "payment_summary": {"policy_premium": "$5,239", "underwriter_fee": "$250"},
        "conditions": ["Mandatory patch test prior to laser treatments."],
        "notable_exclusions": ["Cyber exclusion."],
        "subjectivities": ["Written confirmation to bind."],
        "recommended_coverages": ["Standalone Cyber Liability."],
        "broker_review_flags": [],
    })

    repaired_good_json = json.dumps({
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "carrier_name": "Summit Commercial MGA",
        "quote_or_policy_ref": "Q-884120",
        "quotation_date": "Dec 18, 2026",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "coverage_sections": [
            {
                "section_title": "SECTION 4 - PROFESSIONAL LIABILITY",
                "items": [
                    {"coverage": "PLM008.1 Laser / IPL Treatment", "limit": "$2,000,000", "deductible": "$5,000", "premium": "$5,239"},
                    {"coverage": "PLM010.1 Photographs Requirement Endorsement", "limit": "Per wording", "deductible": "—", "premium": "Included"},
                ],
            }
        ],
        "payment_summary": {"policy_premium": "$5,239", "underwriter_fee": "$250"},
        "conditions": ["PLM008.1 Laser / IPL Mandatory Patch Test ($5,000 deductible).", "PLM010.1 Photographs Requirement Endorsement."],
        "notable_exclusions": ["Cyber exclusion."],
        "subjectivities": ["Written confirmation to bind."],
        "recommended_coverages": ["Standalone Cyber Liability."],
        "broker_review_flags": [],
    })

    agent1_step = {"n": 0}
    agent2_step = {"n": 0}

    async def _fake_agent1(system_prompt: str, user_prompt: str):
        agent1_step["n"] += 1
        return initial_bad_json if agent1_step["n"] == 1 else repaired_good_json

    async def _fake_agent2(system_prompt: str, user_prompt: str):
        agent2_step["n"] += 1
        if agent2_step["n"] == 1:
            return {
                "_model": "gpt-6.3-astra",
                "passed": False,
                "checklist": {
                    "math_and_fees_exact": True,
                    "limits_deductibles_exact": False,
                    "sections_properly_separated": True,
                    "endorsements_warranties_exclusions_complete": False,
                    "header_term_and_cleanliness": True,
                },
                "critical_issues": [
                    {
                        "code": "DEDUCTIBLE_MISMATCH_LASER",
                        "severity": "critical",
                        "field_or_section": "Section 4 — PLM008.1",
                        "expected_from_cover_note": "$5,000 deductible",
                        "found_in_pdf": "$2,500 deductible",
                        "patch_instruction": "Update PLM008.1 Laser / IPL deductible from $2,500 to $5,000.",
                    },
                    {
                        "code": "MISSING_ENDORSEMENT_PLM010",
                        "severity": "major",
                        "field_or_section": "Section 4 — Endorsements",
                        "expected_from_cover_note": "PLM010.1 Photographs Requirement Endorsement",
                        "found_in_pdf": "Omitted",
                        "patch_instruction": "Add PLM010.1 Photographs Requirement Endorsement to Section 4 and Conditions.",
                    },
                ],
                "advisory_notes": [],
                "summary": "Found 2 E&O discrepancies requiring repair.",
            }
        return {
            "_model": "gpt-6.3-astra",
            "passed": True,
            "checklist": {
                "math_and_fees_exact": True,
                "limits_deductibles_exact": True,
                "sections_properly_separated": True,
                "endorsements_warranties_exclusions_complete": True,
                "header_term_and_cleanliness": True,
            },
            "critical_issues": [],
            "advisory_notes": [],
            "summary": "Repaired PDF verified clean against Cover Note.",
        }

    monkeypatch.setattr(proposal_pdf_service, "_call_openai_astra_json", _fake_agent1)
    monkeypatch.setattr(proposal_audit_service, "_call_openai_audit_strict", _fake_agent2)

    pkg = asyncio.run(
        proposal_pdf_service.build_audited_proposal_package(
            quote_text="Laser / IPL PLM008.1 $5,000 Deductible; PLM010.1 Photographs Requirement Endorsement; Jan 11, 2027 to Jan 11, 2028",
            client_name="Northstar Commercial Clinics Ltd.",
            mode="review_draft",
        )
    )

    assert agent1_step["n"] == 2  # Initial + 1 repair pass
    assert agent2_step["n"] == 2  # Initial audit + post-repair verification
    audit = pkg["proposal_audit"]
    assert audit["passed"] is True
    assert audit["audit_status"] == "auto_fixed"
    assert audit["repair_passes_run"] == 1
    assert len(audit["auto_fixed_issues"]) == 2
    assert audit["remaining_issues"] == []

    # Verify final rendered PDF bytes actually contain the repaired values
    doc = fitz.open(stream=pkg["pdf_bytes"], filetype="pdf")
    full_txt = re.sub(r"\s+", " ", "\n".join(p.get_text("text", sort=True) for p in doc))
    doc.close()
    assert "$5,000" in full_txt
    assert "PLM010.1" in full_txt


def test_agent2_hard_loop_cap_stops_after_one_repair_pass(monkeypatch):
    """Task 5.3: Even if Agent 2 keeps returning passed=False, loop stops strictly after 1 repair pass."""
    import asyncio
    from app.core.config import settings
    from app.services import proposal_audit_service, proposal_pdf_service

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-mock")
    monkeypatch.setattr(settings, "PROPOSAL_AUDIT_ENABLED", True)
    monkeypatch.setattr(settings, "PROPOSAL_AUDIT_MAX_REPAIR_PASSES", 1)

    sample_json = json.dumps({
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "carrier_name": "Summit Commercial MGA",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "coverage_sections": [
            {"section_title": "SECTION 1 - PROPERTY", "items": [{"coverage": "Contents", "limit": "$100,000", "deductible": "$1,000", "premium": "$1,000"}]}
        ],
        "payment_summary": {"policy_premium": "$1,000"},
    })

    agent1_calls = {"n": 0}
    agent2_calls = {"n": 0}

    async def _fake_agent1(system_prompt: str, user_prompt: str):
        agent1_calls["n"] += 1
        return sample_json

    async def _always_fail_agent2(system_prompt: str, user_prompt: str):
        agent2_calls["n"] += 1
        return {
            "_model": "gpt-6.3-astra",
            "passed": False,
            "checklist": {
                "math_and_fees_exact": False,
                "limits_deductibles_exact": True,
                "sections_properly_separated": True,
                "endorsements_warranties_exclusions_complete": True,
                "header_term_and_cleanliness": True,
            },
            "critical_issues": [
                {
                    "code": "PERSISTENT_DEFECT",
                    "severity": "critical",
                    "field_or_section": "Payment Summary",
                    "expected_from_cover_note": "$1,500",
                    "found_in_pdf": "$1,000",
                    "patch_instruction": "Verify premium total.",
                }
            ],
            "advisory_notes": [],
            "summary": "Unresolved premium discrepancy.",
        }

    monkeypatch.setattr(proposal_pdf_service, "_call_openai_astra_json", _fake_agent1)
    monkeypatch.setattr(proposal_audit_service, "_call_openai_audit_strict", _always_fail_agent2)

    pkg = asyncio.run(
        proposal_pdf_service.build_audited_proposal_package(
            quote_text="Contents $100,000; Jan 11, 2027 to Jan 11, 2028",
            client_name="Northstar Commercial Clinics Ltd.",
            mode="review_draft",
        )
    )

    assert agent1_calls["n"] == 2  # Strictly 1 initial + 1 repair pass
    assert agent2_calls["n"] == 2  # Strictly 1 initial + 1 post-repair check
    audit = pkg["proposal_audit"]
    assert audit["repair_passes_run"] == 1
    assert audit["passed"] is False
    assert audit["audit_status"] == "needs_review"
    assert len(audit["remaining_issues"]) == 1
    assert audit["remaining_issues"][0]["code"] == "PERSISTENT_DEFECT"


def test_deterministic_pdf_readback_gate_catches_commission_meta_and_tbd_without_openai():
    """Task 5.4: Deterministic PDF read-back catches commission, meta-text & TBD directly from PDF bytes."""
    from app.services.proposal_audit_service import inspect_rendered_proposal_pdf

    # Build a synthetic ReportLab PDF that intentionally leaks commission, meta-text, and TBD
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=letter)
    c.setFont("Helvetica", 10)
    c.drawString(40, 740, "PROPOSED POLICY TERM  TBD")
    c.drawString(40, 720, "Broker's Commission: 15% ($1,407.75)")
    c.drawString(40, 700, "Coverage inferred from the supplied text.")
    c.drawString(40, 680, "Section  - Non Owned Automobile")
    c.showPage()
    c.save()

    res = inspect_rendered_proposal_pdf(
        rendered_pdf_bytes=buf.getvalue(),
        cover_note_text="Quotation Date: December 18, 2026\nEffective Date: January 11, 2027",
        proposal_data={"named_insured": "Northstar Commercial Clinics Ltd."},
        mode="review_draft",
    )
    codes = {i["code"] for i in res["deterministic_issues"]}
    assert "PDF_COMMISSION_LEAKAGE" in codes
    assert "PDF_AI_META_LEAKAGE" in codes
    assert "PDF_POLICY_TERM_TBD" in codes
    assert "PDF_DROPPED_ROMAN_NUMERAL" in codes


def test_agent2_timeout_and_refusal_degrade_gracefully(monkeypatch):
    """Task 5.5: Agent 2 timeout or refusal still returns validated PDF with audit_status='error'."""
    import asyncio
    import httpx
    from app.core.config import settings
    from app.services import proposal_audit_service, proposal_pdf_service

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-mock")
    monkeypatch.setattr(settings, "PROPOSAL_AUDIT_ENABLED", True)

    sample_json = json.dumps({
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "carrier_name": "Summit Commercial MGA",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "coverage_sections": [
            {"section_title": "SECTION 1 - PROPERTY", "items": [{"coverage": "Contents", "limit": "$100,000", "deductible": "$1,000", "premium": "$1,000"}]}
        ],
        "payment_summary": {"policy_premium": "$1,000"},
    })

    async def _fake_agent1(system_prompt: str, user_prompt: str):
        return sample_json

    async def _timeout_agent2(system_prompt: str, user_prompt: str):
        raise httpx.ReadTimeout("Simulated OpenAI audit timeout")

    monkeypatch.setattr(proposal_pdf_service, "_call_openai_astra_json", _fake_agent1)
    monkeypatch.setattr(proposal_audit_service, "_call_openai_audit_strict", _timeout_agent2)

    pkg_timeout = asyncio.run(
        proposal_pdf_service.build_audited_proposal_package(
            quote_text="Contents $100,000; Jan 11, 2027 to Jan 11, 2028",
            client_name="Northstar Commercial Clinics Ltd.",
            mode="review_draft",
        )
    )
    assert pkg_timeout["pdf_bytes"].startswith(b"%PDF")
    assert pkg_timeout["proposal_audit"]["audit_status"] == "error"
    assert any(f["code"] == "AUDIT_AGENT_UNAVAILABLE" for f in pkg_timeout["proposal_data"]["broker_review_flags"])

    # Also verify explicit API refusal degrades gracefully
    async def _refusal_agent2(system_prompt: str, user_prompt: str):
        return {"_refusal": "Policy refusal test", "_model": "gpt-6.3-astra"}

    monkeypatch.setattr(proposal_audit_service, "_call_openai_audit_strict", _refusal_agent2)
    pkg_refusal = asyncio.run(
        proposal_pdf_service.build_audited_proposal_package(
            quote_text="Contents $100,000; Jan 11, 2027 to Jan 11, 2028",
            client_name="Northstar Commercial Clinics Ltd.",
            mode="review_draft",
        )
    )
    assert pkg_refusal["pdf_bytes"].startswith(b"%PDF")
    assert pkg_refusal["proposal_audit"]["audit_status"] == "error"
    assert "refusal" in (pkg_refusal["proposal_audit"].get("error") or "").lower()


# ==============================================================================
# Interactive E&O Audit Triage Tests (dismiss / reopen / apply_fixes)
# ==============================================================================


def _make_isolated_audit_request(tmp_path):
    """Create an isolated SQLite DB + User + Client + Submission + SignatureRequest with 2 open audit issues."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from app.core.database import Base
    from app.models.entities import Client, SignatureRequest, Submission, User
    from app.services.proposal_audit_service import enrich_audit_issues, recompute_audit_resolution_state

    db_path = tmp_path / "test_audit_triage.db"
    engine = create_engine(f"sqlite:///{db_path}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = Session()

    user = User(
        email="broker@test.ca",
        full_name="Kevin Day",
        agency_name="Ocean Falls Insurance Services Limited",
        hashed_password="x",
    )
    db.add(user)
    db.flush()

    client = Client(name="Northstar Commercial Clinics Ltd.", account_number="ACC-001", user_id=user.id)
    db.add(client)
    db.flush()

    sub = Submission(client_id=client.id, broker_id=user.id, title="Northstar Renewal")
    db.add(sub)
    db.flush()

    proposal_data = {
        "named_insured": "Northstar Commercial Clinics Ltd.",
        "carrier_name": "Summit Commercial MGA",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "quote_or_policy_ref": "Q-884120",
        "coverage_sections": [
            {
                "section_title": "SECTION 4 - PROFESSIONAL LIABILITY",
                "items": [
                    {"coverage": "PLM008.1 Laser / IPL Treatment", "limit": "$2,000,000", "deductible": "$2,500", "premium": "$5,239"},
                ],
            }
        ],
        "payment_summary": {"policy_premium": "$5,239", "underwriter_fee": "$250", "total_annual_cost": "$5,489"},
        "conditions": ["Mandatory patch test."],
        "notable_exclusions": ["Cyber exclusion."],
        "subjectivities": ["Written confirmation to bind."],
        "recommended_coverages": ["Standalone Cyber Liability."],
        "broker_review_flags": [],
        "_mode": "review_draft",
        "_quote_filename": "Quote_Q884120.pdf",
        "_cover_note_text": "Suite 1110 in 10-story building; PLM008.1 Laser / IPL $5,000 deductible.",
    }

    pdf_bytes = generate_proposal_pdf(proposal_data=proposal_data, mode="review_draft")
    pdf_file = tmp_path / "initial_proposal.pdf"
    pdf_file.write_bytes(pdf_bytes)

    audit = recompute_audit_resolution_state({
        "audit_status": "needs_review",
        "engine": "gpt-6.3-astra",
        "page_count": 1,
        "passed": False,
        "repair_passes_run": 1,
        "checklist": {},
        "auto_fixed_issues": [],
        "remaining_issues": enrich_audit_issues([
            {
                "code": "SUITE_STORY_QUIRK",
                "severity": "major",
                "field_or_section": "Page 1 — Location",
                "expected_from_cover_note": "10 Stories",
                "found_in_pdf": "Suite 1110 in 10 Stories",
                "patch_instruction": "Confirm suite number.",
            },
            {
                "code": "DEDUCTIBLE_MISMATCH_LASER",
                "severity": "critical",
                "field_or_section": "Section 4 — PLM008.1",
                "expected_from_cover_note": "$5,000 deductible",
                "found_in_pdf": "$2,500 deductible",
                "patch_instruction": "Change PLM008.1 deductible from $2,500 to $5,000.",
            },
        ]),
        "advisory_notes": [],
        "summary": "2 items need review.",
    })

    req = SignatureRequest(
        token="tok_audit_triage_test",
        submission_id=sub.id,
        client_id=client.id,
        broker_id=user.id,
        title="Proposed Summary of Coverage — Northstar",
        blank_pdf_path=str(pdf_file),
        blank_pdf_filename="Proposed_Summary_Northstar_REVIEW_DRAFT.pdf",
        fields_schema_json="[]",
        broker_review_flags_json="[]",
        proposal_data_json=json.dumps(proposal_data),
        proposal_audit_json=json.dumps(audit),
        status="draft",
    )
    db.add(req)
    db.commit()
    db.refresh(req)
    return db, user, req


def test_audit_actions_dismiss_and_reopen_persist_state(tmp_path):
    """Section 4.1 & 4.2: Dismissing issues persists status + broker_note & sets all_resolved; reopening flips it back."""
    import asyncio
    from app.api.esign import apply_proposal_audit_actions
    from app.schemas.schemas import ProposalAuditActionRequest

    db, user, req = _make_isolated_audit_request(tmp_path)
    try:
        initial_audit = json.loads(req.proposal_audit_json)
        id1 = initial_audit["remaining_issues"][0]["id"]
        id2 = initial_audit["remaining_issues"][1]["id"]
        assert initial_audit["all_resolved"] is False

        # Dismiss first item with broker note -> 1 item still open -> all_resolved still False
        res1 = asyncio.run(
            apply_proposal_audit_actions(
                request_id=req.id,
                payload=ProposalAuditActionRequest(
                    action="dismiss",
                    issue_ids=[id1],
                    broker_note="Confirmed accurate — building skips 4th floor",
                ),
                db=db,
                current_user=user,
            )
        )
        aud1 = res1["proposal_audit"]
        assert aud1["all_resolved"] is False
        assert aud1["open_count"] == 1
        assert aud1["dismissed_count"] == 1
        item1 = next(i for i in aud1["remaining_issues"] if i["id"] == id1)
        assert item1["resolution_status"] == "dismissed"
        assert item1["broker_note"] == "Confirmed accurate — building skips 4th floor"
        assert item1["resolved_by"] == "Kevin Day"

        # Dismiss second item -> all open items cleared -> all_resolved True
        res2 = asyncio.run(
            apply_proposal_audit_actions(
                request_id=req.id,
                payload=ProposalAuditActionRequest(action="dismiss", issue_ids=[id2]),
                db=db,
                current_user=user,
            )
        )
        aud2 = res2["proposal_audit"]
        assert aud2["all_resolved"] is True
        assert aud2["open_count"] == 0
        assert aud2["dismissed_count"] == 2

        # Reopen first item -> flips back to "open" and all_resolved False
        res3 = asyncio.run(
            apply_proposal_audit_actions(
                request_id=req.id,
                payload=ProposalAuditActionRequest(action="reopen", issue_ids=[id1]),
                db=db,
                current_user=user,
            )
        )
        aud3 = res3["proposal_audit"]
        assert aud3["all_resolved"] is False
        assert aud3["open_count"] == 1
        reopened = next(i for i in aud3["remaining_issues"] if i["id"] == id1)
        assert reopened["resolution_status"] == "open"
    finally:
        db.close()


def test_audit_actions_apply_fixes_patches_only_selected_and_leaves_dismissed_untouched(tmp_path, monkeypatch):
    """Section 4.3: apply_fixes patches ONLY selected issue_ids, re-renders PDF, and leaves dismissed items untouched."""
    import asyncio
    from app.api.esign import apply_proposal_audit_actions
    from app.core.config import settings
    from app.schemas.schemas import ProposalAuditActionRequest
    from app.services import proposal_pdf_service

    monkeypatch.setattr(settings, "OPENAI_API_KEY", "sk-test-mock")
    db, user, req = _make_isolated_audit_request(tmp_path)
    try:
        initial_audit = json.loads(req.proposal_audit_json)
        id_dismiss = initial_audit["remaining_issues"][0]["id"]
        id_fix = initial_audit["remaining_issues"][1]["id"]

        # 1. Dismiss the suite/story quirk first
        asyncio.run(
            apply_proposal_audit_actions(
                request_id=req.id,
                payload=ProposalAuditActionRequest(
                    action="dismiss",
                    issue_ids=[id_dismiss],
                    broker_note="Building skips 4th floor",
                ),
                db=db,
                current_user=user,
            )
        )

        # 2. Mock Agent 1 targeted patch and verify ONLY id_fix is sent
        captured_prompts = []

        async def _fake_patch_agent1(system_prompt: str, user_prompt: str):
            captured_prompts.append(user_prompt)
            return json.dumps({
                "named_insured": "Northstar Commercial Clinics Ltd.",
                "carrier_name": "Summit Commercial MGA",
                "policy_term_start": "Jan 11, 2027",
                "policy_term_end": "Jan 11, 2028",
                "quote_or_policy_ref": "Q-884120",
                "coverage_sections": [
                    {
                        "section_title": "SECTION 4 - PROFESSIONAL LIABILITY",
                        "items": [
                            {"coverage": "PLM008.1 Laser / IPL Treatment", "limit": "$2,000,000", "deductible": "$5,000", "premium": "$5,239"},
                        ],
                    }
                ],
                "payment_summary": {"policy_premium": "$5,239", "underwriter_fee": "$250"},
                "conditions": ["PLM008.1 Laser / IPL Mandatory Patch Test ($5,000 deductible)."],
                "notable_exclusions": ["Cyber exclusion."],
                "subjectivities": ["Written confirmation to bind."],
                "recommended_coverages": ["Standalone Cyber Liability."],
                "broker_review_flags": [],
            })

        monkeypatch.setattr(proposal_pdf_service, "_call_openai_astra_json", _fake_patch_agent1)

        res = asyncio.run(
            apply_proposal_audit_actions(
                request_id=req.id,
                payload=ProposalAuditActionRequest(
                    action="apply_fixes",
                    issue_ids=[id_fix],
                ),
                db=db,
                current_user=user,
            )
        )

        assert len(captured_prompts) == 1
        assert "DEDUCTIBLE_MISMATCH_LASER" in captured_prompts[0]
        assert "SUITE_STORY_QUIRK" not in captured_prompts[0]

        aud = res["proposal_audit"]
        assert aud["all_resolved"] is True
        assert aud["open_count"] == 0
        assert aud["dismissed_count"] == 1
        assert aud["fixed_count"] == 1
        by_id = {i["id"]: i for i in aud["remaining_issues"]}
        assert by_id[id_dismiss]["resolution_status"] == "dismissed"
        assert by_id[id_fix]["resolution_status"] == "fixed"

        # Verify newly rendered PDF on disk actually has $5,000
        db.refresh(req)
        doc = fitz.open(req.blank_pdf_path)
        pdf_txt = re.sub(r"\s+", " ", "\n".join(p.get_text("text", sort=True) for p in doc))
        doc.close()
        assert "$5,000" in pdf_txt
    finally:
        db.close()


