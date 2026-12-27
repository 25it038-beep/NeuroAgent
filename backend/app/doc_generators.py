from __future__ import annotations

import io
from typing import Any

from docx import Document as DocxDocument
from docx.shared import Inches, Pt
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.datavalidation import DataValidation
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches as PptInches, Pt as PptPt
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def build_rich_pptx(title: str, subtitle: str, slides_spec: list[dict[str, Any]]) -> bytes:
    prs = Presentation()
    prs.slide_width = PptInches(13.333)
    prs.slide_height = PptInches(7.5)

    # Slide 1: Cover
    s0 = prs.slides.add_slide(prs.slide_layouts[0])
    bg = s0.background.fill
    bg.solid()
    bg.fore_color.rgb = RGBColor(18, 17, 23)
    s0.shapes.title.text = title
    s0.shapes.title.text_frame.paragraphs[0].font.color.rgb = RGBColor(236, 233, 228)
    s0.shapes.title.text_frame.paragraphs[0].font.size = PptPt(40)
    s0.placeholders[1].text = subtitle
    s0.placeholders[1].text_frame.paragraphs[0].font.color.rgb = RGBColor(216, 194, 154)

    for idx, spec in enumerate(slides_spec):
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        bg = sl.background.fill
        bg.solid()
        bg.fore_color.rgb = RGBColor(18, 17, 23)
        sl.shapes.title.text = spec.get("title", f"Section {idx + 1}")
        sl.shapes.title.text_frame.paragraphs[0].font.color.rgb = RGBColor(216, 194, 154)
        tf = sl.placeholders[1].text_frame
        tf.clear()
        for b_idx, bullet in enumerate(spec.get("bullets", [])):
            p = tf.paragraphs[0] if b_idx == 0 else tf.add_paragraph()
            p.text = f"• {bullet}"
            p.font.size = PptPt(18)
            p.font.color.rgb = RGBColor(236, 233, 228)

        if spec.get("chart"):
            cdata = CategoryChartData()
            cdata.categories = spec["chart"]["categories"]
            cdata.add_series(spec["chart"]["series_name"], spec["chart"]["values"])
            sl.shapes.add_chart(
                XL_CHART_TYPE.COLUMN_CLUSTERED,
                PptInches(7.2),
                PptInches(2.0),
                PptInches(5.3),
                PptInches(4.3),
                cdata,
            )

    buf = io.BytesIO()
    prs.save(buf)
    data = buf.getvalue()
    Presentation(io.BytesIO(data))
    return data


def build_rich_pdf(title: str, sections: list[dict[str, Any]]) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=letter, title=title)
    styles = getSampleStyleSheet()
    h1 = ParagraphStyle("NeuroH1", parent=styles["Heading1"], textColor=colors.HexColor("#1e1b2e"), spaceAfter=10)
    body = ParagraphStyle("NeuroBody", parent=styles["BodyText"], fontSize=10.5, leading=15, spaceAfter=8)

    story: list[Any] = [Paragraph(title, styles["Title"]), Spacer(1, 16)]
    for idx, sec in enumerate(sections):
        if idx > 0 and sec.get("page_break"):
            story.append(PageBreak())
        story.append(Paragraph(sec.get("heading", f"Section {idx + 1}"), h1))
        for para in sec.get("paragraphs", []):
            story.append(Paragraph(para, body))
        if sec.get("table"):
            t = Table(sec["table"], hAlign="LEFT")
            t.setStyle(
                TableStyle([
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2e2b37")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
                    ("FONTSIZE", (0, 0), (-1, -1), 9),
                    ("PADDING", (0, 0), (-1, -1), 6),
                ])
            )
            story.extend([Spacer(1, 8), t, Spacer(1, 12)])

    def _add_page_num(canvas_obj: Any, doc_obj: Any) -> None:
        canvas_obj.saveState()
        canvas_obj.setFont("Helvetica", 8.5)
        canvas_obj.drawRightString(560, 24, f"NEURO Report • Page {doc_obj.page}")
        canvas_obj.restoreState()

    doc.build(story, onFirstPage=_add_page_num, onLaterPages=_add_page_num)
    data = buf.getvalue()
    if not data.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF header")
    return data


def build_rich_docx(title: str, sections: list[dict[str, Any]]) -> bytes:
    doc = DocxDocument()
    sec_prop = doc.sections[0]
    sec_prop.header.paragraphs[0].text = f"NEURO by HS AI Solutions — {title}"
    sec_prop.footer.paragraphs[0].text = "Confidential Technical Report"

    doc.add_heading(title, level=0)
    for sec in sections:
        doc.add_heading(sec.get("heading", "Section"), level=1)
        for p in sec.get("paragraphs", []):
            para = doc.add_paragraph(p)
            para.paragraph_format.space_after = Pt(6)
        if sec.get("table"):
            rows = sec["table"]
            tbl = doc.add_table(rows=len(rows), cols=len(rows[0]))
            tbl.style = "Table Grid"
            for r_i, row in enumerate(rows):
                for c_i, val in enumerate(row):
                    tbl.cell(r_i, c_i).text = str(val)
            doc.add_paragraph("")

    buf = io.BytesIO()
    doc.save(buf)
    data = buf.getvalue()
    DocxDocument(io.BytesIO(data))
    return data


def build_rich_xlsx(title: str, budget_rows: list[list[Any]], task_rows: list[list[Any]]) -> bytes:
    wb = Workbook()
    ws1 = wb.active
    ws1.title = "Project Budget"
    ws1.append(["Category", "Planned (USD)", "Actual (USD)", "Variance (USD)"])
    header_fill = PatternFill(start_color="2E2B37", end_color="2E2B37", fill_type="solid")
    header_font = Font(color="ECE9E4", bold=True)
    for cell in ws1[1]:
        cell.fill = header_fill
        cell.font = header_font

    for idx, row in enumerate(budget_rows, start=2):
        ws1.append([row[0], row[1], row[2], f"=B{idx}-C{idx}"])

    total_row = len(budget_rows) + 2
    ws1.append(["TOTAL", f"=SUM(B2:B{total_row-1})", f"=SUM(C2:C{total_row-1})", f"=SUM(D2:D{total_row-1})"])
    for cell in ws1[total_row]:
        cell.font = Font(bold=True)

    chart = BarChart()
    chart.title = f"{title} — Planned vs Actual"
    data_ref = Reference(ws1, min_col=2, min_row=1, max_col=3, max_row=total_row - 1)
    cats_ref = Reference(ws1, min_col=1, min_row=2, max_row=total_row - 1)
    chart.add_data(data_ref, titles_from_data=True)
    chart.set_categories(cats_ref)
    ws1.add_chart(chart, "F2")

    ws2 = wb.create_sheet("Task Tracking")
    ws2.append(["Task ID", "Task Name", "Owner", "Status", "Hours"])
    for cell in ws2[1]:
        cell.fill = header_fill
        cell.font = header_font
    for row in task_rows:
        ws2.append(row)

    dv = DataValidation(type="list", formula1='"Planned,In Progress,Completed,Blocked"', allow_blank=False)
    ws2.add_data_validation(dv)
    dv.add(f"D2:D{max(2, len(task_rows) + 1)}")

    buf = io.BytesIO()
    wb.save(buf)
    data = buf.getvalue()
    load_workbook(io.BytesIO(data))
    return data


def build_creative_svg_and_png(title: str, subtitle: str) -> tuple[bytes, bytes]:
    from PIL import Image, ImageDraw
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="800" height="450" viewBox="0 0 800 450">'
        f'<rect width="800" height="450" fill="#121117"/>'
        f'<circle cx="660" cy="110" r="140" fill="#9c8cc4" fill-opacity="0.18"/>'
        f'<rect x="48" y="64" width="64" height="4" fill="#d8c29a"/>'
        f'<text x="48" y="135" fill="#ece9e4" font-family="sans-serif" font-size="38">{title[:40]}</text>'
        f'<text x="48" y="185" fill="#9d99a6" font-family="sans-serif" font-size="20">{subtitle[:60]}</text>'
        f'</svg>'
    ).encode("utf-8")

    img = Image.new("RGB", (800, 450), color=(18, 17, 23))
    draw = ImageDraw.Draw(img)
    draw.rectangle([48, 64, 128, 70], fill=(216, 194, 154))
    draw.ellipse([540, 20, 760, 240], outline=(156, 140, 196), width=3)
    draw.text((48, 120), title[:40], fill=(236, 233, 228))
    draw.text((48, 165), subtitle[:60], fill=(157, 153, 166))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return svg, buf.getvalue()
