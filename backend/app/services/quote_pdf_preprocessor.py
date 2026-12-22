"""
Universal Cover-Note-Only Quote PDF Slicer & Form-Code Inventory.

100% carrier-agnostic across all Canadian commercial insurers and MGAs:
1. Layout-preserving text extraction via PyMuPDF (`pymupdf`) with `pypdf` fallback,
   preserving thin glyphs and Roman numerals (e.g., `Section I - Non Owned Automobile`).
2. Sequential Cover-Note-only boundary detector starting from Page 1:
   - Captures ONLY the Quote Summary / Cover Note / Declarations / Schedule /
     Subjectivities / Subscription pages (hard cap: max 12 pages).
   - Skips obvious marketing inserts (e.g., wildfire flyers, policyholder letters)
     that contain no limits, deductibles, premiums, or form codes.
   - Stops immediately when boilerplate policy wording begins (`STATUTORY CONDITIONS`,
     `GENERAL POLICY CONDITIONS`, `GENERAL CONDITIONS`, `SHORT RATE TABLE`,
     `STANDARD ENDORSEMENT SCHEDULE`, `INSURING AGREEMENT`, `COMMON EXCLUSIONS`,
     or wording-appendix footers like `Page 1 of 13` / dense legal prose).
   - NEVER expands attached multi-page endorsement wordings into proposal tables.
3. Scopes deterministic form-code discovery and subscription insurer detection strictly
   to the sliced Cover Note pages (never the wording appendix).
"""
import io
import logging
import re
from typing import Any, Dict, List, Optional, Set

from pypdf import PdfReader

try:
    import pymupdf as fitz  # PyMuPDF (modern import without FutureWarning)
except ImportError:  # pragma: no cover
    try:
        import fitz  # type: ignore
    except ImportError:
        fitz = None

logger = logging.getLogger(__name__)

# Matches commercial insurance form / endorsement codes requiring at least one digit
# (e.g., C20001.4, CGE070.7, BOILER.1, PLM008.1, PL023.1, C77197.5, LMA5528A, IBC 2100, SEF 94, SPF 6)
FORM_CODE_REGEX = re.compile(
    r"(?<![A-Z0-9])("
    r"BOILER(?:\.\d+[A-Z]?|\d+[A-Z0-9.]*)"
    r"|(?:CGE|PLM|PL|CYB|EBI|EQ|FL|SB|WD|CR|GL|EO|DO|UM|XS|AUTO|PROP|BI|C)\d{2,6}[A-Z]?(?:\.\d+[A-Z]?)?"
    r"|LMA\d{3,5}[A-Z]?"
    r"|NMA\d{3,5}[A-Z]?"
    r"|IBC\s*\d{3,5}[A-Z]?"
    r"|S\.?E\.?F\.?\s*(?:No\.?\s*)?\d{1,3}[A-Z]?"
    r"|S\.?P\.?F\.?\s*(?:No\.?\s*)?\d{1,2}"
    r")(?![A-Z0-9])"
)

# Generic statutory/policy-jacket boilerplate codes that don't need separate bullet callouts
PURE_BOILERPLATE_CODES = frozenset({
    "C10001", "C10001.1", "C10001.2", "C10001.3", "C10001.4", "C10001.5", "C10001.6",
    "C10002", "C10002.1", "C10002.2", "C10002.3", "C10002.4", "C10002.5",
    "C10005", "C10005.1", "C10005.2", "C10005.3",
    "C10007", "C10007.1", "C10007.2", "C10007.3",
    "C60001", "C60001.1", "C60001.2", "C60001.3",
})

# Non-quote marketing flyers / policyholder letters (skipped without stopping the Cover Note walk)
MARKETING_INSERT_SIGNALS = (
    "dear policyholder",
    "wildfire defence systems",
    "wildfire defense systems",
    "wildfire defense program",
    "wildfire defence program",
    "wds canada",
    "introducing enhanced wildfire protection",
    "why choose",
    "about our company",
    "thank you for choosing",
    "optional marketing flyer",
    "enroll today",
)

# Structural headings that signal the start of boilerplate policy wordings / appendices
WORDING_BOUNDARY_HEADINGS = (
    "statutory conditions",
    "general policy conditions",
    "general conditions",
    "short rate table",
    "short rate cancellation table",
    "standard endorsement schedule",
    "insuring agreement",
    "common exclusions",
    "policy wording",
    "commercial property broad form wording",
    "commercial general liability wording",
    "summary of coverages",
    "summary of extensions",
    "basis of claim payment",
    "perils insured",
    "exclusions - property excluded",
)

# Signals that a page is still part of the Cover Note / Quote Summary / Schedule / Subscription
COVER_NOTE_SCHEDULE_SIGNALS = (
    "quotation summary",
    "quote summary",
    "insurance quotation",
    "cover note",
    "declarations",
    "coverage description",
    "limit of insurance",
    "total quoted premium",
    "total annual premium",
    "annual premium",
    "policy fee",
    "minimum retained",
    "subjectivities",
    "subject to:",
    "subscription form",
    "subscribing insurers",
    "authorization / security",
    "section 1",
    "section 2",
    "section 3",
    "section 4",
    "section 5",
    "section 6",
    "section 7",
    "form #",
)

# Wording appendix multi-page footer like "Page 1 of 13" or "Page 1 of 36"
WORDING_PAGE_OF_REGEX = re.compile(r"\bpage\s+(\d+)\s+of\s+(\d+)\b", re.I)

# Reject scraped fragments that are not meaningful endorsement titles
BAD_TITLE_FRAGMENTS = re.compile(
    r"^(?:where provided|as attached|attached|included|per wording|see attached|n/?a|nil|none|\$[\d,.\s]+|\d+%?)$",
    re.I,
)


def normalize_extracted_text(text: str) -> str:
    """
    Clean line breaks while strictly preserving thin glyphs & Roman numerals
    (e.g., `Section I - Non Owned Automobile`, `Section II`, `SPF No. 6`).
    """
    if not text:
        return ""
    s = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for raw_line in s.split("\n"):
        line = raw_line.replace("\u00a0", " ").replace("\u202f", " ")
        line = re.sub(r"[ \t]{3,}", "  ", line).rstrip()
        lines.append(line)
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def extract_pages_layout_preserving(pdf_bytes: bytes) -> List[Dict[str, Any]]:
    """
    Extract page-by-page text using PyMuPDF (`pymupdf`) with `sort=True` for layout fidelity
    and thin-glyph preservation (standalone `I`, Roman numerals, aligned tables).
    Falls back to `pypdf` if PyMuPDF is unavailable.
    """
    pages: List[Dict[str, Any]] = []
    if fitz is not None:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            for idx, page in enumerate(doc, start=1):
                txt = page.get_text("text", sort=True) or ""
                pages.append({
                    "page": idx,
                    "reference": f"Page {idx}",
                    "text": normalize_extracted_text(txt),
                })
        finally:
            doc.close()
        return pages

    reader = PdfReader(io.BytesIO(pdf_bytes))
    for idx, page in enumerate(reader.pages, start=1):
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        pages.append({
            "page": idx,
            "reference": f"Page {idx}",
            "text": normalize_extracted_text(txt),
        })
    return pages


def pages_from_tagged_text(tagged_text: str) -> List[Dict[str, Any]]:
    """Parse already-extracted `[Page N]` text into page dicts."""
    if not tagged_text or not tagged_text.strip():
        return []
    parts = re.split(r"(?=\[Page\s+\d+\])", tagged_text.strip())
    pages: List[Dict[str, Any]] = []
    for idx, part in enumerate(parts, start=1):
        p_txt = part.strip()
        if not p_txt:
            continue
        m = re.match(r"^\[Page\s+(\d+)\]\s*", p_txt)
        pnum = int(m.group(1)) if m else idx
        body = p_txt[m.end():].strip() if m else p_txt
        pages.append({
            "page": pnum,
            "reference": f"Page {pnum}",
            "text": normalize_extracted_text(body),
        })
    return pages


def _is_marketing_noise_page(text: str) -> bool:
    """Detect standalone marketing inserts / policyholder letters with no quote schedule data."""
    low = (text or "").lower()
    if not low.strip():
        return True
    has_marketing = any(sig in low for sig in MARKETING_INSERT_SIGNALS)
    if not has_marketing:
        return False
    has_quote_data = any(
        sig in low
        for sig in (
            "quotation summary",
            "quote summary",
            "limit of insurance",
            "deductible",
            "total quoted premium",
            "total annual premium",
            "section 1",
            "section 2",
            "section 3",
            "section 4",
            "subscription form",
            "subscribing insurers",
        )
    )
    has_currency = bool(re.search(r"\$\s*[0-9]{1,3}(?:,[0-9]{3})+", text))
    has_form_codes = bool(FORM_CODE_REGEX.search(text))
    return not (has_quote_data or has_currency or has_form_codes)


def _is_wording_boundary_page(page_num: int, text: str) -> bool:
    """
    Generic, carrier-agnostic detector for the start of boilerplate policy wordings /
    attached endorsement schedules. Never triggers on Page 1.
    """
    if page_num <= 1:
        return False
    txt = (text or "").strip()
    if not txt:
        return False
    low = txt.lower()

    # Keep Subscription Form / Subscribing Insurers pages if encountered right after schedules
    if any(k in low for k in ("subscription form", "subscribing insurers", "authorization / security")):
        return False

    # Count Cover Note / Quote Schedule signals vs. wording boundary signals
    cover_note_hits = sum(1 for sig in COVER_NOTE_SCHEDULE_SIGNALS if sig in low)
    has_quote_header = any(
        k in low[:500]
        for k in ("quotation summary", "quote summary", "insurance quotation", "cover note", "declarations")
    )

    # 1. Explicit boilerplate wording heading near top or as a standalone heading line
    top_chunk = low[:1200]
    for heading in WORDING_BOUNDARY_HEADINGS:
        if heading in top_chunk:
            # Allow a Cover Note declarations page that merely lists "Statutory Conditions" in a table row
            if has_quote_header and cover_note_hits >= 3:
                continue
            # Check if it appears as a prominent heading line (or repeated across wording prose)
            heading_line_pat = re.compile(rf"(?im)^\s*(?:section\s+[a-z0-9.\-]+\s*[-–—:]\s*)?{re.escape(heading)}\b")
            if heading_line_pat.search(txt[:1600]) or heading in (
                "statutory conditions",
                "general policy conditions",
                "short rate table",
                "short rate cancellation table",
                "standard endorsement schedule",
                "insuring agreement",
                "common exclusions",
                "summary of coverages",
            ):
                if not (has_quote_header and cover_note_hits >= 3):
                    return True

    # 2. Multi-page wording footer (e.g. "Page 1 of 13", "Page 1 of 36") on a non-summary page
    m_page_of = WORDING_PAGE_OF_REGEX.search(txt)
    if m_page_of:
        p_cur = int(m_page_of.group(1))
        p_tot = int(m_page_of.group(2))
        if p_tot >= 8 and p_cur == 1 and not has_quote_header and cover_note_hits < 3:
            return True

    # 3. Dense legal prose with very low tabular/currency density (typical wording body page)
    lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
    long_prose_lines = sum(1 for ln in lines if len(ln) >= 75)
    currency_hits = len(re.findall(r"\$\s*[0-9]", txt))
    if (
        len(txt) >= 1600
        and long_prose_lines >= 14
        and currency_hits <= 2
        and cover_note_hits == 0
        and any(k in low for k in ("hereinafter", "we will not pay", "this policy does not insure", "in the event of", "the insurer shall"))
    ):
        return True

    return False


def slice_cover_note_pages(
    all_pages: List[Dict[str, Any]],
    max_pages: int = 12,
) -> Dict[str, Any]:
    """
    Walk sequentially from Page 1, skipping marketing inserts and stopping immediately
    at the boilerplate policy wording boundary (capped at `max_pages` Cover Note pages).
    """
    cover_note_pages: List[Dict[str, Any]] = []
    skipped_marketing_pages: List[int] = []
    wording_boundary_page: Optional[int] = None

    for p in all_pages:
        pnum = p["page"]
        txt = p.get("text") or ""
        if _is_marketing_noise_page(txt):
            skipped_marketing_pages.append(pnum)
            continue
        if _is_wording_boundary_page(pnum, txt):
            wording_boundary_page = pnum
            break
        cover_note_pages.append(p)
        if len(cover_note_pages) >= max_pages:
            break

    # Safety fallback if page 1 was blank/marketing and nothing was collected
    if not cover_note_pages and all_pages:
        cover_note_pages = [p for p in all_pages[:max_pages] if not _is_marketing_noise_page(p.get("text") or "")] or all_pages[:4]

    return {
        "cover_note_pages": cover_note_pages,
        "skipped_marketing_pages": skipped_marketing_pages,
        "wording_boundary_page": wording_boundary_page,
    }


def _clean_endorsement_title(raw_title: str) -> str:
    """Clean a candidate endorsement title from a Cover Note line; return '' if it is a raw fragment."""
    t = re.sub(r"\s+\$[\d,]+.*$", "", raw_title or "").strip()
    t = re.sub(r"\s+\d+(?:\.\d+)?%.*$", "", t).strip()
    t = re.sub(r"\s{2,}.*$", "", t).strip()
    t = t.strip(" -–—:;|.,\t")
    if not t or BAD_TITLE_FRAGMENTS.match(t):
        return ""
    # Require at least 4 alphabetic characters and 2 words or a clear descriptive word
    alpha_chars = re.sub(r"[^A-Za-z]", "", t)
    if len(alpha_chars) < 5:
        return ""
    return t[:140]


def discover_declarations_form_codes(cover_note_pages: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Deterministically extract form/endorsement codes + clean titles referenced ONLY on
    the sliced Cover Note / Declarations pages — never from the wording appendix.
    """
    found: Dict[str, Dict[str, Any]] = {}

    for p in cover_note_pages:
        pnum = p.get("page", 1)
        lines = (p.get("text") or "").splitlines()
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue
            for match in FORM_CODE_REGEX.finditer(stripped):
                raw_code = match.group(1).strip()
                norm_code = re.sub(r"\s+", " ", raw_code.upper())
                if len(norm_code) < 4:
                    continue
                if re.match(r"^(?:C|P|S)\d{1,2}$", norm_code):
                    continue
                after = stripped[match.end():].strip(" -–—:|\t")
                title_clean = _clean_endorsement_title(after)
                if not title_clean and idx + 1 < len(lines):
                    nxt = lines[idx + 1].strip()
                    if nxt and not FORM_CODE_REGEX.search(nxt[:16]):
                        title_clean = _clean_endorsement_title(nxt)

                if norm_code not in found or (not found[norm_code]["title"] and title_clean):
                    found[norm_code] = {
                        "code": norm_code,
                        "title": title_clean,
                        "page": str(pnum),
                        "is_boilerplate": norm_code in PURE_BOILERPLATE_CODES,
                    }

    return list(found.values())


def extract_subscription_insurers(cover_note_pages: List[Dict[str, Any]]) -> List[str]:
    """Extract subscribing insurer names & percentage shares strictly from Cover Note pages."""
    insurers: List[str] = []
    seen: Set[str] = set()
    for p in cover_note_pages:
        low = (p.get("text") or "").lower()
        if not any(k in low for k in ("subscription form", "subscribing insurers", "authorization / security", "percentage share")):
            continue
        for line in (p.get("text") or "").splitlines():
            s = line.strip()
            m = re.search(r"([A-Z][A-Za-z0-9&.,'\-\s]{4,70}?)\s+(\d{1,3}(?:\.\d{1,2})?\s*%)", s)
            if m:
                entry = f"{m.group(1).strip()} ({m.group(2).strip()})"
                key = entry.lower()
                if key not in seen and "co-ins" not in key and "earthquake" not in key and "spoilage" not in key:
                    seen.add(key)
                    insurers.append(entry)
    return insurers[:12]


def prepare_quote_extraction_bundle(
    pdf_bytes: Optional[bytes] = None,
    fallback_text: str = "",
    max_decl_chars: int = 45000,
    max_cover_note_pages: int = 12,
    max_wording_chars: int = 0,  # Kept for backwards-compatible signature; always Cover-Note-only
) -> Dict[str, Any]:
    """
    Master Cover-Note-only preprocessor entry point:
    Slices ONLY the Cover Note / Quote Summary / Declarations / Subjectivities /
    Subscription pages before boilerplate policy wording begins (max 12 pages),
    inventories Cover-Note-only form codes, and returns a compact bundle for the LLM.
    """
    if pdf_bytes:
        all_pages = extract_pages_layout_preserving(pdf_bytes)
    else:
        all_pages = pages_from_tagged_text(fallback_text)

    if not all_pages:
        return {
            "declarations_text": normalize_extracted_text(fallback_text)[:max_decl_chars],
            "wording_digest": "",
            "form_codes": [],
            "subscription_insurers": [],
            "page_count": 0,
            "included_pages": [],
            "skipped_marketing_pages": [],
            "wording_boundary_page": None,
        }

    sliced = slice_cover_note_pages(all_pages, max_pages=max_cover_note_pages)
    cover_note_pages = sliced["cover_note_pages"]
    included_page_nums = sorted(p["page"] for p in cover_note_pages)

    form_codes = discover_declarations_form_codes(cover_note_pages)
    subscription_insurers = extract_subscription_insurers(cover_note_pages)

    decl_text_parts: List[str] = []
    budget = 0
    for p in cover_note_pages:
        chunk = f"[Page {p['page']}]\n{p['text']}"
        if budget + len(chunk) > max_decl_chars and decl_text_parts:
            break
        decl_text_parts.append(chunk)
        budget += len(chunk)

    return {
        "declarations_text": "\n\n".join(decl_text_parts),
        "wording_digest": "",  # Intentionally empty: Cover-Note-only extraction
        "form_codes": form_codes,
        "subscription_insurers": subscription_insurers,
        "page_count": len(all_pages),
        "included_pages": included_page_nums,
        "skipped_marketing_pages": sliced["skipped_marketing_pages"],
        "wording_boundary_page": sliced["wording_boundary_page"],
    }
