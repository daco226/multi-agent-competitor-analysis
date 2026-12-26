# streamlit_app.py - FAZA 6
#
# GUI za ceo sistem. Jedina stvar iz poslovne logike koju ovaj fajl
# zove je run_research() iz pipeline.py - GUI ne zna nista o tome
# kako scraper/data_model/agents_phase3/agents_phase4 rade ispod.

# Pokreni sa: streamlit run streamlit_app.py

import json
from html import escape as _esc
from pathlib import Path

import streamlit as st

from data_model import list_sessions, load_session
from export_docx import build_docx, item_from_result, item_from_saved, suggested_filename

# performanse - VAZNO: run_research (iz pipeline.py) namerno NE uvozim
# ovde gore. Taj lanac uvoza (pipeline -> agents_phase3/4 -> crewai) je
# jako "tezak" - crewai sa svim svojim zavisnostima (litellm i sl.) ume
# da se uvozi nekoliko sekundi. Kad bih ga uvozio ovde, korisnik bi
# cekao taj trosak SVAKI PUT kad pokrene app, pre nego sto uopste vidi
# pocetnu stranicu. Zato ga uvozim tek unutar main(), bas u trenutku
# kad se pritisne dugme "Pokreni istraživanje" (vidi dole) - tamo se taj
# trosak izgubi u vec ocekivanih 30-90 sekundi za pravu AI analizu.

# ---------------------------------------------------------------------------
# boje, fontovi i sl. - drzim sve na jednom mestu da lakse menjam
# ---------------------------------------------------------------------------

BG_BASE = "#11141A"
BG_PANEL = "#1A1F29"
BORDER = "#2A303D"
TEXT_PRIMARY = "#EDEFF3"
TEXT_MUTED = "#8891A3"

ACCENT_SIGNAL = "#E8A33D"    # akcija, visok prioritet
ACCENT_POSITIVE = "#3FB8AF"  # pozitivan sentiment, prednosti
ACCENT_NEGATIVE = "#E0575B"  # negativan sentiment, slabosti
ACCENT_BLUE = "#6E8FB0"      # neutralan sentiment, srednji prioritet
ACCENT_NEUTRAL = "#5B6472"   # nizak prioritet, muted markeri

SENTIMENT_COLOR = {
    "pozitivan": ACCENT_POSITIVE,
    "neutralan": ACCENT_BLUE,
    "negativan": ACCENT_NEGATIVE,
    "mešovit": ACCENT_SIGNAL,
}
SENTIMENT_TEXT = {
    "pozitivan": "pozitivan utisak",
    "neutralan": "neutralan utisak",
    "negativan": "negativan utisak",
    "mešovit": "mešoviti utisci",
}

PRIORITY_COLOR = {"visok": ACCENT_SIGNAL, "srednji": ACCENT_BLUE, "nizak": ACCENT_NEUTRAL}
PRIORITY_TEXT = {"visok": "Visok prioritet", "srednji": "Srednji prioritet", "nizak": "Nizak prioritet"}
PRIORITY_ORDER = {"visok": 0, "srednji": 1, "nizak": 2}

SESSIONS_DIR = Path("data/sessions")



# CSS - ubacujem direktno u stranicu preko st.markdown


def inject_css() -> None:
    st.markdown(
        f"""
        <style>
        @import url('https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@500;600;700&family=Inter:wght@400;500;600&display=swap');

        html, body, .stApp {{
            background:
                radial-gradient(circle at 12% -8%, rgba(232, 163, 61, 0.10), transparent 42%),
                radial-gradient(circle at 88% 6%, rgba(63, 184, 175, 0.08), transparent 38%),
                radial-gradient(circle at 50% 100%, rgba(232, 163, 61, 0.04), transparent 45%),
                {BG_BASE};
            background-attachment: fixed;
            color: {TEXT_PRIMARY};
            font-family: 'Inter', sans-serif;
        }}

        .block-container {{
            max-width: 900px;
            padding-top: 3rem;
            padding-bottom: 4rem;
        }}

        h1, h2, h3, .hero-title {{
            font-family: 'Space Grotesk', sans-serif;
            font-weight: 600;
            color: {TEXT_PRIMARY};
            letter-spacing: -0.01em;
        }}

        /* hero sekcija na vrhu */
        .hero {{
            padding: 2.5rem 2rem;
            margin-bottom: 2rem;
            border: 1px solid {BORDER};
            border-radius: 6px;
            background:
                radial-gradient(circle at 1px 1px, {BORDER} 1px, transparent 0) 0 0 / 22px 22px,
                {BG_PANEL};
        }}
        .hero-title {{
            font-size: 2.6rem;
            line-height: 1.1;
            margin: 0;
            color: {TEXT_PRIMARY};
            display: inline-block;
        }}
        .hero-sub {{
            font-size: 1rem;
            color: {TEXT_MUTED};
            max-width: 62ch;
            line-height: 1.55;
            margin: 0;
        }}
        .hero-title-row {{
            display: flex;
            align-items: center;
            gap: 0.9rem;
            margin-bottom: 0.8rem;
        }}
        .hero-badge {{
            display: inline-flex;
            align-items: center;
            justify-content: center;
            width: 44px;
            height: 44px;
            flex-shrink: 0;
            border-radius: 10px;
            background: linear-gradient(135deg, rgba(232,163,61,0.18), rgba(63,184,175,0.12));
            border: 1px solid rgba(232,163,61,0.35);
            color: {ACCENT_SIGNAL};
            font-size: 1.3rem;
        }}

        /* "kako radi". 3 koraka vidljivo odmah bez interakcije */
        .steps-row {{
            display: flex;
            flex-wrap: wrap;
            gap: 1.5rem;
            margin: 0 0 2.2rem 0;
        }}
        .step-item {{
            flex: 1 1 220px;
            display: flex;
            gap: 0.9rem;
            align-items: flex-start;
        }}
        .step-num {{
            flex-shrink: 0;
            width: 32px;
            height: 32px;
            border-radius: 50%;
            background: rgba(232, 163, 61, 0.12);
            border: 1px solid rgba(232, 163, 61, 0.4);
            color: {ACCENT_SIGNAL};
            display: flex;
            align-items: center;
            justify-content: center;
            font-family: 'Space Grotesk', sans-serif;
            font-weight: 600;
            font-size: 0.95rem;
        }}
        .step-title {{
            font-family: 'Space Grotesk', sans-serif;
            font-weight: 600;
            font-size: 0.92rem;
            margin-bottom: 0.15rem;
        }}
        .step-desc {{
            font-size: 0.8rem;
            color: {TEXT_MUTED};
            line-height: 1.4;
        }}

        /* forma za unos */
        [data-testid="stForm"] {{
            border: 1px solid {BORDER};
            border-radius: 6px;
            padding: 1.5rem 1.75rem 0.5rem 1.75rem;
            background: {BG_PANEL};
        }}
        label, .stTextInput label, .stTextArea label {{
            font-family: 'Inter', sans-serif !important;
            font-weight: 500 !important;
            color: {TEXT_PRIMARY} !important;
            font-size: 0.92rem !important;
        }}
        .stTextInput input, .stTextArea textarea {{
            background-color: {BG_BASE} !important;
            color: {TEXT_PRIMARY} !important;
            border: 1px solid {BORDER} !important;
            border-radius: 4px !important;
            font-family: 'Inter', sans-serif !important;
        }}
        .stTextInput input:focus, .stTextArea textarea:focus {{
            border-color: {ACCENT_SIGNAL} !important;
            box-shadow: none !important;
        }}
        [data-testid="stFormSubmitButton"] button {{
            background-color: {ACCENT_SIGNAL} !important;
            color: {BG_BASE} !important;
            border: none !important;
            border-radius: 4px !important;
            font-weight: 600 !important;
            padding: 0.5rem 1.4rem !important;
        }}
        [data-testid="stFormSubmitButton"] button:hover {{
            background-color: #f0b158 !important;
        }}
        [data-testid="stFormSubmitButton"] button p {{
            color: {BG_BASE} !important;
        }}

        /* sidebar (istorija) */
        [data-testid="stSidebar"] {{
            background-color: {BG_PANEL};
            border-right: 1px solid {BORDER};
        }}
        [data-testid="stSidebar"] h2 {{
            font-size: 1.05rem;
        }}
        [data-testid="stSidebar"] .stButton button {{
            background: transparent !important;
            border: none !important;
            color: {TEXT_MUTED} !important;
            text-align: left !important;
            font-size: 0.88rem !important;
            padding: 0.4rem 0.2rem !important;
            border-bottom: 1px solid {BORDER} !important;
            border-radius: 0 !important;
        }}
        [data-testid="stSidebar"] .stButton button:hover {{
            color: {ACCENT_SIGNAL} !important;
        }}

        /* success/warning/error/info boxovi */
        [data-testid="stAlert"] {{
            background-color: {BG_PANEL} !important;
            border: 1px solid {BORDER} !important;
            border-radius: 4px !important;
        }}

        /* expander (klik-da-otvoris sekcije) */
        [data-testid="stExpander"] {{
            border: 1px solid {BORDER} !important;
            border-radius: 4px !important;
            background-color: {BG_PANEL} !important;
            margin-bottom: 0.6rem;
        }}
        [data-testid="stExpander"] summary {{
            font-family: 'Space Grotesk', sans-serif !important;
            font-weight: 500 !important;
        }}

        /* naslovi sekcija (Izvrsni sazetak, Preporuke...) */
        .section-label {{
            font-family: 'Space Grotesk', sans-serif;
            font-size: 0.78rem;
            font-weight: 600;
            color: {TEXT_MUTED};
            border-bottom: 1px solid {BORDER};
            padding-bottom: 0.4rem;
            margin: 2rem 0 1rem 0;
        }}

        /* panel za izvrsni sazetak - amber ivica levo */
        .signal-panel {{
            border-left: 3px solid {ACCENT_SIGNAL};
            background: {BG_PANEL};
            padding: 1.1rem 1.3rem;
            border-radius: 0 4px 4px 0;
            line-height: 1.6;
            font-size: 0.98rem;
        }}

        /* red sa brojkama (koliko stranica, koliko preporuka) */
        .metric-row {{
            display: flex;
            gap: 2.5rem;
            padding: 1rem 0 1.4rem 0;
            border-bottom: 1px solid {BORDER};
            margin-bottom: 1.4rem;
        }}
        .metric-item .metric-value {{
            font-family: 'Space Grotesk', sans-serif;
            font-size: 1.8rem;
            font-weight: 600;
            color: {TEXT_PRIMARY};
            font-variant-numeric: tabular-nums;
        }}
        .metric-item .metric-label {{
            font-size: 0.82rem;
            color: {TEXT_MUTED};
            margin-top: 0.1rem;
        }}

        /* liste sa obojenom tackicom (prednosti/slabosti/rupe) */
        .dot-list {{
            list-style: none;
            padding-left: 0;
            margin: 0.2rem 0 0.9rem 0;
        }}
        .dot-list li {{
            position: relative;
            padding-left: 1.15rem;
            margin-bottom: 0.4rem;
            font-size: 0.92rem;
            line-height: 1.5;
            color: {TEXT_PRIMARY};
        }}
        .dot-list li::before {{
            content: '';
            position: absolute;
            left: 0;
            top: 0.5em;
            width: 6px;
            height: 6px;
            border-radius: 50%;
            background: var(--dot-color, {TEXT_MUTED});
        }}

        /* red za jednu preporuku */
        .rec-row {{
            border-left: 3px solid var(--rec-color, {ACCENT_NEUTRAL});
            background: {BG_PANEL};
            padding: 0.85rem 1.1rem;
            border-radius: 0 4px 4px 0;
            margin-bottom: 0.7rem;
        }}
        .rec-title {{
            font-family: 'Space Grotesk', sans-serif;
            font-weight: 600;
            font-size: 0.98rem;
            margin-bottom: 0.25rem;
        }}
        .rec-rationale {{
            color: {TEXT_MUTED};
            font-size: 0.88rem;
            line-height: 1.5;
            margin-bottom: 0.4rem;
        }}

        .sentiment-dot {{
            width: 8px;
            height: 8px;
            border-radius: 50%;
            display: inline-block;
        }}

        .caption-muted {{
            color: {TEXT_MUTED};
            font-size: 0.82rem;
        }}

        /* ============================================================
           SUPTILNA VIZUELNA POJACANJA (nakndano sam dodao)
           - sve motion je hover-triggered (reaguje samo na stvarnu
             interakciju korisnika)
        */

        /* tanka gradijent traka na vrhu stranice  */
        .stApp::before {{
            content: '';
            position: fixed;
            top: 0; left: 0; right: 0;
            height: 3px;
            background: linear-gradient(90deg, {ACCENT_SIGNAL}, {ACCENT_POSITIVE} 50%, {ACCENT_SIGNAL});
            z-index: 1000;
        }}

        /* suptilan topao sjaj oko hero panela (staticki, ne animiran) */
        .hero {{
            box-shadow: 0 10px 30px -14px rgba(232, 163, 61, 0.18);
        }}

        /* interaktivni elementi - glatka tranzicija SAMO na njima, ne globalno */
        [data-testid="stFormSubmitButton"] button,
        .stTextInput input, .stTextArea textarea,
        [data-testid="stExpander"], [data-testid="stExpander"] summary,
        [data-testid="stSidebar"] .stButton button,
        .rec-row {{
            transition: box-shadow 0.2s ease, transform 0.15s ease, border-color 0.2s ease;
        }}

        /* dugme - lift + sjaj na hover (pojacava vec postojecu promenu boje) */
        [data-testid="stFormSubmitButton"] button:hover {{
            box-shadow: 0 6px 18px -6px rgba(232, 163, 61, 0.5);
            transform: translateY(-1px);
        }}

        /* fokus na poljima za unos - blag sjaj uz vec postojecu amber ivicu */
        .stTextInput input:focus, .stTextArea textarea:focus {{
            box-shadow: 0 0 0 3px rgba(232, 163, 61, 0.15) !important;
        }}

        /* expander - ivica se blago istice pri prelasku misem */
        [data-testid="stExpander"]:hover {{
            border-color: {ACCENT_SIGNAL} !important;
        }}

        /* red preporuke - blag pomeraj udesno pri prelasku misem */
        .rec-row:hover {{
            transform: translateX(3px);
            border-left-width: 4px;
        }}

        /* brojevi u metric-row - vrlo blag  sjaj radi vece vaznosti */
        .metric-item .metric-value {{
            text-shadow: 0 0 26px rgba(232, 163, 61, 0.18);
        }}

        /* istorija u sidebar-u - leva ivica se pojavljuje pri prelasku misem */
        [data-testid="stSidebar"] .stButton button {{
            border-left: 2px solid transparent !important;
            padding-left: 0.6rem !important;
        }}
        [data-testid="stSidebar"] .stButton button:hover {{
            border-left: 2px solid {ACCENT_SIGNAL} !important;
            padding-left: 0.8rem !important;
            background: rgba(232, 163, 61, 0.06) !important;
        }}

        /* ============================================================
           DRUGI KRUG POLIRANJA*/

       
        ::-webkit-scrollbar {{
            width: 10px;
            height: 10px;
        }}
        ::-webkit-scrollbar-track {{
            background: {BG_BASE};
        }}
        ::-webkit-scrollbar-thumb {{
            background: {BORDER};
            border-radius: 6px;
            border: 2px solid {BG_BASE};
        }}
        ::-webkit-scrollbar-thumb:hover {{
            background: {ACCENT_NEUTRAL};
        }}

        /* Streamlit spinner - usklađen sa paletom umesto podrazumevane crvene */
        [data-testid="stSpinner"] > div {{
            border-top-color: {ACCENT_SIGNAL} !important;
        }}
        [data-testid="stSpinner"] p {{
            color: {TEXT_MUTED} !important;
            font-size: 0.9rem !important;
        }}

        /* prioritet preporuke - "pill" oznaka umesto samo obojenog teksta */
        .rec-priority-pill {{
            display: inline-block;
            font-size: 0.74rem;
            font-weight: 600;
            color: var(--rec-color, {ACCENT_NEUTRAL});
            background: color-mix(in srgb, var(--rec-color, {ACCENT_NEUTRAL}) 14%, transparent);
            border: 1px solid color-mix(in srgb, var(--rec-color, {ACCENT_NEUTRAL}) 35%, transparent);
            padding: 0.15rem 0.6rem;
            border-radius: 999px;
        }}

        /* sentiment - "pill" tretman, dosledan sa prioritetima preporuka */
        .sentiment-pill {{
            display: inline-flex;
            align-items: center;
            gap: 0.4rem;
            font-size: 0.78rem;
            font-weight: 600;
            padding: 0.2rem 0.65rem 0.2rem 0.5rem;
            border-radius: 999px;
            margin-bottom: 0.7rem;
        }}

        /* glavni expander-i (Pregled konkurencije / Detaljna analiza) - blaga
           "dubina" pri prelasku misem, ne samo promena boje ivice */
        [data-testid="stExpander"] {{
            box-shadow: 0 1px 2px rgba(0,0,0,0.15);
        }}
        [data-testid="stExpander"]:hover {{
            box-shadow: 0 8px 20px -8px rgba(0,0,0,0.35), 0 0 0 1px {ACCENT_SIGNAL}33;
            transform: translateY(-1px);
        }}

        /* otvoren expander - tanka amber traka uz levu ivicu, da se jasno
           razlikuje od zatvorenih dok korisnik skroluje kroz listu */
        [data-testid="stExpander"] details[open] {{
            border-left: 2px solid {ACCENT_SIGNAL};
        }}

        /* section-label - mali obojeni kvadratic ispred teksta za vise "editorial" ton */
        .section-label {{
            display: flex;
            align-items: center;
            gap: 0.5rem;
        }}
        .section-label::before {{
            content: '';
            display: inline-block;
            width: 6px;
            height: 6px;
            background: {ACCENT_SIGNAL};
            flex-shrink: 0;
        }}

        /* suptilan gornji sjaj na formi - "staklast" utisak bez pretpostavljanja podrske za backdrop-filter */
        [data-testid="stForm"] {{
            box-shadow: 0 1px 0 rgba(255,255,255,0.03) inset, 0 20px 40px -24px rgba(0,0,0,0.4);
        }}
        </style>
        """,
        unsafe_allow_html=True,
    )



# mali helperi koji prave HTML komadice za dot-liste/preporuke/sentiment


def dot_list_html(items: list, color: str) -> str:
    if not items:
        return '<p class="caption-muted">Nema podataka.</p>'
    lis = "".join(f"<li>{_esc(str(item))}</li>" for item in items)
    return f'<ul class="dot-list" style="--dot-color:{color}">{lis}</ul>'


def recommendation_html(rec: dict) -> str:
    color = PRIORITY_COLOR.get(rec.get("priority"), ACCENT_NEUTRAL)
    priority_text = PRIORITY_TEXT.get(rec.get("priority"), rec.get("priority", ""))
    title = _esc(str(rec.get("title", "")))
    rationale = _esc(str(rec.get("rationale", "")))
    return f"""
    <div class="rec-row" style="--rec-color:{color}">
        <div class="rec-title">{title}</div>
        <div class="rec-rationale">{rationale}</div>
        <div class="rec-priority-pill" style="--rec-color:{color}">{priority_text}</div>
    </div>
    """


def sentiment_line_html(sentiment: str) -> str:
    color = SENTIMENT_COLOR.get(sentiment, ACCENT_NEUTRAL)
    text = _esc(SENTIMENT_TEXT.get(sentiment, sentiment or ""))
    return (
        f'<div class="sentiment-pill" '
        f'style="background:color-mix(in srgb, {color} 14%, transparent); '
        f'border:1px solid color-mix(in srgb, {color} 35%, transparent); color:{color}">'
        f'<span class="sentiment-dot" style="background:{color}"></span>{text}</div>'
    )



# funkcije koje stvarno crtaju delove stranice


def render_hero() -> None:
    st.markdown(
        """
        <div class="hero">
            <div class="hero-title-row">
                <div class="hero-badge">◆</div>
                <div class="hero-title">Analiza konkurencije</div>
            </div>
            <p class="hero-sub">
                Unesi proizvod i do tri linka konkurenata — sistem čita
                stranice, meri utiske kupaca i generiše strateški izveštaj
                sa konkretnim preporukama.
            </p>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_how_it_works() -> None:
    # potpuno statičan sadržaj (nema AI-generisanog teksta) - prikazuje se
    # ODMAH pri učitavanju stranice, bez potrebe za interakcijom korisnika,
    # za razliku od hover-efekata koji se ne primete dok se ne pomeri miš
    st.markdown(
        """
        <div class="steps-row">
            <div class="step-item">
                <div class="step-num">1</div>
                <div class="step-text">
                    <div class="step-title">Unesi proizvod i linkove</div>
                    <div class="step-desc">Naziv proizvoda i do tri veze ka konkurentima.</div>
                </div>
            </div>
            <div class="step-item">
                <div class="step-num">2</div>
                <div class="step-text">
                    <div class="step-title">Agenti analiziraju</div>
                    <div class="step-desc">Čitaju stranice, mere sentiment, izdvajaju cene.</div>
                </div>
            </div>
            <div class="step-item">
                <div class="step-num">3</div>
                <div class="step-text">
                    <div class="step-title">Dobijaš izveštaj</div>
                    <div class="step-desc">Konkretne preporuke, rangirane po prioritetu.</div>
                </div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_metrics(usable: int, total: int, recommendations_count: int) -> None:
    st.markdown(
        f"""
        <div class="metric-row">
            <div class="metric-item">
                <div class="metric-value">{usable}/{total}</div>
                <div class="metric-label">stranica iskorišćeno</div>
            </div>
            <div class="metric-item">
                <div class="metric-value">{recommendations_count}</div>
                <div class="metric-label">strateških preporuka</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_report(report: dict) -> None:
    st.markdown('<div class="section-label">Izvršni sažetak</div>', unsafe_allow_html=True)
    exec_summary = _esc(report.get("executive_summary") or "Nema dovoljno podataka za izvršni sažetak.")
    st.markdown(f'<div class="signal-panel">{exec_summary}</div>', unsafe_allow_html=True)

    st.markdown('<div class="section-label">Pregled konkurencije</div>', unsafe_allow_html=True)
    for insight in report.get("competitor_insights", []):
        title = insight.get("product_name") or "Nepoznat proizvod (kategorijska stranica)"
        price = insight.get("price")
        label = f"{title} ({price})" if price else title
        with st.expander(label):
            st.caption(insight["url"])
            col1, col2 = st.columns(2)
            with col1:
                st.markdown("**Prednosti**")
                st.markdown(dot_list_html(insight.get("key_strengths", []), ACCENT_POSITIVE), unsafe_allow_html=True)
            with col2:
                st.markdown("**Slabosti**")
                st.markdown(dot_list_html(insight.get("key_weaknesses", []), ACCENT_NEGATIVE), unsafe_allow_html=True)

    if report.get("market_gaps"):
        st.markdown('<div class="section-label">Rupe na tržištu</div>', unsafe_allow_html=True)
        st.markdown(dot_list_html(report["market_gaps"], ACCENT_SIGNAL), unsafe_allow_html=True)

    if report.get("recommendations"):
        st.markdown('<div class="section-label">Strateške preporuke</div>', unsafe_allow_html=True)
        recs = sorted(report["recommendations"], key=lambda r: PRIORITY_ORDER.get(r.get("priority"), 99))
        st.markdown("".join(recommendation_html(r) for r in recs), unsafe_allow_html=True)


def render_analysis_details(analysis: dict) -> None:
    st.markdown('<div class="section-label">Detaljna analiza po stranici</div>', unsafe_allow_html=True)
    structured_by_url = {p["url"]: p for p in analysis.get("structured", [])}
    for sent in analysis.get("sentiment", []):
        url = sent["url"]
        struct = structured_by_url.get(url, {})
        title = struct.get("product_or_service_name") or url
        with st.expander(title):
            st.markdown(sentiment_line_html(sent.get("overall_sentiment")), unsafe_allow_html=True)
            if struct.get("summary"):
                st.markdown(struct["summary"])
            if struct.get("confirmed_price"):
                st.caption(f"Cena: {struct['confirmed_price']}")
            if struct.get("key_features"):
                st.markdown("**Karakteristike**")
                st.markdown(dot_list_html(struct["key_features"], ACCENT_BLUE), unsafe_allow_html=True)

            col1, col2 = st.columns(2)
            with col1:
                st.markdown("**Prednosti**")
                st.markdown(dot_list_html(sent.get("strengths", []), ACCENT_POSITIVE), unsafe_allow_html=True)
            with col2:
                st.markdown("**Tačke bola**")
                st.markdown(dot_list_html(sent.get("pain_points", []), ACCENT_NEGATIVE), unsafe_allow_html=True)

            if sent.get("sentiment_summary"):
                st.caption(sent["sentiment_summary"])


def render_skipped_pages(skipped_pages: list) -> None:
    if not skipped_pages:
        return
    with st.expander(f"{len(skipped_pages)} stranica preskočeno"):
        st.markdown(
            dot_list_html([f"{sp['url']} — {sp['reason']}" for sp in skipped_pages], ACCENT_NEUTRAL),
            unsafe_allow_html=True,
        )


def render_excluded_pages(excluded_pages: list) -> None:
    # ovo prikazuje stranice koje SU imale dovoljno teksta, ali ih je
    # agent za strukturiranje prepoznao da NE opisuju trazeni proizvod
    # (npr slucajno zalepljen link necega sasvim drugog) - namerno NISU
    # usle u izvestaj (Faza 4), da ga ne bi zagadile
    if not excluded_pages:
        return
    with st.expander(f"{len(excluded_pages)} stranica isključeno (ne odgovara traženom proizvodu)"):
        st.markdown(
            dot_list_html(
                [f"{ep['url']} — prepoznato kao: {ep['detected_product']}" for ep in excluded_pages],
                ACCENT_NEGATIVE,
            ),
            unsafe_allow_html=True,
        )


def render_export_button(items: list, key: str, label: str = "Izvezi u Word (.docx)") -> None:
    # pravi .docx u memoriji i nudi ga kao preuzimanje - sav posao radi
    # export_docx.py, ovde je samo dugme
    st.download_button(
        label,
        data=build_docx(items),
        file_name=suggested_filename(items),
        mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        key=key,
    )


def load_saved_report_and_analysis(session_id: str):
    report, analysis = None, None
    report_path = SESSIONS_DIR / f"{session_id}__report.json"
    analysis_path = SESSIONS_DIR / f"{session_id}__analysis.json"
    if report_path.exists():
        with open(report_path, "r", encoding="utf-8") as f:
            report = json.load(f)
    if analysis_path.exists():
        with open(analysis_path, "r", encoding="utf-8") as f:
            analysis = json.load(f)
    return report, analysis



# glavna funkcija - ovo Streamlit pokrece


def main() -> None:
    st.set_page_config(
        page_title="Analiza konkurencije",
        page_icon="◆",
        layout="centered",
    )
    inject_css()
    render_hero()
    render_how_it_works()

    with st.sidebar:
        st.markdown("## Istorija istraživanja")
        sessions = list_sessions()
        if not sessions:
            st.markdown('<p class="caption-muted">Još uvek nema sačuvanih istraživanja.</p>', unsafe_allow_html=True)
        else:
            for s in sessions[:15]:
                label = f"{s['product_name']}  ·  {s['usable_pages_count']}/{s['total_urls']}"
                if st.button(label, key=f"hist_{s['session_id']}", use_container_width=True):
                    st.session_state["view_session_id"] = s["session_id"]
                    st.session_state.pop("last_result", None)

            # zbirni izvoz: vise vec sacuvanih istrazivanja u JEDAN Word dokument
            with st.expander("Izvoz više istraživanja u Word"):
                options = {
                    f"{s['product_name']} · {s['created_at'][:16].replace('T', ' ')}": s["session_id"]
                    for s in sessions[:30]
                }
                chosen = st.multiselect("Izaberi istraživanja", list(options))
                if chosen:
                    try:
                        items = [item_from_saved(options[c]) for c in chosen]
                        render_export_button(items, key="export_history_multi", label="Izvezi izabrano u Word (.docx)")
                    except FileNotFoundError:
                        st.error("Neka od izabranih sesija nije pronađena na disku.")

    with st.form("research_form"):
        product_name = st.text_input(
            "Naziv proizvoda koji istražuješ",
            placeholder="npr. Bežične slušalice",
        )
        url_1 = st.text_input("URL konkurenta 1", placeholder="https://gigatron.rs/proizvod/...")
        url_2 = st.text_input("URL konkurenta 2 (opciono)", placeholder="https://tehnomanija.rs/proizvod/...")
        url_3 = st.text_input("URL konkurenta 3 (opciono)", placeholder="https://...")
        submitted = st.form_submit_button("Pokreni istraživanje")

    if submitted:
        urls = [u.strip() for u in (url_1, url_2, url_3) if u.strip()]
        if not product_name.strip():
            st.error("Unesi naziv proizvoda.")
        elif not urls:
            st.error("Unesi bar jedan URL konkurentske stranice (URL 1).")
        else:
            with st.spinner("Prikupljam podatke, analiziram i sastavljam izveštaj — 30 do 90 sekundi."):
                from pipeline import run_research  # kasni (lazy) uvoz - videti napomenu na vrhu fajla
                result = run_research(product_name.strip(), urls)
            st.session_state["last_result"] = result
            st.session_state.pop("view_session_id", None)

    view_session_id = st.session_state.get("view_session_id")
    result = st.session_state.get("last_result")

    if view_session_id:
        try:
            session = load_session(view_session_id)
            st.markdown('<div class="section-label">Istorijsko istraživanje</div>', unsafe_allow_html=True)
            st.markdown(f"### {session.product_name}")
            report, analysis = load_saved_report_and_analysis(view_session_id)
            if report:
                render_export_button([item_from_saved(view_session_id)], key="export_history_one")
                render_report(report)
                if analysis:
                    render_analysis_details(analysis)
            else:
                st.warning("Za ovu sesiju nije sačuvan finalni izveštaj.")
            st.caption(f"Session ID: {view_session_id}")
        except FileNotFoundError:
            st.error("Sesija nije pronađena na disku.")

    elif result:
        if result.status == "success":
            st.success(f"Istraživanje završeno — {result.usable_pages_count}/{result.total_urls} stranica iskorišćeno.")
            render_export_button([item_from_result(result)], key="export_current")
            render_metrics(result.usable_pages_count, result.total_urls, len(result.report.get("recommendations", [])))
            render_skipped_pages(result.skipped_pages)
            render_excluded_pages(result.excluded_pages)
            render_report(result.report)
            render_analysis_details(result.analysis)
            st.caption(f"Session ID: {result.session_id}")

        elif result.status == "no_usable_pages":
            st.warning(result.error_message)
            st.markdown(
                dot_list_html([f"{sp['url']} — {sp['reason']}" for sp in result.skipped_pages], ACCENT_NEUTRAL),
                unsafe_allow_html=True,
            )

        else:
            st.error(f"Došlo je do greške: {result.error_message}")
            if result.analysis:
                st.info("Delimični rezultati (Faza 3) su ipak dostupni ispod:")
                render_analysis_details(result.analysis)


if __name__ == "__main__":
    main()