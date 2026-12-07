# scraper.py - FAZA 1
#
# Ovo je prvi korak celog sistema - uzima listu URL-ova konkurenata i
# skida im sadrzaj (requests + BeautifulSoup, BEZ izvrsavanja JS-a,
# to mi treba da zapamtim jer to objasnjava par ogranicenja nize).
# Cisti HTML od menija/skripti/stilova i vadi ciscsti tekst + cene,
# to onda ide dalje u data_model.py (Faza 2) pa u agente (Faza 3).
#
# Namerno ovaj fajl NE radi nikakvu AI analizu - samo skuplja sirovi
# materijal. Tako mogu da testiram scraping odvojeno od agenata.

import json
import re
import time
import logging
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from typing import List, Optional
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# podesavanja
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("scraper")

# ovi header-i imitiraju pravi Chrome browser - bez toga me dosta
# sajtova blokira jer prepoznaju da zahtev ne izgleda kao od pravog
# korisnika (bot detekcija)
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "sr-RS,sr;q=0.9,en-US;q=0.8,en;q=0.7",
    # ovi dodatni header-i (Accept, Sec-Fetch-*, Sec-Ch-Ua...) su tu da
    # zahtev izgleda kompletno kao pravi browser - neki sajtovi (Magento
    # prodavnice pogotovo, imaju WAF/Cloudflare zastitu) blokiraju
    # zahteve kojima fali nesto od ovoga, cak i ako je User-Agent ok.
    # NAPOMENA: ovo ne pomaze kod sajtova koji traze da se resi PRAVI
    # JS challenge (Cloudflare verifikacija) - za to treba headless
    # browser, nema prece.
    "Accept": (
        "text/html,application/xhtml+xml,application/xml;q=0.9,"
        "image/webp,*/*;q=0.8"
    ),
    # VAZNO - ne diraj ovo: namerno NEMA Accept-Encoding ovde.
    # requests/urllib3 sam stavlja bezbedan Accept-Encoding i sam ume da
    # dekompresuje odgovor. Kad sam ja rucno dodao "br" (Brotli) u
    # Accept-Encoding, gamecentar.rs mi je vratio brotli-kompresovan
    # sadrzaj koji requests NIJE umeo da raspakuje -> dobio sam citavu
    # stranicu kao necitljivo "smece" i to je jos i pojelo gomilu tokena
    # kad je otislo AI agentu. Ne ponavljaj tu gresku.
    "Connection": "keep-alive",
    "Upgrade-Insecure-Requests": "1",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Sec-Fetch-User": "?1",
    "Sec-Ch-Ua": '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
    "Sec-Ch-Ua-Mobile": "?0",
    "Sec-Ch-Ua-Platform": '"Windows"',
}

REQUEST_TIMEOUT_SECONDS = 10
MAX_RETRIES = 2
RETRY_BACKOFF_SECONDS = 2

# ovo brisem pre nego sto vadim tekst - ne nosi nikakav koristan
# sadrzaj za analizu (meni, skripte, stilovi, reklame...)
TAGS_TO_STRIP = ["script", "style", "noscript", "svg", "iframe", "nav", "footer"]

# regex za hvatanje cena u tekstu (npr "1.299 din", "€49.99", "$59,00").
# ovo je samo prva, gruba heuristika iz Faze 1 - agent u Fazi 3 kasnije
# radi pametniju ekstrakciju uz pomoc LLM-a, ovo je samo "kandidati"
#
# ISPRAVKA (decembar 2026): prva verzija je imala \d{1,3} bez leve granice,
# pa je broj bez separatora hiljada bio odsecan: "1890 RSD" -> "890 RSD",
# "12499 RSD" -> "499 RSD", "11490.00 RSD" -> "490.00 RSD". Uhvaceno tek
# pri rucnom ocenjivanju (naocare Chopper's: agent je preuzeo "890 RSD").
# Sada:
#  - (?<![\d.,]) ne dozvoljava da match pocne usred drugog broja
#  - broj je ili "grupisan" (1.299 / 11.490,00) ili cist niz cifara (1890)
#  - decimalni deo toleriše razmake oko separatora ("165, 00 RSD",
#    "79.999 , 00 RSD") koje neki sajtovi ispisuju
PRICE_REGEX = re.compile(
    r"(?:(?:€|\$|£)\s?(?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:\s?[.,]\s?\d{2})?)"
    r"|(?:(?<![\d.,])(?:\d{1,3}(?:[.,]\d{3})+|\d+)(?:\s?[.,]\s?\d{2})?\s?(?:din|rsd|eur|usd|€|\$)\b)",
    flags=re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# sta ovaj modul vraca
# ---------------------------------------------------------------------------

@dataclass
class ScrapedPage:
    # rezultat za JEDNU stranicu - ovo je "ugovor" izmedju Faze 1 i
    # Faze 3, agenti dalje rade nad listom ovakvih objekata
    url: str
    status: str  # "success" | "error"
    fetched_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    http_status_code: Optional[int] = None
    title: Optional[str] = None
    meta_description: Optional[str] = None
    cleaned_text: Optional[str] = None
    detected_prices: List[str] = field(default_factory=list)
    text_length_chars: int = 0
    error_message: Optional[str] = None

    def to_dict(self) -> dict:
        return asdict(self)


# ---------------------------------------------------------------------------
# preuzimanje, parsiranje, ciscenje, ekstrakcija
# ---------------------------------------------------------------------------

_session: Optional[requests.Session] = None


def _get_session() -> requests.Session:
    # jedan deljeni requests.Session() za ceo program (singleton) -
    # cuva cookie-je izmedju poziva, pa saobracaj vise lici na jednu
    # kontinuiranu browser posetu nego na gomilu izolovanih zahteva
    global _session
    if _session is None:
        _session = requests.Session()
        _session.headers.update(DEFAULT_HEADERS)
    return _session


def _homepage_referer(url: str) -> str:
    # vraca pocetnu stranicu istog domena (za 'sajt.rs/proizvod/x'
    # vraca 'sajt.rs/'). Koristim ovo kao Referer header da izgleda
    # kao da sam prirodno kliknuo sa pocetne stranice, ne da sam
    # upao direktno na duboki link (neki sajtovi to gledaju sumnjivo)
    parsed = urlparse(url)
    return f"{parsed.scheme}://{parsed.netloc}/"


def fetch_html(url: str) -> requests.Response:
    # preuzima sirov HTML sa retry logikom (probaj ponovo ako padne).
    # Ako ni posle MAX_RETRIES pokusaja ne uspe, baca izuzetak koji
    # scrape_page() dole hvata i pretvara u status="error".
    #
    # koristi deljenu sesiju (_get_session) + Referer header
    # (_homepage_referer) - oba su tu da saobracaj lici sto vise na
    # pravog korisnika, ne na bota
    last_exception: Optional[Exception] = None
    session = _get_session()
    request_headers = {"Referer": _homepage_referer(url)}

    for attempt in range(1, MAX_RETRIES + 2):
        try:
            response = session.get(
                url,
                headers=request_headers,
                timeout=REQUEST_TIMEOUT_SECONDS,
            )
            response.raise_for_status()
            return response
        except requests.exceptions.RequestException as exc:
            last_exception = exc
            logger.warning(
                "Pokušaj %d/%d nije uspeo za %s (%s)",
                attempt, MAX_RETRIES + 1, url, exc,
            )
            if attempt <= MAX_RETRIES:
                time.sleep(RETRY_BACKOFF_SECONDS)

    raise last_exception  # posle svih pokusaja, prosledi poslednju gresku dalje


def clean_soup(soup: BeautifulSoup) -> BeautifulSoup:
    # skida tagove koji ne nose nikakav koristan tekst
    for tag_name in TAGS_TO_STRIP:
        for tag in soup.find_all(tag_name):
            tag.decompose()
    return soup


def extract_text(soup: BeautifulSoup) -> str:
    # vadi vidljiv tekst i sredjuje razmake da bude kompaktno - ovo
    # onda ide dalje kao "sirovi tekst" stranice
    raw_text = soup.get_text(separator=" ", strip=True)
    normalized = re.sub(r"\s+", " ", raw_text)  # vise razmaka -> jedan
    return normalized.strip()


def extract_prices(text: str) -> List[str]:
    # vraca listu razlicitih "kandidata" za cenu iz teksta
    found = PRICE_REGEX.findall(text)
    seen = set()
    unique_prices = []
    for price in found:
        normalized = price.strip()
        if normalized not in seen:
            seen.add(normalized)
            unique_prices.append(normalized)
    return unique_prices


def extract_jsonld_price(soup: BeautifulSoup) -> Optional[str]:
    # ovo resava konkretan problem koji sam uhvatio na computerland.rs:
    # sajt prikazuje cenu preko JavaScript-a (npr zbog provere stanja
    # zaliha), pa moj scraper u vidljivom tekstu vidi samo placeholder
    # tipa "0,00 RSD" umesto prave cene. MEDJUTIM - skoro svi ovakvi
    # sajtovi ipak ubace pravu cenu u JSON-LD "Product" schema blok
    # (to je STATICKI HTML, namenjen za Google Shopping/SEO), pa ga
    # moj scraper VIDI i bez izvrsavanja JS-a.
    #
    # MORA se zvati PRE clean_soup() jer ona brise sve <script> tagove
    # (pa i ovaj JSON-LD blok) - ako pozovem posle, podatak je vec izgubljen.
    #
    # vraca cenu kao string (npr "12499 RSD") ili None ako je nema
    for script_tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script_tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue

        # JSON-LD moze biti jedan objekat, lista objekata, ili @graph
        candidates = data if isinstance(data, list) else [data]
        if isinstance(data, dict) and "@graph" in data:
            candidates = data["@graph"]

        for item in candidates:
            if not isinstance(item, dict):
                continue
            item_type = item.get("@type", "")
            is_product = (
                "Product" in item_type if isinstance(item_type, list)
                else item_type == "Product"
            )
            if not is_product:
                continue

            offers = item.get("offers")
            if isinstance(offers, list):
                offers = offers[0] if offers else None
            if not isinstance(offers, dict):
                continue

            price = offers.get("price") or offers.get("lowPrice")
            currency = offers.get("priceCurrency", "")
            if not price:
                continue

            # odbaci ociglednu placeholder/nula cenu (0, 0.00...)
            try:
                if float(str(price).replace(",", ".")) <= 0:
                    continue
            except ValueError:
                pass

            return f"{str(price).strip()} {currency}".strip()

    return None


def extract_jsonld_description(soup: BeautifulSoup) -> Optional[str]:
    # slicna prica kao extract_jsonld_price, samo za OPIS proizvoda.
    # Problem koji ovo resava: na nekim sajtovima (computerland.rs npr)
    # ogroman meni kategorija stoji PRE opisa proizvoda u samom HTML-u.
    # extract_text() vadi tekst tim istim redosledom, pa kad se kasnije
    # (Faza 2) tekst secce na MAX_TEXT_CHARS_PER_PAGE, pravi opis
    # (npr. detalji o trajanju baterije) nikad ne stigne u budzet -
    # agent onda pogresno kaze da ti podaci "nedostaju" iako postoje.
    #
    # JSON-LD Product blok cesto ima "description" polje sa cistim
    # opisom (bez menija) - bas ono sto mi treba. Mora se zvati PRE
    # clean_soup() (isto kao extract_jsonld_price), a rezultat ide
    # NA POCETAK cleaned_text u scrape_page() dole - tako opis
    # prezivi secenje bez obzira gde fizicki sedi u HTML-u.
    #
    # vraca opis kao string ili None
    for script_tag in soup.find_all("script", attrs={"type": "application/ld+json"}):
        try:
            data = json.loads(script_tag.string or "")
        except (json.JSONDecodeError, TypeError):
            continue

        candidates = data if isinstance(data, list) else [data]
        if isinstance(data, dict) and "@graph" in data:
            candidates = data["@graph"]

        for item in candidates:
            if not isinstance(item, dict):
                continue
            item_type = item.get("@type", "")
            is_product = (
                "Product" in item_type if isinstance(item_type, list)
                else item_type == "Product"
            )
            if not is_product:
                continue

            description = item.get("description")
            if isinstance(description, str) and description.strip():
                return description.strip()

    return None


def _looks_like_binary_garbage(text: str) -> bool:
    # provera da tekst nije zapravo pogresno dekodovan binaran sadrzaj
    # (npr kompresovani bajtovi procitani kao tekst - videti napomenu
    # gore uz Accept-Encoding, to se stvarno desilo na gamecentar.rs).
    # Ako bih takav "tekst" ipak poslao agentu, samo bi trosio tokene
    # na besmislicu i mozda "video" lazne cene u nasumicnim brojevima.
    #
    # heuristika: ako je vise od 15% karaktera u prvih 2000 kontrolni/
    # nedekodiv karakter (Unicode replacement char i sl), to je smece
    if not text:
        return False
    sample = text[:2000]  # dovoljan uzorak, ne moram sve da skeniram
    bad_chars = sum(
        1 for ch in sample
        if ch == "\ufffd" or (ord(ch) < 32 and ch not in "\t\n\r")
    )
    return (bad_chars / len(sample)) > 0.15


# fraze koje se skoro iskljucivo pojavljuju na age-verification "zidovima"
# (stranica trazi potvrdu punoletstva pre nego sto prikaze pravi sadrzaj -
# cesto na sajtovima koji prodaju duvanske proizvode, alkohol i sl.)
AGE_GATE_PATTERNS = [
    re.compile(r"imate li \d{1,3} godina", re.IGNORECASE),
    re.compile(r"potvrdite da ste (stariji|punoletni|navršili)", re.IGNORECASE),
    re.compile(r"starosn[oa] (ograničenj|verifikacij)", re.IGNORECASE),
    re.compile(r"potvrd[a-z]* (starosti|punoletstva)", re.IGNORECASE),
]


def _looks_like_age_gate(text: str) -> bool:
    # otkriva da li je stranica zapravo age-verification "zid", ne prava
    # stranica proizvoda. Ovo sam prvi put video na tobacco4you.rs -
    # scraper je dobio SAMO 37 reci ("Imate li 18 godina?...") umesto
    # opisa/cene, jer server ne salje pravi sadrzaj dok ne postoji
    # "potvrdjeno-punoletan" cookie (koju samo pravi browser klikom
    # postavlja). Bez ove provere, izvestaj bi cutke rekao "cena
    # nije navedena" umesto da jasno kaze da stranica uopste nije bila
    # dostupna.
    #
    # trazim KRATAK tekst (do 600 karaktera - prava stranica proizvoda je
    # mnogo duza) KOJI SADRZI bar jednu od prepoznatljivih age-gate fraza.
    # Duzinski uslov je bitan da ne bih lazno oznacio neku dugacku, pravu
    # stranicu koja usput pominje "punoletstvo" u opisu proizvoda.
    if not text or len(text) > 600:
        return False
    return any(p.search(text) for p in AGE_GATE_PATTERNS)


def scrape_page(url: str) -> ScrapedPage:
    # glavna funkcija za JEDNU stranicu - preuzme, parsira, ocisti,
    # vrati ScrapedPage. NIKAD ne pusta izuzetak dalje - hvatam sve i
    # upisujem u status/error_message, jer ako jedan sajt padne ili me
    # blokira, ostali URL-ovi i dalje treba da se obrade normalno
    logger.info("Preuzimanje: %s", url)

    try:
        response = fetch_html(url)
    except Exception as exc:
        logger.error("Konačan neuspeh za %s: %s", url, exc)
        return ScrapedPage(url=url, status="error", error_message=str(exc))

    try:
        # radije lxml (brzi, tolerantniji na los HTML), ali ako paket
        # nije instaliran ne rusim scraping - padam na html.parser
        # (dolazi ugradjen sa Python-om), samo malo sporije
        try:
            soup = BeautifulSoup(response.text, "lxml")
        except Exception:
            soup = BeautifulSoup(response.text, "html.parser")

        # OBAVEZNO ovo pre clean_soup() - ona brise <script> tagove
        # gde zivi JSON-LD (cena/opis), pa moram da izvucem sta mi
        # treba PRE toga, inace je nepovratno izgubljeno
        jsonld_price = extract_jsonld_price(soup)
        jsonld_description = extract_jsonld_description(soup)

        soup = clean_soup(soup)

        title_tag = soup.find("title")
        title = title_tag.get_text(strip=True) if title_tag else None

        meta_tag = soup.find("meta", attrs={"name": "description"})
        meta_description = meta_tag.get("content", "").strip() if meta_tag else None

        cleaned_text = extract_text(soup)

        if jsonld_description and jsonld_description not in cleaned_text:
            # opis ide NA POCETAK, ne na kraj - Faza 2 sece tekst na
            # MAX_TEXT_CHARS_PER_PAGE karaktera od pocetka, pa ako je
            # pravi opis (npr baterija) zakopan duboko iza ogromnog
            # menija, nikad ne bi stigao u budzet. Ovako je siguran.
            cleaned_text = jsonld_description + " " + cleaned_text
            logger.info(
                "Opis proizvoda pronađen u JSON-LD structured data za %s "
                "(prepend-ovan da preživi skraćivanje teksta).", url,
            )

        if _looks_like_binary_garbage(cleaned_text):
            logger.warning(
                "Sadržaj sa %s izgleda kao neispravno dekodovan binaran "
                "sadržaj (ne pravi tekst) - tretiram kao grešku.", url,
            )
            return ScrapedPage(
                url=url,
                status="error",
                http_status_code=response.status_code,
                error_message="Odgovor servera nije bilo moguće ispravno dekodovati kao tekst.",
            )

        if _looks_like_age_gate(cleaned_text):
            logger.warning(
                "Stranica %s izgleda kao age-verification zid (nema pravog "
                "sadržaja bez potvrde punoletstva) - tretiram kao grešku.", url,
            )
            return ScrapedPage(
                url=url,
                status="error",
                http_status_code=response.status_code,
                error_message=(
                    "Stranica zahteva potvrdu punoletstva pre prikaza sadržaja "
                    "(age-verification) - pravi sadržaj nije bio dostupan."
                ),
            )

        prices = extract_prices(cleaned_text)
        if jsonld_price and jsonld_price not in prices:
            # JSON-LD cena ide na PRVO mesto u listi - pouzdanija je od
            # "pogodjenih" regex kandidata jer dolazi iz podataka koje
            # je sam sajt namenio bas za masinsko citanje cene
            prices = [jsonld_price] + prices
            logger.info(
                "Cena pronađena u JSON-LD structured data za %s: %s", url, jsonld_price,
            )

        return ScrapedPage(
            url=url,
            status="success",
            http_status_code=response.status_code,
            title=title,
            meta_description=meta_description,
            cleaned_text=cleaned_text,
            detected_prices=prices,
            text_length_chars=len(cleaned_text),
        )
    except Exception as exc:
        logger.error("Greška pri parsiranju %s: %s", url, exc)
        return ScrapedPage(
            url=url,
            status="error",
            http_status_code=getattr(response, "status_code", None),
            error_message=f"Parsing error: {exc}",
        )


def scrape_competitors(product_name: str, urls: List[str]) -> dict:
    # ovo GUI/pipeline zove spolja - prodje kroz sve URL-ove, izvestaj
    # kolko je uspelo/palo, i vrati sve zajedno kao dict spreman za
    # JSON i za dalje slanje agentima u Fazi 3
    results = [scrape_page(url) for url in urls]

    successful = [r for r in results if r.status == "success"]
    failed = [r for r in results if r.status == "error"]

    if failed:
        logger.warning(
            "%d/%d URL-ova nije uspešno obrađeno.", len(failed), len(urls)
        )

    return {
        "product_name": product_name,
        "scraped_at": datetime.now(timezone.utc).isoformat(),
        "total_urls": len(urls),
        "successful_count": len(successful),
        "failed_count": len(failed),
        "pages": [r.to_dict() for r in results],
    }


def save_results(results: dict, filepath: str = "scraped_data.json") -> None:
    # cuvam u JSON fajl - ovo je ulaz za Fazu 3
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    logger.info("Rezultati sačuvani u: %s", filepath)


# ---------------------------------------------------------------------------
# za brzo rucno testiranje ovog fajla samog (python scraper.py)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # zameni ove URL-ove pravim linkovima kad testiras lokalno
    test_product = "Bežične slušalice XYZ"
    test_urls = [
        "https://example.com/proizvod-a",
        "https://example.com/proizvod-b",
    ]

    data = scrape_competitors(test_product, test_urls)
    save_results(data, "scraped_data.json")

    print(json.dumps(data, ensure_ascii=False, indent=2)[:1000], "...")
