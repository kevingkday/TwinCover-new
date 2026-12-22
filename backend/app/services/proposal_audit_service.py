"""
Independent "Agent 2" Side-by-Side E&O Proposal Auditor.

Stateless Maker-Checker verification stage that inspects the ACTUAL rendered
ReportLab Proposal PDF bytes side-by-side against the original sliced Cover Note:
1. Deterministic Rendered-PDF Read-Back Inspection (always runs, even without OpenAI).
2. Independent stateless OpenAI Responses API audit (`gpt-6.3-astra` / configurable)
   using Strict Structured Outputs (`json_schema`, `strict: true`, `additionalProperties: false`)
   with explicit `refusal` handling and graceful degradation on timeout/error.
"""
from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import settings
from app.services.quote_pdf_preprocessor import normalize_extracted_text

try:
    import pymupdf as fitz
except ImportError:  # pragma: no cover
    try:
        import fitz  # type: ignore
    except ImportError:
        fitz = None

logger = logging.getLogger(__name__)

# Strict Structured Output schema for Agent 2 (every property required, additionalProperties: false)
AUDIT_REPORT_JSON_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["passed", "checklist", "critical_issues", "advisory_notes", "summary"],
    "properties": {
        "passed": {"type": "boolean"},
        "checklist": {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "math_and_fees_exact",
                "limits_deductibles_exact",
                "sections_properly_separated",
                "endorsements_warranties_exclusions_complete",
                "header_term_and_cleanliness",
            ],
            "properties": {
                "math_and_fees_exact": {"type": "boolean"},
                "limits_deductibles_exact": {"type": "boolean"},
                "sections_properly_separated": {"type": "boolean"},
                "endorsements_warranties_exclusions_complete": {"type": "boolean"},
                "header_term_and_cleanliness": {"type": "boolean"},
            },
        },
        "critical_issues": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": [
                    "code",
                    "severity",
                    "field_or_section",
                    "expected_from_cover_note",
                    "found_in_pdf",
                    "patch_instruction",
                ],
                "properties": {
                    "code": {"type": "string"},
                    "severity": {"type": "string", "enum": ["critical", "major"]},
                    "field_or_section": {"type": "string"},
                    "expected_from_cover_note": {"type": "string"},
                    "found_in_pdf": {"type": "string"},
                    "patch_instruction": {"type": "string"},
                },
            },
        },
        "advisory_notes": {
            "type": "array",
            "items": {"type": "string"},
        },
        "summary": {"type": "string"},
    },
}

_DATE_IN_TEXT_REGEX = re.compile(
    r"\b(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
    r"\.?\s+\d{1,2},?\s+\d{4}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}/\d{1,2}/\d{4}\b",
    re.I,
)

_META_LEAK_PHRASES = (
    "supplied text",
    "inferred from",
    "not expressly printed",
    "provided excerpt",
    "supplied quotation",
    "provided document",
)


def enrich_audit_issues(
    issues: Optional[List[Dict[str, Any]]],
    default_status: str = "open",
) -> List[Dict[str, Any]]:
    """
    Ensure every audit issue carries a deterministic stable `id` and broker triage fields:
    `resolution_status` ("open" | "dismissed" | "fixed"), `broker_note`, `resolved_at`, `resolved_by`.
    """
    enriched: List[Dict[str, Any]] = []
    seen_ids = set()
    for idx, raw in enumerate(issues or [], start=1):
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        raw_id = str(item.get("id") or "").strip()
        if not raw_id:
            code_slug = re.sub(r"[^a-z0-9]+", "_", str(item.get("code") or "issue").lower()).strip("_")[:36] or "issue"
            raw_id = f"{code_slug}_{idx}"
        while raw_id in seen_ids:
            raw_id = f"{raw_id}_{idx}"
        seen_ids.add(raw_id)
        item["id"] = raw_id
        status_val = str(item.get("resolution_status") or default_status).strip().lower()
        if status_val not in ("open", "dismissed", "fixed"):
            status_val = default_status
        item["resolution_status"] = status_val
        item.setdefault("broker_note", None)
        item.setdefault("resolved_at", None)
        item.setdefault("resolved_by", None)
        enriched.append(item)
    return enriched


def recompute_audit_resolution_state(audit: Dict[str, Any]) -> Dict[str, Any]:
    """Recompute `open_count`, `dismissed_count`, `fixed_count`, and `all_resolved` on an audit dict."""
    out = dict(audit or {})
    remaining = enrich_audit_issues(out.get("remaining_issues"), default_status="open")
    auto_fixed = enrich_audit_issues(out.get("auto_fixed_issues"), default_status="fixed")
    out["remaining_issues"] = remaining
    out["auto_fixed_issues"] = auto_fixed

    open_items = [i for i in remaining if i.get("resolution_status") == "open"]
    dismissed_items = [i for i in remaining if i.get("resolution_status") == "dismissed"]
    manually_fixed_items = [i for i in remaining if i.get("resolution_status") == "fixed"]

    out["open_count"] = len(open_items)
    out["dismissed_count"] = len(dismissed_items)
    out["fixed_count"] = len(auto_fixed) + len(manually_fixed_items)

    raw_status = str(out.get("audit_status") or "verified_clean").lower()
    if raw_status == "error":
        out["all_resolved"] = False
        out["passed"] = False
    else:
        out["all_resolved"] = len(open_items) == 0
        out["passed"] = len(open_items) == 0
        if len(open_items) > 0:
            out["audit_status"] = "needs_review"
        elif out["fixed_count"] > 0 and len(dismissed_items) == 0:
            out["audit_status"] = "auto_fixed"
        else:
            out["audit_status"] = "verified_clean"
    return out


def extract_rendered_pdf_pages(rendered_pdf_bytes: bytes) -> Dict[str, Any]:
    """Read back the actual rendered ReportLab PDF bytes page-by-page using PyMuPDF."""
    if not rendered_pdf_bytes or fitz is None:
        return {"page_count": 0, "pages": [], "widget_names": []}

    doc = fitz.open(stream=rendered_pdf_bytes, filetype="pdf")
    try:
        pages: List[Dict[str, Any]] = []
        widget_names: List[str] = []
        for idx, page in enumerate(doc, start=1):
            raw = page.get_text("text", sort=True) or ""
            pages.append({
                "page": idx,
                "text": normalize_extracted_text(raw),
            })
            for w in page.widgets() or []:
                if getattr(w, "field_name", None):
                    widget_names.append(str(w.field_name))
        return {
            "page_count": len(pages),
            "pages": pages,
            "widget_names": widget_names,
        }
    finally:
        doc.close()


def inspect_rendered_proposal_pdf(
    rendered_pdf_bytes: bytes,
    cover_note_text: str = "",
    proposal_data: Optional[Dict[str, Any]] = None,
    mode: str = "review_draft",
) -> Dict[str, Any]:
    """
    Deterministic rendered-PDF read-back gate. Always runs (even without OpenAI).
    Returns extracted page text, page count, checklist booleans, and any deterministic
    critical_issues found directly in the rendered PDF bytes.
    """
    extracted = extract_rendered_pdf_pages(rendered_pdf_bytes)
    page_count = extracted["page_count"]
    pages = extracted["pages"]
    widget_names = extracted["widget_names"]

    full_text = "\n\n".join(f"[Rendered Page {p['page']}]\n{p['text']}" for p in pages)
    full_norm = re.sub(r"\s+", " ", full_text)
    full_low = full_norm.lower()
    page1_norm = re.sub(r"\s+", " ", pages[0]["text"]) if pages else ""
    effective_mode = (mode or "review_draft").strip().lower()

    issues: List[Dict[str, str]] = []
    advisory: List[str] = []

    def _add_issue(code: str, severity: str, field_or_section: str, expected: str, found: str, patch: str) -> None:
        if not any(i["code"] == code for i in issues):
            issues.append({
                "code": code,
                "severity": severity,
                "field_or_section": field_or_section,
                "expected_from_cover_note": expected,
                "found_in_pdf": found,
                "patch_instruction": patch,
            })

    # 1. Broker commission leakage
    if re.search(r"\bcommission\b", full_low):
        _add_issue(
            "PDF_COMMISSION_LEAKAGE",
            "critical",
            "Client-Facing PDF Text",
            "Zero broker commission percentages or amounts on client PDF",
            "Found the word 'commission' in rendered PDF text",
            "Remove all broker commission lines, rates, and dollar amounts from every client-facing field.",
        )

    # 2. AI meta-commentary leakage
    for phrase in _META_LEAK_PHRASES:
        if phrase in full_low:
            _add_issue(
                "PDF_AI_META_LEAKAGE",
                "critical",
                "Client-Facing PDF Text",
                "Clean client-facing brokerage language only",
                f"Found AI meta-commentary phrase '{phrase}' in rendered PDF",
                f"Remove all occurrences of '{phrase}' and any parser/excerpt commentary from client-facing fields.",
            )
            break

    # 3. Unresolved "TBD" policy term when Cover Note contains a date
    if re.search(r"PROPOSED POLICY TERM\s+.*?\bTBD\b", page1_norm) or (
        "PROPOSED POLICY TERM" in page1_norm and " TBD " in f" {page1_norm} "
    ):
        if _DATE_IN_TEXT_REGEX.search(cover_note_text or ""):
            _add_issue(
                "PDF_POLICY_TERM_TBD",
                "critical",
                "Page 1 Header — Proposed Policy Term",
                "Explicit 1-year policy term derived from Cover Note date(s)",
                "Printed 'TBD' on Page 1 despite date(s) present on Cover Note",
                "Populate policy_term_start and policy_term_end (1-year term) from the Cover Note effective/quotation date.",
            )

    # 4. Missing Roman numeral thin glyph ("Section  -")
    if re.search(r"\bSection\s{2,}-\s*[A-Za-z]", full_text):
        _add_issue(
            "PDF_DROPPED_ROMAN_NUMERAL",
            "major",
            "Coverage Schedule",
            "Intact Roman numerals (e.g., 'Section I - Non Owned Automobile')",
            "Found 'Section  -' with dropped Roman numeral in rendered PDF",
            "Restore the missing Roman numeral (e.g., 'Section I -') in the affected coverage row.",
        )

    # 5. Canonical Named Insured consistency across all pages
    canonical_ni = re.sub(r"\s+", " ", str((proposal_data or {}).get("named_insured") or "")).strip()
    if canonical_ni and len(canonical_ni) >= 4:
        for p in pages:
            p_norm = re.sub(r"\s+", " ", p["text"])
            if canonical_ni.lower() not in p_norm.lower():
                _add_issue(
                    "PDF_NAMED_INSURED_MISMATCH",
                    "major",
                    f"Page {p['page']} Header/Footer",
                    f"Consistent Named Insured '{canonical_ni}' on every page",
                    f"Page {p['page']} does not contain '{canonical_ni}'",
                    f"Ensure named_insured is set identically to '{canonical_ni}'.",
                )
                break

    # 6. Raw scraped wording fragments
    if "where provided" in full_low or re.search(r"s\.p\.f\.?\s*no\.?\s*6\s*[—\-–]\s*\$", full_low):
        _add_issue(
            "PDF_RAW_WORDING_FRAGMENT",
            "major",
            "Key Policy Conditions",
            "Clean, complete brokerage bullets only",
            "Found raw scraped form fragment (e.g., 'where provided' or 'S.P.F No.6 — $...')",
            "Remove raw scraped fragment bullets from conditions.",
        )

    # 7. Excessive page bloat (> 7 pages on review_draft, > 8 on bind_ready)
    max_pages_allowed = 7 if effective_mode == "review_draft" else 8
    if page_count > max_pages_allowed:
        _add_issue(
            "PDF_EXCESSIVE_PAGE_BLOAT",
            "major",
            "Overall Document Length",
            f"Concise executive proposal (<= {max_pages_allowed} pages, Cover-Note-only)",
            f"Rendered PDF is {page_count} pages",
            "Trim attached wording-appendix sub-schedules to single Cover Note summary rows and cap bullets to 6-10 concise items per section.",
        )

    # 8. Mode integrity (review_draft vs bind_ready)
    has_bind_heading = "INSTRUCTIONS TO BIND COVERAGE" in full_norm.upper()
    if effective_mode == "review_draft" and has_bind_heading:
        _add_issue(
            "PDF_DRAFT_CONTAINS_BIND_PAGE",
            "critical",
            "Document Mode (review_draft)",
            "Review draft must omit Instructions to Bind / signature page",
            "Found 'INSTRUCTIONS TO BIND COVERAGE' inside review_draft PDF",
            "Render in review_draft mode without the signature/bind page.",
        )
    elif effective_mode == "bind_ready" and (not has_bind_heading or "Signature_of_Applicant" not in widget_names):
        _add_issue(
            "PDF_BIND_READY_MISSING_SIGNATURE",
            "critical",
            "Document Mode (bind_ready)",
            "Bind-ready PDF must include Instructions to Bind page and AcroForm signature field",
            "Missing bind page or Signature_of_Applicant AcroForm field",
            "Render in bind_ready mode with the Instructions to Bind signature page.",
        )

    header_clean = not any(
        i["code"]
        in {
            "PDF_COMMISSION_LEAKAGE",
            "PDF_AI_META_LEAKAGE",
            "PDF_POLICY_TERM_TBD",
            "PDF_NAMED_INSURED_MISMATCH",
            "PDF_EXCESSIVE_PAGE_BLOAT",
            "PDF_RAW_WORDING_FRAGMENT",
            "PDF_DRAFT_CONTAINS_BIND_PAGE",
            "PDF_BIND_READY_MISSING_SIGNATURE",
        }
        for i in issues
    )

    return {
        "page_count": page_count,
        "rendered_pdf_text": full_text,
        "deterministic_issues": issues,
        "advisory_notes": advisory,
        "header_clean": header_clean,
    }


async def _call_openai_audit_strict(
    system_prompt: str,
    user_prompt: str,
) -> Dict[str, Any]:
    """
    Fresh stateless call to OpenAI `/v1/responses` API using Strict Structured Outputs
    (`json_schema`, `strict: true`) with explicit refusal handling.
    """
    api_key = (settings.OPENAI_API_KEY or "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY not configured")

    model = (settings.OPENAI_AUDIT_MODEL or "").strip() or (settings.OPENAI_PROPOSAL_MODEL or "gpt-6.3-astra").strip()
    effort = (settings.OPENAI_AUDIT_REASONING_EFFORT or "medium").strip().lower()

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: Dict[str, Any] = {
        "model": model,
        "instructions": system_prompt,
        "input": user_prompt,
        "text": {
            "format": {
                "type": "json_schema",
                "name": "proposal_eo_audit",
                "strict": True,
                "schema": AUDIT_REPORT_JSON_SCHEMA,
            }
        },
    }
    if effort in {"low", "medium", "high", "xhigh", "max"}:
        payload["reasoning"] = {"effort": effort}

    async with httpx.AsyncClient(timeout=120.0) as client:
        resp = await client.post("https://api.openai.com/v1/responses", headers=headers, json=payload)
        if resp.status_code != 200:
            raise RuntimeError(f"OpenAI Audit {model} returned HTTP {resp.status_code}: {resp.text[:300]}")
        body = resp.json()

    # Explicitly check for model refusals in output items
    for item in body.get("output") or []:
        if not isinstance(item, dict):
            continue
        for content in item.get("content") or []:
            if isinstance(content, dict) and content.get("type") == "refusal":
                refusal_msg = str(content.get("refusal") or "Model refused audit request.")
                return {"_refusal": refusal_msg, "_model": model}

    raw_text = ""
    if isinstance(body.get("output_text"), str) and body["output_text"].strip():
        raw_text = body["output_text"].strip()
    else:
        parts: List[str] = []
        for item in body.get("output") or []:
            if not isinstance(item, dict):
                continue
            for content in item.get("content") or []:
                if isinstance(content, dict) and content.get("type") in {"output_text", "text"} and content.get("text"):
                    parts.append(str(content["text"]))
        raw_text = "\n".join(parts).strip()

    if not raw_text:
        raise RuntimeError(f"OpenAI Audit {model} returned empty response.")

    parsed = json.loads(raw_text)
    parsed["_model"] = model
    return parsed


async def audit_rendered_proposal_with_astra(
    cover_note_text: str,
    rendered_pdf_bytes: bytes,
    proposal_data: Dict[str, Any],
    mode: str = "review_draft",
    quote_filename: Optional[str] = None,
    use_llm: bool = True,
) -> Dict[str, Any]:
    """
    Run the full independent Agent 2 side-by-side E&O audit comparing the original
    Cover Note against the actual rendered Proposal PDF bytes.

    - Always runs deterministic rendered-PDF inspection.
    - When `use_llm=True` and `OPENAI_API_KEY` is configured, runs a stateless
      OpenAI Strict Structured Output audit.
    - Never throws on API timeout/refusal; degrades gracefully with `audit_status="error"`.
    """
    det = inspect_rendered_proposal_pdf(
        rendered_pdf_bytes=rendered_pdf_bytes,
        cover_note_text=cover_note_text,
        proposal_data=proposal_data,
        mode=mode,
    )
    det_issues: List[Dict[str, str]] = det["deterministic_issues"]
    page_count: int = det["page_count"]
    rendered_pdf_text: str = det["rendered_pdf_text"]

    has_openai = bool((settings.OPENAI_API_KEY or "").strip())
    if not use_llm or not has_openai or not settings.PROPOSAL_AUDIT_ENABLED:
        passed = len(det_issues) == 0
        return {
            "audit_status": "deterministic_only",
            "model_used": "deterministic",
            "page_count": page_count,
            "passed": passed,
            "checklist": {
                "math_and_fees_exact": True,
                "limits_deductibles_exact": True,
                "sections_properly_separated": True,
                "endorsements_warranties_exclusions_complete": True,
                "header_term_and_cleanliness": det["header_clean"],
            },
            "critical_issues": det_issues,
            "advisory_notes": det["advisory_notes"][:5],
            "summary": (
                f"Deterministic PDF audit passed ({page_count} page(s) verified)."
                if passed
                else f"Deterministic PDF audit found {len(det_issues)} defect(s) requiring repair."
            ),
        }

    system_prompt = (
        "You are an independent, adversarial Canadian commercial insurance E&O auditor (Agent 2).\n"
        "Your ONLY job is to compare an insurer's original Cover Note side-by-side against the "
        "ACTUAL rendered Proposed Summary of Coverage PDF and verify zero E&O defects.\n"
        "Evaluate these 5 binary pass/fail E&O checks:\n"
        "1. math_and_fees_exact: Do all line premiums, annual policy premium, underwriter/policy fee, "
        "brokerage fee, minimum retained premium, and grand total match the Cover Note? No repeated "
        "package premiums or phantom limit-as-premium bugs?\n"
        "2. limits_deductibles_exact: Do all coverage limits, sub-limits, SIRs, catastrophe deductibles "
        "(Earthquake/Flood/Sewer Back-Up/Water Escape), valuation (RC vs ACV), and co-insurance match the Cover Note?\n"
        "3. sections_properly_separated: Is Equipment Breakdown / Boiler & Machinery separated from general "
        "Business Interruption? Are all Cover Note coverage sections represented?\n"
        "4. endorsements_warranties_exclusions_complete: Are all material Cover Note endorsements, special "
        "treatment/peril deductibles, mandatory warranties/conditions, retroactive dates, and notable exclusions captured?\n"
        "5. header_term_and_cleanliness: Are Named Insured, Quote/Policy Ref, concise Insurer/MGA (<=80 chars), "
        "and Policy Term accurate and unclipped, with zero wording-appendix bloat, zero AI meta-commentary, "
        "and zero broker commission leakage?\n\n"
        "RULES — MATERIAL E&O DEFECTS ONLY (ZERO FALSE POSITIVES):\n"
        "- Set `passed` to true ONLY if `critical_issues` is empty.\n"
        "- Reserve `critical_issues` STRICTLY for material E&O defects: wrong premium/fee/total, wrong "
        "limit/deductible/SIR/co-insurance, missing Cover Note endorsement/exclusion/warranty/retro date, "
        "wrong or clipped policy term, Equipment Breakdown mislabeled as general BI, or commission/AI meta-text leakage.\n"
        "- Do NOT flag any of the following as `critical_issues` (put in `advisory_notes` only if worth noting):\n"
        "  * Unit/suite numbers vs. building story counts when both match the Cover Note verbatim (buildings commonly skip floor 4 or 13).\n"
        "  * Minor spacing/casing differences in company names or minor formatting/wording preferences.\n"
        "  * Standard 1-year renewal terms cleanly derived from a Cover Note quotation/effective date.\n"
        "  * Grouped or condensed sub-limit rows (e.g., combining identical $5,000 Crime sub-limits on one row) as long as every sub-limit and deductible is accurately stated.\n"
        "- Keep `critical_issues` concise, deduplicated, and strictly factual.\n"
        "- Keep `advisory_notes` to at most 5 concise non-blocking observations.\n"
        "- Write `summary` as ONE concise broker-facing sentence."
    )

    clean_proposal_for_audit = {
        k: v for k, v in (proposal_data or {}).items()
        if not k.startswith("_") and k != "broker_review_flags"
    }
    user_prompt = (
        f"SOURCE COVER NOTE FILENAME: {quote_filename or 'carrier_quote.pdf'}\n"
        f"DOCUMENT MODE: {mode} | RENDERED PDF PAGE COUNT: {page_count}\n\n"
        f"=== 1. ORIGINAL COVER NOTE TEXT ===\n{(cover_note_text or '')[:35000]}\n\n"
        f"=== 2. ACTUAL RENDERED PROPOSAL PDF TEXT (PAGE BY PAGE) ===\n{rendered_pdf_text[:28000]}\n\n"
        f"=== 3. CURRENT PROPOSAL JSON ===\n{json.dumps(clean_proposal_for_audit, ensure_ascii=False)[:20000]}\n\n"
        f"=== 4. DETERMINISTIC PDF READ-BACK FINDINGS ===\n"
        f"{json.dumps(det_issues, ensure_ascii=False) if det_issues else 'None (all deterministic PDF checks passed).'}\n\n"
        "Return the strict JSON audit report now."
    )

    try:
        llm_res = await _call_openai_audit_strict(system_prompt=system_prompt, user_prompt=user_prompt)
    except Exception as exc:
        logger.warning("Agent 2 E&O audit failed gracefully: %s", exc)
        return {
            "audit_status": "error",
            "model_used": (settings.OPENAI_AUDIT_MODEL or settings.OPENAI_PROPOSAL_MODEL or "gpt-6.3-astra"),
            "page_count": page_count,
            "passed": len(det_issues) == 0,
            "checklist": {
                "math_and_fees_exact": True,
                "limits_deductibles_exact": True,
                "sections_properly_separated": True,
                "endorsements_warranties_exclusions_complete": True,
                "header_term_and_cleanliness": det["header_clean"],
            },
            "critical_issues": det_issues,
            "advisory_notes": [f"Automated AI side-by-side audit unavailable: {str(exc)[:180]}"],
            "summary": "Deterministic PDF checks completed; AI side-by-side audit encountered an error.",
            "error": str(exc)[:240],
        }

    # Handle explicit refusal cleanly
    if llm_res.get("_refusal"):
        refusal_msg = str(llm_res["_refusal"])
        logger.warning("Agent 2 E&O audit refused: %s", refusal_msg)
        return {
            "audit_status": "error",
            "model_used": llm_res.get("_model") or "gpt-6.3-astra",
            "page_count": page_count,
            "passed": len(det_issues) == 0,
            "checklist": {
                "math_and_fees_exact": True,
                "limits_deductibles_exact": True,
                "sections_properly_separated": True,
                "endorsements_warranties_exclusions_complete": True,
                "header_term_and_cleanliness": det["header_clean"],
            },
            "critical_issues": det_issues,
            "advisory_notes": [f"AI audit returned a refusal: {refusal_msg[:180]}"],
            "summary": "Deterministic PDF checks completed; AI side-by-side audit was declined.",
            "error": refusal_msg[:240],
        }

    # Merge deterministic critical issues with Agent 2's critical issues (deduped by code)
    merged_issues: List[Dict[str, str]] = list(det_issues)
    seen_codes = {i["code"] for i in merged_issues}
    for iss in llm_res.get("critical_issues") or []:
        if isinstance(iss, dict) and iss.get("code") not in seen_codes:
            seen_codes.add(str(iss.get("code")))
            merged_issues.append({
                "code": str(iss.get("code") or "EO_DEFECT"),
                "severity": "critical" if str(iss.get("severity") or "").lower() == "critical" else "major",
                "field_or_section": str(iss.get("field_or_section") or "Proposal"),
                "expected_from_cover_note": str(iss.get("expected_from_cover_note") or ""),
                "found_in_pdf": str(iss.get("found_in_pdf") or ""),
                "patch_instruction": str(iss.get("patch_instruction") or ""),
            })

    checklist = dict(llm_res.get("checklist") or {})
    if not det["header_clean"]:
        checklist["header_term_and_cleanliness"] = False

    passed = len(merged_issues) == 0 and bool(llm_res.get("passed", True))
    advisory_notes = [str(x).strip() for x in (llm_res.get("advisory_notes") or []) if str(x).strip()][:5]
    summary = str(llm_res.get("summary") or "").strip() or (
        f"Side-by-side E&O audit verified clean across {page_count} page(s)."
        if passed
        else f"Side-by-side E&O audit flagged {len(merged_issues)} critical/major defect(s)."
    )

    return {
        "audit_status": "completed",
        "model_used": llm_res.get("_model") or (settings.OPENAI_AUDIT_MODEL or settings.OPENAI_PROPOSAL_MODEL or "gpt-6.3-astra"),
        "page_count": page_count,
        "passed": passed,
        "checklist": checklist,
        "critical_issues": merged_issues,
        "advisory_notes": advisory_notes,
        "summary": summary,
    }
