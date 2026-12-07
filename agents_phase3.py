# agents_phase3.py - FAZA 3
#
# Ovde pravim CrewAI agente: jedan strukturira tekst (izvlaci naziv,
# karakteristike, cenu), drugi meri sentiment i trazi "tacke bola"
# korisnika. Oba citaju iste stranice (payload iz data_model.py).

import ssl

import certifi

# --- FIX za Windows SSL store bug ---
# Windows Python ssl modul zna da pukne sa "[ASN1] nested asn1 error"
# kad pokusa da ucita SVE root sertifikate iz Windows Certificate Store-a
# odjednom, ako je makar jedan losse enkodiran (desavalo mi se sa
# srpskim drzavnim eID sertifikatima). PAZI: ne sme se samo "ugasiti"
# ta metoda (lambda: None) - to bi ostavilo SSLContext BEZ ijednog
# trusted sertifikata (aiohttp, koji litellm koristi, nema svoj fallback
# na certifi), pa bi SVAKI https poziv ka Groq-u pukao sa "unable to get
# local issuer certificate". Zato ovde menjam IZVOR sertifikata na
# certifi bundle - provera ostaje, samo vise ne zavisi od (pokvarenog)
# Windows store-a.
if hasattr(ssl.SSLContext, "_load_windows_store_certs"):
    def _safe_load_default_certs(self, purpose=ssl.Purpose.SERVER_AUTH):
        self.load_verify_locations(cafile=certifi.where())

    ssl.SSLContext.load_default_certs = _safe_load_default_certs

import os
import json
import logging
import re
import time
from pathlib import Path
from typing import List, Literal, Optional

from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError
from crewai import Agent, Task, Crew, Process, LLM
import litellm

# --- FIX za poznat CrewAI bug: cache_breakpoint polje procuri u Groq zahtev ---
# CrewAI interno stavlja "cache_breakpoint" polje u poruke (to je za
# Anthropic prompt-caching). Samo native Anthropic adapter zna da ga
# skine pre slanja - za Groq (i sve ostale ne-Anthropic provajdere preko
# LiteLLM-a) polje procuri u zahtev i Groq ga odbije sa "property
# 'cache_breakpoint' is unsupported". Ovo je poznat prijavljen bug
# (github.com/crewAIInc/crewAI/issues/5886), popravljen u novijim PR-ovima
# ali ocigledno jos nije stigao u verziju koju imam instaliranu. Ovo je
# zvanican workaround iz samog bug reporta:
import crewai.llms.cache as _crewai_cache
_crewai_cache.mark_cache_breakpoint = lambda msg: msg

# ucita .env fajl automatski ako postoji
load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)
logger = logging.getLogger("agents_phase3")

# ---------------------------------------------------------------------------
# LLM podesavanje - Groq
# ---------------------------------------------------------------------------

# NAPOMENA (16.09.2026): ovde je prvobitno bio "llama-3.3-70b-versatile",
# ali ga je Groq ugasio 16.08.2026. Probao sam DVE preporucene zamene
# (openai/gpt-oss-120b i qwen/qwen3.6-27b) uz CrewAI-jev output_pydantic
# (prisilan tool-calling) - obe nestabilne/nedostupne (gpt-oss-120b
# dosledno baca "Tool choice is required, but model did not call a tool";
# qwen3.6-27b uopste nije dostupan na mom nalogu, 404).
#
# RESENJE: umesto da se oslanjam na Groq-ov prisilan tool-calling
# (output_pydantic), trazim od modela cist JSON kroz sam prompt i
# PARSIRAM GA SAM u analyze_competitors(). Ovo zaobilazi tool-calling
# sloj potpuno i radi pouzdano sa bilo kojim modelom. Vratio sam se na
# openai/gpt-oss-120b, koji JESTE dostupan i generise ispravan JSON
# sadrzaj (video sam to i u ranijim "tool_use_failed" greskama - problem
# je bio u mehanizmu, ne u samom modelu).
# TREBA OVO POMENUTI U TEKSTU RADA (poglavlje 4.4)!
GROQ_MODEL = "groq/openai/gpt-oss-120b"


def build_llm(temperature: float = 1.0, top_p: float = 1.0) -> LLM:
    # pravi CrewAI LLM objekat za Groq, ciscim API kljuc od navodnika/razmaka
    # (lako se desi da se to zalepi kad kopiras kljuc)
    #
    # temperature=1.0, top_p=1.0 su Groq-ove zvanicne preporucene vrednosti
    # za gpt-oss-120b. Posto vise NE koristim prisilan tool-calling
    # (output_pydantic - videti napomenu gore uz GROQ_MODEL), nema vise
    # razloga da se brinem da ce ovo praviti probleme - ovo su prosto
    # parametri za koje je model treniran.
    raw_api_key = os.environ.get("GROQ_API_KEY", "")

    # skidam razmake i navodnike (", ') sa pocetka/kraja kljuca
    api_key = raw_api_key.strip().strip('"').strip("'")

    if not api_key:
        raise EnvironmentError(
            "GROQ_API_KEY nije pronađen ili je prazan. Kreiraj .env fajl "
            "sa linijom GROQ_API_KEY=tvoj_kljuc ili postavi promenljivu u okruženju."
        )

    return LLM(model=GROQ_MODEL, api_key=api_key, temperature=temperature, top_p=top_p)


# ---------------------------------------------------------------------------
# strukturirani izlazni formati (Pydantic modeli)
# ---------------------------------------------------------------------------

class StructuredPage(BaseModel):
    url: str = Field(description="URL stranice na koju se odnosi ovaj unos")
    matches_product: bool = Field(
        default=True,
        description=(
            "Da li stranica STVARNO opisuje traženi proizvod/kategoriju "
            "(product_name) - False ako stranica opisuje očigledno drugačiji, "
            "nepovezan proizvod (npr. tražene su slušalice, a stranica opisuje "
            "toster)."
        ),
    )
    product_or_service_name: Optional[str] = Field(
        default=None,
        description="Naziv proizvoda/usluge kako je naveden na stranici",
    )
    key_features: List[str] = Field(
        default_factory=list,
        description="Ključne karakteristike/specifikacije proizvoda pronađene u tekstu",
    )
    confirmed_price: Optional[str] = Field(
        default=None, description="Cena proizvoda ako je jasno navedena u tekstu"
    )
    summary: Optional[str] = Field(
        default=None,
        description="Neutralan sažetak sadržaja stranice u 2-4 rečenice, ili null ako stranica nema dovoljno sadržaja za smislen sažetak",
    )


class StructuredPagesOutput(BaseModel):
    pages: List[StructuredPage]


class SentimentPage(BaseModel):
    url: str = Field(description="URL stranice na koju se odnosi ova analiza")
    overall_sentiment: Literal["pozitivan", "neutralan", "negativan", "mešovit"]
    strengths: List[str] = Field(
        default_factory=list,
        description="Prednosti konkurenta prepoznate iz teksta",
    )
    pain_points: List[str] = Field(
        default_factory=list,
        description="Konkretne 'tačke bola' korisnika - pritužbe, nedostaci, šta im nedostaje",
    )
    sentiment_summary: Optional[str] = Field(
        default=None,
        description="Kratko obrazloženje ocenjenog sentimenta u 1-3 rečenice, ili null ako nema dovoljno osnova za obrazloženje",
    )


class SentimentPagesOutput(BaseModel):
    pages: List[SentimentPage]


# primeri formata koje ubacujem direktno u prompt (tekstualno) - posto
# vise ne koristim output_pydantic (koji je ovo generisao automatski
# kroz prisilan tool-calling), sad to radim rucno
STRUCTURED_JSON_EXAMPLE = """{
  "pages": [
    {
      "url": "https://primer.rs/proizvod",
      "matches_product": true,
      "product_or_service_name": "naziv ili null ako nije naveden",
      "key_features": ["karakteristika 1", "karakteristika 2"],
      "confirmed_price": "cena kao tekst ili null ako nije navedena",
      "summary": "neutralan sažetak u 2-4 rečenice"
    }
  ]
}"""

SENTIMENT_JSON_EXAMPLE = """{
  "pages": [
    {
      "url": "https://primer.rs/proizvod",
      "overall_sentiment": "pozitivan",
      "strengths": ["prednost 1", "prednost 2"],
      "pain_points": ["konkretna pritužba 1", "konkretna pritužba 2"],
      "sentiment_summary": "kratko obrazloženje u 1-3 rečenice"
    }
  ]
}"""


def _extract_json(raw_text: str) -> str:
    # model ume da zamota JSON u markdown code-fence (```json ... ```)
    # iako sam ga eksplicitno zamolio da to ne radi - ovo to skida
    # pre nego sto pozovem json.loads()
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(.*?)\s*```", text, re.DOTALL)
    if fence_match:
        return fence_match.group(1).strip()
    return text


# ---------------------------------------------------------------------------
# agenti
# ---------------------------------------------------------------------------

def create_structuring_agent(llm: LLM) -> Agent:
    return Agent(
        role="Analitičar za strukturiranje podataka o proizvodima",
        goal=(
            "Iz sirovog teksta preuzetog sa konkurentskih veb stranica "
            "izdvojiti i strukturirati ključne poslovne informacije: naziv "
            "proizvoda, karakteristike, cenu i kratak neutralan opis."
        ),
        backstory=(
            "Iskusan si analitičar tržišta koji godinama radi na "
            "sistematizaciji nestrukturisanih podataka o proizvodima za "
            "potrebe internih izveštaja kompanije."
        ),
        llm=llm,
        verbose=True,
        allow_delegation=False,
    )


def create_sentiment_agent(llm: LLM) -> Agent:
    return Agent(
        role="Analitičar sentimenta i korisničkog iskustva",
        goal=(
            "Proceniti opšti sentiment teksta i identifikovati konkretne "
            "'tačke bola' korisnika - nedostatke, pritužbe i probleme "
            "vezane za konkurentski proizvod."
        ),
        backstory=(
            "Specijalizovan si za analizu korisničkih recenzija i "
            "marketinškog sadržaja, sa akcentom na prepoznavanje "
            "skrivenih potreba i tačaka nezadovoljstva."
        ),
        llm=llm,
        verbose=True,
        allow_delegation=False,
    )


# ---------------------------------------------------------------------------
# task-ovi (ovde definisem TACNO sta agent treba da uradi - ovo je prompt
# koji agent stvarno vidi, ne diram ga, samo strukturiram fajl oko njega)
# ---------------------------------------------------------------------------

def build_structuring_task(agent: Agent) -> Task:
    return Task(
        description=(
            "Ovo su podaci prikupljeni sa konkurentskih veb stranica za "
            "proizvod '{product_name}', u JSON formatu:\n\n"
            "{pages_json}\n\n"
            "Za SVAKU stranicu iz liste NAJPRE proveri da li stranica "
            "STVARNO opisuje '{product_name}' ili blisko povezanu "
            "kategoriju - postavi polje matches_product na false SAMO ako "
            "stranica očigledno opisuje potpuno drugačiji, nepovezan "
            "proizvod (npr. traženi su '{product_name}', a stranica "
            "opisuje toster ili nešto sasvim nepovezano). Ako stranica "
            "opisuje traženi proizvod (ili razumno blisku varijantu/model "
            "iz iste kategorije), matches_product mora biti true - ne budi "
            "prestrog, ne odbacuj stranicu samo zato što se naziv ne "
            "poklapa reč-za-reč.\n\n"
            "Zatim, za SVAKU stranicu izdvoj i strukturiraj naziv, "
            "ključne karakteristike, cenu i neutralan sažetak. "
            "Koristi ISKLJUČIVO informacije iz datog teksta i polja "
            "detected_prices.\n\n"
            "NAPOMENA o ceni: polje detected_prices sadrži kandidate za "
            "cenu koje je sistem unapred detektovao (uključujući, kada "
            "postoji, pouzdanu cenu iz strukturiranih podataka same "
            "stranice). Ako je prvi unos u detected_prices smislena, "
            "nenulta cena, koristi baš njega za confirmed_price. IGNORIŠI "
            "vrednosti koje očigledno nisu prava cena proizvoda (npr. "
            "'0,00 RSD', '0.00' i slično - to su obično prazni placeholderi "
            "za korpu, ne cena proizvoda).\n\n"
            "VAŽNO: Sav tekst u odgovoru (key_features, summary, "
            "product_or_service_name) MORA biti na srpskom jeziku, čak i "
            "ako je izvorni tekst na engleskom ili mešovitom jeziku - "
            "prevedi po potrebi.\n\n"
            "VRATI ISKLJUČIVO validan JSON, tačno u ovom obliku, bez "
            "ikakvog dodatnog teksta pre ili posle, bez markdown ograda "
            "(```):\n\n"
            f"{STRUCTURED_JSON_EXAMPLE}"
        ),
        expected_output="Čist JSON objekat (bez markdown ograda) sa poljem 'pages', tačno u zadatom formatu, sav tekst na srpskom jeziku, uz ispravno postavljeno matches_product za svaku stranicu.",
        agent=agent,
    )


def build_sentiment_task(agent: Agent, structuring_task: Task) -> Task:
    return Task(
        description=(
            "Ovo su podaci prikupljeni sa konkurentskih veb stranica za "
            "proizvod '{product_name}', u JSON formatu:\n\n"
            "{pages_json}\n\n"
            "Za SVAKU stranicu iz liste oceni opšti sentiment, identifikuj "
            "prednosti i konkretne 'tačke bola' korisnika.\n\n"
            "PRAVILO O TAČKAMA BOLA (obavezno): u pain_points upiši SAMO "
            "ono što tekst stranice IZRIČITO navodi kao pritužbu, "
            "ograničenje, nedostatak ili problem (npr. recenzije kupaca, "
            "navedena ograničenja proizvoda). NE izvodi pretpostavke o tome "
            "šta bi kupcima moglo da smeta (npr. 'cena može biti visoka', "
            "'dizajn može biti neudoban') ako to u tekstu nigde ne piše. "
            "Ako tekst ne sadrži nijednu izričitu pritužbu ili nedostatak, "
            "vrati praznu listu za pain_points - to je ispravan odgovor. "
            "Isto važi za strengths: samo ono što tekst stvarno navodi. "
            "U sentiment_summary možeš da navedeš da stranica ne sadrži "
            "pritužbe.\n\n"
            "VAŽNO: Sav tekst u odgovoru (strengths, pain_points, "
            "sentiment_summary) MORA biti na srpskom jeziku, čak i ako je "
            "izvorni tekst na engleskom ili mešovitom jeziku - prevedi po "
            "potrebi.\n\n"
            "VRATI ISKLJUČIVO validan JSON, tačno u ovom obliku, bez "
            "ikakvog dodatnog teksta pre ili posle, bez markdown ograda "
            "(```). Polje overall_sentiment mora biti tačno jedna od "
            "vrednosti: pozitivan, neutralan, negativan, mešovit.\n\n"
            f"{SENTIMENT_JSON_EXAMPLE}"
        ),
        expected_output="Čist JSON objekat (bez markdown ograda) sa poljem 'pages', tačno u zadatom formatu, sav tekst na srpskom jeziku.",
        agent=agent,
        context=[structuring_task],
    )


# ---------------------------------------------------------------------------
# orkestracija - ovo spaja agente/task-ove u jedan crew i pokrece ga
# ---------------------------------------------------------------------------

# minimalno cekanje izmedju pokusaja kad se udari u Groq TPM limit - Groq-ov
# prozor je 60 sekundi, pa kracce cekanje cesto ne prazni potrosene tokene
MIN_RETRY_WAIT_SECONDS = 62.0


def _kickoff_with_retry(crew: Crew, inputs: dict, max_retries: int = 5) -> None:
    # pokrece crew.kickoff() uz automatski retry ako udarim u Groq-ov
    # rate limit (koliko tokena po minuti) - cesto se desava na
    # besplatnom nivou kad se Faza 3 i Faza 4 pokrenu odmah jedna za
    # drugom, pre nego sto se "minutni prozor" resetuje.
    #
    # Groq u samoj poruci greske kaze tacno koliko da cekam (npr "Please
    # try again in 4.1025s") - to citam regex-om i cekam bas toliko.
    #
    # DODATNO: kad je trazeno skoro ceo budzet u jednom pozivu (videla
    # sam sluzaj "Limit 8000, Requested 5434" - jedan poziv skoro sam
    # popuni ceo minutni prozor), Groq-ov predlozeni kratki wait (npr
    # 1.44s) cesto NIJE dovoljan - prozor se jos nije stvarno ispraznio
    # do sledeceg pokusaja. Zato dodajem rastucu rezervu po pokusaju
    # (attempt * 1.5s povrh predlozenog vremena) - sto vise pokusaja
    # propadne, to duze cekam pre sledeceg, umesto da svaki put cekam
    # isto malo vreme i opet udaram u istu blokadu.
    #
    # NAKNADNA IZMENA (decembar 2026): i to se pokazalo nedovoljnim. Faza 3
    # ima DVA zadatka (strukturiranje + sentiment), a svaki trazi 4-6 hiljada
    # tokena, pa zajedno prelaze limit od 8000 u istom minutu. Kad drugi
    # zadatak padne, CrewAI ponavlja CEO crew od pocetka (prvi zadatak se
    # ponovo racuna), a cekanje od 20-30s je kraće od minutnog prozora, pa
    # je u merenju na 8 sesija vise njih potrosilo svih 5 pokusaja. Zato
    # cekam najmanje MIN_RETRY_WAIT_SECONDS (ceo minutni prozor) pre
    # sledeceg pokusaja.
    last_exception: Optional[Exception] = None

    for attempt in range(1, max_retries + 1):
        try:
            crew.kickoff(inputs=inputs)
            return
        except litellm.RateLimitError as exc:
            last_exception = exc
            wait_match = re.search(r"try again in ([\d.]+)s", str(exc))
            base_wait = float(wait_match.group(1)) if wait_match else 5.0
            wait_seconds = max(base_wait + (attempt * 1.5), MIN_RETRY_WAIT_SECONDS)
            logger.warning(
                "Groq rate limit dostignut (pokušaj %d/%d) - čekam %.1fs pre ponovnog pokušaja.",
                attempt, max_retries, wait_seconds,
            )
            time.sleep(wait_seconds)

    raise last_exception  # potrosio sve pokusaje - prosledi poslednju gresku dalje


def analyze_competitors(product_name: str, pages_payload: List[dict]) -> dict:
    if not pages_payload:
        raise ValueError("pages_payload je prazan - nema stranica za analizu.")

    llm = build_llm()

    structuring_agent = create_structuring_agent(llm)
    sentiment_agent = create_sentiment_agent(llm)

    structuring_task = build_structuring_task(structuring_agent)
    sentiment_task = build_sentiment_task(sentiment_agent, structuring_task)

    crew = Crew(
        agents=[structuring_agent, sentiment_agent],
        tasks=[structuring_task, sentiment_task],
        process=Process.sequential,
        verbose=True,
    )

    inputs = {
        "product_name": product_name,
        "pages_json": json.dumps(pages_payload, ensure_ascii=False),
    }

    logger.info("Pokrećem Crew analizu za proizvod: %s (%d stranica)", product_name, len(pages_payload))
    _kickoff_with_retry(crew, inputs)

    structured_result = _parse_agent_json(
        structuring_task.output.raw, StructuredPagesOutput, "Agent za strukturiranje"
    )
    sentiment_result = _parse_agent_json(
        sentiment_task.output.raw, SentimentPagesOutput, "Agent za sentiment"
    )

    return {
        "structured": structured_result.model_dump()["pages"],
        "sentiment": sentiment_result.model_dump()["pages"],
    }


def _parse_agent_json(raw_output: str, model_cls, agent_label: str):
    # parsira sirov tekst od agenta u Pydantic model. Posto ne koristim
    # Groq-ov prisilan tool-calling (output_pydantic), ovde rucno radim
    # ono sto bi taj mehanizam radio automatski - uz jasnu gresku ako
    # model ipak ne vrati ispravan JSON
    cleaned = _extract_json(raw_output)
    try:
        return model_cls.model_validate_json(cleaned)
    except (json.JSONDecodeError, ValidationError) as exc:
        raise RuntimeError(
            f"{agent_label} nije vratio validan JSON u očekivanom formatu.\n"
            f"Greška: {exc}\n"
            f"Sirovi odgovor modela (prvih 800 karaktera):\n{raw_output[:800]}"
        ) from exc


def save_analysis(
    session_id: str, analysis: dict, base_dir: Path = Path("data/sessions")
) -> Path:
    base_dir.mkdir(parents=True, exist_ok=True)
    filepath = base_dir / f"{session_id}__analysis.json"
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(analysis, f, ensure_ascii=False, indent=2)
    logger.info("Analiza (Faza 3) sačuvana: %s", filepath)
    return filepath


# ---------------------------------------------------------------------------
# za brzo rucno testiranje - uzima poslednju sacuvanu sesiju i analizira je
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data_model import list_sessions, load_session, to_agent_payload

    sessions = list_sessions()
    if not sessions:
        raise SystemExit("Nema sačuvanih sesija iz Faze 2.")

    latest = sessions[0]
    session = load_session(latest["session_id"])
    payload = to_agent_payload(session)

    print(f"Analiziram sesiju: {session.session_id} ({len(payload)} upotrebljivih stranica)")

    result = analyze_competitors(session.product_name, payload)
    save_analysis(session.session_id, result)

    print(json.dumps(result, ensure_ascii=False, indent=2)[:1500], "...")
