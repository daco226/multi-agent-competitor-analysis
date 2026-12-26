# test_full_pipeline.py
#
# Integracioni test - proverava da Faza 1 (scraping) + Faza 2 (data model)
# + Faza 3 (agenti) + Faza 4 (sinteza) rade ispravno zajedno, od pocetka
# do kraja, sa jasnim izvestajem sta je proslo a sta nije - da ne moram
# rucno da trazim po dugackim logovima.
#
# Pokreni: python test_full_pipeline.py
# Treba GROQ_API_KEY u .env (koristi se u Fazi 3 i 4).
#
# VAZNO pre pokretanja: zameni TEST_URLS ispod stvarnim linkovima.
# Bar jedan neka bude stranica KONKRETNOG proizvoda (sa cenom i
# specifikacijama), ne kategorijska stranica - videla sam da kategorijska
# stranica daje prazan "product_or_service_name" pa Faza 3/4 nemaju sta
# bogato da strukturiraju.

import sys

from scraper import scrape_competitors
from data_model import build_session, save_session, load_session, to_agent_payload
from agents_phase3 import analyze_competitors, save_analysis
from agents_phase4 import generate_report, save_report

PRODUCT_NAME = "Bežične slušalice"

TEST_URLS = [
    "https://gigatron.rs/proizvod/jbl-tune-beam-2-black-1200130016479",
    "https://gigatron.rs/slusalice/bluetooth-bezicne-slusalice",  # kategorijska stranica, za poredjenje
    "https://ovaj-sajt-sigurno-ne-postoji-xyz123.rs",  # namerno los URL - test da li se greska lepo hvata
]


def check(label: str, condition: bool) -> bool:
    status = "PROLAZI" if condition else "NE PROLAZI"
    marker = "[OK]" if condition else "[GRESKA]"
    print(f"  {marker} {status:12s} {label}")
    return condition


def main() -> None:
    all_passed = True

    # --- Faza 1 ---
    print("=" * 78)
    print("FAZA 1: Web Scraping")
    print("=" * 78)
    raw = scrape_competitors(PRODUCT_NAME, TEST_URLS)
    print(
        f"Ukupno URL-ova: {raw['total_urls']}, "
        f"uspešno: {raw['successful_count']}, "
        f"neuspešno: {raw['failed_count']}"
    )
    all_passed &= check(
        "Bar jedna stranica uspešno preuzeta",
        raw["successful_count"] >= 1,
    )
    all_passed &= check(
        "Namerno loš URL je ispravno uhvaćen kao greška (ne ruši program)",
        any(p["status"] == "error" for p in raw["pages"]),
    )

    # --- Faza 2 ---
    print()
    print("=" * 78)
    print("FAZA 2: Data model i perzistencija")
    print("=" * 78)
    session = build_session(PRODUCT_NAME, raw)
    saved_path = save_session(session)
    reloaded = load_session(session.session_id)

    all_passed &= check("Sesija je sačuvana na disk", saved_path.exists())
    all_passed &= check(
        "Round-trip (save -> load) je bit-za-bit identičan originalu",
        reloaded.to_dict() == session.to_dict(),
    )
    all_passed &= check(
        "Bar jedna stranica je upotrebljiva za agente",
        session.usable_pages_count >= 1,
    )

    payload = to_agent_payload(session)
    print(f"\nUpotrebljivih stranica za agente: {len(payload)}/{session.total_urls}")
    for p in session.pages:
        status = "upotrebljivo" if p.is_usable else f"preskočeno ({p.skip_reason})"
        print(f"   - {p.url}\n     -> {status}")

    if not payload:
        print(
            "\n[STOP] Nema nijedne upotrebljive stranice - Faza 3 se ne može "
            "testirati.\nZameni TEST_URLS pravim linkovima i pokreni ponovo."
        )
        sys.exit(1)

    # --- Faza 3 ---
    print()
    print("=" * 78)
    print("FAZA 3: CrewAI agenti (strukturiranje + sentiment)")
    print("=" * 78)
    result = analyze_competitors(session.product_name, payload)
    save_analysis(session.session_id, result)

    all_passed &= check(
        "Structured izlaz postoji za SVAKU upotrebljivu stranicu",
        len(result["structured"]) == len(payload),
    )
    all_passed &= check(
        "Sentiment izlaz postoji za SVAKU upotrebljivu stranicu",
        len(result["sentiment"]) == len(payload),
    )

    valid_sentiments = {"pozitivan", "neutralan", "negativan", "mešovit"}
    all_passed &= check(
        "Svaki overall_sentiment je iz dozvoljenog skupa vrednosti",
        all(p["overall_sentiment"] in valid_sentiments for p in result["sentiment"]),
    )

    structured_urls = {p["url"] for p in result["structured"]}
    payload_urls = {p["url"] for p in payload}
    all_passed &= check(
        "URL-ovi u structured izlazu se tačno poklapaju sa ulaznim payload-om",
        structured_urls == payload_urls,
    )

    sentiment_urls = {p["url"] for p in result["sentiment"]}
    all_passed &= check(
        "URL-ovi u sentiment izlazu se tačno poklapaju sa ulaznim payload-om",
        sentiment_urls == payload_urls,
    )

    # provera da je bar JEDNA stranica dala konkretan naziv proizvoda -
    # ako nijedna nije, to nije greska u kodu, samo znaci da treba
    # testirati sa linkom konkretnog proizvoda umesto kategorijske stranice
    any_product_named = any(
        p.get("product_or_service_name") for p in result["structured"]
    )
    if not any_product_named:
        print(
            "\n[NAPOMENA] Nijedna stranica nije dala konkretan naziv "
            "proizvoda - verovatno su sve bile kategorijske/opšte stranice. "
            "Ovo NIJE greška u kodu, ali za bogatiji test dodaj URL "
            "konkretnog proizvoda u TEST_URLS."
        )

    # --- Faza 4 ---
    print()
    print("=" * 78)
    print("FAZA 4: Sinteza strateškog izveštaja")
    print("=" * 78)
    report = generate_report(session.product_name, result)

    # stranice koje matches_product (Faza 3) označi kao nepovezane sa
    # traženim proizvodom NAMERNO ne ulaze u competitor_insights (videti
    # _partition_by_relevance u agents_phase4.py) - zato očekivani skup
    # URL-ova za poređenje NIJE ceo payload, nego payload MINUS te
    # isključene stranice. Izvlačim ih ovde PRE save_report(), isto kao
    # što to radi pipeline.py, da sačuvani __report.json ostane čist.
    excluded_pages = report.pop("excluded_irrelevant_pages", [])
    save_report(session.session_id, report)

    excluded_urls = {p["url"] for p in excluded_pages}
    relevant_urls = payload_urls - excluded_urls

    if excluded_pages:
        print(f"\n[NAPOMENA] {len(excluded_pages)} stranica isključeno iz izveštaja "
              f"(matches_product=false - ne opisuju traženi proizvod):")
        for p in excluded_pages:
            print(f"   - {p['url']} (detektovano: {p['detected_product']})")

    all_passed &= check(
        "Izveštaj ima neprazan executive_summary",
        bool(report.get("executive_summary", "").strip()),
    )
    all_passed &= check(
        "competitor_insights postoji za SVAKU relevantnu stranicu (isključujući nepovezane)",
        len(report["competitor_insights"]) == len(relevant_urls),
    )

    insight_urls = {c["url"] for c in report["competitor_insights"]}
    all_passed &= check(
        "URL-ovi u competitor_insights se tačno poklapaju sa relevantnim stranicama",
        insight_urls == relevant_urls,
    )
    all_passed &= check(
        "Izveštaj sadrži bar jednu stratešku preporuku",
        len(report.get("recommendations", [])) >= 1,
    )

    valid_priorities = {"visok", "srednji", "nizak"}
    all_passed &= check(
        "Svaki prioritet preporuke je iz dozvoljenog skupa vrednosti",
        all(r["priority"] in valid_priorities for r in report.get("recommendations", [])),
    )

    print(f"\nExecutive summary:\n  {report['executive_summary']}")
    print(f"\nBroj preporuka: {len(report.get('recommendations', []))}")
    for rec in report.get("recommendations", []):
        print(f"   - [{rec['priority']}] {rec['title']}")

    # --- rezultat ---
    print()
    print("=" * 78)
    print("REZULTAT")
    print("=" * 78)
    if all_passed:
        print("SVI TESTOVI PROLAZE - Faze 1, 2, 3 i 4 rade ispravno end-to-end.")
    else:
        print("Neki testovi NISU prošli - pogledaj [GRESKA] linije iznad.")

    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()