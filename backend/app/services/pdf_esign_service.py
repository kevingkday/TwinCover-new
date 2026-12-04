import base64
import hashlib
import io
import json
import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import httpx
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import NameObject
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen import canvas

from app.core.config import settings
from app.services.ollama_client import ollama_client

logger = logging.getLogger(__name__)

DEFAULT_LEGAL_NOTICE = (
    "I certify that all statements made in this application are complete and accurate, "
    "I am authorized to contract on behalf of the Named Insured, and I agree that this "
    "electronic declaration and signature shall form part of the insurance contract and "
    "carry the same legal effect as a handwritten signature under applicable Canadian "
    "Electronic Transactions legislation."
)

CONFIRMATION_KEYWORDS = (
    "claim",
    "loss",
    "damage",
    "circumstance",
    "change",
    "changes",
    "significant",
    "aware",
    "incident",
    "lawsuit",
    "cancelled",
    "declined",
    "bankrupt",
)


def _deref(obj):
    if obj is None:
        return None
    return obj.get_object() if hasattr(obj, "get_object") else obj


def _get_full_field_name(annot) -> str:
    parts: List[str] = []
    cur = annot
    visited = set()
    while cur is not None and id(cur) not in visited:
        visited.add(id(cur))
        cur_obj = _deref(cur)
        t_val = cur_obj.get("/T") if hasattr(cur_obj, "get") else None
        if t_val:
            parts.append(str(t_val))
        cur = cur_obj.get("/Parent") if hasattr(cur_obj, "get") else None
    parts.reverse()
    return ".".join(parts)


def _get_inherited_attr(annot, key: str):
    cur = annot
    visited = set()
    while cur is not None and id(cur) not in visited:
        visited.add(id(cur))
        cur_obj = _deref(cur)
        if hasattr(cur_obj, "get") and key in cur_obj:
            return _deref(cur_obj.get(key))
        cur = cur_obj.get("/Parent") if hasattr(cur_obj, "get") else None
    return None


def _humanize_field_label(raw_name: str, tooltip: Optional[str] = None) -> str:
    if tooltip and len(tooltip.strip()) >= 3:
        return tooltip.strip()
    leaf = raw_name.split(".")[-1]
    cleaned = re.sub(r"[_\-]+", " ", leaf)
    cleaned = re.sub(r"([a-z])([A-Z])", r"\1 \2", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return raw_name
    return cleaned[0].upper() + cleaned[1:]


def _classify_field(name: str, label: str, ft: str, rect: Optional[List[float]]) -> Tuple[str, str, bool]:
    """Return (field_type, section, requires_confirmation)."""
    combined = f"{name} {label}".lower()
    requires_conf = any(kw in combined for kw in CONFIRMATION_KEYWORDS)

    if ft == "/Sig" or ("signature" in combined and "date" not in combined):
        return "signature", "Applicant Signature & Declaration", False
    if ft == "/Btn":
        section = "Underwriting Declarations" if requires_conf else "Application Details"
        return "checkbox", section, requires_conf
    if ft == "/Ch":
        return "dropdown", "Application Details", requires_conf

    # Text fields
    label_clean = (label or "").strip().lower()
    if label_clean in {"date", "date signed", "application date"} or ("date" in combined and "sign" in combined):
        return "date", "Applicant Signature & Declaration", False
    if any(k in combined for k in ("position", "title", "print name", "printed name", "signer", "applicant name")):
        return "text", "Applicant Signature & Declaration", False
    if any(k in combined for k in ("activity (", "% of your total revenue")):
        return "text", "Underwriting Declarations", False
    if any(k in combined for k in ("revenue", "payroll", "premises", "manual work", "hazardous work", "employee", "subcontractor", "sales", "receipts", "tiv", "limit")):
        return "text", "Revenue, Payroll & Headcount", False
    if any(k in combined for k in ("insured", "company", "address", "email", "phone", "website", "policy")):
        return "text", "Insured & Account Details", False
    if requires_conf or any(k in combined for k in ("detail", "explain", "description", "activity", "notes")):
        if rect and (rect[3] - rect[1]) > 34:
            return "textarea", "Underwriting Declarations", requires_conf
        return "text", "Underwriting Declarations" if requires_conf else "Application Details", requires_conf

    if rect and (rect[3] - rect[1]) > 36:
        return "textarea", "Application Details", requires_conf
    return "text", "Application Details", requires_conf


def _extract_legal_notice(reader: PdfReader) -> str:
    full_text_parts = []
    for page in reader.pages[:5]:
        try:
            full_text_parts.append(page.extract_text() or "")
        except Exception:
            pass
    full_text = "\n".join(full_text_parts).strip()
    if not full_text:
        return DEFAULT_LEGAL_NOTICE

    for marker in ("NOTICE TO APPLICANT", "DECLARATION", "I CERTIFY THAT"):
        idx = full_text.upper().find(marker)
        if idx != -1:
            snippet = full_text[idx:idx + 1800].strip()
            # Trim trailing signature line labels
            for stop in ("Signature of Applicant", "Applicant's Signature", "TF:", "Tel:"):
                s_idx = snippet.find(stop)
                if s_idx > 120:
                    snippet = snippet[:s_idx].strip()
            if len(snippet) >= 60:
                return snippet
    return DEFAULT_LEGAL_NOTICE


def _build_flat_pdf_fallback_fields() -> List[Dict[str, Any]]:
    """Fallback renewal confirmation schema when an uploaded PDF has no AcroForm fields."""
    return [
        {"name": "named_insured", "label": "Named Insured", "field_type": "text", "page": 1, "rect": None, "value": "", "required": True, "requires_confirmation": False, "section": "Insured & Account Details"},
        {"name": "revenue_last_year_domestic", "label": "Last Complete Financial Year — Domestic Revenue ($)", "field_type": "text", "page": 1, "rect": None, "value": "", "required": True, "requires_confirmation": False, "section": "Revenue, Payroll & Headcount"},
        {"name": "revenue_current_est_domestic", "label": "Current Financial Year (Estimate) — Domestic Revenue ($)", "field_type": "text", "page": 1, "rect": None, "value": "", "required": True, "requires_confirmation": False, "section": "Revenue, Payroll & Headcount"},
        {"name": "payroll_premises", "label": "Annual Payroll — At Premises ($)", "field_type": "text", "page": 1, "rect": None, "value": "", "required": False, "requires_confirmation": False, "section": "Revenue, Payroll & Headcount"},
        {"name": "employees_count", "label": "Number of Employees", "field_type": "text", "page": 1, "rect": None, "value": "", "required": False, "requires_confirmation": False, "section": "Revenue, Payroll & Headcount"},
        {"name": "subcontractors_count", "label": "Number of Subcontractors", "field_type": "text", "page": 1, "rect": None, "value": "", "required": False, "requires_confirmation": False, "section": "Revenue, Payroll & Headcount"},
        {"name": "significant_changes", "label": "Any significant changes to business activities since last application?", "field_type": "dropdown", "options": ["No", "Yes"], "page": 1, "rect": None, "value": "", "required": True, "requires_confirmation": True, "section": "Underwriting Declarations"},
        {"name": "changes_details", "label": "If Yes, detail changes to business activities", "field_type": "textarea", "page": 1, "rect": None, "value": "", "required": False, "requires_confirmation": False, "section": "Underwriting Declarations"},
        {"name": "claims_awareness", "label": "Aware of any claims, loss, damage, or circumstances that may give rise to a claim?", "field_type": "dropdown", "options": ["No", "Yes"], "page": 1, "rect": None, "value": "", "required": True, "requires_confirmation": True, "section": "Underwriting Declarations"},
        {"name": "claims_details", "label": "If Yes, provide claim/circumstance details", "field_type": "textarea", "page": 1, "rect": None, "value": "", "required": False, "requires_confirmation": False, "section": "Underwriting Declarations"},
    ]


GENERIC_NAME_REGEX = re.compile(
    r"^(?:\d+|(?:text|field|checkbox|check_?box|cb|radio|combo|dropdown|txt|fld|sig|date|row|col)[\s_\-]*\d*)$",
    re.I,
)


def _is_generic_field_name(raw_name: str, tooltip: Optional[str]) -> bool:
    if tooltip and len(tooltip.strip()) >= 3:
        return False
    leaf = (raw_name or "").split(".")[-1].strip()
    if len(leaf) <= 2:
        return True
    return bool(GENERIC_NAME_REGEX.match(leaf))


def _extract_page_text_items(page) -> List[Dict[str, Any]]:
    """Extract positioned text runs `(x, y, text)` from a PDF page for spatial label resolution."""
    raw_items: List[Dict[str, Any]] = []

    def visitor(text, cm, tm, font_dict, font_size):
        t = (text or "").strip()
        if not t:
            return
        raw_items.append({
            "x": float(tm[4]),
            "y": float(tm[5]),
            "text": t,
            "size": float(font_size or 9.0),
        })

    try:
        page.extract_text(visitor_text=visitor)
    except Exception:
        return []

    # Merge split fragments that sit on the exact same baseline and are very close horizontally
    raw_items.sort(key=lambda it: (-round(it["y"], 1), it["x"]))
    merged: List[Dict[str, Any]] = []
    for it in raw_items:
        if (
            merged
            and abs(merged[-1]["y"] - it["y"]) <= 2.2
            and it["x"] >= merged[-1]["x"]
            and (it["x"] - (merged[-1]["x"] + len(merged[-1]["text"]) * (merged[-1]["size"] * 0.48))) < 14.0
        ):
            sep = "" if (merged[-1]["text"].endswith(("[", "(", "-")) or it["text"].startswith(("]", ")", ".", ",", "?", ":"))) else " "
            merged[-1]["text"] = f"{merged[-1]['text']}{sep}{it['text']}".strip()
        else:
            merged.append(dict(it))
    return merged


def _clean_row_prefix(text: str) -> str:
    """Strip trailing currency/percent placeholders and colons from a table row label."""
    t = re.sub(r"(?:\s*[$%]\s*)+$", "", (text or "").strip())
    t = t.rstrip(":").strip()
    return t


def _resolve_spatial_labels_for_page(
    page_widgets: List[Dict[str, Any]],
    text_items: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Resolve human-readable labels for unnamed/numbered AcroForm widgets (e.g. '1', '2', 'checkbox1')
    using the exact PDF text coordinates around each widget's /Rect, and merge adjacent Yes/No
    checkbox pairs into clean single-question Yes/No choice fields.
    """
    if not page_widgets or not text_items:
        return page_widgets

    # Group widgets into horizontal rows by vertical midpoint
    sorted_w = sorted(
        page_widgets,
        key=lambda w: (
            -round(((w["rect"][1] + w["rect"][3]) / 2.0) / 8.0) if w.get("rect") else 0,
            w["rect"][0] if w.get("rect") else 0,
        ),
    )

    rows: List[List[Dict[str, Any]]] = []
    for w in sorted_w:
        if not w.get("rect"):
            rows.append([w])
            continue
        ymid = (w["rect"][1] + w["rect"][3]) / 2.0
        if rows and rows[-1][0].get("rect"):
            prev_ymid = (rows[-1][0]["rect"][1] + rows[-1][0]["rect"][3]) / 2.0
            if abs(ymid - prev_ymid) <= 10.0:
                rows[-1].append(w)
                continue
        rows.append([w])

    for r in rows:
        r.sort(key=lambda w: w["rect"][0] if w.get("rect") else 0)

    # Track header repeat counts for unlabeled multi-row tables (e.g. Activity Row 1, Row 2, Row 3)
    unlabeled_col_counts: Dict[str, int] = {}
    resolved_output: List[Dict[str, Any]] = []

    for row_idx, row in enumerate(rows):
        if not row[0].get("rect"):
            resolved_output.extend(row)
            continue

        row_y_min = min(w["rect"][1] for w in row)
        row_y_max = max(w["rect"][3] for w in row)
        row_y_mid = (row_y_min + row_y_max) / 2.0
        prev_row_y = rows[row_idx - 1][0]["rect"][1] if row_idx > 0 and rows[row_idx - 1][0].get("rect") else row_y_max + 90.0

        # Check for Yes/No checkbox pair on this row
        if len(row) == 2 and all(w["raw_ft"] == "/Btn" for w in row):
            w_yes, w_no = row[0], row[1]
            yes_txt = [
                t for t in text_items
                if abs(t["y"] - row_y_mid) <= 9.0
                and w_yes["rect"][2] - 2 <= t["x"] <= w_yes["rect"][2] + 30
                and t["text"].strip().lower().startswith("yes")
            ]
            no_txt = [
                t for t in text_items
                if abs(t["y"] - row_y_mid) <= 9.0
                and w_no["rect"][2] - 2 <= t["x"] <= w_no["rect"][2] + 30
                and t["text"].strip().lower().startswith("no")
            ]
            if yes_txt and no_txt:
                # Gather full question text to the left of w_yes (same row + 1 wrapped line below/above)
                q_lines = [
                    t for t in text_items
                    if t["x"] < w_yes["rect"][0] - 10
                    and (row_y_min - 14.0) <= t["y"] <= (row_y_max + 8.0)
                    and t["text"].strip().lower() not in {"yes", "no"}
                ]
                q_lines.sort(key=lambda t: (-round(t["y"], 1), t["x"]))
                question_text = " ".join(t["text"].strip() for t in q_lines).strip()
                question_text = re.sub(r"\s+", " ", question_text)
                if not question_text:
                    question_text = f"{w_yes['label']} (Yes / No)"

                merged_val = ""
                if w_yes.get("value") is True:
                    merged_val = "Yes"
                elif w_no.get("value") is True:
                    merged_val = "No"

                merged_entry = {
                    **w_yes,
                    "name": f"{w_yes['name']}__{w_no['name']}",
                    "label": question_text,
                    "field_type": "radio",
                    "options": ["Yes", "No"],
                    "value": merged_val,
                    "requires_confirmation": True,
                    "section": "Underwriting Declarations",
                    "widget_rects": {
                        "Yes": {"page": w_yes["page"], "rect": w_yes["rect"]},
                        "No": {"page": w_no["page"], "rect": w_no["rect"]},
                    },
                }
                resolved_output.append(merged_entry)
                continue

        # Collect text items on the same horizontal band as this row
        same_row_texts = [
            t for t in text_items
            if (row_y_min - 5.0) <= t["y"] <= (row_y_max + 5.0)
            and t["text"].strip() not in {"$", "%"}
        ]
        same_row_texts.sort(key=lambda t: t["x"])

        # Check for inline multi-colon labels on this row (e.g. "Signature of Applicant: Position:" or "Please state the number of: Employees: Subcontractors:")
        inline_colon_parts: List[str] = []
        if same_row_texts and len(row) >= 2:
            combined_row_str = " ".join(t["text"] for t in same_row_texts)
            if combined_row_str.count(":") >= len(row):
                parts = [p.strip() for p in combined_row_str.split(":") if p.strip()]
                if len(parts) == len(row) + 1 and parts[0].lower().startswith(("please state", "state the", "enter")):
                    parts = parts[1:]
                if len(parts) == len(row):
                    inline_colon_parts = parts

        if inline_colon_parts:
            for w, seg_label in zip(row, inline_colon_parts):
                if w.get("is_generic"):
                    w["label"] = seg_label
            resolved_output.extend(row)
            continue

        # Left-side row label (strictly to the left of the first widget)
        left_texts = [t for t in same_row_texts if t["x"] < row[0]["rect"][0] - 4]
        row_label = _clean_row_prefix(" ".join(t["text"] for t in left_texts)) if left_texts else ""

        # For each widget on the row, find column header above (if multi-column row or table)
        for w in row:
            if not w.get("is_generic"):
                resolved_output.append(w)
                continue

            x0, y0, x1, y1 = w["rect"]
            xmid = (x0 + x1) / 2.0

            if len(row) == 1 and row_label:
                w["label"] = row_label
                resolved_output.append(w)
                continue

            # Search upward for the nearest column header centered/aligned over this widget
            # Limit search window to 95pt above the widget (handles 2-row and 3-row tables cleanly)
            header_candidates = [
                t for t in text_items
                if y1 + 2.0 <= t["y"] <= y1 + 95.0
                and t["text"].strip() not in {"$", "%", "Yes", "No"}
                and len(t["text"].strip()) <= 45
                and not t["text"].strip().lower().startswith(("please ", "if ", "have ", "are "))
                and (x0 - 25.0) <= (t["x"] + len(t["text"]) * 2.2) <= (x1 + 25.0)
            ]
            # Prefer headers closest vertically above the widget
            header_candidates.sort(key=lambda t: (t["y"] - y1, abs((t["x"] + len(t["text"]) * 2.2) - xmid)))
            col_header = _clean_row_prefix(header_candidates[0]["text"]) if header_candidates else ""

            if row_label and col_header:
                label_text = f"{row_label} — {col_header}"
                if any(k in label_text.lower() for k in ("non-manual work", "manual work", "hazardous work")) and "payroll" not in label_text.lower():
                    label_text = f"Annual Payroll: {label_text}"
                w["label"] = label_text
            elif col_header:
                unlabeled_col_counts[col_header] = unlabeled_col_counts.get(col_header, 0) + 1
                w["label"] = f"{col_header} (Row {unlabeled_col_counts[col_header]})"
            elif row_label:
                w["label"] = row_label
            resolved_output.append(w)

    return resolved_output


class PdfEsignService:
    """
    Sovereign AcroForm PDF parser, prior-year AI pre-fill mapper,
    and flattened signed-PDF + E&O Audit Certificate generator.
    """

    def extract_acroform_fields(self, pdf_bytes: bytes) -> Tuple[List[Dict[str, Any]], bool, str]:
        """
        Inspect a blank carrier PDF and extract all fillable AcroForm fields in visual reading order.
        Returns: `(fields_schema, is_acroform, legal_notice_text)`.
        """
        reader = PdfReader(io.BytesIO(pdf_bytes))
        legal_notice = _extract_legal_notice(reader)

        extracted: List[Dict[str, Any]] = []
        seen_names: Dict[str, Dict[str, Any]] = {}

        for page_idx, page in enumerate(reader.pages):
            annots = page.get("/Annots")
            if not annots:
                continue
            annot_list = _deref(annots) or []
            page_widgets: List[Dict[str, Any]] = []

            for w_idx, annot_ref in enumerate(annot_list):
                annot = _deref(annot_ref)
                if not annot or not hasattr(annot, "get"):
                    continue
                if str(annot.get("/Subtype", "")) != "/Widget":
                    continue

                ft = str(_get_inherited_attr(annot, "/FT") or "")
                ff = int(_get_inherited_attr(annot, "/Ff") or 0)
                # Skip pushbuttons (e.g. green "Reset Form" button)
                if ft == "/Btn" and (ff & (1 << 16)):
                    continue

                raw_rect = _deref(annot.get("/Rect"))
                rect = [round(float(x), 2) for x in raw_rect] if raw_rect and len(raw_rect) == 4 else None

                field_name = _get_full_field_name(annot)
                if not field_name:
                    if rect:
                        field_name = f"field_p{page_idx + 1}_{int(rect[0])}_{int(rect[1])}"
                    else:
                        field_name = f"field_p{page_idx + 1}_{w_idx}"

                tooltip = _get_inherited_attr(annot, "/TU")
                tooltip_str = str(tooltip).strip() if tooltip else None

                # Determine checkbox/radio "on" state name from /AP /N
                on_value = "Yes"
                ap = _deref(annot.get("/AP"))
                if ap and hasattr(ap, "get"):
                    ap_n = _deref(ap.get("/N"))
                    if ap_n and hasattr(ap_n, "keys"):
                        for k in ap_n.keys():
                            ks = str(k).lstrip("/")
                            if ks.lower() != "off":
                                on_value = ks
                                break

                raw_val = _get_inherited_attr(annot, "/V")
                current_val: Any = ""
                if ft == "/Btn":
                    val_str = str(raw_val).lstrip("/") if raw_val is not None else ""
                    as_str = str(annot.get("/AS", "")).lstrip("/")
                    is_checked = (val_str and val_str.lower() != "off") or (as_str and as_str.lower() != "off")
                    is_radio = bool(ff & (1 << 15))
                    if is_radio:
                        current_val = val_str if (val_str and val_str.lower() != "off") else ""
                    else:
                        current_val = bool(is_checked)
                elif raw_val is not None:
                    current_val = str(raw_val).strip()

                options: Optional[List[str]] = None
                if ft == "/Ch":
                    raw_opts = _get_inherited_attr(annot, "/Opt") or []
                    options = []
                    for opt in raw_opts:
                        opt_obj = _deref(opt)
                        if isinstance(opt_obj, (list, tuple)) and opt_obj:
                            options.append(str(opt_obj[-1]))
                        else:
                            options.append(str(opt_obj))

                # Handle multi-widget radio groups sharing the same field_name
                is_radio = (ft == "/Btn") and bool(ff & (1 << 15))
                if field_name in seen_names:
                    existing = seen_names[field_name]
                    if is_radio:
                        existing["field_type"] = "radio"
                        opts = existing.get("options") or []
                        if on_value not in opts:
                            opts.append(on_value)
                        existing["options"] = opts
                        existing.setdefault("widget_rects", {})[on_value] = {"page": page_idx + 1, "rect": rect}
                    continue

                is_generic = _is_generic_field_name(field_name, tooltip_str)
                label = _humanize_field_label(field_name, tooltip_str)
                has_prefill = bool(current_val) if not isinstance(current_val, bool) else current_val
                entry: Dict[str, Any] = {
                    "name": field_name,
                    "label": label,
                    "raw_ft": ft,
                    "is_generic": is_generic,
                    "is_radio": is_radio,
                    "field_type": "radio" if is_radio else "text",
                    "page": page_idx + 1,
                    "rect": rect,
                    "options": [on_value] if is_radio else options,
                    "on_value": on_value if ft == "/Btn" else None,
                    "value": current_val,
                    "prior_value": None,
                    "source_hint": "Pre-filled on blank PDF" if has_prefill else None,
                    "required": False,
                    "requires_confirmation": False,
                    "section": "Application Details",
                }
                if is_radio and rect:
                    entry["widget_rects"] = {on_value: {"page": page_idx + 1, "rect": rect}}

                seen_names[field_name] = entry
                page_widgets.append(entry)

            # Resolve spatial labels from printed PDF text & merge Yes/No checkbox pairs
            text_items = _extract_page_text_items(page)
            resolved_page_widgets = _resolve_spatial_labels_for_page(page_widgets, text_items)

            for entry in resolved_page_widgets:
                ft = entry.pop("raw_ft", "/Tx")
                entry.pop("is_generic", None)
                is_radio_orig = entry.pop("is_radio", False)
                if entry.get("field_type") != "radio":
                    field_type, section, requires_conf = _classify_field(
                        entry["name"], entry["label"], ft, entry.get("rect")
                    )
                    if is_radio_orig:
                        field_type = "radio"
                    entry["field_type"] = field_type
                    entry["section"] = section
                    entry["requires_confirmation"] = requires_conf
                entry["required"] = (
                    entry["field_type"] == "signature"
                    or entry["requires_confirmation"]
                    or ("insured" in entry["label"].lower())
                )
                extracted.append(entry)

        if not extracted:
            return _build_flat_pdf_fallback_fields(), False, legal_notice

        # Sort in visual reading order: page ascending, y descending (top-to-bottom), x ascending
        extracted.sort(
            key=lambda f: (
                f.get("page", 1),
                -round((f["rect"][3] if f.get("rect") else 0) / 10.0),
                f["rect"][0] if f.get("rect") else 0,
            )
        )
        return extracted, True, legal_notice

    async def _extract_prior_pdf_content(self, prior_pdf_bytes: bytes) -> str:
        """Extract text (or run local qwen2.5vl:7b vision OCR on embedded scans) from a prior-year PDF."""
        reader = PdfReader(io.BytesIO(prior_pdf_bytes))
        text_chunks: List[str] = []
        for idx, page in enumerate(reader.pages[:4]):
            try:
                t = (page.extract_text() or "").strip()
                if t:
                    text_chunks.append(f"--- Page {idx + 1} ---\n{t}")
            except Exception:
                pass

        # Also include any AcroForm values if prior PDF was filled electronically
        try:
            fields = reader.get_fields() or {}
            filled_pairs = []
            for k, v in fields.items():
                val = v.get("/V") if hasattr(v, "get") else None
                if val is not None and str(val).strip() and str(val).lstrip("/").lower() != "off":
                    filled_pairs.append(f"{k}: {str(val).lstrip('/')}")
            if filled_pairs:
                text_chunks.append("--- Prior Filled Form Fields ---\n" + "\n".join(filled_pairs))
        except Exception:
            pass

        combined_text = "\n\n".join(text_chunks).strip()
        if len(combined_text) >= 120:
            return combined_text

        # Scanned/handwritten prior PDF: extract page images and read via local qwen2.5vl:7b
        vision_notes: List[str] = []
        for idx, page in enumerate(reader.pages[:2]):
            try:
                images = list(getattr(page, "images", []) or [])
                if not images:
                    continue
                # Pick the largest embedded image on the page (the full scan) and downscale for fast vision OCR
                images.sort(key=lambda im: len(im.data or b""), reverse=True)
                img_bytes = images[0].data
                if not img_bytes:
                    continue
                try:
                    pil_img = Image.open(io.BytesIO(img_bytes)).convert("RGB")
                    pil_img.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
                    out_buf = io.BytesIO()
                    pil_img.save(out_buf, format="JPEG", quality=82, optimize=True)
                    img_bytes = out_buf.getvalue()
                except Exception as resize_exc:
                    logger.warning(f"Prior PDF image downscale fallback: {resize_exc}")

                b64 = base64.b64encode(img_bytes).decode("ascii")
                prompt = (
                    "Read this scanned Canadian commercial insurance renewal application carefully, "
                    "including ALL handwritten numbers, revenue figures (Domestic, USA, Other Territory for both Last complete financial year and Current financial year estimate), "
                    "annual payroll figures (Non-Manual, Manual, Hazardous for At your premises and Away from your premises), "
                    "number of employees/subcontractors, checked Yes/No boxes, activity changes, "
                    "named insured, position/title, printed name, and date. "
                    "Return a clear structured list of every row/column label and its exact handwritten or printed value."
                )
                async with httpx.AsyncClient(timeout=90.0, headers=ollama_client._get_headers()) as client:
                    resp = await client.post(
                        f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/generate",
                        json={
                            "model": settings.VISION_MODEL,
                            "prompt": prompt,
                            "images": [b64],
                            "stream": False,
                            "options": {"temperature": 0.1},
                        },
                    )
                    if resp.status_code == 200:
                        txt = (resp.json().get("response") or "").strip()
                        if txt:
                            vision_notes.append(f"--- Scanned Page {idx + 1} (Vision OCR) ---\n{txt}")
            except Exception as exc:
                logger.warning(f"Prior PDF vision OCR skipped on page {idx + 1}: {exc}")

        return "\n\n".join(vision_notes).strip() or combined_text

    async def prefill_fields(
        self,
        fields: List[Dict[str, Any]],
        client_obj: Any,
        prior_pdf_bytes: Optional[bytes] = None,
        prior_saved_values: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Instantly pre-fill blank PDF fields from:
        1. Values already pre-typed on the blank PDF (preserved as-is).
        2. The Client record (name, address, email, phone, primary contact).
        3. The client's previously saved/signed applications in the database (exact/normalized label match),
           so once entered once, future renewals auto-populate instantaneously with zero OCR.
        """
        # 1. Deterministic Client Profile pre-fill (only for empty fields)
        if client_obj:
            for f in fields:
                if f.get("value"):
                    continue
                low = f"{f['name']} {f['label']}".lower()
                if f["field_type"] in ("text", "textarea"):
                    if any(k in low for k in ("named insured", "name insured", "insured name", "applicant company", "company name")) and client_obj.name:
                        f["value"] = client_obj.name
                        f["source_hint"] = "Client profile"
                    elif "address" in low and getattr(client_obj, "address", None):
                        f["value"] = client_obj.address
                        f["source_hint"] = "Client profile"
                    elif "email" in low and client_obj.email:
                        f["value"] = client_obj.email
                        f["source_hint"] = "Client profile"
                    elif "phone" in low and client_obj.phone:
                        f["value"] = client_obj.phone
                        f["source_hint"] = "Client profile"
                    elif any(k in low for k in ("print name", "printed name", "contact name")) and client_obj.primary_contact:
                        f["value"] = client_obj.primary_contact
                        f["source_hint"] = "Client profile"

        # 2. Instant DB History pre-fill from client's prior saved/signed applications (no OCR)
        if prior_saved_values:
            norm_saved = {
                re.sub(r"[^a-z0-9]+", " ", str(k).lower()).strip(): v
                for k, v in prior_saved_values.items()
                if v not in (None, "", False)
            }
            for f in fields:
                if f["field_type"] in ("signature", "date") or f.get("requires_confirmation"):
                    continue
                if f.get("value"):
                    continue
                norm_label = re.sub(r"[^a-z0-9]+", " ", str(f.get("label") or "").lower()).strip()
                norm_name = re.sub(r"[^a-z0-9]+", " ", str(f.get("name") or "").lower()).strip()
                matched_val = norm_saved.get(norm_label) or norm_saved.get(norm_name)
                if matched_val not in (None, "", False):
                    f["value"] = matched_val
                    f["prior_value"] = matched_val
                    f["source_hint"] = "Saved from prior application"

        # 3. Optional digital-text prior PDF mapping (only when embedded text is present; skips slow handwriting OCR)
        if prior_pdf_bytes:
            reader = PdfReader(io.BytesIO(prior_pdf_bytes))
            text_parts = []
            for p in reader.pages[:4]:
                try:
                    t = (p.extract_text() or "").strip()
                    if t:
                        text_parts.append(t)
                except Exception:
                    pass
            prior_text = "\n\n".join(text_parts).strip()
            if len(prior_text) >= 40:
                mappable_fields = [
                    {
                        "name": f["name"],
                        "label": f["label"],
                        "field_type": f["field_type"],
                        "current_value": f.get("value"),
                    }
                    for f in fields
                    if f["field_type"] not in ("signature", "date") and not f.get("requires_confirmation")
                ]
                prompt = (
                    "Map values from the prior digital application text onto the target blank form fields. "
                    "Return ONLY a JSON object mapping exact `name` -> string value. Do not invent values.\n\n"
                    f"Target Fields:\n{json.dumps(mappable_fields, indent=2)}\n\n"
                    f"Prior Application Text:\n{prior_text[:5000]}"
                )
                llm_raw = await ollama_client.generate(
                    prompt=prompt,
                    system="You output strict JSON only with no markdown fences.",
                    timeout=30.0,
                )
                if llm_raw:
                    try:
                        cleaned_json = re.sub(r"^```(?:json)?\s*|\s*```$", "", llm_raw.strip(), flags=re.S)
                        match_obj = re.search(r"\{[\s\S]*\}", cleaned_json)
                        if match_obj:
                            mapped = json.loads(match_obj.group(0))
                            if isinstance(mapped, dict):
                                for f in fields:
                                    if f["field_type"] in ("signature", "date") or f.get("requires_confirmation") or f.get("value"):
                                        continue
                                    new_val = mapped.get(f["name"])
                                    if new_val is not None and str(new_val).strip() != "":
                                        f["value"] = new_val
                                        f["prior_value"] = new_val
                                        f["source_hint"] = "Carried from prior PDF — verify"
                    except Exception as exc:
                        logger.warning(f"Prior PDF JSON mapping parse skipped: {exc}")

        return fields

    def _decode_signature_image(self, signature_data_url: Optional[str]) -> Optional[ImageReader]:
        if not signature_data_url or "," not in signature_data_url:
            return None
        try:
            b64_part = signature_data_url.split(",", 1)[1]
            raw_png = base64.b64decode(b64_part)
            img = Image.open(io.BytesIO(raw_png)).convert("RGBA")
            # Trim excess transparent margin around drawn signature
            bbox = img.getbbox()
            if bbox:
                img = img.crop(bbox)
            out_buf = io.BytesIO()
            img.save(out_buf, format="PNG")
            out_buf.seek(0)
            return ImageReader(out_buf)
        except Exception as exc:
            logger.warning(f"Unable to decode drawn signature PNG: {exc}")
            return None

    def fill_native_acroform_pdf(
        self,
        blank_pdf_bytes: bytes,
        fields_schema: List[Dict[str, Any]],
        current_values: Optional[Dict[str, Any]] = None,
        signer_name: Optional[str] = None,
        signer_position: Optional[str] = None,
        signed_date: Optional[str] = None,
    ) -> bytes:
        """
        Populate values directly into the PDF's native AcroForm fields (keeping them editable)
        so the PDF can be opened directly in Adobe/Chrome/SignuDoc with native form fields intact.
        """
        reader = PdfReader(io.BytesIO(blank_pdf_bytes))
        writer = PdfWriter()
        writer.clone_document_from_reader(reader)
        vals = current_values or {}

        # Build field-name -> PDF value dict per page
        per_page_updates: Dict[int, Dict[str, Any]] = {}
        for f in fields_schema:
            ftype = f.get("field_type", "text")
            if ftype == "signature":
                continue
            fname = f["name"]
            page_idx = max(0, int(f.get("page", 1)) - 1)
            val = vals.get(fname, f.get("value", ""))

            low = f"{fname} {f.get('label', '')}".lower()
            if ftype == "date" and signed_date and not val:
                val = signed_date
            elif f.get("section") == "Applicant Signature & Declaration" and ftype == "text":
                if any(k in low for k in ("print name", "printed name", "applicant name")) and signer_name and not val:
                    val = signer_name
                elif "position" in low and signer_position and not val:
                    val = signer_position

            # Handle merged Yes/No checkbox pairs (`checkbox1__checkbox2`)
            if ftype == "radio" and "__" in fname:
                yes_name, no_name = fname.split("__", 1)
                on_val = f.get("on_value") or "Yes"
                if not on_val.startswith("/"):
                    on_val = f"/{on_val}"
                chosen = str(val or "").strip().lower()
                if chosen == "yes":
                    per_page_updates.setdefault(page_idx, {})[yes_name] = on_val
                    per_page_updates.setdefault(page_idx, {})[no_name] = "/Off"
                elif chosen == "no":
                    per_page_updates.setdefault(page_idx, {})[yes_name] = "/Off"
                    per_page_updates.setdefault(page_idx, {})[no_name] = on_val
                continue

            if ftype == "checkbox":
                on_val = f.get("on_value") or "Yes"
                if not on_val.startswith("/"):
                    on_val = f"/{on_val}"
                checked = val in (True, "true", "True", "yes", "Yes", "1", f.get("on_value"))
                per_page_updates.setdefault(page_idx, {})[fname] = on_val if checked else "/Off"
                continue

            if val is not None and str(val).strip() != "":
                per_page_updates.setdefault(page_idx, {})[fname] = str(val).strip()

        for page_idx, field_map in per_page_updates.items():
            if page_idx < len(writer.pages) and field_map:
                try:
                    writer.update_page_form_field_values(
                        writer.pages[page_idx],
                        field_map,
                        auto_regenerate=False,
                    )
                except Exception as exc:
                    logger.warning(f"AcroForm native fill warning on page {page_idx + 1}: {exc}")

        writer.set_need_appearances_writer(True)
        out_buf = io.BytesIO()
        writer.write(out_buf)
        return out_buf.getvalue()

    def render_filled_preview_pdf(
        self,
        blank_pdf_bytes: bytes,
        fields_schema: List[Dict[str, Any]],
        is_acroform: bool,
        current_values: Optional[Dict[str, Any]] = None,
        signer_name: Optional[str] = None,
        signer_position: Optional[str] = None,
        signed_date: Optional[str] = None,
    ) -> bytes:
        """
        Render a clean live preview of the official carrier PDF with all current values
        and Yes/No checkmarks stamped into their exact AcroForm box coordinates (without
        adding a signature or Audit Certificate page). Also ready for external signing tools like SignuDoc.
        """
        reader = PdfReader(io.BytesIO(blank_pdf_bytes))
        writer = PdfWriter()
        vals = current_values or {}

        fields_by_page: Dict[int, List[Dict[str, Any]]] = {}
        for f in fields_schema:
            fields_by_page.setdefault(int(f.get("page", 1)), []).append(f)

        for idx, page in enumerate(reader.pages):
            page_num = idx + 1
            width = float(page.mediabox.width)
            height = float(page.mediabox.height)
            page_fields = fields_by_page.get(page_num, [])

            if "/Annots" in page:
                annots_obj = _deref(page["/Annots"])
                if annots_obj:
                    non_widgets = [
                        a for a in annots_obj
                        if str(_deref(a).get("/Subtype", "")) != "/Widget"
                    ]
                    if non_widgets:
                        page[NameObject("/Annots")] = non_widgets
                    else:
                        del page[NameObject("/Annots")]

            writer_page = writer.add_page(page)

            if is_acroform and page_fields:
                overlay_buf = io.BytesIO()
                c = canvas.Canvas(overlay_buf, pagesize=(width, height))

                for f in page_fields:
                    rect = f.get("rect")
                    fname = f["name"]
                    ftype = f.get("field_type", "text")
                    if ftype == "signature":
                        continue

                    val = vals.get(fname, f.get("value", ""))
                    low = f"{fname} {f.get('label', '')}".lower()
                    if ftype == "date" and signed_date:
                        val = signed_date
                    elif f.get("section") == "Applicant Signature & Declaration" and ftype == "text":
                        if any(k in low for k in ("print name", "printed name", "applicant name")) and signer_name:
                            val = signer_name
                        elif "position" in low and signer_position:
                            val = signer_position

                    if ftype == "checkbox" and rect:
                        checked = val in (True, "true", "True", "yes", "Yes", "1", f.get("on_value"))
                        if checked:
                            x0, y0, x1, y1 = rect
                            cx = (x0 + x1) / 2.0
                            cy = (y0 + y1) / 2.0
                            c.setStrokeColor(colors.HexColor("#0F172A"))
                            c.setLineWidth(1.6)
                            r = min(x1 - x0, y1 - y0) * 0.28
                            c.line(cx - r, cy, cx - r * 0.2, cy - r * 0.85)
                            c.line(cx - r * 0.2, cy - r * 0.85, cx + r * 1.05, cy + r * 0.9)
                        continue

                    if ftype == "radio":
                        widget_rects = f.get("widget_rects") or {}
                        chosen = str(val or "")
                        target = widget_rects.get(chosen)
                        if target and target.get("page") == page_num and target.get("rect"):
                            x0, y0, x1, y1 = target["rect"]
                            cx = (x0 + x1) / 2.0
                            cy = (y0 + y1) / 2.0
                            c.setStrokeColor(colors.HexColor("#0F172A"))
                            c.setLineWidth(1.6)
                            r = min(x1 - x0, y1 - y0) * 0.28
                            c.line(cx - r, cy, cx - r * 0.2, cy - r * 0.85)
                            c.line(cx - r * 0.2, cy - r * 0.85, cx + r * 1.05, cy + r * 0.9)
                        continue

                    if rect and val is not None and str(val).strip() != "":
                        x0, y0, x1, y1 = rect
                        box_w = max(16.0, x1 - x0)
                        box_h = max(10.0, y1 - y0)
                        c.setFillColor(colors.white)
                        c.rect(x0 + 0.5, y0 + 0.5, box_w - 1, box_h - 1, fill=1, stroke=0)

                        c.setFillColor(colors.HexColor("#0F172A"))
                        text_str = str(val).strip()
                        if ftype == "textarea" or box_h > 28:
                            c.setFont("Helvetica", 8.5)
                            y_cursor = y1 - 10
                            for line in text_str.splitlines():
                                while line and y_cursor >= y0 + 3:
                                    max_chars = max(12, int(box_w / 4.8))
                                    c.drawString(x0 + 3, y_cursor, line[:max_chars])
                                    line = line[max_chars:]
                                    y_cursor -= 10
                        else:
                            font_size = min(10.0, max(7.5, box_h * 0.62))
                            c.setFont("Helvetica", font_size)
                            c.drawString(x0 + 3, y0 + (box_h - font_size) / 2.0 + 1.5, text_str[:110])

                c.save()
                overlay_buf.seek(0)
                overlay_reader = PdfReader(overlay_buf)
                writer_page.merge_page(overlay_reader.pages[0])

        out_buf = io.BytesIO()
        writer.write(out_buf)
        return out_buf.getvalue()

    def render_signed_pdf_with_audit_certificate(
        self,
        blank_pdf_bytes: bytes,
        fields_schema: List[Dict[str, Any]],
        is_acroform: bool,
        submitted_values: Dict[str, Any],
        signer_name: str,
        signer_position: Optional[str],
        signer_email: Optional[str],
        signed_date: str,
        signature_data_url: Optional[str],
        typed_signature: Optional[str],
        audit_meta: Dict[str, Any],
    ) -> Tuple[bytes, str]:
        """
        Stamp confirmed values + signature onto the official carrier PDF, flatten interactive widgets,
        and append a formal Electronic Signature & E&O Audit Certificate page.
        Returns `(final_pdf_bytes, sha256_hex)`.
        """
        reader = PdfReader(io.BytesIO(blank_pdf_bytes))
        writer = PdfWriter()
        sig_reader = self._decode_signature_image(signature_data_url)

        # Group fields by 1-indexed page number
        fields_by_page: Dict[int, List[Dict[str, Any]]] = {}
        sig_field_drawn = False
        for f in fields_schema:
            fields_by_page.setdefault(int(f.get("page", 1)), []).append(f)

        for idx, page in enumerate(reader.pages):
            page_num = idx + 1
            width = float(page.mediabox.width)
            height = float(page.mediabox.height)
            page_fields = fields_by_page.get(page_num, [])

            # Flatten interactive widget annotations on this page before attaching to writer
            if "/Annots" in page:
                annots_obj = _deref(page["/Annots"])
                if annots_obj:
                    non_widgets = [
                        a for a in annots_obj
                        if str(_deref(a).get("/Subtype", "")) != "/Widget"
                    ]
                    if non_widgets:
                        page[NameObject("/Annots")] = non_widgets
                    else:
                        del page[NameObject("/Annots")]

            writer_page = writer.add_page(page)

            if is_acroform and page_fields:
                overlay_buf = io.BytesIO()
                c = canvas.Canvas(overlay_buf, pagesize=(width, height))

                for f in page_fields:
                    rect = f.get("rect")
                    fname = f["name"]
                    ftype = f.get("field_type", "text")
                    val = submitted_values.get(fname, f.get("value", ""))

                    # Always stamp confirmed signer name / position / date on Applicant Signature & Declaration fields
                    low = f"{fname} {f.get('label', '')}".lower()
                    if ftype == "date" and signed_date:
                        val = signed_date
                    elif f.get("section") == "Applicant Signature & Declaration" and ftype == "text":
                        if any(k in low for k in ("print name", "printed name", "applicant name")) and signer_name:
                            val = signer_name
                        elif "position" in low and signer_position:
                            val = signer_position

                    if ftype == "signature" and rect:
                        x0, y0, x1, y1 = rect
                        box_w = max(20.0, x1 - x0)
                        box_h = max(14.0, y1 - y0)
                        if sig_reader:
                            c.drawImage(
                                sig_reader,
                                x0 + 2,
                                y0 + 1,
                                width=box_w - 4,
                                height=box_h - 2,
                                preserveAspectRatio=True,
                                mask="auto",
                            )
                        elif typed_signature or signer_name:
                            c.setFillColor(colors.HexColor("#0F172A"))
                            c.setFont("Times-BoldItalic", min(15, max(10, box_h * 0.65)))
                            c.drawString(x0 + 4, y0 + box_h * 0.28, (typed_signature or signer_name)[:48])
                        sig_field_drawn = True
                        continue

                    if ftype == "checkbox" and rect:
                        checked = val in (True, "true", "True", "yes", "Yes", "1", f.get("on_value"))
                        if checked:
                            x0, y0, x1, y1 = rect
                            cx = (x0 + x1) / 2.0
                            cy = (y0 + y1) / 2.0
                            c.setStrokeColor(colors.HexColor("#0F172A"))
                            c.setLineWidth(1.6)
                            r = min(x1 - x0, y1 - y0) * 0.28
                            c.line(cx - r, cy, cx - r * 0.2, cy - r * 0.85)
                            c.line(cx - r * 0.2, cy - r * 0.85, cx + r * 1.05, cy + r * 0.9)
                        continue

                    if ftype == "radio":
                        widget_rects = f.get("widget_rects") or {}
                        chosen = str(val or "")
                        target = widget_rects.get(chosen)
                        if target and target.get("page") == page_num and target.get("rect"):
                            x0, y0, x1, y1 = target["rect"]
                            cx = (x0 + x1) / 2.0
                            cy = (y0 + y1) / 2.0
                            c.setStrokeColor(colors.HexColor("#0F172A"))
                            c.setLineWidth(1.6)
                            r = min(x1 - x0, y1 - y0) * 0.28
                            c.line(cx - r, cy, cx - r * 0.2, cy - r * 0.85)
                            c.line(cx - r * 0.2, cy - r * 0.85, cx + r * 1.05, cy + r * 0.9)
                        continue

                    if rect and val is not None and str(val).strip() != "":
                        x0, y0, x1, y1 = rect
                        box_w = max(16.0, x1 - x0)
                        box_h = max(10.0, y1 - y0)
                        c.setFillColor(colors.white)
                        c.rect(x0 + 0.5, y0 + 0.5, box_w - 1, box_h - 1, fill=1, stroke=0)

                        c.setFillColor(colors.HexColor("#0F172A"))
                        text_str = str(val).strip()
                        if ftype == "textarea" or box_h > 28:
                            c.setFont("Helvetica", 8.5)
                            y_cursor = y1 - 10
                            for line in text_str.splitlines():
                                while line and y_cursor >= y0 + 3:
                                    max_chars = max(12, int(box_w / 4.8))
                                    c.drawString(x0 + 3, y_cursor, line[:max_chars])
                                    line = line[max_chars:]
                                    y_cursor -= 10
                        else:
                            font_size = min(10.0, max(7.5, box_h * 0.62))
                            c.setFont("Helvetica", font_size)
                            c.drawString(x0 + 3, y0 + (box_h - font_size) / 2.0 + 1.5, text_str[:110])

                if not sig_field_drawn and page_num == len(reader.pages):
                    if sig_reader:
                        c.drawImage(sig_reader, 110, 82, width=165, height=30, preserveAspectRatio=True, mask="auto")
                    elif typed_signature or signer_name:
                        c.setFillColor(colors.HexColor("#0F172A"))
                        c.setFont("Times-BoldItalic", 14)
                        c.drawString(110, 90, (typed_signature or signer_name)[:48])
                    sig_field_drawn = True

                c.save()
                overlay_buf.seek(0)
                overlay_reader = PdfReader(overlay_buf)
                writer_page.merge_page(overlay_reader.pages[0])

        # If flat PDF fallback, append a clean Renewal Confirmation Summary page before the Audit Certificate
        if not is_acroform:
            summary_buf = io.BytesIO()
            sc = canvas.Canvas(summary_buf, pagesize=letter)
            w, h = letter
            sc.setFillColor(colors.HexColor("#0F172A"))
            sc.setFont("Helvetica-Bold", 15)
            sc.drawString(48, h - 54, "CONFIRMED RENEWAL APPLICATION RESPONSES")
            sc.setFont("Helvetica", 9.5)
            sc.setFillColor(colors.HexColor("#475569"))
            sc.drawString(48, h - 72, f"Document: {audit_meta.get('title', 'Renewal Application')}  |  Client: {audit_meta.get('client_name', '')}")
            sc.setStrokeColor(colors.HexColor("#E2E8F0"))
            sc.line(48, h - 82, w - 48, h - 82)

            y = h - 106
            for f in fields_schema:
                val = submitted_values.get(f["name"], f.get("value", ""))
                if isinstance(val, bool):
                    val = "Yes" if val else "No"
                if y < 120:
                    sc.showPage()
                    y = h - 60
                sc.setFont("Helvetica-Bold", 9.5)
                sc.setFillColor(colors.HexColor("#334155"))
                sc.drawString(48, y, f"{f['label']}:")
                sc.setFont("Helvetica", 9.5)
                sc.setFillColor(colors.HexColor("#0F172A"))
                sc.drawString(48, y - 13, str(val or "—")[:95])
                y -= 32

            sc.save()
            summary_buf.seek(0)
            for p in PdfReader(summary_buf).pages:
                writer.add_page(p)

        # Compute pre-certificate content hash
        pre_buf = io.BytesIO()
        writer.write(pre_buf)
        content_sha256 = hashlib.sha256(pre_buf.getvalue()).hexdigest()

        # Append Final Page: Electronic Signature & E&O Audit Certificate
        cert_buf = io.BytesIO()
        cc = canvas.Canvas(cert_buf, pagesize=letter)
        w, h = letter

        # Header banner
        cc.setFillColor(colors.HexColor("#0F172A"))
        cc.rect(0, h - 86, w, 86, fill=1, stroke=0)
        cc.setFillColor(colors.white)
        cc.setFont("Helvetica-Bold", 16)
        cc.drawString(46, h - 42, "ELECTRONIC SIGNATURE & E&O AUDIT CERTIFICATE")
        cc.setFont("Helvetica", 9.5)
        cc.setFillColor(colors.HexColor("#CBD5E1"))
        cc.drawString(46, h - 62, f"Issued by TwinCover Sovereign E-Sign  •  Brokerage: {audit_meta.get('agency_name', 'TwinCover Commercial Advisors')}")

        y = h - 118
        cc.setFillColor(colors.HexColor("#0F172A"))
        cc.setFont("Helvetica-Bold", 11)
        cc.drawString(46, y, "1. Document & Signer Summary")
        y -= 10
        cc.setStrokeColor(colors.HexColor("#E2E8F0"))
        cc.line(46, y, w - 46, y)
        y -= 18

        rows = [
            ("Document Title", audit_meta.get("title") or "Renewal Application"),
            ("Original File", audit_meta.get("blank_pdf_filename") or "application.pdf"),
            ("Named Insured / Client", audit_meta.get("client_name") or "Commercial Account"),
            ("Signer Printed Name", signer_name or "—"),
            ("Signer Position / Title", signer_position or "—"),
            ("Signer Email", signer_email or "—"),
            ("Signed Date (Declared)", signed_date or "—"),
            ("Broker / Producer", f"{audit_meta.get('broker_name', '')} ({audit_meta.get('broker_email', '')})"),
            ("Request Reference ID", f"SIG-{audit_meta.get('request_id', '')} / Token {str(audit_meta.get('token', ''))[:12]}..."),
        ]
        for k, v in rows:
            cc.setFont("Helvetica-Bold", 9)
            cc.setFillColor(colors.HexColor("#475569"))
            cc.drawString(46, y, f"{k}:")
            cc.setFont("Helvetica", 9)
            cc.setFillColor(colors.HexColor("#0F172A"))
            cc.drawString(185, y, str(v)[:72])
            y -= 16

        y -= 10
        cc.setFont("Helvetica-Bold", 11)
        cc.setFillColor(colors.HexColor("#0F172A"))
        cc.drawString(46, y, "2. Captured Electronic Signature")
        y -= 10
        cc.setStrokeColor(colors.HexColor("#E2E8F0"))
        cc.line(46, y, w - 46, y)
        y -= 74

        cc.setFillColor(colors.HexColor("#F8FAFC"))
        cc.setStrokeColor(colors.HexColor("#CBD5E1"))
        cc.roundRect(46, y, 270, 62, 6, fill=1, stroke=1)
        if sig_reader:
            cc.drawImage(sig_reader, 56, y + 8, width=250, height=46, preserveAspectRatio=True, mask="auto")
        else:
            cc.setFillColor(colors.HexColor("#0F172A"))
            cc.setFont("Times-BoldItalic", 18)
            cc.drawString(62, y + 24, (typed_signature or signer_name or "Signed Electronically")[:36])

        cc.setFont("Helvetica", 8.5)
        cc.setFillColor(colors.HexColor("#475569"))
        cc.drawString(332, y + 42, f"Signed UTC: {audit_meta.get('signed_at', '')}")
        cc.drawString(332, y + 26, f"IP Address: {audit_meta.get('signer_ip', 'unknown')}")
        cc.drawString(332, y + 10, f"Consent: Electronic signature & contract binding accepted")

        y -= 28
        cc.setFont("Helvetica-Bold", 11)
        cc.setFillColor(colors.HexColor("#0F172A"))
        cc.drawString(46, y, "3. Timestamped Audit Trail & Cryptographic Provenance")
        y -= 10
        cc.setStrokeColor(colors.HexColor("#E2E8F0"))
        cc.line(46, y, w - 46, y)
        y -= 18

        events = [
            ("Created & Prepared", audit_meta.get("created_at") or "—"),
            ("First Viewed by Signer", audit_meta.get("viewed_at") or audit_meta.get("signed_at") or "—"),
            ("Signed & Sealed (UTC)", audit_meta.get("signed_at") or "—"),
            ("Signer IP Address", audit_meta.get("signer_ip") or "unknown"),
            ("Signer User-Agent", str(audit_meta.get("signer_user_agent") or "unknown")[:78]),
            ("Document SHA-256", content_sha256),
        ]
        for k, v in events:
            cc.setFont("Helvetica-Bold", 8.5)
            cc.setFillColor(colors.HexColor("#475569"))
            cc.drawString(46, y, f"{k}:")
            cc.setFont("Courier" if "SHA" in k else "Helvetica", 8 if "SHA" in k else 8.5)
            cc.setFillColor(colors.HexColor("#0F172A"))
            cc.drawString(185, y, str(v)[:78])
            y -= 15

        y -= 12
        cc.setFont("Helvetica-Bold", 10)
        cc.setFillColor(colors.HexColor("#0F172A"))
        cc.drawString(46, y, "4. Applicant Legal Attestation")
        y -= 14
        cc.setFont("Helvetica", 8)
        cc.setFillColor(colors.HexColor("#334155"))
        notice = (audit_meta.get("legal_notice_text") or DEFAULT_LEGAL_NOTICE).replace("\n", " ")
        for i in range(0, min(len(notice), 640), 96):
            if y < 56:
                break
            cc.drawString(46, y, notice[i:i + 96].strip())
            y -= 11

        cc.save()
        cert_buf.seek(0)
        for p in PdfReader(cert_buf).pages:
            writer.add_page(p)

        final_buf = io.BytesIO()
        writer.write(final_buf)
        final_bytes = final_buf.getvalue()
        final_sha256 = hashlib.sha256(final_bytes).hexdigest()
        return final_bytes, final_sha256


pdf_esign_service = PdfEsignService()
