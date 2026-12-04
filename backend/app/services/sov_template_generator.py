"""
Executive-grade Fillable Statement of Values (SOV) AcroForm PDF Generator.

Generates a clean, landscape US Letter (11" x 8.5") commercial property Statement of Values
with native AcroForm fields that integrate seamlessly with TwinCover's Direct In-PDF Editor,
Client Signing Link, DB renewal history persistence, and Evidence Vault.
"""
import io
from typing import Optional

from reportlab.lib import colors
from reportlab.lib.pagesizes import landscape, letter
from reportlab.pdfgen import canvas


def _wrap_text(c: canvas.Canvas, text: str, font_name: str, font_size: float, max_width: float):
    words = text.split()
    lines = []
    current = ""
    for w in words:
        candidate = f"{current} {w}".strip()
        if c.stringWidth(candidate, font_name, font_size) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = w
    if current:
        lines.append(current)
    return lines


def generate_statement_of_values_pdf(
    agency_name: str = "Ocean Falls Insurance Services",
    agency_subtitle: str = "Commercial Insurance & Risk Advisory  |  oceanfallsinsurance.com",
    default_valuation_basis: str = "Replacement Cost (Stock ACV) - 90% Co-Insurance",
) -> bytes:
    """Build a crisp, executive fillable AcroForm Statement of Values PDF."""
    buf = io.BytesIO()
    width, height = landscape(letter)  # 792 x 612 pt
    c = canvas.Canvas(buf, pagesize=(width, height))
    c.setTitle(f"{agency_name} — Statement of Values")
    c.setAuthor(agency_name)

    # Executive Color Palette (matches TwinFlow Executive Light Theme)
    NAVY = colors.HexColor("#0F172A")
    BRAND_BLUE = colors.HexColor("#1D4ED8")
    ACCENT_BLUE = colors.HexColor("#2563EB")
    SLATE = colors.HexColor("#475569")
    MUTED = colors.HexColor("#64748B")
    BORDER = colors.HexColor("#CBD5E1")
    LIGHT_BG = colors.HexColor("#F8FAFC")
    SOFT_BLUE_BG = colors.HexColor("#EFF6FF")
    WARN_BG = colors.HexColor("#FEF2F2")
    WARN_BORDER = colors.HexColor("#FECACA")
    WARN_TEXT = colors.HexColor("#991B1B")
    FIELD_FILL = colors.HexColor("#FFFFFF")
    FIELD_BORDER = colors.HexColor("#CBD5E1")

    margin = 36

    # ── Top Accent Bars ────────────────────────────────────────────────────────
    c.setFillColor(NAVY)
    c.rect(0, height - 10, width, 10, stroke=0, fill=1)
    c.setFillColor(ACCENT_BLUE)
    c.rect(0, height - 13, width, 3, stroke=0, fill=1)

    # ── Executive Header ───────────────────────────────────────────────────────
    header_top = height - 42
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 17)
    c.drawString(margin, header_top, agency_name.upper())
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 8.5)
    c.drawString(margin, header_top - 13, agency_subtitle)

    c.setFillColor(BRAND_BLUE)
    c.setFont("Helvetica-Bold", 18)
    c.drawRightString(width - margin, header_top, "STATEMENT OF VALUES")
    c.setFillColor(SLATE)
    c.setFont("Helvetica", 8.5)
    c.drawRightString(width - margin, header_top - 13, "Commercial Property Schedule & Valuation Confirmation")

    # Divider line
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.8)
    c.line(margin, header_top - 22, width - margin, header_top - 22)

    # ── Account Information Strip (AcroForm Fields) ────────────────────────────
    info_y = header_top - 64
    c.setFillColor(LIGHT_BG)
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.75)
    c.roundRect(margin, info_y, width - 2 * margin, 36, 4, stroke=1, fill=1)

    # Field layout inside info strip: Named Insured | Effective/Renewal Date | File / Policy Ref | Valuation Basis
    fields_row = [
        ("Named_Insured", "Named Insured", margin + 8, 228, ""),
        ("Effective_Date", "Effective / Renewal Date", margin + 244, 118, ""),
        ("Policy_Reference", "File / Policy Reference", margin + 370, 118, ""),
        ("Valuation_Basis", "Valuation Basis", margin + 496, 216, default_valuation_basis),
    ]
    for fname, label, fx, fw, default_val in fields_row:
        c.setFillColor(MUTED)
        c.setFont("Helvetica-Bold", 7.2)
        c.drawString(fx, info_y + 24.5, label.upper())
        c.acroForm.textfield(
            name=fname,
            tooltip=label,
            x=fx,
            y=info_y + 4.5,
            width=fw,
            height=17,
            value=default_val,
            fontName="Helvetica",
            fontSize=8.3 if fname == "Valuation_Basis" else 9,
            borderWidth=0.6,
            borderColor=FIELD_BORDER,
            fillColor=FIELD_FILL,
            textColor=NAVY,
        )

    # ── Property Schedule Table ────────────────────────────────────────────────
    table_top = info_y - 12
    table_w = width - 2 * margin  # 720 pt

    # Column widths summing to 720 pt
    cols = [
        ("loc_num", "LOC #", 40, "center"),
        ("address", "LOCATION ADDRESS (STREET, SUITE, CITY, PROVINCE, POSTAL CODE)", 276, "left"),
        ("building_tib", "BUILDING / TIB ($)", 82, "right"),
        ("equipment", "EQUIPMENT ($)", 80, "right"),
        ("stock", "STOCK ($)", 74, "right"),
        ("contents", "CONTENTS OF EVERY DESC. ($)", 90, "right"),
        ("total", "TOTAL ($)", 78, "right"),
    ]

    header_h = 24
    row_h = 26
    num_rows = 3
    total_row_h = 26

    # Table Header Bar
    c.setFillColor(NAVY)
    c.rect(margin, table_top - header_h, table_w, header_h, stroke=0, fill=1)

    cx = margin
    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 7.3)
    for key, title, cw, align in cols:
        if key == "contents":
            c.drawCentredString(cx + cw / 2, table_top - 10.5, "CONTENTS OF")
            c.drawCentredString(cx + cw / 2, table_top - 19.5, "EVERY DESC. ($)")
        elif key == "building_tib":
            c.drawCentredString(cx + cw / 2, table_top - 10.5, "BUILDING /")
            c.drawCentredString(cx + cw / 2, table_top - 19.5, "TIB ($)")
        elif align == "left":
            c.drawString(cx + 6, table_top - 15, title)
        else:
            c.drawCentredString(cx + cw / 2, table_top - 15, title)
        cx += cw

    # Data Rows (3 locations)
    curr_y = table_top - header_h
    for r_idx in range(1, num_rows + 1):
        row_bottom = curr_y - row_h
        c.setFillColor(colors.white if r_idx % 2 == 1 else LIGHT_BG)
        c.setStrokeColor(BORDER)
        c.setLineWidth(0.6)
        c.rect(margin, row_bottom, table_w, row_h, stroke=1, fill=1)

        cx = margin
        for key, title, cw, _align in cols:
            if cx > margin:
                c.setStrokeColor(BORDER)
                c.setLineWidth(0.5)
                c.line(cx, row_bottom, cx, curr_y)

            pretty_col = {
                "loc_num": "Location #",
                "address": "Location Address",
                "building_tib": "Building / Tenants Improvements",
                "equipment": "Equipment",
                "stock": "Stock",
                "contents": "Contents of Every Description",
                "total": "Total Insured Value",
            }[key]

            c.acroForm.textfield(
                name=f"Loc_{r_idx}_{key}",
                tooltip=f"Location {r_idx} - {pretty_col}",
                x=cx + 3,
                y=row_bottom + 4,
                width=cw - 6,
                height=row_h - 8,
                value=str(r_idx) if (key == "loc_num" and r_idx == 1) else "",
                fontName="Helvetica",
                fontSize=9,
                borderWidth=0.4,
                borderColor=colors.HexColor("#E2E8F0"),
                fillColor=FIELD_FILL,
                textColor=NAVY,
            )
            cx += cw

        curr_y = row_bottom

    # Totals Row
    tot_bottom = curr_y - total_row_h
    c.setFillColor(SOFT_BLUE_BG)
    c.setStrokeColor(ACCENT_BLUE)
    c.setLineWidth(0.9)
    c.rect(margin, tot_bottom, table_w, total_row_h, stroke=1, fill=1)

    # Label spanning first 2 columns
    label_span = cols[0][2] + cols[1][2]
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 9)
    c.drawRightString(margin + label_span - 10, tot_bottom + 9.5, "TOTAL INSURED VALUES ($)")

    cx = margin + label_span
    for key, _title, cw, _align in cols[2:]:
        c.setStrokeColor(colors.HexColor("#BFDBFE"))
        c.setLineWidth(0.6)
        c.line(cx, tot_bottom, cx, curr_y)

        pretty_tot = {
            "building_tib": "Total Building / Tenants Improvements",
            "equipment": "Total Equipment",
            "stock": "Total Stock",
            "contents": "Total Contents of Every Description",
            "total": "Grand Total Property Value",
        }[key]

        c.acroForm.textfield(
            name=f"Total_{key}",
            tooltip=pretty_tot,
            x=cx + 3,
            y=tot_bottom + 4,
            width=cw - 6,
            height=total_row_h - 8,
            value="",
            fontName="Helvetica-Bold",
            fontSize=9,
            borderWidth=0.5,
            borderColor=colors.HexColor("#93C5FD"),
            fillColor=FIELD_FILL,
            textColor=NAVY,
        )
        cx += cw

    # ── Notes & E&O Valuation Disclaimer ───────────────────────────────────────
    notes_top = tot_bottom - 14
    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 8.2)
    c.drawString(margin, notes_top, "IMPORTANT VALUATION TERMS & NOTICE TO APPLICANT:")

    terms_p1 = (
        "This Statement of Values does not form part of the insurance policy, but serves as the basis for the property limits "
        "and coverage placed; omissions or misstatements may affect coverage or result in co-insurance penalties. Please review, "
        "update any changed values, sign, and return promptly. Values should be updated throughout the policy term as per appraisals."
    )
    terms_p2 = (
        "All values are provided by the Insured and are based on Replacement Cost without deduction for depreciation (except Stock "
        "at Actual Cash Value, unless otherwise stated), including increased costs of construction due to bylaw or building code requirements."
    )

    ty = notes_top - 13
    c.setFillColor(SLATE)
    c.setFont("Helvetica", 8.0)
    for line in _wrap_text(c, terms_p1, "Helvetica", 8.0, table_w):
        c.drawString(margin, ty, line)
        ty -= 10.5
    ty -= 3
    for line in _wrap_text(c, terms_p2, "Helvetica", 8.0, table_w):
        c.drawString(margin, ty, line)
        ty -= 10.5

    # Red-accented E&O Appraisal Notice Box
    warn_text = (
        f"PROFESSIONAL VALUATION NOTICE: In assessing the type and amount of insurance required, {agency_name}, its affiliates, "
        f"agents, and brokers have relied solely upon information provided by you as to the type, use, and value of the property, "
        f"contents, and business insured. We have not conducted an independent valuation and strongly recommend obtaining a "
        f"professional appraisal to ensure limits are sufficient to cover a potential loss. {agency_name} shall not be held "
        f"responsible in the event of a loss if the limit or amount of insurance placed is insufficient to fully cover such loss."
    )
    warn_lines = _wrap_text(c, warn_text, "Helvetica", 7.8, table_w - 20)
    warn_h = len(warn_lines) * 10.5 + 14
    warn_bottom = ty - 6 - warn_h

    c.setFillColor(WARN_BG)
    c.setStrokeColor(WARN_BORDER)
    c.setLineWidth(0.8)
    c.roundRect(margin, warn_bottom, table_w, warn_h, 4, stroke=1, fill=1)
    c.setFillColor(WARN_TEXT)
    c.setFont("Helvetica", 7.8)
    wy = warn_bottom + warn_h - 12
    for line in warn_lines:
        c.drawString(margin + 10, wy, line)
        wy -= 10.5

    # ── Confirmation & Electronic Signature Block ──────────────────────────────
    sig_block_top = warn_bottom - 16
    sig_block_h = 98
    sig_block_bottom = max(48, sig_block_top - sig_block_h)

    c.setFillColor(LIGHT_BG)
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.8)
    c.roundRect(margin, sig_block_bottom, table_w, sig_block_h, 5, stroke=1, fill=1)

    c.setFillColor(NAVY)
    c.setFont("Helvetica-Bold", 8.5)
    c.drawString(margin + 12, sig_block_bottom + sig_block_h - 16, "INSURED CONFIRMATION & AUTHORIZED SIGNATURE")

    # Left side: Signature Box (auto-detected by TwinCover as `signature`)
    sig_x = margin + 12
    sig_y = sig_block_bottom + 12
    sig_w = 270
    sig_h = 48
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(sig_x, sig_y + sig_h + 5, "SIGNATURE OF APPLICANT (ON BEHALF OF INSURED)")
    c.acroForm.textfield(
        name="Signature_of_Applicant",
        tooltip="Signature of Applicant",
        x=sig_x,
        y=sig_y,
        width=sig_w,
        height=sig_h,
        value="",
        fontName="Helvetica",
        fontSize=10,
        borderWidth=0.8,
        borderColor=ACCENT_BLUE,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    # Right side: Printed Name, Position / Title, Date
    right_x = sig_x + sig_w + 18
    field_col_w = 198
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(right_x, sig_y + 53, "PLEASE PRINT NAME")
    c.acroForm.textfield(
        name="Printed_Name",
        tooltip="Please print name here",
        x=right_x,
        y=sig_y + 31,
        width=field_col_w,
        height=19,
        value="",
        fontName="Helvetica",
        fontSize=9,
        borderWidth=0.6,
        borderColor=FIELD_BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    pos_x = right_x + field_col_w + 14
    pos_w = 200
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(pos_x, sig_y + 53, "POSITION / TITLE")
    c.acroForm.textfield(
        name="Position",
        tooltip="Position",
        x=pos_x,
        y=sig_y + 31,
        width=pos_w,
        height=19,
        value="",
        fontName="Helvetica",
        fontSize=9,
        borderWidth=0.6,
        borderColor=FIELD_BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    # Bottom right: Date + Optional Comments/Notes
    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(right_x, sig_y + 19, "ADDITIONAL NOTES (OPTIONAL)")
    c.acroForm.textfield(
        name="Additional_Notes",
        tooltip="Additional Valuation Notes",
        x=right_x,
        y=sig_y,
        width=field_col_w,
        height=16,
        value="",
        fontName="Helvetica",
        fontSize=8.5,
        borderWidth=0.5,
        borderColor=FIELD_BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    c.setFillColor(MUTED)
    c.setFont("Helvetica-Bold", 7.2)
    c.drawString(pos_x, sig_y + 19, "DATE SIGNED")
    c.acroForm.textfield(
        name="Date",
        tooltip="Date",
        x=pos_x,
        y=sig_y,
        width=pos_w,
        height=16,
        value="",
        fontName="Helvetica",
        fontSize=8.5,
        borderWidth=0.5,
        borderColor=FIELD_BORDER,
        fillColor=FIELD_FILL,
        textColor=NAVY,
    )

    # ── Footer ─────────────────────────────────────────────────────────────────
    c.setStrokeColor(BORDER)
    c.setLineWidth(0.6)
    c.line(margin, 32, width - margin, 32)
    c.setFillColor(MUTED)
    c.setFont("Helvetica", 7.5)
    c.drawString(margin, 20, f"{agency_name}   |   Commercial Property Statement of Values   |   Confidential")
    c.drawRightString(width - margin, 20, "Page 1 of 1")

    c.save()
    return buf.getvalue()
