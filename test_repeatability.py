# test_repeatability.py
#
# Meri koliko je izlaz agenata STABILAN kad se isti ulaz obradi vise puta.
# LLM nije deterministican (temperature=1.0), pa ovo ne proverava da li je
# izlaz "isti", nego KOLIKO se razlikuje od pokretanja do pokretanja.
#
# Radi nad vec sacuvanom sesijom (data/sessions/<id>.json) - Faza 1
# (scraping) se NE ponavlja, tako da se meri samo varijabilnost modela, ne
# varijabilnost sajtova. Svako pokretanje = Faza 3 (strukturiranje +
# sentiment) pa Faza 4 (sinteza), isto kao u pipeline.py.
#
# Pokreni (potreban GROQ_API_KEY u .env):
#   python test_repeatability.py                      # poslednja sesija, 5 pokretanja
#   python test_repeatability.py --session ID --runs 5
#   python test_repeatability.py --runs 3 --pause 30  # duza pauza zbog Groq limita
#
# Rezultat: ispis u terminalu + data/eval/repeatability_<sesija>_<vreme>.json
# (sirovi izlazi svih pokretanja + sazetak - ovo mozes da citiras u radu).
#
# NAPOMENA: svako pokretanje trosi Groq tokene (Faza 3 + Faza 4). Na
# besplatnom nivou 5 pokretanja moze potrajati nekoliko minuta zbog
# rate limita - kod sam ceka i ponavlja pokusaj.

import argparse
import itertools
import json
import re
import statistics
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

EVAL_DIR = Path("data/eval")

# heuristike za ponasanje prompta iz Faze 4 (izmena iz decembra 2026):
# preporuka treba da bude USLOVNA ("ako vas proizvod ima...") i okrenuta
# ka firmi koja narucuje analizu, ne ka konkurentu
CONDITIONAL_RE = re.compile(r"\bako\s+va[šs]", re.IGNORECASE)
ADDRESSES_COMPETITOR_RE = re.compile(
    r"konkurent\w*\s+(bi\s+)?(treba|trebalo|mora|moze|može)", re.IGNORECASE
)


# ---------------------------------------------------------------------------
# pomocne funkcije za metrike
# ---------------------------------------------------------------------------

def _words(items) -> set:
    # skup reci (min. 4 slova, mala slova) iz liste tekstova - grubo
    # leksicko poredjenje, jer model isti sadrzaj formulise drugacijim
    # recima pa poredjenje celih recenica nema smisla
    text = " ".join(str(i) for i in items if i)
    return set(re.findall(r"\w{4,}", text.lower()))


def _jaccard(a: set, b: set) -> float:
    if not a and not b:
        return 1.0  # oba prazna = potpuno slaganje
    return len(a & b) / len(a | b)


def _mean_pairwise_jaccard(word_sets: List[set]) -> Optional[float]:
    if len(word_sets) < 2:
        return None
    vals = [_jaccard(a, b) for a, b in itertools.combinations(word_sets, 2)]
    return round(statistics.mean(vals), 3)


def _norm_price(value) -> str:
    # "230.495 RSD" i "230495 RSD" su ista cena - poredim samo cifre
    digits = re.sub(r"\D", "", str(value))
    return digits if digits else str(value).strip().lower()


def _modal_agreement(values: list, price: bool = False) -> Optional[dict]:
    # najcesca vrednost i udeo pokretanja koja se s njom slazu
    if not values:
        return None
    normalized = [
        "null" if v is None
        else (_norm_price(v) if price else re.sub(r"\s+", " ", str(v)).strip().lower())
        for v in values
    ]
    value, count = Counter(normalized).most_common(1)[0]
    return {"modal_value": value, "agreement": round(count / len(normalized), 3)}


# ---------------------------------------------------------------------------
# sazetak svih pokretanja
# ---------------------------------------------------------------------------

def summarize(runs: List[dict]) -> dict:
    ok_runs = [r for r in runs if r.get("ok")]
    failed = [r for r in runs if not r.get("ok")]

    summary: dict = {
        "runs_total": len(runs),
        "runs_ok": len(ok_runs),
        "runs_failed": len(failed),
        "failure_rate": round(len(failed) / len(runs), 3) if runs else None,
        "failure_messages": [f.get("error", "")[:200] for f in failed],
    }

    # --- po stranici (Faza 3) ---
    per_url: Dict[str, dict] = {}
    urls = []
    for r in ok_runs:
        for p in r["analysis"]["structured"]:
            if p["url"] not in urls:
                urls.append(p["url"])

    for url in urls:
        structured = []
        sentiment = []
        for r in ok_runs:
            s = next((p for p in r["analysis"]["structured"] if p["url"] == url), None)
            t = next((p for p in r["analysis"]["sentiment"] if p["url"] == url), None)
            if s:
                structured.append(s)
            if t:
                sentiment.append(t)

        pain_empty = [not t.get("pain_points") for t in sentiment]
        per_url[url] = {
            "runs_with_data": len(structured),
            "matches_product": _modal_agreement([s.get("matches_product") for s in structured]),
            "confirmed_price": _modal_agreement([s.get("confirmed_price") for s in structured], price=True),
            "product_name": _modal_agreement([s.get("product_or_service_name") for s in structured]),
            "sentiment_label": _modal_agreement([t.get("overall_sentiment") for t in sentiment]),
            "key_features_overlap": _mean_pairwise_jaccard(
                [_words(s.get("key_features", [])) for s in structured]
            ),
            "pain_points_empty_share": (
                round(sum(pain_empty) / len(pain_empty), 3) if pain_empty else None
            ),
        }
    summary["per_url"] = per_url

    # --- izvestaj (Faza 4) ---
    reports = [r["report"] for r in ok_runs]
    rec_counts = [len(rp.get("recommendations", [])) for rp in reports]
    all_recs = [rec for rp in reports for rec in rp.get("recommendations", [])]

    def _rec_text(rec: dict) -> str:
        return f"{rec.get('title', '')} {rec.get('rationale', '')}"

    if reports:
        summary["report"] = {
            "recommendations_count": {
                "mean": round(statistics.mean(rec_counts), 2),
                "min": min(rec_counts),
                "max": max(rec_counts),
            },
            "market_gaps_count_mean": round(
                statistics.mean(len(rp.get("market_gaps", [])) for rp in reports), 2
            ),
            "executive_summary_present_share": round(
                sum(1 for rp in reports if rp.get("executive_summary")) / len(reports), 3
            ),
            "market_gaps_overlap": _mean_pairwise_jaccard(
                [_words(rp.get("market_gaps", [])) for rp in reports]
            ),
            "recommendation_titles_overlap": _mean_pairwise_jaccard(
                [_words([rec.get("title") for rec in rp.get("recommendations", [])]) for rp in reports]
            ),
            # heuristike prompta iz Faze 4 (nisu zamena za rucnu proveru)
            "recs_total": len(all_recs),
            "recs_conditional_share": (
                round(sum(1 for rec in all_recs if CONDITIONAL_RE.search(_rec_text(rec))) / len(all_recs), 3)
                if all_recs else None
            ),
            "recs_addressing_competitor_share": (
                round(sum(1 for rec in all_recs if ADDRESSES_COMPETITOR_RE.search(_rec_text(rec))) / len(all_recs), 3)
                if all_recs else None
            ),
        }
    return summary


def print_summary(summary: dict) -> None:
    print("\n" + "=" * 70)
    print("REZIME PONOVLJIVOSTI")
    print("=" * 70)
    print(f"Pokretanja: {summary['runs_ok']}/{summary['runs_total']} uspešno "
          f"(stopa neuspeha: {summary['failure_rate']})")
    for msg in summary["failure_messages"]:
        print(f"  - greška: {msg}")

    for url, m in summary.get("per_url", {}).items():
        print(f"\nStranica: {url}  (podaci u {m['runs_with_data']} pokretanja)")
        for key in ("matches_product", "confirmed_price", "product_name", "sentiment_label"):
            v = m[key]
            if v:
                print(f"  {key:<18} slaganje {v['agreement']:.0%}  (najčešće: {v['modal_value'][:50]})")
        print(f"  {'key_features':<18} leksičko preklapanje (Jaccard): {m['key_features_overlap']}")
        print(f"  {'pain_points prazno':<18} udeo pokretanja sa praznom listom: {m['pain_points_empty_share']}")

    rep = summary.get("report")
    if rep:
        print("\nIzveštaj (Faza 4):")
        rc = rep["recommendations_count"]
        print(f"  broj preporuka: prosek {rc['mean']} (min {rc['min']}, max {rc['max']})")
        print(f"  broj rupa na tržištu (prosek): {rep['market_gaps_count_mean']}")
        print(f"  preklapanje rupa na tržištu (Jaccard): {rep['market_gaps_overlap']}")
        print(f"  preklapanje naslova preporuka (Jaccard): {rep['recommendation_titles_overlap']}")
        print(f"  preporuke sa uslovnom formulacijom ('ako vaš...'): {rep['recs_conditional_share']}")
        print(f"  preporuke koje liče na savet konkurentu (heuristika): {rep['recs_addressing_competitor_share']}")
    print("\nJaccard: 1.0 = identičan skup reči, 0.0 = nema zajedničkih reči. Mera je grubo")
    print("leksička - model isti sadržaj često formuliše drugim rečima.")


# ---------------------------------------------------------------------------
# pokretanje
# ---------------------------------------------------------------------------

def run_repeatability(session_id: Optional[str], n_runs: int, pause: float) -> Path:
    # importi su ovde da bi summarize() mogao da se testira i bez crewai
    from data_model import list_sessions, load_session, to_agent_payload
    from agents_phase3 import analyze_competitors
    from agents_phase4 import generate_report

    if session_id is None:
        sessions = list_sessions()
        if not sessions:
            raise SystemExit("Nema sačuvanih sesija u data/sessions.")
        session_id = sessions[0]["session_id"]

    session = load_session(session_id)
    payload = to_agent_payload(session)
    if not payload:
        raise SystemExit(f"Sesija {session_id} nema upotrebljivih stranica.")

    print(f"Sesija: {session_id} | proizvod: {session.product_name} | "
          f"stranica: {len(payload)} | pokretanja: {n_runs}")

    runs = []
    for i in range(1, n_runs + 1):
        print(f"\n--- Pokretanje {i}/{n_runs} ---")
        try:
            analysis = analyze_competitors(session.product_name, payload)
            report = generate_report(session.product_name, analysis)
            runs.append({"ok": True, "analysis": analysis, "report": report})
        except Exception as exc:  # namerno sve - neuspeh je takodje rezultat merenja
            print(f"Pokretanje {i} nije uspelo: {exc}")
            runs.append({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
        if i < n_runs:
            time.sleep(pause)  # pauza da se Groq minutni prozor isprazni

    summary = summarize(runs)
    print_summary(summary)

    EVAL_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = EVAL_DIR / f"repeatability_{session_id}_{stamp}.json"
    with open(out, "w", encoding="utf-8") as f:
        json.dump(
            {"session_id": session_id, "product_name": session.product_name,
             "runs": runs, "summary": summary},
            f, ensure_ascii=False, indent=2,
        )
    print(f"\nSačuvano: {out}")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Test ponovljivosti izlaza agenata.")
    parser.add_argument("--session", default=None, help="ID sesije (podrazumevano: poslednja)")
    parser.add_argument("--runs", type=int, default=5, help="broj pokretanja (podrazumevano 5)")
    parser.add_argument("--pause", type=float, default=20.0,
                        help="pauza između pokretanja u sekundama (podrazumevano 20)")
    args = parser.parse_args()
    run_repeatability(args.session, args.runs, args.pause)
