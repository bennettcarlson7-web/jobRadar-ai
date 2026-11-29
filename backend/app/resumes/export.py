"""ATS-readable DOCX and PDF export: single column, standard headings, no tables or images."""
from __future__ import annotations

from io import BytesIO
from typing import Any
from xml.sax.saxutils import escape

DRAFT_NOTE = "DRAFT - not approved for external use"


def _dates(e: dict[str, Any]) -> str:
    start = e.get("start_date") or ""
    end = "Present" if e.get("is_current") else (e.get("end_date") or "")
    return f"{start} - {end}".strip(" -")


def _contact_line(content: dict[str, Any]) -> str:
    c = content.get("contact") or {}
    parts = [c.get("email"), c.get("phone"), *(c.get("links") or [])]
    return " | ".join(str(p) for p in parts if p)


def resume_docx(content: dict[str, Any], *, draft: bool) -> bytes:
    from docx import Document
    from docx.shared import Pt

    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(10.5)
    if draft:
        doc.add_paragraph(DRAFT_NOTE)
    doc.add_heading(content.get("name") or "Resume", level=0)
    if content.get("headline"):
        doc.add_paragraph(content["headline"])
    if _contact_line(content):
        doc.add_paragraph(_contact_line(content))
    if content.get("summary"):
        doc.add_heading("Summary", level=1)
        doc.add_paragraph(content["summary"])
    if content.get("skills"):
        doc.add_heading("Skills", level=1)
        doc.add_paragraph(", ".join(content["skills"]))
    if content.get("experience"):
        doc.add_heading("Experience", level=1)
        for e in content["experience"]:
            p = doc.add_paragraph()
            p.add_run(f"{e['title']}, {e['company']}").bold = True
            p.add_run(f"   {_dates(e)}")
            for b in e.get("bullets", []):
                doc.add_paragraph(b, style="List Bullet")
    for key, title in (("education", "Education"), ("certifications", "Certifications")):
        if content.get(key):
            doc.add_heading(title, level=1)
            for item in content[key]:
                doc.add_paragraph(item)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def resume_pdf(content: dict[str, Any], *, draft: bool) -> bytes:
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import inch
    from reportlab.platypus import ListFlowable, ListItem, Paragraph, SimpleDocTemplate, Spacer

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=LETTER, leftMargin=0.7 * inch, rightMargin=0.7 * inch,
                            topMargin=0.6 * inch, bottomMargin=0.6 * inch,
                            title=content.get("name") or "Resume")
    ss = getSampleStyleSheet()
    body = ParagraphStyle("body", parent=ss["Normal"], fontName="Helvetica", fontSize=10, leading=13)
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontName="Helvetica-Bold", fontSize=16, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=11.5, spaceBefore=8, spaceAfter=3)
    flow: list[Any] = []
    if draft:
        flow.append(Paragraph(f"<font color='#b45309'>{DRAFT_NOTE}</font>", body))
    flow.append(Paragraph(escape(content.get("name") or "Resume"), h1))
    for line in (content.get("headline"), _contact_line(content)):
        if line:
            flow.append(Paragraph(escape(line), body))
    if content.get("summary"):
        flow += [Paragraph("Summary", h2), Paragraph(escape(content["summary"]), body)]
    if content.get("skills"):
        flow += [Paragraph("Skills", h2), Paragraph(escape(", ".join(content["skills"])), body)]
    if content.get("experience"):
        flow.append(Paragraph("Experience", h2))
        for e in content["experience"]:
            flow.append(Paragraph(f"<b>{escape(e['title'])}, {escape(e['company'])}</b> &nbsp; {escape(_dates(e))}", body))
            if e.get("bullets"):
                flow.append(ListFlowable([ListItem(Paragraph(escape(b), body), leftIndent=12) for b in e["bullets"]],
                                         bulletType="bullet", start="•", leftIndent=12))
            flow.append(Spacer(1, 4))
    for key, title in (("education", "Education"), ("certifications", "Certifications")):
        if content.get(key):
            flow.append(Paragraph(title, h2))
            flow += [Paragraph(escape(i), body) for i in content[key]]
    doc.build(flow)
    return buf.getvalue()


def text_docx(title: str, body: str, *, draft: bool) -> bytes:
    from docx import Document

    doc = Document()
    if draft:
        doc.add_paragraph(DRAFT_NOTE)
    doc.add_heading(title, level=1)
    for para in body.split("\n"):
        doc.add_paragraph(para)
    buf = BytesIO()
    doc.save(buf)
    return buf.getvalue()


def text_pdf(title: str, body: str, *, draft: bool) -> bytes:
    from reportlab.lib.pagesizes import LETTER
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

    buf = BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=LETTER, title=title)
    ss = getSampleStyleSheet()
    flow: list[Any] = []
    if draft:
        flow.append(Paragraph(DRAFT_NOTE, ss["Normal"]))
    flow.append(Paragraph(escape(title), ss["Heading2"]))
    for para in body.split("\n"):
        flow.append(Paragraph(escape(para), ss["Normal"]) if para.strip() else Spacer(1, 8))
    doc.build(flow)
    return buf.getvalue()
