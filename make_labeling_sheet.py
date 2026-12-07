# make_labeling_sheet.py
#
# Pravi Excel tabelu za RUCNO ocenjivanje izlaza agenata (tacnost
# ekstrakcije i utemeljenost tvrdnji), iz vec sacuvanih sesija.
#
# Cita iz data/sessions:
#   <id>.json             - sesija (tekst koji je agent stvarno video)
#   <id>__analysis.json   - izlaz Faze 3 (OBAVEZNO - bez njega se sesija preskace)
#   <id>__report.json     - izlaz Faze 4 (opciono)
#
# Pokreni:
#   pip install openpyxl           (jednom)
#   python make_labeling_sheet.py                        # sve sesije koje imaju analizu
#   python make_labeling_sheet.py --sessions ID1 ID2     # samo izabrane
#   python make_labeling_sheet.py --dir data/sessions --out ocenjivanje.xlsx
#
# Zatim otvori ocenjivanje.xlsx i popuni ZUTE kolone (padajuce liste).
# List "Rezime" sam racuna procente - to su brojke za poglavlje o evaluaciji.

import argparse
import json
from pathlib import Path
from typing import List

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

HEADER_FILL = PatternFill("solid", fgColor="D9D9D9")
INPUT_FILL = PatternFill("solid", fgColor="FFF2CC")  # zuto = ovde ti upisujes ocenu
WRAP_TOP = Alignment(wrap_text=True, vertical="top")

CLAIM_TYPES = [
    "karakteristika",
    "prednost",
    "tačka bola",
    "rupa na tržištu",
    "preporuka",
]


def _load_json(path: Path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _style_header(ws, row: int = 1) -> None:
    for cell in ws[row]:
        cell.font = Font(bold=True)
        cell.fill = HEADER_FILL
        cell.alignment = Alignment(wrap_text=True, vertical="top")


def _widths(ws, widths: List[int]) -> None:
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w


def _add_list_validation(ws, col_letter: str, first_row: int, last_row: int, options: str) -> None:
    if last_row < first_row:
        return
    dv = DataValidation(type="list", formula1=f'"{options}"', allow_blank=True)
    ws.add_data_validation(dv)
    dv.add(f"{col_letter}{first_row}:{col_letter}{last_row}")


def build_workbook(sessions_dir: Path, session_ids: List[str]) -> Workbook:
    wb = Workbook()

    # ---------------- Uputstvo ----------------
    ws_help = wb.active
    ws_help.title = "Uputstvo"
    help_lines = [
        "UPUTSTVO ZA OCENJIVANJE",
        "",
        "1. Ocenjuješ ISKLJUČIVO prema onome što je agent video (list 'Tekstovi': naslov,",
        "   meta opis i tekst stranice), a ne prema živoj stranici. Stranica se u međuvremenu",
        "   mogla promeniti, a agent vidi samo skraćen tekst (budžet teksta po stranici).",
        "   Tvrdnja je utemeljena i ako piše u naslovu ili meta opisu, ne samo u tekstu.",
        "2. Popuni ŽUTE kolone preko padajućih lista. Ne menjaj ostale kolone.",
        "3. List 'Ekstrakcija' - po stranici: da li su naziv, cena i matches_product tačni.",
        "   Cena: 'nema na stranici' koristi kad tekst uopšte ne sadrži cenu (ne ulazi u procenat).",
        "4. List 'Utemeljenost' - po tvrdnji: da li tvrdnja ima uporište u tekstu.",
        "   da = jasno piše u tekstu | delimično = delom piše ili je preterano uopšteno",
        "   ne = ne piše u tekstu (izmišljeno ili izvedeno iz opšteg znanja modela)",
        "   Za 'rupa na tržištu' i 'preporuka' proveri uporište u tekstovima te sesije.",
        "5. Za preporuke postoji i kolona 'Okrenuta ka firmi' (da/ne): da = savet je za firmu",
        "   koja naručuje analizu, ne za analiziranog konkurenta.",
        "6. List 'Rezime' sam računa procente.",
        "",
        "NAPOMENA ZA RAD: ocenjivanje radi jedan ocenjivač (autor), pa postoji rizik",
        "subjektivnosti. To treba navesti kao ograničenje. Kriterijume (da/delimično/ne)",
        "ne menjaj usred ocenjivanja.",
    ]
    for i, line in enumerate(help_lines, start=1):
        ws_help.cell(row=i, column=1, value=line)
    ws_help["A1"].font = Font(bold=True, size=13)
    ws_help.column_dimensions["A"].width = 110

    # ---------------- Tekstovi ----------------
    ws_txt = wb.create_sheet("Tekstovi")
    ws_txt.append([
        "Sesija", "URL", "Naslov stranice (title)", "Meta opis (meta_description)",
        "Tekst koji je agent video", "Detektovane cene (scraper)",
    ])
    _style_header(ws_txt)

    # ---------------- Ekstrakcija ----------------
    ws_ext = wb.create_sheet("Ekstrakcija")
    ws_ext.append([
        "Sesija", "URL", "Naziv (agent)", "Cena (agent)", "Detektovane cene (scraper)",
        "matches_product (agent)",
        "Tačan naziv?", "Tačna cena?", "Tačan matches_product?", "Napomena",
    ])
    _style_header(ws_ext)

    # ---------------- Utemeljenost ----------------
    ws_gr = wb.create_sheet("Utemeljenost")
    ws_gr.append([
        "Sesija", "Izvor (URL ili 'izveštaj')", "Tip", "Tvrdnja",
        "Utemeljeno?", "Okrenuta ka firmi? (samo preporuke)", "Napomena",
    ])
    _style_header(ws_gr)

    used = 0
    for sid in session_ids:
        analysis_path = sessions_dir / f"{sid}__analysis.json"
        session_path = sessions_dir / f"{sid}.json"
        report_path = sessions_dir / f"{sid}__report.json"
        if not analysis_path.exists():
            print(f"Preskačem {sid}: nema {analysis_path.name}")
            continue
        if not session_path.exists():
            print(f"Preskačem {sid}: nema {session_path.name}")
            continue

        analysis = _load_json(analysis_path)
        session = _load_json(session_path)
        pages_by_url = {p["url"]: p for p in session.get("pages", [])}
        sentiment_by_url = {p["url"]: p for p in analysis.get("sentiment", [])}
        used += 1

        # tekstovi koje je agent video
        for p in session.get("pages", []):
            if p.get("is_usable"):
                ws_txt.append([
                    sid, p["url"], p.get("title") or "", p.get("meta_description") or "",
                    p.get("text", ""), ", ".join(p.get("detected_prices", []) or []),
                ])

        # ekstrakcija + tvrdnje po stranici
        for s in analysis.get("structured", []):
            url = s["url"]
            page = pages_by_url.get(url, {})
            ws_ext.append([
                sid, url, s.get("product_or_service_name") or "",
                s.get("confirmed_price") or "",
                ", ".join(page.get("detected_prices", []) or []),
                "da" if s.get("matches_product", True) else "ne",
            ])
            for feat in s.get("key_features", []) or []:
                ws_gr.append([sid, url, "karakteristika", feat])
            sent = sentiment_by_url.get(url, {})
            for strength in sent.get("strengths", []) or []:
                ws_gr.append([sid, url, "prednost", strength])
            for pain in sent.get("pain_points", []) or []:
                ws_gr.append([sid, url, "tačka bola", pain])

        # tvrdnje iz izvestaja (Faza 4)
        if report_path.exists():
            report = _load_json(report_path)
            for gap in report.get("market_gaps", []) or []:
                ws_gr.append([sid, "izveštaj", "rupa na tržištu", gap])
            for rec in report.get("recommendations", []) or []:
                ws_gr.append([sid, "izveštaj", "preporuka", f"{rec.get('title', '')} — {rec.get('rationale', '')}"])

    if used == 0:
        raise SystemExit("Nijedna sesija nema kompletan par <id>.json + <id>__analysis.json.")

    # formatiranje + padajuce liste
    last_ext = ws_ext.max_row
    last_gr = ws_gr.max_row
    for ws in (ws_txt, ws_ext, ws_gr):
        for row in ws.iter_rows(min_row=2):
            for cell in row:
                cell.alignment = WRAP_TOP
    ws_txt.freeze_panes = "A2"
    ws_ext.freeze_panes = "A2"
    ws_gr.freeze_panes = "A2"

    _widths(ws_txt, [28, 45, 40, 60, 110, 30])
    _widths(ws_ext, [28, 45, 30, 16, 28, 14, 14, 18, 20, 30])
    _widths(ws_gr, [28, 40, 16, 80, 14, 22, 30])

    for col in ("G", "I"):
        _add_list_validation(ws_ext, col, 2, last_ext, "da,ne")
    _add_list_validation(ws_ext, "H", 2, last_ext, "da,ne,nema na stranici")
    for r in range(2, last_ext + 1):
        for col in ("G", "H", "I", "J"):
            ws_ext[f"{col}{r}"].fill = INPUT_FILL

    _add_list_validation(ws_gr, "E", 2, last_gr, "da,delimično,ne")
    _add_list_validation(ws_gr, "F", 2, last_gr, "da,ne")
    for r in range(2, last_gr + 1):
        for col in ("E", "G"):
            ws_gr[f"{col}{r}"].fill = INPUT_FILL
        if ws_gr[f"C{r}"].value == "preporuka":
            ws_gr[f"F{r}"].fill = INPUT_FILL

    # hiperlinkovi na URL-ove u Ekstrakciji (da mozes brzo da otvoris stranicu)
    for r in range(2, last_ext + 1):
        url = ws_ext[f"B{r}"].value
        if url:
            ws_ext[f"B{r}"].hyperlink = url

    # ---------------- Rezime ----------------
    ws_sum = wb.create_sheet("Rezime", 1)
    ws_sum.append(["Mera", "Vrednost", "Obrazloženje"])
    _style_header(ws_sum)

    def pct(num: str, den: str) -> str:
        return f'=IFERROR(({num})/({den}),"nema ocena")'

    ext = "Ekstrakcija"
    ws_sum.append(["TAČNOST EKSTRAKCIJE (Faza 3)", "", ""])
    ws_sum.append([
        "Tačan naziv proizvoda",
        pct(f'COUNTIF({ext}!G:G,"da")', f'COUNTIF({ext}!G:G,"da")+COUNTIF({ext}!G:G,"ne")'),
        "da / (da + ne)",
    ])
    ws_sum.append([
        "Tačna cena",
        pct(f'COUNTIF({ext}!H:H,"da")', f'COUNTIF({ext}!H:H,"da")+COUNTIF({ext}!H:H,"ne")'),
        "da / (da + ne); 'nema na stranici' se ne računa",
    ])
    ws_sum.append([
        "Stranice bez cene u tekstu",
        f'=COUNTIF({ext}!H:H,"nema na stranici")',
        "broj stranica (ne ulazi u procenat tačnosti cene)",
    ])
    ws_sum.append([
        "Tačan matches_product",
        pct(f'COUNTIF({ext}!I:I,"da")', f'COUNTIF({ext}!I:I,"da")+COUNTIF({ext}!I:I,"ne")'),
        "da / (da + ne)",
    ])
    ws_sum.append(["Ocenjenih stranica", f'=COUNTA({ext}!G:G)-1', "broj popunjenih ocena naziva"])
    ws_sum.append(["", "", ""])
    ws_sum.append(["UTEMELJENOST TVRDNJI (Faze 3 i 4)", "", ""])

    gr = "Utemeljenost"
    for t in CLAIM_TYPES:
        total = f'COUNTIFS({gr}!C:C,"{t}",{gr}!E:E,"<>")'
        ws_sum.append([
            f"{t}: utemeljeno ('da')",
            pct(f'COUNTIFS({gr}!C:C,"{t}",{gr}!E:E,"da")', total),
            f"od ocenjenih; broj ocenjenih: vidi dole",
        ])
        ws_sum.append([
            f"{t}: 'da' ili 'delimično'",
            pct(f'COUNTIFS({gr}!C:C,"{t}",{gr}!E:E,"da")+COUNTIFS({gr}!C:C,"{t}",{gr}!E:E,"delimično")', total),
            "",
        ])
        ws_sum.append([f"{t}: broj ocenjenih", f"={total}", ""])
    ws_sum.append([
        "SVE tvrdnje: utemeljeno ('da')",
        pct(f'COUNTIF({gr}!E:E,"da")', f'COUNTA({gr}!E:E)-1'),
        "od svih ocenjenih tvrdnji",
    ])
    ws_sum.append([
        "SVE tvrdnje: neutemeljeno ('ne') - udeo halucinacija",
        pct(f'COUNTIF({gr}!E:E,"ne")', f'COUNTA({gr}!E:E)-1'),
        "grubo: udeo tvrdnji bez uporišta u tekstu",
    ])
    ws_sum.append(["", "", ""])
    ws_sum.append([
        "Preporuke okrenute ka firmi koja naručuje analizu",
        pct(f'COUNTIFS({gr}!C:C,"preporuka",{gr}!F:F,"da")',
            f'COUNTIFS({gr}!C:C,"preporuka",{gr}!F:F,"<>")'),
        "da / ocenjene (provera izmene prompta iz Faze 4)",
    ])

    for r in range(2, ws_sum.max_row + 1):
        if ws_sum[f"A{r}"].value and ws_sum[f"B{r}"].value == "":
            ws_sum[f"A{r}"].font = Font(bold=True)
        ws_sum[f"B{r}"].number_format = "0.0%"
    # brojevi (ne procenti) - ponovo postavi format
    for r in range(2, ws_sum.max_row + 1):
        label = str(ws_sum[f"A{r}"].value or "")
        if "broj" in label.lower() or label.startswith("Stranice bez") or label.startswith("Ocenjenih"):
            ws_sum[f"B{r}"].number_format = "0"
    _widths(ws_sum, [58, 16, 60])

    print(f"Sesija u tabeli: {used} | stranica: {last_ext - 1} | tvrdnji za ocenu: {last_gr - 1}")
    return wb


def main() -> None:
    parser = argparse.ArgumentParser(description="Pravi tabelu za ručno ocenjivanje izlaza agenata.")
    parser.add_argument("--dir", default="data/sessions", help="folder sa sesijama")
    parser.add_argument("--sessions", nargs="*", default=None, help="ID-jevi sesija (podrazumevano: sve sa analizom)")
    parser.add_argument("--out", default="ocenjivanje.xlsx", help="izlazni xlsx fajl")
    args = parser.parse_args()

    sessions_dir = Path(args.dir)
    if args.sessions:
        ids = args.sessions
    else:
        ids = sorted(p.name[: -len("__analysis.json")] for p in sessions_dir.glob("*__analysis.json"))
    if not ids:
        raise SystemExit(f"Nema fajlova *__analysis.json u {sessions_dir}")

    wb = build_workbook(sessions_dir, ids)
    wb.save(args.out)
    print(f"Sačuvano: {args.out}")


if __name__ == "__main__":
    main()
