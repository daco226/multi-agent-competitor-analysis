# Multi-Agent Competitor Analysis System

Bachelor's thesis project (University of Belgrade, Faculty of Organizational Sciences – FON, Information Systems and Technologies).

The system scrapes competitor product pages, extracts structured data and sentiment using two CrewAI agents, and a third agent synthesizes a strategic report **for the company commissioning the analysis** (not for the competitors).

> **Language note:** The system is built for the Serbian market. Agent prompts, the UI and the generated reports are in Serbian by design. Code identifiers are in English; many code comments and log messages are in Serbian.

## Architecture

| Phase | File | Role |
|---|---|---|
| 1 | `scraper.py` | Fetches and cleans pages (up to three URLs), extracts price candidates (JSON-LD and regex) |
| 2 | `data_model.py` | Validation, text truncation, session persistence to `data/sessions` |
| 3 | `agents_phase3.py` | Structuring agent and sentiment agent (CrewAI + Groq) |
| 4 | `agents_phase4.py` | Synthesis agent that writes the strategic report |
| 5 | `pipeline.py` | Orchestrates phases 1–4 |
| 6 | `streamlit_app.py` | Streamlit web UI |
| – | `export_docx.py` | Word (.docx) export of one or several reports; read-only, does not touch the analysis pipeline |

Model: `groq/openai/gpt-oss-120b` on Groq's free tier (limit: 8,000 tokens per minute). The pipeline detects rate-limit errors and retries automatically with a minimum 62-second wait.

## Getting started

1. Python 3.10+. In the project folder:
   ```
   python -m venv venv
   venv\Scripts\activate        # Windows
   pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and set your `GROQ_API_KEY`.
3. Run the app:
   ```
   streamlit run streamlit_app.py
   ```
   (or double-click `Pokreni_Analizu.bat` on Windows).

## Export to Word

After a research run finishes, the report can be downloaded as a Word (.docx) document. Several saved researches (products) can also be combined into one document from the sidebar ("Izvoz više istraživanja u Word"): the document has a cover page with an overview table, then one section per product (executive summary, competitor overview, market gaps, prioritized recommendations, notes on skipped pages).

## Tests

Run from the project root:

```
python -m testovi.test_edge_cases        # offline, no AI calls (16 checks)
python -m testovi.test_export            # offline, Word export (23 checks)
python -m testovi.test_full_pipeline     # real scraping and Groq calls (15 checks)
python -m testovi.test_js_coverage       # scraping coverage over 15 sites (no Groq)
python -m testovi.test_repeatability --session <ID> --runs 5
```

## Evaluation

Output quality was evaluated with an LLM-as-a-judge approach (Zheng et al., 2023) plus a blind human check:

- 210 claims from 8 sessions (13 pages) judged for groundedness in the page text: 82% fully grounded, 16% partially, 2.4% not grounded.
- Blind human sample of 42 claims: 74% exact agreement with the judge, Cohen's kappa 0.27 (25/28 on extracted facts, 6/14 on market gaps and recommendations).
- Extraction check on 13 pages: product name 13/13, product match 13/13, price 12/13 (the one error exposed a scraper regex bug, since fixed).
- Repeatability (10 runs over 4 pages): no failures; price, product match and sentiment largely stable; free-text wording varies.

Evaluation helpers (in `testovi/`): `python -m testovi.rerun_sessions` (re-run phases 3–4 over stored sessions), `python -m testovi.make_labeling_sheet` (builds the Excel sheet for rating claims; needs `pip install -r requirements-test.txt`).

## Known limitations

- Pages that render content with JavaScript, bot protection (HTTP 403) and age-verification pages are not handled well.
- Small evaluation sample; single human rater.
- Recommendations occasionally propose new product features instead of communication changes.

## Repository notes

`.env` (API key) and the `data/` folder (sessions, evaluation output) are intentionally not part of the repository.
