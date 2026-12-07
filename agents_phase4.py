# agents_phase4.py - FAZA 4
#
# Treci i poslednji agent - uzima izlaze Faze 3 (structured + sentiment,
# po stranici) i spaja ih u JEDAN finalni strateski izvestaj: gde
# konkurencija ima prednost, gde ima rupa (prostor za mene), i konkretne
# preporuke.
#
# Namerno koristim build_llm/_extract_json/_parse_agent_json iz
# agents_phase3.py umesto da ih prepisujem ovde - tako SSL zakrpa i
# CrewAI cache_breakpoint zakrpa vaze samo sa JEDNOG mesta.
#
# Isti "rucni JSON parsing" pristup kao Faza 3 (bez output_pydantic) -
# isti razlog, pouzdanije je na Groq-u.

import json
from pathlib import Path
from typing import List, Literal, Optional

from pydantic import BaseModel, Field
from crewai import Agent, Task, Crew, Process

from agents_phase3 import build_llm, _parse_agent_json, _kickoff_with_retry, logger


# ---------------------------------------------------------------------------
# format finalnog izvestaja (Pydantic modeli)
# ---------------------------------------------------------------------------

class CompetitorInsight(BaseModel):
    url: str = Field(description="URL konkurentske stranice na koju se odnosi ovaj unos")
    product_name: Optional[str] = Field(default=None, description="Naziv proizvoda ili null")
    price: Optional[str] = Field(default=None, description="Cena proizvoda ili null")
    key_strengths: List[str] = Field(
        default_factory=list, description="Ključne prednosti ovog konkurenta"
    )
    key_weaknesses: List[str] = Field(
        default_factory=list, description="Ključne slabosti/tačke bola kod ovog konkurenta"
    )


class StrategicRecommendation(BaseModel):
    title: str = Field(description="Kratak naslov preporuke")
    rationale: str = Field(description="Obrazloženje zašto je ova preporuka relevantna")
    priority: Literal["visok", "srednji", "nizak"] = Field(
        description="Prioritet preporuke"
    )


class FinalReport(BaseModel):
    product_name: str
    executive_summary: Optional[str] = Field(
        default=None,
        description="3-5 rečenica koje sumiraju glavne nalaze i najvažniju preporuku, ili null ako nema dovoljno podataka",
    )
    competitor_insights: List[CompetitorInsight]
    market_gaps: List[str] = Field(
        default_factory=list,
        description="Konkretne stvari koje nijedan konkurent ne radi dobro - prilika za diferencijaciju",
    )
    recommendations: List[StrategicRecommendation] = Field(default_factory=list)


REPORT_JSON_EXAMPLE = """{
  "product_name": "...",
  "executive_summary": "3-5 rečenica opšteg pregleda nalaza i glavne preporuke",
  "competitor_insights": [
    {
      "url": "https://primer.rs/proizvod",
      "product_name": "naziv ili null",
      "price": "cena ili null",
      "key_strengths": ["prednost 1", "prednost 2"],
      "key_weaknesses": ["slabost 1", "slabost 2"]
    }
  ],
  "market_gaps": ["konkretan nedostatak/prilika 1", "konkretan nedostatak/prilika 2"],
  "recommendations": [
    {"title": "kratak naslov (korak za firmu koja naručuje analizu)", "rationale": "na koji konkretan nalaz kod konkurenta se oslanja i zašto je to prilika za nas", "priority": "visok"}
  ]
}"""


# ---------------------------------------------------------------------------
# agent
# ---------------------------------------------------------------------------

def create_synthesis_agent(llm) -> Agent:
    # ovaj agent dobija spojene structured + sentiment podatke za SVE
    # analizirane stranice i vraca kompletan izvestaj - sazetak, pregled
    # po konkurentu, rupe na trzistu, preporuke sa prioritetima. Jedini
    # agent u sistemu koji "povezuje tacke" izmedju pojedinacnih nalaza
    return Agent(
        role="Strateški analitičar za sintezu izveštaja",
        goal=(
            "Sintetisati strukturirane podatke i analizu sentimenta o "
            "konkurenciji u jasan, akcion strateški izveštaj sa konkretnim "
            "preporukama za poslovnu prednost firme koja naručuje analizu "
            "(a ne analiziranih konkurenata)."
        ),
        backstory=(
            "Iskusan si konsultant za konkurentsku analizu koji piše "
            "izveštaje za menadžment kompanije. Fokusiran si na akcione "
            "uvide, ne uopštene opise - svaka preporuka mora biti "
            "konkretna i zasnovana na stvarno uočenim slabostima "
            "konkurencije, ne na generičkim marketinškim frazama."
        ),
        llm=llm,
        verbose=True,
        allow_delegation=False,
    )


# ---------------------------------------------------------------------------
# priprema ulaza - spajam Faza 3 izlaze po URL-u
# ---------------------------------------------------------------------------

def _merge_analysis(structured: List[dict], sentiment: List[dict]) -> List[dict]:
    # spaja structured i sentiment izlaze Faze 3 po URL-u u jedan zapis
    # po stranici - agentu je lakse da radi sa jednim spojenim JSON-om
    # nego da sam uparuje dva odvojena
    #
    # prenosim i matches_product polje (default True ako ga agent za
    # strukturiranje iz nekog razloga ne vrati) - koristi ga
    # _partition_by_relevance() dole da izbaci stranice koje NE opisuju
    # trazeni proizvod
    sentiment_by_url = {p["url"]: p for p in sentiment}
    merged = []
    for s in structured:
        sent = sentiment_by_url.get(s["url"], {})
        merged.append({
            "url": s["url"],
            "matches_product": s.get("matches_product", True),
            "product_name": s.get("product_or_service_name"),
            "price": s.get("confirmed_price"),
            "key_features": s.get("key_features", []),
            "summary": s.get("summary"),
            "overall_sentiment": sent.get("overall_sentiment"),
            "strengths": sent.get("strengths", []),
            "pain_points": sent.get("pain_points", []),
        })
    return merged


def _partition_by_relevance(merged: List[dict]) -> tuple[List[dict], List[dict]]:
    # deli spojene podatke na (relevantne, isključene) na osnovu
    # matches_product polja koje postavlja agent za strukturiranje
    #
    # zasto mi ovo treba: bez ove provere, ako slucajno dodam URL koji
    # vodi na potpuno drugaciji proizvod (npr trazim 'Slusalice' a jedan
    # link vodi na toster), agent za sintezu bi taj toster tretirao kao
    # pravog konkurenta - njegova cena/karakteristike bi zagadile
    # competitor_insights, market_gaps i recommendations. Ovako ih
    # izbacim PRE nego sto uopste stignu do agenta za sintezu, pa
    # izvestaj ostaje cist i fokusiran samo na stvarne konkurente
    relevant = [p for p in merged if p.get("matches_product", True)]
    excluded = [
        {
            "url": p["url"],
            "detected_product": p.get("product_name") or "(nepoznato)",
        }
        for p in merged
        if not p.get("matches_product", True)
    ]
    return relevant, excluded


# ---------------------------------------------------------------------------
# task - ovde definisem tacno sta agent za sintezu treba da uradi
# ---------------------------------------------------------------------------

def build_synthesis_task(agent: Agent) -> Task:
    return Task(
        description=(
            "Analiziraš konkurenciju za proizvod '{product_name}'. Ovo su "
            "podaci prikupljeni i analizirani za svaku konkurentsku "
            "stranicu (strukturirani podaci spojeni sa sentiment "
            "analizom), u JSON formatu:\n\n{merged_json}\n\n"
            "Na osnovu OVIH podataka, napiši strateški izveštaj koji "
            "sadrži:\n"
            "1. Kratak izvršni sažetak (executive_summary) - 3-5 rečenica "
            "koje sumiraju glavne nalaze i najvažniju preporuku.\n"
            "2. Pregled svake konkurentske stranice (competitor_insights) "
            "- prenesi naziv, cenu, prednosti i slabosti.\n"
            "3. Identifikovane 'rupe na tržištu' (market_gaps) - konkretne "
            "stvari koje NIJEDAN konkurent ne radi dobro, a predstavljaju "
            "priliku za diferencijaciju. Formuliši ih kao ono što analizirane "
            "stranice NE NAVODE ili ne ističu (npr. 'Stranica ne navodi "
            "informacije o garanciji'), a NE kao tvrdnju da konkurentski "
            "proizvod to nema (npr. NE 'Konkurent nema garanciju'), jer "
            "izostanak na jednoj stranici ne dokazuje da proizvod to nema.\n"
            "4. Konkretne preporuke (recommendations) za KOMPANIJU KOJA "
            "NARUČUJE OVU ANALIZU - to je firma koja želi da se izdvoji u "
            "odnosu na analizirane konkurente. Svaka preporuka ima naslov, "
            "obrazloženje i prioritet (visok/srednji/nizak).\n\n"
            "PRAVILA ZA PREPORUKE (obavezna):\n"
            "- Preporuke se odnose ISKLJUČIVO na firmu koja naručuje analizu, "
            "NIKADA na analizirane konkurente. NE piši šta bi konkurent "
            "trebalo da popravi, doda, objavi ili promeni na svojoj stranici "
            "ili u svojoj ponudi. Slabost konkurenta je PRILIKA za firmu "
            "koja naručuje analizu, a ne zadatak za konkurenta.\n"
            "- Ne znaš šta firma koja naručuje analizu već nudi. Zato "
            "preporuke formuliši uslovno i usmereno na isticanje i "
            "komunikaciju (npr. 'Ako vaš proizvod ima X, istaknite to jer...'), "
            "a ne kao naređenje da se proizvod menja.\n"
            "- Predlaži ISKLJUČIVO isticanje, komunikaciju i pozicioniranje "
            "onoga što firma možda već ima. NE predlaži uvođenje novih "
            "funkcija, tehničkih karakteristika ili izmene samog proizvoda "
            "(npr. NE 'dodajte žičanu konekciju', NE 'uvedite hi-res "
            "kodeke'). Ne tvrdi da firma ima nešto što ne znaš - uvek "
            "koristi uslov 'ako vaš proizvod ima...'.\n"
            "- U polju rationale OBAVEZNO navedi na koji konkretan nalaz iz "
            "datih podataka se preporuka oslanja (konkretna slabost, tačka "
            "bola ili rupa na tržištu, uz naznaku na kojoj stranici ili kod "
            "kog konkurenta je uočena). Preporuka bez uporišta u podacima "
            "ne sme da se pojavi.\n"
            "- Ako podaci ne sadrže dovoljno nalaza za konkretnu preporuku, "
            "napiši manje preporuka umesto generičkih saveta.\n\n"
            "Koristi ISKLJUČIVO informacije iz datih podataka - ne "
            "izmišljaj detalje o proizvodima ili tržištu koji nisu tu. "
            "Ako podaci za neku stranicu ne sadrže dovoljno informacija "
            "(npr. kategorijska stranica bez konkretnog proizvoda), to "
            "navedi kao takvo umesto da izmišljaš detalje.\n\n"
            "VAŽNO: Sav tekst u odgovoru MORA biti na srpskom jeziku, čak "
            "i ako ulazni podaci sadrže tekst na engleskom ili mešovitom "
            "jeziku - prevedi po potrebi.\n\n"
            "VRATI ISKLJUČIVO validan JSON, tačno u ovom obliku, bez "
            "ikakvog dodatnog teksta pre ili posle, bez markdown ograda "
            "(```):\n\n"
            f"{REPORT_JSON_EXAMPLE}"
        ),
        expected_output=(
            "Čist JSON objekat (bez markdown ograda) sa finalnim "
            "strateškim izveštajem, tačno u zadatom formatu, sav tekst na "
            "srpskom jeziku."
        ),
        agent=agent,
    )


# ---------------------------------------------------------------------------
# orkestracija
# ---------------------------------------------------------------------------

def generate_report(product_name: str, analysis: dict) -> dict:
    # pokrece agenta za sintezu nad izlazom Faze 3.
    #
    # vraca finalni izvestaj (FinalReport.model_dump()) PLUS jos jedan
    # kljuc "excluded_irrelevant_pages" (lista {"url", "detected_product"})
    # - stranice koje je agent za strukturiranje oznacio kao nepovezane
    # sa trazenim proizvodom i koje NISU usle u sintezu. GUI ovo koristi
    # da pokaze korisniku zasto neka stranica nije uracunata, isto kao
    # sto prikazuje i preskocene stranice iz Faze 2.
    #
    # baca ValueError ako NIJEDNA stranica nije relevantna (npr uneo sam
    # samo pogresne URL-ove) - tad nema sta da se sintetise
    merged = _merge_analysis(analysis["structured"], analysis["sentiment"])
    if not merged:
        raise ValueError("Analiza je prazna - nema podataka za sintezu izveštaja.")

    relevant, excluded = _partition_by_relevance(merged)
    if excluded:
        logger.warning(
            "Faza 4: %d stranica isključeno iz sinteze (ne odgovaraju proizvodu '%s'): %s",
            len(excluded), product_name, [p["url"] for p in excluded],
        )
    if not relevant:
        raise ValueError(
            f"Nijedna od {len(merged)} stranica ne opisuje traženi proizvod "
            f"'{product_name}' - proveri da li su uneti URL-ovi tačni."
        )

    llm = build_llm()
    agent = create_synthesis_agent(llm)
    task = build_synthesis_task(agent)

    crew = Crew(agents=[agent], tasks=[task], process=Process.sequential, verbose=True)

    inputs = {
        "product_name": product_name,
        "merged_json": json.dumps(relevant, ensure_ascii=False),
    }

    logger.info(
        "Pokrećem sintezu izveštaja za proizvod: %s (%d relevantnih stranica)",
        product_name, len(relevant),
    )
    _kickoff_with_retry(crew, inputs)

    report = _parse_agent_json(task.output.raw, FinalReport, "Agent za sintezu izveštaja")
    result = report.model_dump()
    result["excluded_irrelevant_pages"] = excluded
    return result


def save_report(
    session_id: str, report: dict, base_dir: Path = Path("data/sessions")
) -> Path:
    # cuva finalni izvestaj kao data/sessions/<session_id>__report.json
    base_dir.mkdir(parents=True, exist_ok=True)
    filepath = base_dir / f"{session_id}__report.json"
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    logger.info("Finalni izveštaj (Faza 4) sačuvan: %s", filepath)
    return filepath


# ---------------------------------------------------------------------------
# za brzo rucno testiranje - uzima poslednju sesiju i njenu sacuvanu
# analizu (mora prvo agents_phase3.py da se pokrene nad njom)
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    from data_model import list_sessions, load_session

    sessions = list_sessions()
    if not sessions:
        raise SystemExit("Nema sačuvanih sesija iz Faze 2.")

    latest = sessions[0]
    session = load_session(latest["session_id"])

    analysis_path = Path("data/sessions") / f"{session.session_id}__analysis.json"
    if not analysis_path.exists():
        raise SystemExit(
            f"Nema sačuvane analize (Faza 3) za sesiju {session.session_id}. "
            "Prvo pokreni agents_phase3.py nad ovom sesijom."
        )

    with open(analysis_path, "r", encoding="utf-8") as f:
        analysis = json.load(f)

    print(f"Generišem izveštaj za sesiju: {session.session_id}")
    report = generate_report(session.product_name, analysis)
    save_report(session.session_id, report)

    print(json.dumps(report, ensure_ascii=False, indent=2))
