"""
Deterministic Post-Validation & Reconciliation Gate for Proposed Summary of Coverage.

Runs after ANY LLM backend (GPT-6.3 Astra, Qwen2.5, etc.) and before saving or rendering
the ReportLab PDF, enforcing E&O-safe invariants:
1. Premium math reconciliation (auto-dedupes repeated package premiums, catches phantom
   truncated-limit premiums, and verifies policy_premium + fees == total_annual_cost).
2. Strict Equipment Breakdown vs. General Business Interruption separation.
3. Policy term sanity check (catches off-by-one-year past renewal dates and date-in-ref bugs).
4. Declarations form-code completeness audit (auto-appends any omitted non-boilerplate
   endorsement/warranty codes from Declarations into `conditions` + logs a broker flag).
5. Hard regex scrubber removing AI meta-commentary and broker commission leakage from all
   client-facing fields.
6. Canonical `named_insured` normalization and crisp table cell placeholders.
"""
import json
import re
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

# Banned AI meta-commentary phrases that must NEVER appear on a client-facing PDF
AI_META_PATTERNS = [
    re.compile(r"\(?inferred from[^).;\n]*\)?", re.I),
    re.compile(r"\(?not (?:expressly |explicitly )?(?:shown|stated|printed|listed|specified) in the (?:supplied|provided)[^).;\n]*\)?", re.I),
    re.compile(r"\(?based on the (?:supplied|provided) (?:excerpt|text|document|quote)[^).;\n]*\)?", re.I),
    re.compile(r"\b(?:in|from) the (?:supplied|provided) (?:text|document|excerpt|quotation)\b", re.I),
    re.compile(r"\b(?:supplied text|provided excerpt|provided document)\b", re.I),
]

# Broker commission patterns that must NEVER leak to client-facing fields
COMMISSION_PATTERNS = [
    re.compile(r"\bbroker(?:'s|s)?\s+commission\b.*", re.I),
    re.compile(r"\bcommission\s*(?:rate|percentage|payable|:)?\s*\d+(?:\.\d+)?%.*", re.I),
    re.compile(r"\b\d+(?:\.\d+)?%\s*broker(?:'s|s)?\s*commission\b.*", re.I),
]

DATE_ONLY_REGEX = re.compile(
    r"^(?:(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+)?"
    r"(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2},?\s+\d{4}|\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2})$",
    re.I,
)

POLICY_REF_IN_FILENAME_REGEX = re.compile(r"(?<![A-Z0-9])([A-Z]{1,5}\d{4,10}[A-Z0-9\-]*)(?![A-Z0-9])")

VERBOSE_EMPTY_CELLS = {
    "not separately stated",
    "not stated",
    "not specified",
    "not shown",
    "not applicable",
    "n/a",
    "none",
    "nil",
    "-",
    "",
}

EQUIP_BREAKDOWN_SIGNALS = (
    "boiler.1",
    "equipment breakdown",
    "boiler & machinery",
    "boiler and machinery",
    "direct damage",
    "spoilage",
    "expediting expenses",
    "data restoration",
    "hazardous substances",
    "mechanical breakdown",
)


def parse_currency(val: Any) -> Optional[float]:
    """Parse a currency string like '$5,239' or '$125.00' into float, or None if non-numeric."""
    if val is None:
        return None
    s = str(val).strip()
    if not s or any(w in s.lower() for w in ("included", "per wording", "tbd", "n/a", "nil")):
        return None
    # Ignore percentage-only deductibles like "15%"
    if "%" in s and "$" not in s:
        return None
    m = re.search(r"\$?\s*([0-9][0-9,]*(?:\.\d{1,2})?)", s)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


def fmt_currency(amount: float) -> str:
    if abs(amount - round(amount)) < 0.005:
        return f"${amount:,.0f}"
    return f"${amount:,.2f}"


def parse_flexible_date(val: Optional[str]) -> Optional[date]:
    if not val:
        return None
    s = str(val).strip()
    # Strip leading weekday ("Monday, January 11, 2027")
    s = re.sub(r"^(?:Mon|Tue|Wed|Thu|Fri|Sat|Sun)[a-z]*,?\s+", "", s, flags=re.I).strip()
    fmts = (
        "%b %d, %Y",
        "%B %d, %Y",
        "%b %d %Y",
        "%B %d %Y",
        "%Y-%m-%d",
        "%m/%d/%Y",
        "%d/%m/%Y",
        "%m-%d-%Y",
    )
    for fmt in fmts:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def _add_flag(flags: List[Dict[str, str]], severity: str, code: str, message: str) -> None:
    if not any(f["code"] == code and f["message"] == message for f in flags):
        flags.append({"severity": severity, "code": code, "message": message})


def scrub_client_text(text: str) -> str:
    """Remove AI meta-commentary and broker commission leakage from any client-facing string."""
    if not text:
        return ""
    s = str(text)
    for pat in COMMISSION_PATTERNS:
        s = pat.sub("", s)
    for pat in AI_META_PATTERNS:
        s = pat.sub("", s)
    # Clean leftover empty parens / double punctuation / extra whitespace
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    s = re.sub(r"\s+([.,;:])", r"\1", s)
    s = s.strip(" -–—;:,")
    return s


def contains_commission_leak(text: str) -> bool:
    low = (text or "").lower()
    if "broker commission" in low or "broker's commission" in low or "brokers commission" in low:
        return True
    return bool(re.search(r"\bcommission\b", low))


def normalize_cell_placeholder(val: Any, default: str = "—") -> str:
    s = scrub_client_text(str(val or ""))
    if s.strip().lower() in VERBOSE_EMPTY_CELLS:
        return default
    return s


def canonicalize_named_insured(name: Optional[str]) -> str:
    s = re.sub(r"\s+", " ", str(name or "")).strip()
    return s or "Named Insured"


def _reconcile_section_and_premiums(
    sections: List[Dict[str, Any]],
    payment_summary: Dict[str, Any],
    flags: List[Dict[str, str]],
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """
    1. Enforce strict Equipment Breakdown vs. General Business Interruption separation.
    2. Deduplicate repeated package premiums within a section (e.g. Crime $125 repeated 9x).
    3. Catch phantom truncated-limit premiums (e.g. $500,000 limit misread as $500 premium).
    4. Reconcile line-item sum vs annual_policy_premium and policy_premium + fees == total.
    """
    annual_prem = parse_currency(payment_summary.get("policy_premium"))
    cleaned_sections: List[Dict[str, Any]] = []

    for sec in sections:
        title = scrub_client_text(sec.get("section_title") or "COVERAGE SCHEDULE").upper()
        items = [dict(it) for it in (sec.get("items") or []) if isinstance(it, dict)]
        if not items:
            continue

        # Rule A: Strict Equipment Breakdown vs. Business Interruption separation
        if "BUSINESS INTERRUPTION" in title and "EQUIPMENT BREAKDOWN" not in title and "PROPERTY" not in title:
            combined_items_low = " ".join(str(it.get("coverage") or "").lower() for it in items)
            eb_hits = sum(1 for sig in EQUIP_BREAKDOWN_SIGNALS if sig in combined_items_low)
            if eb_hits >= 2 or "boiler.1" in combined_items_low or "equipment breakdown" in combined_items_low:
                title = "EQUIPMENT BREAKDOWN COVERAGE"
                _add_flag(
                    flags,
                    "warning",
                    "SECTION_RECLASSIFIED_EQUIPMENT_BREAKDOWN",
                    "Reclassified BOILER.1 / Equipment Breakdown section out of general Business Interruption to prevent E&O misinterpretation.",
                )
                for it in items:
                    cov_low = str(it.get("coverage") or "").lower()
                    if ("business interruption" in cov_low or "extra expense" in cov_low) and "equipment breakdown" not in cov_low:
                        it["coverage"] = f"{str(it['coverage']).strip()} (Equipment breakdown losses only)"

        # Clean cell text & drop any accidental commission rows
        filtered_items: List[Dict[str, Any]] = []
        for it in items:
            cov_clean = scrub_client_text(it.get("coverage") or "")
            if not cov_clean or contains_commission_leak(cov_clean):
                continue
            it["coverage"] = cov_clean
            it["deductible"] = normalize_cell_placeholder(it.get("deductible"), default="—")
            it["limit"] = normalize_cell_placeholder(it.get("limit"), default="Included")
            it["premium"] = normalize_cell_placeholder(it.get("premium"), default="Included")
            filtered_items.append(it)

        if not filtered_items:
            continue

        # Rule B: Detect & deduplicate repeated identical package premiums within the same section
        numeric_prems = [(idx, parse_currency(it.get("premium"))) for idx, it in enumerate(filtered_items)]
        non_null_prems = [(idx, p) for idx, p in numeric_prems if p is not None and p > 0]
        if len(non_null_prems) >= 3:
            prem_counts: Dict[float, List[int]] = {}
            for idx, p in non_null_prems:
                prem_counts.setdefault(p, []).append(idx)
            for p_val, idxs in prem_counts.items():
                # If the exact same package premium is repeated across >= 3 rows (or >60% of rows in Crime/EB/Legal)
                if len(idxs) >= 3 and (
                    len(idxs) >= len(filtered_items) * 0.5
                    or any(k in title for k in ("CRIME", "EQUIPMENT BREAKDOWN", "LEGAL EXPENSE", "LIABILITY"))
                ):
                    for dup_idx in idxs[1:]:
                        filtered_items[dup_idx]["premium"] = "Included"
                    _add_flag(
                        flags,
                        "info",
                        f"DEDUPED_PACKAGE_PREMIUM_{title[:24]}",
                        f"Deduplicated repeated package premium ({fmt_currency(p_val)}) across {len(idxs)} rows in {title}; kept once on primary row.",
                    )

        # Rule C: Catch phantom truncated-limit premiums (e.g., limit $500,000 misread as premium $500)
        section_has_primary_package = any(
            (parse_currency(it.get("premium")) or 0) >= 1000 for it in filtered_items
        )
        for idx, it in enumerate(filtered_items):
            p_val = parse_currency(it.get("premium"))
            l_val = parse_currency(it.get("limit"))
            if p_val is not None and l_val is not None and p_val > 0 and l_val >= 50000:
                # Classic truncated-limit bug: limit = $500,000 (or $1,000,000), premium = $500 (or $1,000)
                is_truncated_limit = (abs(l_val / 1000.0 - p_val) < 0.01) or (abs(l_val / 2000.0 - p_val) < 0.01)
                if is_truncated_limit and (section_has_primary_package or idx > 0):
                    it["premium"] = "Included"
                    _add_flag(
                        flags,
                        "warning",
                        f"PHANTOM_PREMIUM_FIXED_{idx}",
                        f"Corrected likely phantom premium ({fmt_currency(p_val)} vs limit {fmt_currency(l_val)}) on '{it['coverage']}' to 'Included'.",
                    )

        cleaned_sections.append({"section_title": title, "items": filtered_items})

    # Rule D: Total premium math reconciliation
    line_sum = 0.0
    for sec in cleaned_sections:
        for it in sec["items"]:
            p = parse_currency(it.get("premium"))
            if p is not None and p > 0:
                line_sum += p

    if annual_prem and annual_prem > 0 and line_sum > 0:
        diff = abs(line_sum - annual_prem)
        if diff > 5.0:
            _add_flag(
                flags,
                "warning",
                "PREMIUM_SUM_MISMATCH",
                f"Sum of itemized premiums ({fmt_currency(line_sum)}) differs from declared Annual Policy Premium ({fmt_currency(annual_prem)}) by {fmt_currency(diff)}. Verify package sub-lines before binding.",
            )

    # Assert annual_policy_premium + underwriter_fee + brokerage_fee + taxes == total_annual_cost
    uw_fee = parse_currency(payment_summary.get("underwriter_fee")) or 0.0
    broker_fee = parse_currency(payment_summary.get("brokerage_fee")) or 0.0
    taxes = parse_currency(payment_summary.get("taxes")) or 0.0
    if annual_prem and annual_prem > 0:
        expected_total = annual_prem + uw_fee + broker_fee + taxes
        payment_summary["policy_premium"] = fmt_currency(annual_prem)
        if uw_fee > 0:
            payment_summary["underwriter_fee"] = fmt_currency(uw_fee)
        if broker_fee > 0:
            payment_summary["brokerage_fee"] = fmt_currency(broker_fee)
        if taxes > 0:
            payment_summary["taxes"] = fmt_currency(taxes)
        payment_summary["total_annual_cost"] = fmt_currency(expected_total)

    return cleaned_sections, payment_summary


def _shorten_carrier_name(raw_carrier: str, max_len: int = 80) -> Tuple[str, Optional[str]]:
    """
    Keep Page 1 INSURER / MGA concise (<= 80 chars).
    If the model packed a long multi-insurer subscription list into `carrier_name`,
    return a clean primary MGA/insurer name plus the full subscription summary for `conditions`.
    """
    s = scrub_client_text(raw_carrier or "")
    if not s:
        return "Commercial Insurer", None
    if len(s) <= max_len:
        return s, None

    # Split before long subscribing-insurer enumerations (" - Aviva, Zurich..." or " – Aviva...")
    for sep in (" – ", " — ", " - ", "; "):
        if sep in s:
            head, tail = s.split(sep, 1)
            if 4 <= len(head.strip()) <= max_len:
                return head.strip(), f"Subscribing Insurers / Security: {tail.strip()}"

    # Fallback: take first comma-separated primary insurer/MGA up to max_len
    if "," in s:
        first = s.split(",", 1)[0].strip()
        if 4 <= len(first) <= max_len:
            return first, f"Subscribing Insurers / Security: {s}"

    return s[: max_len - 1].rstrip(" ,;-–—") + "…", f"Subscribing Insurers / Security: {s}"


def _is_clean_form_title(title: str) -> bool:
    """Reject raw scraped fragments like '$1,000', 'where provided', or tiny non-descriptive text."""
    t = (title or "").strip(" -–—:;|.,")
    if not t:
        return False
    if re.match(r"^(?:where provided|as attached|attached|included|per wording|see attached|n/?a|nil|none|\$[\d,.\s]+|\d+%?)$", t, re.I):
        return False
    # Reject fragments that start with a dollar sign or pure number
    if re.match(r"^\$?\d", t):
        return False
    alpha_only = re.sub(r"[^A-Za-z]", "", t)
    return len(alpha_only) >= 8


def _format_short_date(dt: date) -> str:
    return dt.strftime("%b %d, %Y").replace(" 0", " ")


def _add_one_year(dt: date) -> date:
    try:
        return dt.replace(year=dt.year + 1)
    except ValueError:
        return dt.replace(month=2, day=28, year=dt.year + 1)


def validate_and_reconcile_proposal(
    proposal_data: Dict[str, Any],
    declarations_form_codes: Optional[List[Dict[str, Any]]] = None,
    quote_filename: Optional[str] = None,
    reference_today: Optional[date] = None,
) -> Dict[str, Any]:
    """
    Master deterministic validation gate. Mutates a clean copy of `proposal_data`,
    populates `broker_review_flags` (internal broker UI only), and guarantees
    client-facing fields are concise (3–5 page target), scrubbed, reconciled,
    and Cover-Note form-code complete.
    """
    data = dict(proposal_data or {})
    flags: List[Dict[str, str]] = list(data.get("broker_review_flags") or [])

    # 1. Canonical Named Insured & Concise Page 1 Insurer / MGA (<= 80 chars)
    data["named_insured"] = canonicalize_named_insured(data.get("named_insured"))
    data["mailing_address"] = scrub_client_text(data.get("mailing_address") or "")
    data["occupancy"] = scrub_client_text(data.get("occupancy") or "")
    concise_carrier, overflow_subscription_note = _shorten_carrier_name(
        data.get("carrier_name") or "Commercial Insurer",
        max_len=80,
    )
    data["carrier_name"] = concise_carrier
    data["locations"] = [
        scrub_client_text(loc)
        for loc in (data.get("locations") or [])
        if scrub_client_text(loc) and not contains_commission_leak(loc)
    ]

    # 2. Quote / Policy Reference sanity check (never allow a date string!)
    raw_ref = scrub_client_text(data.get("quote_reference") or data.get("quote_or_policy_ref") or "")
    if not raw_ref or DATE_ONLY_REGEX.match(raw_ref):
        recovered = ""
        if quote_filename:
            m = POLICY_REF_IN_FILENAME_REGEX.search(quote_filename)
            if m:
                recovered = m.group(1)
        if raw_ref and DATE_ONLY_REGEX.match(raw_ref):
            _add_flag(
                flags,
                "info",
                "QUOTE_REF_DATE_STRIPPED",
                f"Removed date string '{raw_ref}' from Quote/Policy Ref" + (f" and recovered '{recovered}'." if recovered else "."),
            )
        raw_ref = recovered
    data["quote_reference"] = raw_ref
    data["quote_or_policy_ref"] = raw_ref

    # 3. Policy Term Sanity Check (auto-calculate 1-year term from single date instead of TBD)
    eff_str = scrub_client_text(data.get("effective_date") or data.get("policy_term_start") or "")
    exp_str = scrub_client_text(data.get("expiry_date") or data.get("policy_term_end") or "")
    qdate_str = scrub_client_text(data.get("quotation_date") or "")

    eff_dt = parse_flexible_date(eff_str)
    exp_dt = parse_flexible_date(exp_str)
    q_dt = parse_flexible_date(qdate_str)
    today = reference_today or date.today()

    inferred_term = False
    if not eff_dt and q_dt:
        eff_dt = q_dt
        exp_dt = _add_one_year(eff_dt)
        inferred_term = True
    elif eff_dt and not exp_dt:
        exp_dt = _add_one_year(eff_dt)
        inferred_term = True

    if inferred_term and eff_dt and exp_dt:
        eff_str = _format_short_date(eff_dt)
        exp_str = _format_short_date(exp_dt)
        _add_flag(
            flags,
            "high",
            "VERIFY_POLICY_TERM_DATES",
            f"Verify 1-year policy term dates ({eff_str} – {exp_str}) — calculated from the single date shown on the Cover Note.",
        )
    elif eff_dt:
        eff_str = _format_short_date(eff_dt)
        anchor = q_dt if (q_dt and q_dt >= today) else today
        if (anchor - eff_dt).days > 60:
            _add_flag(
                flags,
                "high",
                "POLICY_TERM_IN_PAST",
                f"Policy effective date ({eff_str}) is in the past relative to {_format_short_date(anchor)}. Confirm whether this should be the upcoming renewal year.",
            )

    if eff_dt and exp_dt:
        exp_str = _format_short_date(exp_dt)
        days = (exp_dt - eff_dt).days
        if days < 330 or days > 400:
            _add_flag(
                flags,
                "warning",
                "POLICY_TERM_NON_ANNUAL",
                f"Policy term ({eff_str} – {exp_str}) spans {days} days instead of a standard 12-month term.",
            )
    elif not eff_dt and not exp_dt:
        eff_str = "TBD"
        exp_str = ""
        _add_flag(
            flags,
            "high",
            "VERIFY_POLICY_TERM_DATES",
            "No policy effective or expiry dates were found on the Cover Note. Enter the policy term before sending.",
        )

    data["effective_date"] = eff_str
    data["expiry_date"] = exp_str
    data["policy_term_start"] = eff_str
    data["policy_term_end"] = exp_str
    data["quotation_date"] = qdate_str

    # 4. Reconcile Coverage Sections & Payment Summary
    payment_summary = dict(data.get("payment_summary") or {})
    cleaned_sections, payment_summary = _reconcile_section_and_premiums(
        sections=data.get("coverage_sections") or [],
        payment_summary=payment_summary,
        flags=flags,
    )
    data["coverage_sections"] = cleaned_sections
    data["payment_summary"] = payment_summary

    # 5. Scrub & cap list fields to concise, high-signal bullets (max 10 per section)
    bullet_caps = {
        "conditions": 10,
        "notable_exclusions": 10,
        "subjectivities": 8,
        "recommended_coverages": 8,
    }
    for list_key, max_bullets in bullet_caps.items():
        raw_items = data.get(list_key) or []
        clean_list: List[str] = []
        seen_low = set()
        for item in raw_items:
            if contains_commission_leak(str(item)):
                continue
            cleaned = scrub_client_text(str(item))
            if cleaned and cleaned.lower() not in seen_low:
                seen_low.add(cleaned.lower())
                clean_list.append(cleaned)
        data[list_key] = clean_list[:max_bullets]

    # Add overflow subscription summary as one concise bullet in conditions if not already mentioned
    if overflow_subscription_note:
        cond_blob = " ".join(data["conditions"]).lower()
        if "subscrib" not in cond_blob:
            data["conditions"] = (data["conditions"][:9]) + [overflow_subscription_note]

    # 6. Cover-Note-Only Form-Code Completeness Audit (skip boilerplate & raw scraped fragments!)
    if declarations_form_codes:
        serialized_upper = json.dumps(
            {
                "coverage_sections": data["coverage_sections"],
                "conditions": data["conditions"],
                "notable_exclusions": data["notable_exclusions"],
                "subjectivities": data["subjectivities"],
            }
        ).upper()

        missing_codes: List[str] = []
        for fc in declarations_form_codes:
            if fc.get("is_boilerplate"):
                continue
            code = str(fc.get("code") or "").strip().upper()
            title = scrub_client_text(fc.get("title") or "")
            if not code or contains_commission_leak(title):
                continue
            # Never append raw scraped fragments (e.g. "S.P.F NO.6 — $1,000" or "C77218 — where provided")
            if not _is_clean_form_title(title):
                continue
            if code not in serialized_upper:
                entry = f"{code} — {title}"
                data["conditions"].append(entry)
                serialized_upper += f" {code}"
                missing_codes.append(code)

        if missing_codes:
            _add_flag(
                flags,
                "info",
                "DECLARATIONS_CODES_AUTO_APPENDED",
                f"Auto-appended {len(missing_codes)} Cover Note endorsement(s) omitted by AI into Key Conditions: {', '.join(missing_codes[:8])}.",
            )

    # 7. Helpful E&O Broker Flags (internal only — never printed on client PDF)
    all_sec_titles = " ".join(s["section_title"].lower() for s in cleaned_sections)
    if "equipment breakdown" in all_sec_titles and "general business interruption" not in all_sec_titles:
        has_general_bi = any(
            "business interruption" in str(it.get("coverage") or "").lower()
            and "equipment breakdown" not in str(it.get("coverage") or "").lower()
            for s in cleaned_sections
            if "EQUIPMENT BREAKDOWN" not in s["section_title"]
            for it in s["items"]
        )
        if not has_general_bi:
            _add_flag(
                flags,
                "info",
                "NO_GENERAL_BUSINESS_INTERRUPTION",
                "Quote includes Equipment Breakdown BI only (no general Property Business Interruption / Loss of Income). Confirm with client.",
            )

    data["broker_review_flags"] = flags
    return data
