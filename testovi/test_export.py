# test_export.py
#
# Offline test izvoza u Word (export_docx.py) - nema interneta ni AI poziva.
# Proverava da se pravi ispravan .docx za jedan i za vise proizvoda, da
# sadrzi ocekivani tekst, da neuspesni proizvodi ne ruse izvoz i da radi
# citanje sacuvanih sesija sa diska.
#
# Pokreni iz GLAVNOG foldera projekta:
#   python -m testovi.test_export

import io
import json
import tempfile
import zipfile
from pathlib import Path

from docx import Document

from export_docx import build_docx, item_from_saved, suggested_filename

PASSED = []
FAILED = []


def check(name: str, condition: bool, detail: str = "") -> None:
    if condition:
        PASSED.append(name)
        print(f"  [OK] {name}")
    else:
        FAILED.append(name)
        print(f"  [FAIL] {name}  {detail}")


def full_text(docx_bytes: bytes) -> str:
    doc = Document(io.BytesIO(docx_bytes))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.extend(cell.text for cell in row.cells)
    return "\n".join(parts)


REPORT = {
    "product_name": "Bežične slušalice",
    "executive_summary": "Kratak sažetak nalaza.",
    "competitor_insights": [
        {
            "url": "https://primer.rs/a", "product_name": "JBL Tune", "price": "12499 RSD",
            "key_strengths": ["Duga baterija"], "key_weaknesses": ["Stranica ne navodi garanciju"],
        }
    ],
    "market_gaps": ["Stranice ne navode garanciju."],
    "recommendations": [
        {"title": "Nizak prioritet test", "rationale": "Razlog 1", "priority": "nizak"},
        {"title": "Visok prioritet test", "rationale": "Razlog 2", "priority": "visok"},
    ],
}


def make_item(name: str, status: str = "success", report=REPORT) -> dict:
    return {
        "product_name": name, "status": status, "session_id": "sid-" + name,
        "total_urls": 2, "usable_pages_count": 2 if status == "success" else 0,
        "report": report if status == "success" else None,
        "analysis": {"sentiment": [{"url": "https://primer.rs/a", "overall_sentiment": "pozitivan"}], "structured": []},
        "skipped_pages": [{"url": "https://skip.rs", "reason": "scrape_error"}],
        "excluded_pages": [{"url": "https://tost.rs", "detected_product": "Toster"}],
        "error_message": None if status == "success" else "Nijedna stranica nije bila upotrebljiva.",
    }


def main() -> None:
    print("=" * 70)
    print("TEST IZVOZA U WORD")
    print("=" * 70)

    # --- jedan proizvod ---
    print("\n[1] Jedan proizvod")
    data = build_docx([make_item("Bežične slušalice")])
    check("rezultat je validan .docx (zip sa word/document.xml)",
          zipfile.is_zipfile(io.BytesIO(data)) and "word/document.xml" in zipfile.ZipFile(io.BytesIO(data)).namelist())
    text = full_text(data)
    check("sadrzi naziv proizvoda", "Bežične slušalice" in text)
    check("sadrzi izvrsni sazetak", "Kratak sažetak nalaza." in text)
    check("sadrzi cenu i naziv konkurenta", "JBL Tune" in text and "12499 RSD" in text)
    check("sadrzi opsti utisak iz analize", "pozitivan" in text)
    check("sadrzi rupe na trzistu", "Stranice ne navode garanciju." in text)
    check("sadrzi preporuke", "Visok prioritet test" in text and "Razlog 2" in text)
    check("preporuke su sortirane po prioritetu (visok pre niskog)",
          text.index("Visok prioritet test") < text.index("Nizak prioritet test"))
    check("sadrzi napomene o preskocenim i iskljucenim stranicama",
          "https://skip.rs" in text and "Toster" in text)
    check("jedan proizvod nema naslovnu stranu sa pregledom", "Pregled istraživanja" not in text)

    # --- vise proizvoda, jedan neuspesan ---
    print("\n[2] Vise proizvoda, jedan neuspesan")
    items = [make_item("Slušalice"), make_item("Pivo", status="no_usable_pages"), make_item("Laptop")]
    data = build_docx(items)
    text = full_text(data)
    check("ima naslovnu stranu sa pregledom", "Pregled istraživanja" in text and "Broj proizvoda: 3" in text)
    check("svi proizvodi su u dokumentu", all(n in text for n in ("Slušalice", "Pivo", "Laptop")))
    check("neuspesan proizvod ima poruku o gresci, ne ruši izvoz",
          "Nijedna stranica nije bila upotrebljiva." in text)
    check("status neuspesnog proizvoda je u pregledu", "Nema upotrebljivih stranica" in text)

    # --- prazan ulaz ---
    print("\n[3] Rubni slucajevi")
    try:
        build_docx([])
        check("prazna lista baca ValueError", False)
    except ValueError:
        check("prazna lista baca ValueError", True)

    sparse = make_item("Sparse", report={
        "product_name": "Sparse", "executive_summary": None, "competitor_insights": [],
        "market_gaps": [], "recommendations": [],
    })
    sparse["analysis"] = None
    try:
        text = full_text(build_docx([sparse]))
        check("izvestaj bez konkurenata/preporuka se izvozi bez greske",
              "Nema dovoljno podataka za izvršni sažetak." in text)
    except Exception as exc:
        check("izvestaj bez konkurenata/preporuka se izvozi bez greske", False, str(exc))

    special = make_item("Šampon <b>&</b> čaj")
    try:
        check("specijalni karakteri u nazivu ne prave problem",
              "Šampon <b>&</b> čaj" in full_text(build_docx([special])))
    except Exception as exc:
        check("specijalni karakteri u nazivu ne prave problem", False, str(exc))

    # --- imena fajlova ---
    print("\n[4] Ime fajla")
    check("jedan proizvod: ime bez dijakritika",
          suggested_filename([make_item("Bežične slušalice")]) == "analiza_bezicne-slusalice.docx")
    check("vise proizvoda: zbirno ime sa datumom",
          suggested_filename(items).startswith("analiza_konkurencije_") and suggested_filename(items).endswith(".docx"))

    # --- ucitavanje sacuvane sesije ---
    print("\n[5] Izvoz iz sacuvane sesije")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        session = {
            "session_id": "test-sesija", "product_name": "Sačuvani proizvod", "created_at": "2026-12-26T10:00:00+00:00",
            "total_urls": 2, "usable_pages_count": 1,
            "pages": [
                {"url": "https://ok.rs", "is_usable": True},
                {"url": "https://los.rs", "is_usable": False, "skip_reason": "insufficient_content", "skip_detail": None},
            ],
        }
        (base / "test-sesija.json").write_text(json.dumps(session), encoding="utf-8")
        (base / "test-sesija__report.json").write_text(json.dumps(REPORT, ensure_ascii=False), encoding="utf-8")
        item = item_from_saved("test-sesija", base_dir=base)
        check("sacuvana sesija se ucitava kao uspesna stavka", item["status"] == "success" and item["report"] is not None)
        check("preskocene stranice se citaju iz sesije", item["skipped_pages"][0]["url"] == "https://los.rs")
        text = full_text(build_docx([item]))
        check("izvoz iz sacuvane sesije sadrzi izvestaj", "Kratak sažetak nalaza." in text and "https://los.rs" in text)

        (base / "bez-izvestaja.json").write_text(json.dumps({**session, "session_id": "bez-izvestaja"}), encoding="utf-8")
        item2 = item_from_saved("bez-izvestaja", base_dir=base)
        check("sesija bez izvestaja daje stavku sa greskom (ne rusi izvoz)",
              item2["status"] == "error" and "Sačuvani proizvod" in full_text(build_docx([item2])))

    print("\n" + "=" * 70)
    print(f"Prolazi: {len(PASSED)}   Ne prolazi: {len(FAILED)}")
    if FAILED:
        print("NE PROLAZE:", ", ".join(FAILED))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
