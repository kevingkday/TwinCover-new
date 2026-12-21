"""
Regression test suite for TwinCover's Proposed Summary of Coverage pipeline:
  1. Deterministic quote PDF preprocessing (PyMuPDF layout extraction, form-code discovery,
     marketing-flyer filtering, targeted wording digest, Roman numeral preservation).
  2. Deterministic post-validation & reconciliation gate (premium math, repeated package
     premium dedupe, phantom truncated-limit catch, Equipment Breakdown vs. Business
     Interruption separation, policy term & quote ref sanity checks, Declarations form-code
     completeness audit, AI meta-commentary & broker commission scrubber).
  3. ReportLab PDF rendering in both `review_draft` and `bind_ready` modes verified via
     PyMuPDF round-trip text extraction (zero clipping, canonical Named Insured, Roman
     numerals intact, zero commission / meta-commentary / broker-flag leakage).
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

# Ensure backend/ is importable whether pytest is invoked from repo root or backend/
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


SAMPLE_DECLARATIONS_TEXT = """
COMMERCIAL INSURANCE QUOTATION — DECLARATIONS
Quote / Policy Reference: CS630092
Quotation Date: December 18, 2026
Named Insured: Marjan DaVinci Laser & Cosmetics Inc.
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
  PLM013.1 - Cyber and Data Exclusion
  PL023.1 - Communicable Disease Exclusion
"""


def _build_synthetic_quote_pdf() -> bytes:
    """Create a 4-page synthetic carrier quote PDF to test PyMuPDF preprocessing."""
    buf = io.BytesIO()
    c = rl_canvas.Canvas(buf, pagesize=letter)

    # Page 1: Declarations & Coverage Schedule
    y = 740
    for line in SAMPLE_DECLARATIONS_TEXT.strip().splitlines():
        c.setFont("Helvetica", 9.5)
        c.drawString(40, y, line)
        y -= 15
    c.showPage()

    # Page 2: Marketing insert (should be skipped)
    c.setFont("Helvetica-Bold", 14)
    c.drawString(40, 740, "WILDFIRE DEFENSE PROGRAM — ENROLL TODAY")
    c.setFont("Helvetica", 10)
    c.drawString(40, 715, "Protect your commercial property with our complimentary wildfire defense program.")
    c.drawString(40, 695, "Learn more at www.example-insurer.ca/wildfire-program. Optional marketing flyer.")
    c.showPage()

    # Page 3: CGE070.7 Summary of Coverages
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, 740, "CGE070.7 ENHANCED PROPERTY EXTENSION ENDORSEMENT")
    c.drawString(40, 720, "SUMMARY OF COVERAGES")
    c.setFont("Helvetica", 9.5)
    c.drawString(40, 695, "Extra Expense: $50,000")
    c.drawString(40, 680, "Accounts Receivable: $50,000")
    c.drawString(40, 665, "Valuable Papers and Records: $50,000")
    c.showPage()

    # Page 4: Subscription Form / Security
    c.setFont("Helvetica-Bold", 11)
    c.drawString(40, 740, "SUBSCRIPTION FORM — AUTHORIZATION / SECURITY")
    c.setFont("Helvetica", 9.5)
    c.drawString(40, 715, "Certain Underwriters at Lloyd's — 80%")
    c.drawString(40, 698, "Aviva Insurance Company of Canada — 20%")
    c.showPage()

    c.save()
    return buf.getvalue()


def test_math_reconciliation_catches_repeated_crime_and_phantom_liability_premiums():
    """
    Task 5.1: Catch repeated Crime $125 rows and phantom $500 liability premiums
    (from $500,000 limits), and reconcile policy_premium + fees == total_annual_cost.
    """
    raw_proposal = {
        "named_insured": "Marjan DaVinci Laser & Cosmetics Inc.",
        "carrier_name": "Cansure / SPG Canada",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "quotation_date": "Dec 18, 2026",
        "quote_or_policy_ref": "CS630092",
        "payment_summary": {
            "policy_premium": "$9,385",
            "underwriter_fee": "$250",
            "brokerage_fee": "$0",
            "total_annual_cost": "$9,999",  # deliberately wrong to verify auto-reconcile
        },
        "coverage_sections": [
            {
                "section_title": "SECTION 1 - COMMERCIAL PROPERTY COVERAGES",
                "items": [
                    {
                        "coverage": "Contents of Every Description",
                        "limit": "$771,750",
                        "deductible": "$2,500",
                        "premium": "$3,466",
                    },
                ],
            },
            {
                "section_title": "SECTION 2 - CRIME COVERAGE",
                "items": [
                    {"coverage": "Employee Dishonesty", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Broad Form Money & Securities (Inside)", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Broad Form Money & Securities (Outside)", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Money Orders & Counterfeit Paper Currency", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Depositors Forgery", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Computer Fraud", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Funds Transfer Fraud", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Credit Card Forgery", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
                    {"coverage": "Audit Expenses", "limit": "$10,000", "deductible": "$1,000", "premium": "$125"},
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
                    {"coverage": "Legal Expense Coverage", "limit": "$25,000 / $100,000 Agg", "deductible": "10% co-pay over $10,000", "premium": "$100"},
                ],
            },
        ],
    }

    validated = validate_and_reconcile_proposal(raw_proposal, reference_today=date(2026, 12, 21))

    # 1. Crime $125 repeated 9 times -> only first row keeps "$125", remaining 8 become "Included"
    crime_items = validated["coverage_sections"][1]["items"]
    assert crime_items[0]["premium"] == "$125"
    assert all(it["premium"] == "Included" for it in crime_items[1:])

    # 2. Phantom $500 premiums on $500,000 limits -> reset to "Included"
    liab_items = validated["coverage_sections"][3]["items"]
    assert liab_items[0]["premium"] == "$5,239"
    assert liab_items[1]["premium"] == "Included"
    assert liab_items[2]["premium"] == "Included"

    # 3. Total annual cost strictly equals policy_premium + underwriter_fee + brokerage_fee
    ps = validated["payment_summary"]
    assert ps["policy_premium"] == "$9,385"
    assert ps["underwriter_fee"] == "$250"
    assert ps["total_annual_cost"] == "$9,635"

    flag_codes = [f["code"] for f in validated["broker_review_flags"]]
    assert any(c.startswith("DEDUPED_PACKAGE_PREMIUM_") for c in flag_codes)
    assert any(c.startswith("PHANTOM_PREMIUM_FIXED_") for c in flag_codes)


def test_equipment_breakdown_never_under_general_business_interruption():
    """Task 5.2: BOILER.1 / Equipment Breakdown must be reclassified out of Business Interruption."""
    raw_proposal = {
        "named_insured": "Acme Clinic Inc.",
        "policy_term_start": "Jan 11, 2027",
        "policy_term_end": "Jan 11, 2028",
        "payment_summary": {
            "policy_premium": "$455",
            "underwriter_fee": "$0",
            "brokerage_fee": "$0",
            "total_annual_cost": "$455",
        },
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

    bi_row = sec["items"][2]
    assert "equipment breakdown losses only" in bi_row["coverage"].lower()
    # Clean placeholder normalization
    assert sec["items"][1]["deductible"] == "—"


def test_declarations_form_code_completeness_audit():
    """
    Task 5.3: Given Declarations text with PLM008.1, PLM009.1, PLM010.1, PLM012.1,
    CGE070.7, C20198.6, all codes survive into validated JSON even if LLM omits PLM010.1 & PLM012.1.
    """
    discovered = discover_declarations_form_codes([{"page": 1, "text": SAMPLE_DECLARATIONS_TEXT}])
    discovered_codes = {d["code"] for d in discovered}
    for required in ("PLM008.1", "PLM009.1", "PLM010.1", "PLM012.1", "CGE070.7", "C20198.6"):
        assert required in discovered_codes

    # LLM output deliberately omits PLM010.1 and PLM012.1 and puts a date into quote_or_policy_ref
    llm_proposal = {
        "named_insured": "Marjan DaVinci Laser & Cosmetics Inc.",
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
                    {"coverage": "Enhanced Property Extension (CGE070.7)", "limit": "$50,000 Extra Expense", "deductible": "$2,500", "premium": "$5,000"},
                    {"coverage": "Earthquake (C20198.6)", "limit": "$771,750", "deductible": "15% / $100,000 min", "premium": "Included"},
                ],
            }
        ],
        "conditions": [
            "PLM008.1 Laser / IPL Mandatory Patch Test ($5,000 deductible).",
            "PLM009.1 Semi-Permanent Makeup Mandatory Patch Test ($2,500 deductible).",
        ],
        "notable_exclusions": [
            "PLM013.1 Cyber and Data Exclusion.",
            "PL023.1 Communicable Disease Exclusion.",
        ],
    }

    validated = validate_and_reconcile_proposal(
        llm_proposal,
        declarations_form_codes=discovered,
        quote_filename="Quote_2_CS630092_MarjanDaVinci.pdf",
        reference_today=date(2026, 12, 21),
    )

    serialized = json.dumps(validated)
    for required in ("PLM008.1", "PLM009.1", "PLM010.1", "PLM012.1", "CGE070.7", "C20198.6"):
        assert required in serialized, f"Expected {required} in validated summary"

    # Date string in quote_or_policy_ref must be replaced by recovered CS630092
    assert validated["quote_or_policy_ref"] == "CS630092"

    # Missing codes must be surfaced in broker_review_flags
    flag_codes = {f["code"] for f in validated["broker_review_flags"]}
    assert "DECLARATIONS_CODES_AUTO_APPENDED" in flag_codes


def test_scrubber_blocks_ai_meta_commentary_and_broker_commission():
    """Task 5.4: AI meta-commentary and broker commission lines are scrubbed from client payload."""
    raw_proposal = {
        "named_insured": "Marjan DaVinci Laser & Cosmetics Inc.",
        "policy_term_start": "Jan 11, 2026",  # off-by-one-year past term bug
        "policy_term_end": "Jan 11, 2027",
        "quotation_date": "Dec 18, 2026",
        "quote_or_policy_ref": "CS630092",
        "payment_summary": {
            "policy_premium": "$1,000",
            "underwriter_fee": "$0",
            "brokerage_fee": "$0",
            "total_annual_cost": "$1,000",
        },
        "coverage_sections": [
            {
                "section_title": "SECTION 1 - PROPERTY",
                "items": [
                    {
                        "coverage": "Contents (inferred from the supplied text)",
                        "limit": "$100,000",
                        "deductible": "Not separately stated",
                        "premium": "$1,000",
                    },
                    {
                        "coverage": "Broker Commission 15%",
                        "limit": "—",
                        "deductible": "—",
                        "premium": "$150",
                    },
                ],
            }
        ],
        "conditions": [
            "Retroactive date Jan 11, 2024 (not expressly printed in the supplied quotation).",
            "Broker's Commission: 15% ($150.00) retained by brokerage.",
            "Mandatory patch test prior to laser treatments.",
        ],
        "notable_exclusions": [
            "Cyber exclusion applies; exact wording not shown in the supplied text.",
            "Botox/Filler product liability excluded.",
        ],
        "subjectivities": [
            "Signed confirmation to bind based on the provided excerpt.",
        ],
    }

    validated = validate_and_reconcile_proposal(raw_proposal, reference_today=date(2026, 12, 21))

    client_only_payload = {
        k: v for k, v in validated.items() if k != "broker_review_flags"
    }
    blob = json.dumps(client_only_payload).lower()

    for forbidden in (
        "commission",
        "supplied text",
        "supplied quotation",
        "inferred from",
        "provided excerpt",
        "not separately stated",
    ):
        assert forbidden not in blob, f"Forbidden string leaked into client payload: {forbidden}"

    # Verify high-severity past policy term warning was flagged for the broker
    high_flags = [f for f in validated["broker_review_flags"] if f.get("severity") == "high"]
    assert any(f.get("code") == "POLICY_TERM_IN_PAST" for f in high_flags)


def test_pdf_layout_text_integrity_review_draft_and_bind_ready():
    """
    Task 5.5: Generate real ReportLab PDFs in both `review_draft` and `bind_ready` modes,
    parse back via PyMuPDF, and verify zero clipping, Roman numeral preservation,
    identical Named Insured on every page, mode differences, and zero leakage.
    """
    proposal = validate_and_reconcile_proposal(
        {
            "named_insured": "Marjan DaVinci Laser & Cosmetics Inc.",
            "mailing_address": "1110 - 6388 No. 3 Road, Richmond, BC V6Y 2B3",
            "carrier_name": "Cansure / SPG Canada (Lloyd's Underwriters)",
            "occupancy": "Medical Spa, Laser & Cosmetic Skin Care Clinic",
            "policy_term_start": "Jan 11, 2027",
            "policy_term_end": "Jan 11, 2028",
            "quotation_date": "Dec 18, 2026",
            "quote_or_policy_ref": "CS630092",
            "payment_summary": {
                "policy_premium": "$9,385",
                "underwriter_fee": "$250",
                "brokerage_fee": "$0",
                "total_annual_cost": "$9,635",
            },
            "coverage_sections": [
                {
                    "section_title": "SECTION 1 - PROPERTY AND BUSINESS INTERRUPTION COVERAGES",
                    "items": [
                        {
                            "coverage": "Contents of Every Description (Replacement Cost; 90% Co-Insurance)",
                            "limit": "$771,750",
                            "deductible": "$2,500",
                            "premium": "$3,466",
                        },
                        {
                            "coverage": "Enhanced Property Extension (CGE070.7) — Extra Expense",
                            "limit": "$50,000",
                            "deductible": "$2,500",
                            "premium": "Included",
                        },
                    ],
                },
                {
                    "section_title": "SECTION 4 - PROFESSIONAL LIABILITY COVERAGES (CONT.)",
                    "items": [
                        {
                            "coverage": "Section A - Medical Malpractice / E&O (Claims-Made, Retro Jan 11, 2024)",
                            "limit": "$2,000,000",
                            "deductible": "$1,000 SIR",
                            "premium": "$5,239",
                        },
                        {
                            "coverage": "Section I - Non Owned Automobile",
                            "limit": "$2,000,000",
                            "deductible": "$1,000 SIR",
                            "premium": "Included",
                        },
                    ],
                },
            ],
            "conditions": [
                "PLM008.1 Laser / IPL Mandatory Patch Test ($5,000 deductible).",
                "PLM010.1 Photographs Requirement Endorsement.",
                "PLM012.1 Batch Numbers Endorsement.",
            ],
            "notable_exclusions": [
                "Botox / Dermal Filler product liability excluded.",
                "PLM013.1 Cyber and Data Breach Exclusion.",
            ],
            "subjectivities": [
                "Written confirmation to bind prior to January 11, 2027.",
                "No active wildfire within 50 km or flood alert at binding.",
            ],
            "recommended_coverages": [
                "Cyber Liability — Cansure $50,000 add-on or standalone $1,000,000 option.",
                "General Business Interruption (Loss of Income) for fire/water perils.",
            ],
            "broker_review_flags": [
                {
                    "severity": "high",
                    "code": "INTERNAL_BROKER_ONLY_SENTINEL",
                    "message": "INTERNAL_FLAG_MUST_NEVER_PRINT_ON_PDF",
                }
            ],
        },
        reference_today=date(2026, 12, 21),
    )

    # --- 1. REVIEW DRAFT MODE ---
    draft_bytes = generate_proposal_pdf(
        proposal_data=proposal,
        agency_name="Ocean Falls Insurance Services Limited",
        broker_name="Kevin Day",
        broker_email="kevin@oceanfallsinsurance.com",
        mode="review_draft",
    )
    draft_doc = fitz.open(stream=draft_bytes, filetype="pdf")
    draft_pages = [normalize_extracted_text(p.get_text("text", sort=True)) for p in draft_doc]
    draft_full = "\n".join(draft_pages)
    draft_norm = re.sub(r"\s+", " ", draft_full)

    # Policy term end year intact & unclipped
    assert "Jan 11, 2027" in draft_norm
    assert "Jan 11, 2028" in draft_norm
    # Full section banners intact (no truncation)
    assert "SECTION 1 - PROPERTY AND BUSINESS INTERRUPTION COVERAGES" in draft_norm
    assert "SECTION 4 - PROFESSIONAL LIABILITY COVERAGES (CONT.)" in draft_norm
    # Roman numeral Section I preserved
    assert "Section I - Non Owned Automobile" in draft_norm
    # Canonical Named Insured identical across every page (no spacing drift)
    for page_txt in draft_pages:
        assert "Marjan DaVinci Laser & Cosmetics Inc." in re.sub(r"\s+", " ", page_txt)
        assert "MarjanDaVinci" not in page_txt
    # Review draft specifics: has draft badge, NO bind page, NO Initials box
    assert "DRAFT FOR REVIEW ONLY" in draft_norm
    assert "INSTRUCTIONS TO BIND COVERAGE" not in draft_norm.upper()
    assert "Initials" not in draft_norm
    # Zero leakage of commission, AI meta-commentary, or broker_review_flags
    assert "commission" not in draft_norm.lower()
    assert "supplied text" not in draft_norm.lower()
    assert "INTERNAL_FLAG_MUST_NEVER_PRINT_ON_PDF" not in draft_norm

    # --- 2. BIND-READY MODE ---
    bind_bytes = generate_proposal_pdf(
        proposal_data=proposal,
        agency_name="Ocean Falls Insurance Services Limited",
        broker_name="Kevin Day",
        broker_email="kevin@oceanfallsinsurance.com",
        mode="bind_ready",
    )
    bind_doc = fitz.open(stream=bind_bytes, filetype="pdf")
    bind_pages = [normalize_extracted_text(p.get_text("text", sort=True)) for p in bind_doc]
    bind_full = "\n".join(bind_pages)
    bind_norm = re.sub(r"\s+", " ", bind_full)

    assert "DRAFT FOR REVIEW ONLY" not in bind_norm
    assert "INSTRUCTIONS TO BIND COVERAGE" in bind_norm.upper()
    assert "Initials" in bind_norm
    assert "Jan 11, 2028" in bind_norm
    assert "Section I - Non Owned Automobile" in bind_norm
    assert "commission" not in bind_norm.lower()
    assert "supplied text" not in bind_norm.lower()
    assert "INTERNAL_FLAG_MUST_NEVER_PRINT_ON_PDF" not in bind_norm
    # Bind-ready PDF must have more pages than review_draft (because of bind/signature page)
    assert len(bind_pages) >= len(draft_pages) + 1
    # Verify AcroForm signature fields exist on the bind-ready PDF
    widget_names = [w.field_name for p in bind_doc for w in (p.widgets() or [])]
    assert "Signature_of_Applicant" in widget_names
    assert "Printed_Name" in widget_names


def test_preprocessor_preserves_roman_numerals_filters_flyers_and_digests_wordings():
    """Task 1 & 5: PyMuPDF extraction preserves Section I, skips marketing flyers, digests wordings."""
    pdf_bytes = _build_synthetic_quote_pdf()
    bundle = prepare_quote_extraction_bundle(pdf_bytes=pdf_bytes)

    assert bundle["page_count"] == 4
    # Page 1 (Declarations) included; Page 2 (Wildfire marketing flyer) skipped
    assert 1 in bundle["included_pages"]
    assert 2 not in bundle["included_pages"]
    # Roman numeral preserved
    assert "Section I - Non Owned Automobile" in bundle["declarations_text"]
    # Referenced form codes discovered
    codes = {d["code"] for d in bundle["form_codes"]}
    assert {"CGE070.7", "C20198.6", "BOILER.1", "PLM008.1", "PLM009.1", "PLM010.1", "PLM012.1"}.issubset(codes)
    # Targeted wording digest captured CGE070.7 Extra Expense & Subscription Form
    combined = f"{bundle['declarations_text']}\n{bundle['wording_digest']}"
    assert "Extra Expense: $50,000" in combined
    assert "Lloyd's" in combined
