# test_js_coverage.py
#
# Empirijski test - na uzorku od ~15 srpskih e-commerce stranica merim
# koliko njih moj scraper.py (requests + BeautifulSoup, BEZ izvrsavanja
# JavaScript-a) stvarno moze da obradi, a koliko zavrsi kao
# "insufficient_content" (prazan/skoro prazan tekst - znak da je JS SPA
# stranica) ili "scrape_error" (mrezna greska, blokada i sl.).
#
# Koristim ISTI kod (scraper.py) koji pipeline stvarno koristi, pa je
# rezultat pouzdan - ne nagadjam "na oko" koliko sajtova ne radi.
#
# Pokreni sa: python test_js_coverage.py
#
# Napomena: neki URL-ovi ispod su pogodjeni na osnovu strukture sajta i
# mogu biti mrtvi (404) do trenutka kad ovo pokrenem - nije problem,
# scraper.py to hvata kao scrape_error i test ide dalje. Slobodno
# zameni mrtve linkove svezim ako mi treba precizniji uzorak.

import logging
from scraper import scrape_competitors
from data_model import build_session, MIN_USABLE_TEXT_CHARS

logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")

# mesavina velikih medjunarodnih lanaca i manjih/lokalnih prodavnica,
# razlicite kategorije (elektronika, apoteka/kozmetika, namestaj, moda, knjige)
SAMPLE_URLS = [
    # ovi vec potvrdjeno RADE (iz ranijih testova)
    "https://gigatron.rs/proizvod/jbl-tune-beam-2-black-1200130016479",
    "https://www.vichy.rs/Nega-tela/CLINICAL-CONTROL-ANTIPERSPIRANT-SPREJ-PROTIV-ZNOJENJA-VICHY-HOMME/p50152.aspx",
    "https://www.apotekajankovic.rs/ben-anna-natural-deodorant-green-fusion-40g",
    # ovaj vec potvrdjeno NE RADI (iz ranijih testova)
    "https://www.dm.rs/p/d/1693982/balea-5in1-protection-anti-transpirant-sprej",
    # elektronika
    "https://www.tehnomanija.rs/telefoni-smart-satovi-i-tableti/mobilni-telefoni/smart-telefoni/apple-iphone-18-pro-256-gb-burgundy-1269320",
    "https://www.winwin.rs/it-gaming/laptopovi/laptop-racunari-za-svakodnevnu-upotrebu/lenovo-laptop-82lx00bfya-15-6-intel-celeron-n4500-8-gb-256-gb-ssd-intel-uhd-1214806",
    # namestaj
    "https://jysk.rs/spavaca-soba/duseci/duseci-od-pene/dusek-od-pene-150x180cm-jora",
    "https://www.ikea.com/rs/sr/p/billy-biblioteka-bela-50263838/",
    "https://www.emmezeta.rs/ugaona-garnitura-premium-l-monolith-92-1218439.html",
    # moda / obuca
    "https://www.deichmann.com/sr-rs/p/puma-patike-siva-104001",
    "https://www.intersport.rs/patike-za-trcanje/muske-patike-za-trcanje-nike-vomero-18.html",
    # marketplace / oglasnik stil
    "https://www.kupindo.com/Ostalo/86031095_PRODAJA-KNJIGA",
    "https://ananas.rs/proizvod/stapni-usisivac-120-w-600-ml-beli/1752495",
    # knjige
    "https://delfi.rs/knjige/90011-na-drini-cuprija-knjiga-delfi-knjizare.html",
    "https://www.knjizare-vulkan.rs/asertivnost-motivacija-samopostovanje/161327-mit-o-normalnom",
]


def main() -> None:
    print(f"Testiram {len(SAMPLE_URLS)} URL-ova...\n")

    raw = scrape_competitors("Test proizvod", SAMPLE_URLS)
    session = build_session("Test proizvod", raw)

    usable = []
    insufficient = []
    scrape_error = []

    for page in session.pages:
        if page.is_usable:
            usable.append(page.url)
        elif page.skip_reason == "insufficient_content":
            insufficient.append((page.url, page.word_count))
        else:
            scrape_error.append(page.url)

    total = len(SAMPLE_URLS)
    print("=" * 70)
    print("REZULTAT")
    print("=" * 70)
    print(f"Ukupno testirano: {total}")
    print(f"Upotrebljivo (dovoljno teksta):        {len(usable)}/{total} ({100*len(usable)/total:.0f}%)")
    print(f"Nedovoljno teksta (verovatno JS SPA):   {len(insufficient)}/{total} ({100*len(insufficient)/total:.0f}%)")
    print(f"Scrape greska (mreza/blokirano):        {len(scrape_error)}/{total} ({100*len(scrape_error)/total:.0f}%)")
    print()

    if insufficient:
        print("Stranice sa nedovoljno teksta (kandidati za JS-rendering problem):")
        for url, wc in insufficient:
            print(f"  - {url}  ({wc} reci)")
        print()

    if scrape_error:
        print("Stranice sa scrape greskom:")
        for url in scrape_error:
            print(f"  - {url}")
        print()

    neobradjeno = len(insufficient) + len(scrape_error)
    print(f"UKUPAN PROCENAT NEOBRADJENIH STRANICA: {100*neobradjeno/total:.0f}% ({neobradjeno}/{total})")


if __name__ == "__main__":
    main()
