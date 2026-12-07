# pipeline.py - FAZA 5
#
# Ovde samo spajam sve 4 faze u jednu funkciju da ne moram rucno da
# zovem scraper -> data_model -> agents_phase3 -> agents_phase4 svaki
# put. Streamlit (streamlit_app.py) ce zvati SAMO run_research() odavde,
# nista drugo - tako GUI ne mora da zna kako pojedinacni delovi rade.
#
# Redosled: scraping -> upisi u sesiju/proveri da li ima dovoljno teksta ->
# agenti citaju stranice (strukturiraju + mere sentiment) -> na kraju
# agent za sintezu pravi finalni izvestaj.

import logging
from dataclasses import dataclass, field
from typing import List, Optional

from scraper import scrape_competitors
from data_model import build_session, save_session, to_agent_payload
from agents_phase3 import analyze_competitors, save_analysis
from agents_phase4 import generate_report, save_report

logger = logging.getLogger("pipeline")


@dataclass
class ResearchResult:
    # Sve sto run_research() vrati - i kad uspe i kad ne uspe. Umesto
    # da bacam exception kad nesto pukne, vracam ovaj objekat sa
    # statusom, pa GUI odlucuje kako da prikaze poruku korisniku.
    #
    # status moze biti:
    #   "success"         - proslo je sve, imam i analysis i report
    #   "no_usable_pages" - scraping je prosao ali nijedna stranica
    #                        nije imala dovoljno teksta za AI
    #   "error"           - nesto je puklo negde usput (pogledaj
    #                        error_message), ili je ispalo da NIJEDNA
    #                        stranica ne odgovara trazenom proizvodu
    #                        (onda pogledaj excluded_pages)
    status: str
    session_id: Optional[str] = None
    product_name: str = ""
    total_urls: int = 0
    usable_pages_count: int = 0
    skipped_pages: List[dict] = field(default_factory=list)  # [{"url", "reason"}, ...]
    excluded_pages: List[dict] = field(default_factory=list)  # [{"url", "detected_product"}, ...]
    analysis: Optional[dict] = None  # {"structured": [...], "sentiment": [...]}
    report: Optional[dict] = None    # finalni strateski izvestaj (Faza 4)
    error_message: Optional[str] = None


def run_research(product_name: str, urls: List[str]) -> ResearchResult:
    # Glavna funkcija - ovo GUI zove. Uzima naziv proizvoda + listu URL-ova
    # i vodi ih kroz sve 4 faze do gotovog izvestaja.
    #
    # VAZNO: nikad ne bacam exception napolje odavde - sve hvatam i
    # vracam kroz status="error", inace bi cela Streamlit app pukla
    # korisniku pred nosom umesto da lepo pise sta je proslo naopako.
    if not product_name or not product_name.strip():
        return ResearchResult(status="error", error_message="Naziv proizvoda ne sme biti prazan.")

    if not urls:
        return ResearchResult(status="error", error_message="Mora se uneti bar jedan URL konkurencije.")

    # ovde uklanjam duplikate - ako slucajno nalepim isti link u dva
    # polja (lako se desi copy-paste), bez ovoga bi se ista stranica
    # scrape-ovala i analizirala DVA PUTA (gubi vreme i tokene, a i
    # isti konkurent bi se dupliran pojavio u izvestaju). Ne diram
    # velika/mala slova jer neki serveri prave razliku.
    seen = set()
    deduped_urls = []
    for u in urls:
        normalized = u.strip().rstrip("/")
        if normalized and normalized not in seen:
            seen.add(normalized)
            deduped_urls.append(u.strip())
    if len(deduped_urls) < len(urls):
        logger.info(
            "Pipeline: uklonjeno %d duplikat URL-ova (%d -> %d).",
            len(urls) - len(deduped_urls), len(urls), len(deduped_urls),
        )
    urls = deduped_urls

    # --- Faza 1: scraping ---
    logger.info("Pipeline: Faza 1 (scraping) - %d URL-ova", len(urls))
    try:
        raw = scrape_competitors(product_name, urls)
    except Exception as exc:
        logger.exception("Pipeline: Faza 1 neuspešna")
        return ResearchResult(
            status="error",
            product_name=product_name,
            total_urls=len(urls),
            error_message=f"Greška pri prikupljanju podataka: {exc}",
        )

    # --- Faza 2: upisi u sesiju + provera da li ima dovoljno teksta ---
    logger.info("Pipeline: Faza 2 (validacija/perzistencija)")
    session = build_session(product_name, raw)
    save_session(session)

    skipped_pages = [
        {"url": p.url, "reason": p.skip_detail or p.skip_reason}
        for p in session.pages
        if not p.is_usable
    ]

    payload = to_agent_payload(session)

    if not payload:
        # nijedna stranica nije prosla - nema smisla ici dalje na AI agente
        logger.warning("Pipeline: nema upotrebljivih stranica - zaustavljam pre Faze 3")
        return ResearchResult(
            status="no_usable_pages",
            session_id=session.session_id,
            product_name=product_name,
            total_urls=session.total_urls,
            usable_pages_count=0,
            skipped_pages=skipped_pages,
            error_message=(
                "Nijedna stranica nije bila upotrebljiva za analizu "
                "(sve su ili neuspešno preuzete, ili sadrže premalo teksta). "
                "Proveri URL-ove i pokušaj ponovo."
            ),
        )

    # --- Faza 3: agenti citaju stranice (strukturiranje + sentiment) ---
    logger.info("Pipeline: Faza 3 (agenti) - %d upotrebljivih stranica", len(payload))
    try:
        analysis = analyze_competitors(session.product_name, payload)
        save_analysis(session.session_id, analysis)
    except Exception as exc:
        logger.exception("Pipeline: Faza 3 neuspešna")
        return ResearchResult(
            status="error",
            session_id=session.session_id,
            product_name=product_name,
            total_urls=session.total_urls,
            usable_pages_count=session.usable_pages_count,
            skipped_pages=skipped_pages,
            error_message=f"Greška pri AI analizi stranica: {exc}",
        )

    # --- Faza 4: agent za sintezu pravi finalni izvestaj ---
    logger.info("Pipeline: Faza 4 (sinteza izveštaja)")
    try:
        report = generate_report(session.product_name, analysis)
        # excluded_irrelevant_pages nije deo pravog izvestaja, samo
        # info za mene/GUI - zato ga izvlacim iz report dict-a ovde
        # pre nego sto ga sacuvam na disk
        excluded_pages = report.pop("excluded_irrelevant_pages", [])
        save_report(session.session_id, report)
    except Exception as exc:
        logger.exception("Pipeline: Faza 4 neuspešna")
        return ResearchResult(
            status="error",
            session_id=session.session_id,
            product_name=product_name,
            total_urls=session.total_urls,
            usable_pages_count=session.usable_pages_count,
            skipped_pages=skipped_pages,
            analysis=analysis,
            error_message=f"Greška pri sintezi izveštaja: {exc}",
        )

    logger.info("Pipeline: uspešno završeno za sesiju %s", session.session_id)
    return ResearchResult(
        status="success",
        session_id=session.session_id,
        product_name=product_name,
        total_urls=session.total_urls,
        usable_pages_count=session.usable_pages_count,
        skipped_pages=skipped_pages,
        excluded_pages=excluded_pages,
        analysis=analysis,
        report=report,
    )


# ---------------------------------------------------------------------------
# ako pokrenem ovaj fajl direktno (python pipeline.py) - za brzo rucno
# testiranje bez pokretanja cele Streamlit app
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

    # menjaj ovo dole kad testiras neki drugi proizvod
    test_product = "Bežične slušalice"
    test_urls = [
        "https://gigatron.rs/proizvod/jbl-tune-beam-2-black-1200130016479",
    ]

    result = run_research(test_product, test_urls)

    print(f"\nStatus: {result.status}")
    print(f"Session ID: {result.session_id}")
    print(f"Upotrebljivo: {result.usable_pages_count}/{result.total_urls}")

    if result.skipped_pages:
        print("Preskočene stranice:")
        for sp in result.skipped_pages:
            print(f"   - {sp['url']} ({sp['reason']})")

    if result.excluded_pages:
        print("Isključene stranice (ne odgovaraju traženom proizvodu):")
        for ep in result.excluded_pages:
            print(f"   - {ep['url']} (detektovano: {ep['detected_product']})")

    if result.status == "success":
        print(f"\nExecutive summary:\n{result.report['executive_summary']}")
    elif result.error_message:
        print(f"\nGreška: {result.error_message}")

    sys.exit(0 if result.status == "success" else 1)