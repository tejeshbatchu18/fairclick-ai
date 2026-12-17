"""PDF export of a scan report (reportlab)."""
from __future__ import annotations

import io
import os
from pathlib import Path
from typing import Any, Optional

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from xml.sax.saxutils import escape

from report.drafts import DISCLAIMER

# Fonts that contain ₹ (and, for some, Hindi/Telugu). First one found is used.
FONT_CANDIDATES = [
    os.environ.get("FAIRCLICK_PDF_FONT", ""),
    "C:/Windows/Fonts/Nirmala.ttf",
    "C:/Windows/Fonts/arial.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    "/System/Library/Fonts/Supplemental/Arial Unicode.ttf",
    "/Library/Fonts/Arial Unicode.ttf",
]
_FONT: Optional[str] = None


def _font() -> str:
    """Register the first available Unicode TTF; fall back to Helvetica."""
    global _FONT
    if _FONT:
        return _FONT
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    for path in FONT_CANDIDATES:
        if path and Path(path).is_file():
            try:
                pdfmetrics.registerFont(TTFont("FairClickSans", path))
                _FONT = "FairClickSans"
                return _FONT
            except Exception:  # noqa: BLE001 - unreadable font file
                continue
    _FONT = "Helvetica"
    return _FONT


def _t(text: Any) -> str:
    """Escape for Paragraph; with Helvetica, write ₹ as Rs. (Helvetica has no ₹ glyph)."""
    s = escape(str(text if text is not None else ""))
    return s.replace("₹", "Rs. ") if _font() == "Helvetica" else s


def build_pdf(report: dict[str, Any]) -> bytes:
    """Render the report dict (from service) to PDF bytes."""
    font = _font()
    base = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=base["BodyText"], fontName=font, fontSize=9, leading=12)
    small = ParagraphStyle("s", parent=body, fontSize=8, leading=10, textColor=colors.HexColor("#444444"))
    h1 = ParagraphStyle("h1", parent=base["Heading1"], fontName=font, fontSize=18)
    h2 = ParagraphStyle("h2", parent=base["Heading2"], fontName=font, fontSize=12, spaceBefore=8)
    warn = ParagraphStyle("w", parent=body, backColor=colors.HexColor("#fff3bf"), borderPadding=4)

    story: list = [Paragraph("FairClick AI - scan report", h1),
                   Paragraph(_t("See the trick. Make the choice."), small),
                   Spacer(1, 4),
                   Paragraph(_t(DISCLAIMER), warn), Spacer(1, 6)]
    sc = report["score"]
    story.append(Paragraph(_t(f"Risk score: {sc['score']} / 100 ({sc['band']})"
                              + (" - PROVISIONAL" if sc.get("provisional") else "")), h2))
    story.append(Paragraph(_t(sc.get("note", "")), small))
    story.append(Paragraph(_t(f"Source: {report.get('source', '')}   Scan id: {report['id']}   "
                              f"Mode: {report.get('mode')}   Retrieval: {report.get('retrieval_mode')}   "
                              f"Rejected by verifier: {report.get('rejected_count', 0)}"), small))
    for w in report.get("warnings", []):
        story.append(Paragraph(_t("Warning: " + w), warn))
        story.append(Spacer(1, 2))

    sections = [("Findings (verified, counted in the score)", report.get("findings", [])),
                ("Low confidence (not counted)", report.get("low_confidence", [])),
                ("Unexplained rule findings (not checked by the LLM)", report.get("unexplained", []))]
    chunks = report.get("chunks", {})
    for title, items in sections:
        if not items:
            continue
        story.append(Paragraph(_t(f"{title}: {len(items)}"), h2))
        for n, f in enumerate(items, start=1):
            conf = "-" if f.get("confidence") is None else f"{f['confidence']:.2f}"
            srcs = []
            for cid in f.get("guideline_chunk_ids", []):
                ch = chunks.get(cid, {})
                src, ref = ch.get("source", cid), ch.get("reference", "")
                srcs.append(src if not ref or ref == src else f"{src} ({ref})")
            rows = [
                [Paragraph(_t(f"{n}. {f.get('display_name')}"), body),
                 Paragraph(_t(f"confidence {conf} | page {f.get('page_id')} | possible, needs review"), small)],
                [Paragraph(_t("On the page"), small), Paragraph(_t(f"\"{f.get('page_quote', '')}\""), body)],
                [Paragraph(_t("Why it may matter"), small), Paragraph(_t(f.get("explanation", "")), body)],
                [Paragraph(_t("What you can do"), small), Paragraph(_t(f.get("user_advice", "")), body)],
                [Paragraph(_t("Guideline"), small), Paragraph(_t("; ".join(srcs) or "-"), small)],
            ]
            tbl = Table(rows, colWidths=[35 * mm, 135 * mm])
            tbl.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#999999")),
                                     ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#f1f3f5")),
                                     ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            story += [tbl, Spacer(1, 5)]
    if not any(items for _, items in sections):
        story.append(Paragraph(_t("No possible dark patterns were flagged in this scan."), body))

    story.append(Paragraph("How the score is calculated", h2))
    story.append(Paragraph(_t(sc["formula"] + f", k = {sc['k']}. Bands: 0-24 Low, 25-49 Moderate, "
                              "50-74 High, 75-100 Very high."), small))
    wrows = [[Paragraph(_t("Pattern"), small), Paragraph(_t("Weight"), small)]] + [
        [Paragraph(_t(k), small), Paragraph(_t(f"{v:g}"), small)] for k, v in sorted(sc["weights"].items())]
    wt = Table(wrows, colWidths=[60 * mm, 20 * mm])
    wt.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.3, colors.HexColor("#bbbbbb"))]))
    story += [wt, Spacer(1, 6)]
    kb = report.get("kb_status", {})
    story.append(Paragraph(_t(f"Knowledge base: {kb.get('message', '')}"), small))
    story.append(Spacer(1, 6))
    story.append(Paragraph(_t(DISCLAIMER), warn))

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=15 * mm,
                      bottomMargin=15 * mm, title="FairClick AI report").build(story)
    return buf.getvalue()
