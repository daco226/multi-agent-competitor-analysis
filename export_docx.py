# export_docx.py - izvoz izvestaja u Word (.docx)
#
# Ovaj modul je NAMERNO potpuno odvojen od ostatka sistema: ne uvozi
# pipeline, scraper ni agente (ne vuce crewai), samo CITA rezultate koje
# run_research() vec vraca (ili sacuvane JSON fajlove iz data/sessions).
# Zbog toga izvoz ne moze da utice na kvalitet analize - meri se i dalje
# samo ono sto su agenti proizveli.
#
# Svi ulazi se prvo pretvore u obican dict ("stavka" izvoza):
#   {
#     "product_name": str,
#     "status": "success" | "no_usable_pages" | "error",
#     "session_id": str | None,
#     "total_urls": int,
#     "usable_pages_count": int,
#     "report": dict | None,        # izlaz Faze 4
#     "analysis": dict | None,      # izlaz Faze 3
#     "skipped_pages": [{"url", "reason"}],
#     "excluded_pages": [{"url", "detected_product"}],
#     "error_message": str | None,
#   }
# - item_from_result(result)  : iz ResearchResult objekta (pipeline.py)
# - item_from_saved(session_id): iz sacuvanih fajlova (istorija u sidebar-u)
#
# Glavna funkcija je build_docx(stavke) -> bytes (gotov .docx u memoriji,
# spreman za st.download_button).

import io
import json
from datetime import datetime
from pathlib import Path
from typing import List, Optional

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

SESSIONS_DIR = Path("data/sessions")

FONT_NAME = "Calibri"
COLOR_TITLE = RGBColor(0x1F, 0x2A, 0x44)
COLOR_MUTED = RGBColor(0x6B, 0x72, 0x80)
HEADER_FILL = "1F2A44"
ROW_FILL = "F3F5F9"

PRIORITY_TEXT = {"visok": "Visok", "srednji": "Srednji", "nizak": "Nizak"}
PRIORITY_ORDER = {"visok": 0, "srednji": 1, "nizak": 2}
SENTIMENT_TEXT = {
    "pozitivan": "pozitivan",
    "neutralan": "neutralan",
    "negativan": "negativan",
    "mešovit": "mešovit",
}
STATUS_TEXT = {
    "success": "Završeno",
    "no_usable_pages": "Nema upotrebljivih stranica",
    "error": "Greška",
}


# ---------------------------------------------------------------------------
# pretvaranje ulaza u "stavke"
# ---------------------------------------------------------------------------

def item_from_result(result) -> dict:
    # result je ResearchResult iz pipeline.py (ne uvozim klasu, samo citam polja)
    return {
        "product_name": result.product_name,
        "status": result.status,
        "session_id": result.session_id,
        "total_urls": result.total_urls,
        "usable_pages_count": result.usable_pages_count,
        "report": result.report,
        "analysis": result.analysis,
        "skipped_pages": list(result.skipped_pages or []),
        "excluded_pages": list(result.excluded_pages or []),
        "error_message": result.error_message,
    }


def item_from_saved(session_id: str, base_dir: Path = SESSIONS_DIR) -> dict:
    # cita sacuvanu sesiju (<id>.json) + izvestaj i analizu ako postoje.
    # Isključene (nerelevantne) stranice se ne cuvaju na disku, pa ih
    # u istorijskom izvozu nema.
    with open(base_dir / f"{session_id}.json", "r", encoding="utf-8") as f:
        session = json.load(f)

    def _load(suffix: str) -> Optional[dict]:
        path = base_dir / f"{session_id}__{suffix}.json"
        if path.exists():
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        return None

    report = _load("report")
    analysis = _load("analysis")
    skipped = [
        {"url": p["url"], "reason": p.get("skip_detail") or p.get("skip_reason") or ""}
        for p in session.get("pages", [])
        if not p.get("is_usable")
    ]
    return {
        "product_name": session["product_name"],
        "status": "success" if report else "error",
        "session_id": session_id,
        "total_urls": session.get("total_urls", 0),
        "usable_pages_count": session.get("usable_pages_count", 0),
        "report": report,
        "analysis": analysis,
        "skipped_pages": skipped,
        "excluded_pages": [],
        "error_message": None if report else "Za ovu sesiju nije sačuvan finalni izveštaj.",
    }


# ---------------------------------------------------------------------------
# pomocne funkcije za formatiranje
# ---------------------------------------------------------------------------

def _style_document(doc: Document) -> None:
    section = doc.sections[0]
    section.page_height = Cm(29.7)
    section.page_width = Cm(21.0)
    section.left_margin = section.right_margin = Cm(2.3)
    section.top_margin = Cm(2.2)
    section.bottom_margin = Cm(2.0)

    normal = doc.styles["Normal"]
    normal.font.name = FONT_NAME
    normal.font.size = Pt(10.5)
    normal.element.rPr.rFonts.set(qn("w:eastAsia"), FONT_NAME)
    normal.paragraph_format.space_after = Pt(4)
    normal.paragraph_format.line_spacing = 1.12

    for name, size, before, after in (
        ("Heading 1", 18, 6, 8),
        ("Heading 2", 13, 14, 4),
        ("Heading 3", 11, 10, 2),
    ):
        st = doc.styles[name]
        st.font.name = FONT_NAME
        st.font.size = Pt(size)
        st.font.bold = True
        st.font.color.rgb = COLOR_TITLE
        st.element.rPr.rFonts.set(qn("w:eastAsia"), FONT_NAME)
        st.element.rPr.rFonts.set(qn("w:ascii"), FONT_NAME)
        st.element.rPr.rFonts.set(qn("w:hAnsi"), FONT_NAME)
        st.paragraph_format.space_before = Pt(before)
        st.paragraph_format.space_after = Pt(after)
        st.paragraph_format.keep_with_next = True


def _add_page_number_footer(doc: Document) -> None:
    footer = doc.sections[0].footer
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = p.add_run()
    run.font.size = Pt(9)
    run.font.color.rgb = COLOR_MUTED
    for tag, text in (("begin", None), (None, "PAGE"), ("end", None)):
        if tag:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), tag)
        else:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = text
        run._r.append(el)


def _shade(cell, fill: str) -> None:
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), fill)
    tc_pr.append(shd)


def _set_cell(cell, text: str, bold: bool = False, color: Optional[RGBColor] = None, size: float = 10) -> None:
    cell.text = ""
    p = cell.paragraphs[0]
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run(text)
    run.bold = bold
    run.font.size = Pt(size)
    if color is not None:
        run.font.color.rgb = color


def _make_table(doc: Document, headers: List[str], widths_cm: List[float]):
    table = doc.add_table(rows=1, cols=len(headers))
    table.style = "Table Grid"
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    for i, (h, w) in enumerate(zip(headers, widths_cm)):
        cell = table.rows[0].cells[i]
        cell.width = Cm(w)
        _set_cell(cell, h, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF))
        _shade(cell, HEADER_FILL)
        table.columns[i].width = Cm(w)
    return table


def _add_row(table, values: List[str], widths_cm: List[float], zebra: bool, bold_first: bool = False) -> None:
    row = table.add_row()
    for i, (v, w) in enumerate(zip(values, widths_cm)):
        cell = row.cells[i]
        cell.width = Cm(w)
        _set_cell(cell, v, bold=(bold_first and i == 0))
        if zebra:
            _shade(cell, ROW_FILL)


def _bullets(doc: Document, items: List[str], empty_text: str = "Nema podataka.") -> None:
    if not items:
        p = doc.add_paragraph(empty_text)
        p.runs[0].italic = True
        p.runs[0].font.color.rgb = COLOR_MUTED
        return
    for it in items:
        doc.add_paragraph(str(it), style="List Bullet")


def _muted(doc: Document, text: str, size: float = 9) -> None:
    p = doc.add_paragraph()
    run = p.add_run(text)
    run.font.size = Pt(size)
    run.font.color.rgb = COLOR_MUTED


def _page_break(doc: Document) -> None:
    doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)


# ---------------------------------------------------------------------------
# sekcije dokumenta
# ---------------------------------------------------------------------------

def _add_cover(doc: Document, items: List[dict]) -> None:
    title = doc.add_paragraph()
    title.paragraph_format.space_before = Pt(40)
    run = title.add_run("Analiza konkurencije")
    run.bold = True
    run.font.size = Pt(28)
    run.font.color.rgb = COLOR_TITLE

    sub = doc.add_paragraph()
    run = sub.add_run("Strateški izveštaj")
    run.font.size = Pt(14)
    run.font.color.rgb = COLOR_MUTED

    _muted(
        doc,
        f"Datum: {datetime.now().strftime('%d.%m.%Y.')}   ·   "
        f"Broj proizvoda: {len(items)}",
        size=10,
    )

    doc.add_heading("Pregled istraživanja", level=2)
    widths = [5.6, 3.6, 2.6, 3.0]
    table = _make_table(doc, ["Proizvod", "Status", "Stranice", "Preporuke"], widths)
    for i, it in enumerate(items):
        rec_count = len((it.get("report") or {}).get("recommendations", []))
        _add_row(
            table,
            [
                it.get("product_name") or "—",
                STATUS_TEXT.get(it.get("status"), str(it.get("status"))),
                f"{it.get('usable_pages_count', 0)}/{it.get('total_urls', 0)}",
                str(rec_count) if it.get("status") == "success" else "—",
            ],
            widths,
            zebra=(i % 2 == 1),
            bold_first=True,
        )
    _muted(
        doc,
        "Izveštaj je generisan automatski (web scraping + višeagentni AI sistem). "
        "Sve tvrdnje oslanjaju se isključivo na tekst analiziranih stranica; "
        "izostanak podatka na stranici ne dokazuje da proizvod to nema.",
    )


def _add_product_section(doc: Document, item: dict) -> None:
    name = item.get("product_name") or "Proizvod"
    doc.add_heading(name, level=1)

    status = item.get("status")
    report = item.get("report")
    analysis = item.get("analysis") or {}

    _muted(
        doc,
        f"Stranica iskorišćeno: {item.get('usable_pages_count', 0)}/{item.get('total_urls', 0)}"
        + (f"   ·   ID sesije: {item['session_id']}" if item.get("session_id") else ""),
    )

    if status != "success" or not report:
        p = doc.add_paragraph()
        run = p.add_run(item.get("error_message") or "Istraživanje nije završeno.")
        run.font.color.rgb = RGBColor(0xB4, 0x23, 0x18)
        _add_page_notes(doc, item)
        return

    # --- izvrsni sazetak ---
    doc.add_heading("Izvršni sažetak", level=2)
    doc.add_paragraph(report.get("executive_summary") or "Nema dovoljno podataka za izvršni sažetak.")

    # --- pregled konkurencije ---
    sentiment_by_url = {s.get("url"): s for s in analysis.get("sentiment", [])}
    insights = report.get("competitor_insights", [])
    doc.add_heading("Pregled konkurencije", level=2)
    if not insights:
        _bullets(doc, [])
    for insight in insights:
        title = insight.get("product_name") or "Nepoznat proizvod (kategorijska stranica)"
        if insight.get("price"):
            title += f" — {insight['price']}"
        doc.add_heading(title, level=3)
        _muted(doc, insight.get("url", ""), size=8.5)

        sent = sentiment_by_url.get(insight.get("url"))
        if sent and sent.get("overall_sentiment"):
            label = SENTIMENT_TEXT.get(sent["overall_sentiment"], sent["overall_sentiment"])
            p = doc.add_paragraph()
            r = p.add_run("Opšti utisak: ")
            r.bold = True
            p.add_run(label)

        p = doc.add_paragraph()
        p.add_run("Prednosti").bold = True
        p.paragraph_format.keep_with_next = True
        _bullets(doc, insight.get("key_strengths", []))
        p = doc.add_paragraph()
        p.add_run("Slabosti").bold = True
        p.paragraph_format.keep_with_next = True
        _bullets(doc, insight.get("key_weaknesses", []))

    # --- rupe na trzistu ---
    if report.get("market_gaps"):
        doc.add_heading("Rupe na tržištu", level=2)
        _bullets(doc, report["market_gaps"])

    # --- preporuke ---
    recs = sorted(
        report.get("recommendations", []),
        key=lambda r: PRIORITY_ORDER.get(r.get("priority"), 99),
    )
    if recs:
        doc.add_heading("Strateške preporuke", level=2)
        widths = [2.2, 4.6, 9.8]
        table = _make_table(doc, ["Prioritet", "Preporuka", "Obrazloženje"], widths)
        for i, rec in enumerate(recs):
            _add_row(
                table,
                [
                    PRIORITY_TEXT.get(rec.get("priority"), str(rec.get("priority", ""))),
                    str(rec.get("title", "")),
                    str(rec.get("rationale", "")),
                ],
                widths,
                zebra=(i % 2 == 1),
                bold_first=True,
            )

    _add_page_notes(doc, item)


REASON_TEXT = {
    "scrape_error": "preuzimanje stranice nije uspelo",
    "insufficient_content": "stranica ima premalo teksta (verovatno se sadržaj učitava preko JavaScript-a)",
}


def _add_page_notes(doc: Document, item: dict) -> None:
    skipped = item.get("skipped_pages") or []
    excluded = item.get("excluded_pages") or []
    if not skipped and not excluded:
        return
    doc.add_heading("Napomene o obradi stranica", level=2)
    if skipped:
        p = doc.add_paragraph()
        p.add_run("Preskočene stranice (nisu mogle da se analiziraju)").bold = True
        _bullets(doc, [f"{s.get('url', '')} — {REASON_TEXT.get(s.get('reason'), s.get('reason', ''))}" for s in skipped])
    if excluded:
        p = doc.add_paragraph()
        p.add_run("Isključene stranice (ne odgovaraju traženom proizvodu)").bold = True
        _bullets(
            doc,
            [f"{e.get('url', '')} — prepoznato kao: {e.get('detected_product', '')}" for e in excluded],
        )


# ---------------------------------------------------------------------------
# glavna funkcija
# ---------------------------------------------------------------------------

def build_docx(items: List[dict]) -> bytes:
    # pravi JEDAN Word dokument za sve prosledjene stavke (proizvode) i
    # vraca ga kao bytes - GUI ga prosledjuje direktno st.download_button-u,
    # bez pisanja privremenih fajlova na disk
    if not items:
        raise ValueError("Nema stavki za izvoz.")

    doc = Document()
    _style_document(doc)
    _add_page_number_footer(doc)
    doc.core_properties.title = "Analiza konkurencije"
    doc.core_properties.author = "Sistem za analizu konkurencije"

    if len(items) > 1:
        _add_cover(doc, items)

    for idx, item in enumerate(items):
        if idx > 0 or len(items) > 1:
            _page_break(doc)
        _add_product_section(doc, item)

    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def suggested_filename(items: List[dict]) -> str:
    # ime fajla: za jedan proizvod "analiza_<naziv>.docx", za vise
    # "analiza_konkurencije_<datum>.docx"
    import re
    if len(items) == 1:
        name = (items[0].get("product_name") or "proizvod").lower()
        for a, b in (("č", "c"), ("ć", "c"), ("š", "s"), ("ž", "z"), ("đ", "dj")):
            name = name.replace(a, b)
        slug = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
        return f"analiza_{slug or 'proizvod'}.docx"
    return f"analiza_konkurencije_{datetime.now().strftime('%Y-%m-%d')}.docx"
