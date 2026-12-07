# data_model.py - FAZA 2
#
# Zasto uopste treba ova faza, a ne da Fazu 1 direktno posaljem agentima?
#
# Faza 1 (scraper.py) mi vraca "sirov" rezultat - neujednacen:
#   - neke stranice mozda uopste nisu preuzete (status="error")
#   - neke vrate prazan/kratak tekst (JS stranica, blokada...)
#   - neke vrate ogromnu kolicinu teksta
#
# Kad bih to sirovo poslao direktno LLM agentu:
#   - trosio bih tokene na prazne/beskorisne stranice
#   - predugacak tekst po stranici moze da probije budzet/kontekst
#
# Zato ovaj fajl radi:
#   1) sredjuje sirove podatke u ResearchSession model
#   2) proverava svaku stranicu - da li je uopste upotrebljiva (i zasto ne, ako nije)
#   3) sece predugacak tekst na bezbedan broj karaktera
#   4) cuva svaku sesiju na disk sa jedinstvenim ID-jem (za istoriju u GUI-ju)
#   5) pravi finalni "payload" - samo upotrebljive stranice, kompaktno, za agente

import json
import logging
import re
import uuid
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Dict, Any

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("data_model")

# ---------------------------------------------------------------------------
# podesavanja
# ---------------------------------------------------------------------------

# ako stranica ima manje karaktera od ovoga, smatram je beskorisnom
# (verovatno gresk pri scraping-u, prazna strana, ili blokada)
MIN_USABLE_TEXT_CHARS = 150

# koliko karaktera po stranici saljem agentu. Bilo je 6000, pa 2800,
# sad sam spustio na 1500 - NAMERNO konzervativno. Ispostavilo se da
# je stvaran limit 6000 tokena po minuti (ne 8000 kako sam prvo
# mislio - videla se prava vrednost u Groq gresci: "Limit 6000").
# Vece iznenadjenje: jedan JEDINI poziv za JEDNU stranicu (2800
# karaktera) je trazio 5434 tokena - skoro ceo budzet! Znaci srpski
# tekst na ovom modelu trosi dosta vise tokena po
# karakteru nego sto sam procenila. 1500 karaktera ostavlja mnogo vecu
# sigurnosnu marginu.
MAX_TEXT_CHARS_PER_PAGE = 1500

# gde cuvam sesije - jedan JSON fajl po sesiji
SESSIONS_DIR = Path("data/sessions")


# ---------------------------------------------------------------------------
# model podataka
# ---------------------------------------------------------------------------

@dataclass
class CompetitorPage:
    # sredjena, provalidirana verzija JEDNE stranice - ovo agenti u
    # Fazi 3 stvarno dobijaju (za razliku od sirovog ScrapedPage iz Faze 1)
    url: str
    is_usable: bool
    title: Optional[str] = None
    meta_description: Optional[str] = None
    text: Optional[str] = None
    text_truncated: bool = False
    detected_prices: List[str] = field(default_factory=list)
    word_count: int = 0
    skip_reason: Optional[str] = None  # "scrape_error" | "insufficient_content" | None
    skip_detail: Optional[str] = None  # konkretna poruka (npr age-gate, binarno smece...)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "CompetitorPage":
        return cls(**d)


@dataclass
class ResearchSession:
    # celo istrazivanje za jedan proizvod - jedan fajl na disku = jedna sesija
    session_id: str
    product_name: str
    created_at: str
    pages: List[CompetitorPage]
    total_urls: int
    usable_pages_count: int

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "product_name": self.product_name,
            "created_at": self.created_at,
            "total_urls": self.total_urls,
            "usable_pages_count": self.usable_pages_count,
            "pages": [p.to_dict() for p in self.pages],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ResearchSession":
        pages = [CompetitorPage.from_dict(p) for p in d["pages"]]
        return cls(
            session_id=d["session_id"],
            product_name=d["product_name"],
            created_at=d["created_at"],
            pages=pages,
            total_urls=d["total_urls"],
            usable_pages_count=d["usable_pages_count"],
        )


# ---------------------------------------------------------------------------
# pomocne funkcije
# ---------------------------------------------------------------------------

def _slugify(text: str, max_len: int = 40) -> str:
    # pretvara naziv proizvoda u bezbedan deo imena fajla (samo slova/brojevi/crtice)
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", text.strip().lower()).strip("-")
    return slug[:max_len] if slug else "proizvod"


def _generate_session_id(product_name: str) -> str:
    # format: <datum-vreme>__<slug-naziva>__<kratak-uuid>
    # sortabilno po vremenu, citljivo, i garantovano jedinstveno (uuid deo)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    short_uuid = uuid.uuid4().hex[:8]
    return f"{timestamp}__{_slugify(product_name)}__{short_uuid}"


def _truncate_text(text: str, max_chars: int) -> tuple[str, bool]:
    # secem tekst na granici reci, ne nasred reci
    if len(text) <= max_chars:
        return text, False
    truncated = text[:max_chars].rsplit(" ", 1)[0]
    return truncated + " […]", True


# ---------------------------------------------------------------------------
# glavna stvar: sirov rezultat Faze 1 -> ResearchSession
# ---------------------------------------------------------------------------

def build_session(product_name: str, scraped_results: Dict[str, Any]) -> ResearchSession:
    # prima sirov izlaz iz scraper.scrape_competitors() i vraca
    # sredjen, provalidiran ResearchSession - svaka stranica oznacena
    # kao upotrebljiva ili ne (uz razlog zasto ne), tekst skracen gde treba
    pages: List[CompetitorPage] = []

    for raw_page in scraped_results.get("pages", []):
        url = raw_page.get("url", "")

        # slucaj 1: stranica uopste nije uspesno preuzeta u Fazi 1
        if raw_page.get("status") != "success":
            pages.append(
                CompetitorPage(
                    url=url,
                    is_usable=False,
                    skip_reason="scrape_error",
                    skip_detail=raw_page.get("error_message"),
                )
            )
            continue

        raw_text = (raw_page.get("cleaned_text") or "").strip()

        # slucaj 2: preuzeta je, ali ima premalo teksta
        if len(raw_text) < MIN_USABLE_TEXT_CHARS:
            pages.append(
                CompetitorPage(
                    url=url,
                    is_usable=False,
                    title=raw_page.get("title"),
                    text=raw_text or None,
                    word_count=len(raw_text.split()),
                    skip_reason="insufficient_content",
                )
            )
            continue

        # slucaj 3: stranica je ok - secem tekst ako je predugacak
        final_text, was_truncated = _truncate_text(raw_text, MAX_TEXT_CHARS_PER_PAGE)

        pages.append(
            CompetitorPage(
                url=url,
                is_usable=True,
                title=raw_page.get("title"),
                meta_description=raw_page.get("meta_description"),
                text=final_text,
                text_truncated=was_truncated,
                detected_prices=raw_page.get("detected_prices", []),
                word_count=len(final_text.split()),
                skip_reason=None,
            )
        )

    usable_count = sum(1 for p in pages if p.is_usable)

    session = ResearchSession(
        session_id=_generate_session_id(product_name),
        product_name=product_name,
        created_at=datetime.now(timezone.utc).isoformat(),
        pages=pages,
        total_urls=len(pages),
        usable_pages_count=usable_count,
    )

    logger.info(
        "Sesija %s: %d/%d stranica upotrebljivo za analizu.",
        session.session_id, usable_count, len(pages),
    )
    return session


# ---------------------------------------------------------------------------
# cuvanje na disk
# ---------------------------------------------------------------------------

def save_session(session: ResearchSession, base_dir: Path = SESSIONS_DIR) -> Path:
    # cuva sesiju kao JSON: data/sessions/<session_id>.json
    base_dir.mkdir(parents=True, exist_ok=True)
    filepath = base_dir / f"{session.session_id}.json"

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(session.to_dict(), f, ensure_ascii=False, indent=2)

    logger.info("Sesija sačuvana: %s", filepath)
    return filepath


def load_session(session_id: str, base_dir: Path = SESSIONS_DIR) -> ResearchSession:
    # ucitava sesiju sa diska po ID-ju
    filepath = base_dir / f"{session_id}.json"
    with open(filepath, "r", encoding="utf-8") as f:
        data = json.load(f)
    return ResearchSession.from_dict(data)


def list_sessions(base_dir: Path = SESSIONS_DIR) -> List[dict]:
    # vraca laganu listu svih sacuvanih sesija (bez celog teksta) - ovo
    # koristi Streamlit GUI za prikaz istorije istrazivanja u sidebar-u
    if not base_dir.exists():
        return []

    summaries = []
    for filepath in sorted(base_dir.glob("*.json"), reverse=True):
        # preskacem fajlove Faze 3/4 (__analysis.json, __report.json) -
        # to nisu sesije, imaju svoju strukturu, ne parsiram ih ovde
        if filepath.stem.endswith("__analysis") or filepath.stem.endswith("__report"):
            continue
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                data = json.load(f)
            summaries.append({
                "session_id": data["session_id"],
                "product_name": data["product_name"],
                "created_at": data["created_at"],
                "total_urls": data["total_urls"],
                "usable_pages_count": data["usable_pages_count"],
            })
        except (json.JSONDecodeError, KeyError) as exc:
            logger.warning("Preskačem oštećen fajl sesije %s: %s", filepath, exc)

    return summaries


# ---------------------------------------------------------------------------
# priprema payload-a za agente (Faza 3)
# ---------------------------------------------------------------------------

def to_agent_payload(session: ResearchSession) -> List[dict]:
    # vraca SAMO upotrebljive stranice, u kompaktnom obliku - ovo agenti
    # direktno koriste kao kontekst. Namerno izbacujem interna polja
    # (skip_reason, word_count...) jer agentu ne trebaju, samo prave "sum"
    return [
        {
            "url": p.url,
            "title": p.title,
            "meta_description": p.meta_description,
            "text": p.text,
            "detected_prices": p.detected_prices,
        }
        for p in session.pages
        if p.is_usable
    ]


# ---------------------------------------------------------------------------
# za brzo rucno testiranje ovog fajla samog (python data_model.py)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    # simuliram izlaz Faze 1 bez mreze, da mogu da testiram Fazu 2 samu za sebe
    fake_scraped_results = {
        "product_name": "Bežične slušalice XYZ",
        "pages": [
            {
                "url": "https://example.com/proizvod-a",
                "status": "success",
                "title": "Slušalice A - Prodavnica",
                "meta_description": "Kupite slušalice A po najboljoj ceni.",
                "cleaned_text": (
                    "Bežične slušalice A imaju odličan kvalitet zvuka i "
                    "bateriju do 30 sati. Cena: 49.99 EUR. Korisnici hvale "
                    "udobnost, ali se žale na slabu Bluetooth vezu na "
                    "većim razdaljinama. Dostupne su u tri boje."
                ) * 3,  # vestacki produzavam tekst da testiram truncation
                "detected_prices": ["49.99 EUR"],
            },
            {
                "url": "https://example.com/proizvod-b-prazna-strana",
                "status": "success",
                "title": "Stranica u izradi",
                "cleaned_text": "Uskoro dostupno.",
                "detected_prices": [],
            },
            {
                "url": "https://example.com/proizvod-c-blokiran",
                "status": "error",
                "error_message": "403 Client Error: Forbidden",
            },
        ],
    }

    session = build_session(fake_scraped_results["product_name"], fake_scraped_results)
    saved_path = save_session(session)

    # provera da ucitavanje sa diska da identican rezultat (round-trip)
    reloaded = load_session(session.session_id)
    assert reloaded.to_dict() == session.to_dict(), "Round-trip serijalizacije nije ispravan!"

    print(f"\nSesija ID: {session.session_id}")
    print(f"Upotrebljivo: {session.usable_pages_count}/{session.total_urls} stranica\n")

    for page in session.pages:
        status = "OK" if page.is_usable else f"PRESKOČENO ({page.skip_reason})"
        print(f"  - {page.url} -> {status}")

    print("\nPayload spreman za CrewAI agente (Faza 3):")
    payload = to_agent_payload(session)
    print(json.dumps(payload, ensure_ascii=False, indent=2)[:500], "...")

    print(f"\nSve sesije na disku: {len(list_sessions())}")
    print("Round-trip serijalizacije: OK")