# rerun_sessions.py
#
# Ponovo pokrece Fazu 3 (agenti za strukturiranje i sentiment) i Fazu 4
# (sinteza) nad VEC prikupljenim stranicama starih sesija, sa trenutnim
# (konacnim) promptovima. Scraping se NE ponavlja - koristi se tekst koji
# je vec sacuvan u data/sessions/<id>.json.
#
# Zasto: stare analize su nastale sa starim promptovima, pa ne mere
# konacan sistem. Ovako dobijas sveze analize za mnogo razlicitih
# proizvoda (kosulja, laptop, pivo...) bez novog unosa u aplikaciju.
#
# NEDESTRUKTIVNO: originalni fajlovi u data/sessions se NE diraju. Novi
# rezultati idu u poseban folder (podrazumevano data/eval_sessions), koji
# zatim koristis kao ulaz za make_labeling_sheet.py (--dir) i
# test_repeatability.py.
#
# Pokreni (potreban GROQ_API_KEY u .env):
#   python rerun_sessions.py ID1 ID2 ID3
#   python rerun_sessions.py ID1 ID2 --pause 30
#   python rerun_sessions.py ID1 --force        # ponovi i ako je vec uradjeno
#
# Ako se prekine (npr. Groq limit), samo pokreni ponovo istu komandu -
# vec zavrsene sesije se preskacu.

import argparse
import time
from pathlib import Path
from typing import List

from data_model import load_session, save_session, to_agent_payload
from agents_phase3 import analyze_competitors, save_analysis
from agents_phase4 import generate_report, save_report

SRC_DIR = Path("data/sessions")


def rerun(session_ids: List[str], out_dir: Path, pause: float, force: bool) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    results = []

    for idx, sid in enumerate(session_ids, start=1):
        print(f"\n=== [{idx}/{len(session_ids)}] {sid} ===")
        try:
            session = load_session(sid, base_dir=SRC_DIR)
        except FileNotFoundError:
            print(f"  nema fajla {SRC_DIR / (sid + '.json')} - preskacem")
            results.append((sid, 0, "nema sesije"))
            continue

        payload = to_agent_payload(session)
        if not payload:
            print("  sesija nema upotrebljivih stranica - preskacem")
            results.append((sid, 0, "nema upotrebljivih stranica"))
            continue

        if (out_dir / f"{sid}__report.json").exists() and not force:
            print("  vec uradjeno (postoji izvestaj) - preskacem (koristi --force za ponavljanje)")
            results.append((sid, len(payload), "vec uradjeno"))
            continue

        try:
            save_session(session, base_dir=out_dir)  # kopija sesije (tekst koji agent vidi)
            analysis = analyze_competitors(session.product_name, payload)
            save_analysis(sid, analysis, base_dir=out_dir)
            report = generate_report(session.product_name, analysis)
            save_report(sid, report, base_dir=out_dir)
            results.append((sid, len(payload), "OK"))
            print("  gotovo")
        except Exception as exc:  # jedna neuspela sesija ne sme da obori ostale
            print(f"  GRESKA: {type(exc).__name__}: {exc}")
            results.append((sid, len(payload), f"greska: {type(exc).__name__}"))

        if idx < len(session_ids):
            time.sleep(pause)  # pauza da se Groq minutni prozor isprazni

    print("\n" + "=" * 70)
    print("REZIME")
    print("=" * 70)
    for sid, n_pages, status in results:
        print(f"{status:<28} stranica: {n_pages}  {sid}")
    ok = [sid for sid, _, st in results if st in ("OK", "vec uradjeno")]
    if ok:
        print(f"\nRezultati su u: {out_dir}")
        print("Sledeci korak (tabela za ocenjivanje):")
        print(f"  python make_labeling_sheet.py --dir {out_dir} --sessions " + " ".join(ok))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Ponovo pokrece Fazu 3 i 4 nad starim sesijama.")
    parser.add_argument("sessions", nargs="+", help="ID-jevi sesija iz data/sessions (bez .json)")
    parser.add_argument("--out", default="data/eval_sessions", help="izlazni folder")
    parser.add_argument("--pause", type=float, default=20.0, help="pauza izmedju sesija (sekunde)")
    parser.add_argument("--force", action="store_true", help="ponovi i vec uradjene sesije")
    args = parser.parse_args()
    rerun(args.sessions, Path(args.out), args.pause, args.force)
