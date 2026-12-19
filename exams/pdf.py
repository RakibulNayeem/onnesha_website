"""Receipts as real PDF files made on the server, so the text can be selected, searched and copied
(the old browser-made PDF was a picture of the page). Bengali is shaped with HarfBuzz."""
from django.conf import settings
from fpdf import FPDF

FONTS = settings.BASE_DIR / "static" / "fonts"
TEAL, INK, MUTED = (11, 85, 99), (20, 35, 43), (91, 107, 115)


def _pdf():
    pdf = FPDF(format="A4")
    pdf.add_font("Sans", "", str(FONTS / "NotoSans-Regular.ttf"))
    pdf.add_font("Sans", "B", str(FONTS / "NotoSans-Bold.ttf"))
    pdf.add_font("Bn", "", str(FONTS / "NotoSansBengali-Regular.ttf"))
    pdf.add_font("Bn", "B", str(FONTS / "NotoSansBengali-Bold.ttf"))
    pdf.set_fallback_fonts(["Bn"])                    # Bengali letters and the ৳ sign fall through to the Bengali font
    pdf.set_text_shaping(True)
    pdf.set_margins(18, 16, 18)
    pdf.set_auto_page_break(False)
    pdf.add_page()
    return pdf


def receipt(ctx):
    """ctx: p (FeePayment), u, name, batch, no, admission, fee, month_paid, left, org. Returns the PDF as bytes."""
    p, org, admission = ctx["p"], ctx["org"], ctx["admission"]
    pdf = _pdf()
    pdf.set_title(f"Receipt {ctx['no']}")
    pdf.set_author("Onnesha")
    logo = settings.BASE_DIR / "static" / "img" / "logo-new" / "mark-c-512.png"
    if logo.exists():
        pdf.image(str(logo), x=18, y=16, w=18)
    pdf.set_xy(40, 16)
    pdf.set_font("Sans", "B", 20); pdf.set_text_color(*TEAL)
    pdf.cell(80, 9, "অন্বেষা  Onnesha", new_x="LEFT", new_y="NEXT")
    pdf.set_x(40); pdf.set_font("Sans", "", 10); pdf.set_text_color(*MUTED)
    pdf.cell(80, 6, org["tagline"])
    pdf.set_xy(120, 16); pdf.set_font("Sans", "B", 14); pdf.set_text_color(*INK)
    pdf.cell(72, 8, ctx["no"], align="R", new_x="LEFT", new_y="NEXT")
    pdf.set_x(120); pdf.set_font("Sans", "", 10); pdf.set_text_color(*MUTED)
    pdf.cell(72, 6, f"{p.paid_on:%d %B %Y}", align="R", new_x="LEFT", new_y="NEXT")
    pdf.set_x(120); pdf.set_font("Sans", "B", 9); pdf.set_text_color(*TEAL)
    pdf.cell(72, 6, ("ADMISSION FEE" if admission else "MONTHLY FEE") + " RECEIPT", align="R")
    pdf.set_draw_color(*TEAL); pdf.set_line_width(0.6); pdf.line(18, 42, 192, 42)
    pdf.set_xy(18, 45); pdf.set_font("Sans", "", 9); pdf.set_text_color(*MUTED)
    pdf.cell(174, 5, org["address"] + "   ·   " + "  ·  ".join(org["phones"]), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(6)
    rows = [("Student", ctx["name"]), ("Username", ctx["u"].username)]
    if ctx["batch"]:
        rows.append(("Class", ctx["batch"]))
    if getattr(ctx["u"].profile, "phone", ""):
        rows.append(("Phone", ctx["u"].profile.phone))
    rows += [("Fee for", "Admission fee (one-time)" if admission else f"{p.month:%B %Y}"),
             ("Method", p.get_method_display() + (f" · Txn {p.reference}" if p.reference else ""))]
    for k, v in rows:
        pdf.set_font("Sans", "", 10); pdf.set_text_color(*MUTED); pdf.cell(42, 7, k)
        pdf.set_font("Sans", "B", 11); pdf.set_text_color(*INK); pdf.cell(0, 7, v, new_x="LMARGIN", new_y="NEXT")

    pdf.ln(4)
    y = pdf.get_y()
    pdf.set_draw_color(*TEAL); pdf.set_line_width(0.8); pdf.rect(18, y, 174, 18, round_corners=True, style="D")
    pdf.set_xy(24, y + 5); pdf.set_font("Sans", "", 11); pdf.set_text_color(*INK); pdf.cell(60, 8, "Amount received")
    pdf.set_font("Sans", "B", 20); pdf.set_text_color(*TEAL); pdf.set_xy(100, y + 3); pdf.cell(86, 12, f"৳{p.amount}", align="R")

    pdf.set_xy(18, y + 26)
    lines = [("Admission fee" if admission else "Monthly fee", ctx["fee"]),
             ("Total paid" + ("" if admission else f" for {p.month:%B %Y}"), ctx["month_paid"]),
             ("Balance" + ("" if admission else " for the month"), ctx["left"])]
    pdf.set_draw_color(227, 232, 236); pdf.set_line_width(0.2)
    for k, v in lines:
        pdf.set_font("Sans", "", 10); pdf.set_text_color(*INK); pdf.cell(120, 8, k, border="B")
        pdf.set_font("Sans", "B", 10); pdf.cell(54, 8, f"৳{v}", border="B", align="R", new_x="LMARGIN", new_y="NEXT")
    if p.note:
        pdf.ln(3); pdf.set_font("Sans", "", 10); pdf.multi_cell(0, 6, f"Note: {p.note}")

    pdf.set_y(max(pdf.get_y() + 26, 150))
    pdf.set_draw_color(138, 151, 157); pdf.set_font("Sans", "", 9); pdf.set_text_color(*MUTED)
    by = p.recorded_by.username if p.recorded_by else "—"
    pdf.cell(70, 6, f"Received by {by}", border="T", align="C")
    pdf.cell(34, 6, "")
    pdf.cell(70, 6, "Guardian / student", border="T", align="C", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(10)
    pdf.set_font("Sans", "B", 9); pdf.set_text_color(*INK)
    pdf.cell(0, 5, "Thank you. Please keep this receipt.", align="C", new_x="LMARGIN", new_y="NEXT")
    if p.voided:
        pdf.set_font("Sans", "B", 90); pdf.set_text_color(235, 180, 180)
        with pdf.rotation(25, x=105, y=150):
            pdf.text(55, 160, "VOID")
    return bytes(pdf.output())
