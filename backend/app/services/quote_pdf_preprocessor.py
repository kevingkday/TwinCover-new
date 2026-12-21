"""
Smart Quote-PDF Preprocessor & Deterministic Form-Code Inventory.

Handles short (5-page) and massive (150+ page) Canadian commercial insurance quote PDFs:
1. Layout-preserving text extraction via PyMuPDF (`fitz`) with `pypdf` fallback,
   preserving thin glyphs and Roman numerals (e.g., `Section I - Non Owned Automobile`).
2. Filters out marketing inserts (e.g., wildfire flyers) while ALWAYS keeping all
   Declarations, Quote Summary, Coverage Schedule, Subjectivities, and Subscription pages.
3. Deterministically inventories every referenced form/endorsement code + title from
   Declarations pages (even when no separate limit/deductible/premium is printed).
4. Scans the full PDF for targeted wording pages matching those referenced codes
   (`SUMMARY OF COVERAGES`, `SUBSCRIPTION FORM`, Legal Expense / Cyber / MedMal conditions)
   and builds a compact structured digest so the LLM has exact facts without truncation.
"""
import io
import logging
import re
from typing import Any, Dict, List, Optional, Set, Tuple

from pypdf import PdfReader

try:
    import pymupdf as fitz  # PyMuPDF (modern import without FutureWarning)
except ImportError:  # pragma: no cover
    try:
        import fitz  # type: ignore
    except ImportError:
        fitz = None

logger = logging.getLogger(__name__)

# Matches Canadian commercial insurance form / endorsement codes such as:
# C20001.4, CGE070.7, BOILER.1, PLM008.1, PL023.1, C77197.5, LMA5528A, IBC 2100, SEF 94, SPF 6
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

# Codes that are purely generic statutory/policy-jacket boilerplate unless they carry specific conditions
PURE_BOILERPLATE_CODES = frozenset({
    "C10001", "C10001.1", "C10001.2", "C10001.3", "C10001.4",
    "C10002", "C10002.1", "C10002.2", "C10002.3",
    "C60001", "C60001.1", "C60001.2", "C60001.3",
})

MARKETING_INSERT_SIGNALS = (
    "dear policyholder",
    "wildfire defence systems",
    "wildfire defense systems",
    "wds canada",
    "introducing enhanced wildfire protection",
    "why choose",
    "about our company",
    "thank you for choosing",
)

DECLARATION_SIGNALS = (
    "quotation summary",
    "insurance quotation",
    "declarations",
    "section 1",
    "section 2",
    "section 3",
    "section 4",
    "section 5",
    "section 6",
    "section 7",
    "coverage description",
    "limit of insurance",
    "total quoted premium",
    "policy fee",
    "minimum retained",
    "subject to",
    "subjectivities",
    "applicable to all",
    "subscription form",
    "subscribing insurers",
    "equipment breakdown",
    "boiler.1",
)

TARGETED_WORDING_SIGNALS = (
    "summary of coverages",
    "summary of extensions",
    "subscription form",
    "subscribing insurers",
    "authorization / security",
    "co-payment",
    "co-pay",
    "hourly rate",
    "helpline",
    "pre-authorization",
    "retroactive date",
    "patch test",
    "photographs",
    "batch number",
    "extra expense",
    "botox",
    "spoilage",
)


def normalize_extracted_text(text: str) -> str:
    """
    Clean line breaks while strictly preserving thin glyphs & Roman numerals
    (e.g., `Section I - Non Owned Automobile`, `Section II`, `SPF No. 6`).
    """
    if not text:
        return ""
    s = text.replace("\r\n", "\n").replace("\r", "\n")
    # Collapse excessive spaces within lines but preserve single spaces around Roman numerals
    lines = []
    for raw_line in s.split("\n"):
        # Replace non-breaking spaces with regular spaces
        line = raw_line.replace("\u00a0", " ").replace("\u202f", " ")
        line = re.sub(r"[ \t]{3,}", "  ", line).rstrip()
        lines.append(line)
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def extract_pages_layout_preserving(pdf_bytes: bytes) -> List[Dict[str, Any]]:
    """
    Extract page-by-page text using PyMuPDF (`fitz`) with `sort=True` for layout fidelity
    and thin-glyph preservation (standalone `I`, Roman numerals, aligned tables).
    Falls back to `pypdf` if PyMuPDF is unavailable.
    """
    pages: List[Dict[str, Any]] = []
    if fitz is not None:
        doc = fitz.open(stream=pdf_bytes, filetype="pdf")
        try:
            for idx, page in enumerate(doc, start=1):
                # `sort=True` preserves visual reading order and table rows; flags keep ligatures/thin glyphs intact
                txt = page.get_text("text", sort=True) or ""
                pages.append({
                    "page": idx,
                    "reference": f"Page {idx}",
                    "text": normalize_extracted_text(txt),
                })
        finally:
            doc.close()
        return pages

    # Fallback: pypdf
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
    low = (text or "").lower()
    if not low.strip():
        return True
    has_marketing = any(sig in low for sig in MARKETING_INSERT_SIGNALS)
    has_schedule = any(
        sig in low
        for sig in (
            "quotation summary",
            "limit of insurance",
            "deductible",
            "total quoted premium",
            "section 1",
            "section 2",
            "section 3",
            "section 4",
            "subscription form",
        )
    )
    return has_marketing and not has_schedule


def _is_declarations_or_schedule_page(page_num: int, text: str) -> bool:
    low = (text or "").lower()
    if _is_marketing_noise_page(text):
        return False
    hits = sum(1 for sig in DECLARATION_SIGNALS if sig in low)
    if hits >= 2:
        return True
    # First page is almost always the quote summary / cover declarations
    if page_num == 1 and len(low) > 80:
        return True
    # Pages containing explicit form tables ("FORM # ... COVERAGE")
    if "form #" in low or "applicable to all" in low or "subjectivities" in low:
        return True
    return False


def discover_declarations_form_codes(decl_pages: List[Dict[str, Any]]) -> List[Dict[str, str]]:
    """
    Deterministically extract every form/endorsement code + title referenced on the
    Declarations / Quote Summary pages — including endorsements/warranties that have
    no separate dollar limit, deductible, or premium printed next to them.
    """
    found: Dict[str, Dict[str, str]] = {}

    for p in decl_pages:
        pnum = p.get("page", 1)
        lines = (p.get("text") or "").splitlines()
        for idx, line in enumerate(lines):
            stripped = line.strip()
            if not stripped:
                continue
            for match in FORM_CODE_REGEX.finditer(stripped):
                raw_code = match.group(1).strip()
                norm_code = re.sub(r"\s+", " ", raw_code.upper())
                # Filter false positives like standalone currency or short noise (e.g. "C1", "P1")
                if len(norm_code) < 4:
                    continue
                if re.match(r"^(?:C|P|S)\d{1,2}$", norm_code):
                    continue
                # Extract title on the same line after the code (and optional continuation line)
                after = stripped[match.end():].strip(" -–—:|\t")
                # Strip trailing dollar/rate/premium columns to keep the clean endorsement title
                title_clean = re.sub(r"\s+\$[\d,]+.*$", "", after).strip()
                title_clean = re.sub(r"\s+\d+(?:\.\d+)?%.*$", "", title_clean).strip()
                title_clean = re.sub(r"\s{2,}.*$", "", title_clean).strip()
                if not title_clean and idx + 1 < len(lines):
                    nxt = lines[idx + 1].strip()
                    if nxt and not FORM_CODE_REGEX.search(nxt[:16]):
                        title_clean = re.sub(r"\s+\$[\d,]+.*$", "", nxt).strip()[:120]

                if norm_code not in found or (not found[norm_code]["title"] and title_clean):
                    found[norm_code] = {
                        "code": norm_code,
                        "title": title_clean[:140],
                        "page": str(pnum),
                        "is_boilerplate": norm_code in PURE_BOILERPLATE_CODES,
                    }

    return list(found.values())


def extract_subscription_insurers(pages: List[Dict[str, Any]]) -> List[str]:
    """Extract subscribing insurer names & percentage shares from Subscription Form pages."""
    insurers: List[str] = []
    seen: Set[str] = set()
    for p in pages:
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


def build_targeted_wording_digest(
    all_pages: List[Dict[str, Any]],
    decl_page_nums: Set[int],
    form_codes: List[Dict[str, str]],
    max_chars: int = 18000,
) -> str:
    """
    Scan non-declarations pages (even in a 150-page quote PDF) for pages matching discovered
    form codes that contain high-value wording schedules:
    - SUMMARY OF COVERAGES tables (e.g. CGE070.7 Extra Expense $50,000)
    - SUBSCRIPTION FORM / Security tables
    - Legal Expense / Cyber / Professional Liability conditions (co-pay, helpline, retro dates, warranties)
    """
    code_tokens = [fc["code"].lower() for fc in form_codes if not fc.get("is_boilerplate")]
    scored_pages: List[Tuple[int, int, str]] = []

    for p in all_pages:
        pnum = p["page"]
        if pnum in decl_page_nums:
            continue
        txt = p.get("text") or ""
        if not txt or _is_marketing_noise_page(txt):
            continue
        low = txt.lower()
        signal_hits = sum(1 for sig in TARGETED_WORDING_SIGNALS if sig in low)
        code_hits = sum(1 for c in code_tokens if c in low)
        if signal_hits == 0 and code_hits == 0:
            continue
        # Only pull pages that carry concrete schedule/condition signals (skip pure boilerplate definitions)
        if signal_hits >= 1 or (code_hits >= 1 and any(k in low for k in ("limit", "deductible", "exclusion", "warranty", "condition", "retroactive"))):
            score = signal_hits * 3 + code_hits * 2
            scored_pages.append((score, pnum, txt))

    scored_pages.sort(key=lambda x: (-x[0], x[1]))
    chosen: List[Tuple[int, str]] = []
    budget = 0
    for _score, pnum, txt in scored_pages:
        snippet = txt[:3200]
        block = f"[Wording Digest — Page {pnum}]\n{snippet}"
        if budget + len(block) > max_chars and chosen:
            continue
        chosen.append((pnum, block))
        budget += len(block)
        if budget >= max_chars:
            break

    chosen.sort(key=lambda x: x[0])
    return "\n\n".join(blk for _p, blk in chosen)


def prepare_quote_extraction_bundle(
    pdf_bytes: Optional[bytes] = None,
    fallback_text: str = "",
    max_decl_chars: int = 60000,
    max_wording_chars: int = 18000,
) -> Dict[str, Any]:
    """
    Master preprocessor entry point:
    Returns full Declarations/Schedule text (marketing stripped), deterministic form-code inventory,
    targeted wording digest from deep policy pages, and subscribing insurer list.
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
        }

    # Select all Declarations, Quote Summary, Coverage Schedule, Subjectivities & Subscription pages
    decl_pages: List[Dict[str, Any]] = []
    for p in all_pages:
        if _is_declarations_or_schedule_page(p["page"], p["text"]):
            decl_pages.append(p)

    # Safety fallback: if heuristic selected nothing, keep non-marketing first 12 pages
    if not decl_pages:
        decl_pages = [p for p in all_pages[:12] if not _is_marketing_noise_page(p["text"])] or all_pages[:8]

    decl_page_nums = {p["page"] for p in decl_pages}
    form_codes = discover_declarations_form_codes(decl_pages)
    subscription_insurers = extract_subscription_insurers(all_pages)
    wording_digest = build_targeted_wording_digest(
        all_pages=all_pages,
        decl_page_nums=decl_page_nums,
        form_codes=form_codes,
        max_chars=max_wording_chars,
    )

    decl_text_parts: List[str] = []
    budget = 0
    for p in decl_pages:
        chunk = f"[Page {p['page']}]\n{p['text']}"
        if budget + len(chunk) > max_decl_chars and decl_text_parts:
            break
        decl_text_parts.append(chunk)
        budget += len(chunk)

    return {
        "declarations_text": "\n\n".join(decl_text_parts),
        "wording_digest": wording_digest,
        "form_codes": form_codes,
        "subscription_insurers": subscription_insurers,
        "page_count": len(all_pages),
        "included_pages": sorted(decl_page_nums),
    }
