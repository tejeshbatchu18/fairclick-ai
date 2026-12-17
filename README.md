# FairClick AI

**See the trick. Make the choice.**

FairClick AI scans a web page or a whole checkout flow (product → cart → checkout) and flags **possible** dark patterns that **need review**. Each finding comes with the exact text from the page and a cited guideline.

> **Not legal advice.** FairClick never says a site is breaking the law. It points at things worth a second look, and a person must review every finding.

How it works: **code finds candidates and computes the score**. Retrieval supplies guideline text and page evidence. The LLM only explains, using the retrieved text. A verifier rejects anything unsupported.

```
pages ─► scanner (DOM, CSS, chunks) ─► 15 rule detectors ─► candidates
                                                            │
             KB1 guidelines/playbook/examples + KB2 page ◄──┤ hybrid retrieval (BM25 + embeddings, RRF)
                                                            ▼
                                   one Gemini call per page (strict JSON)
                                                            ▼
                              verifier V1–V6 ─► verified / low-confidence / rejected
                                                            ▼
                         score (code only) ─► API · Streamlit UI · PDF · extension · auditor
```

## Status

| Stage | What | State |
|---|---|---|
| 1 | Scanner: URL, pasted HTML, files; DOM, CSS, chunks; plug-in registry | Done |
| 2 | 15 rule detectors (P0, P1, P2) | Done |
| 3 | Knowledge base and hybrid retrieval | Done. Official CCPA Annexure 1 text loaded (13 patterns) |
| 4 | Batched LLM classifier and V1–V6 verifier | Done. **Live Gemini call not yet tested** |
| 5 | Scoring | Done |
| 6 | FastAPI, Streamlit UI, PDF, drafts, review queue | Done |
| 7 | Mock shop and evaluation | Done (S2/S3 need a key to run) |
| 8 | Extension, dynamic scan, re-scan, Hindi/Telugu, auditor mode | Done |

377 automated tests pass on Python 3.11 and 3.13. They need no API key or network.

## Setup

Python 3.11 or newer.

```bash
cd fairclick
python -m venv .venv
.venv\Scripts\activate            # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
python -m playwright install chromium   # only for the optional JavaScript-rendering scan
cp .env.example .env                    # then put your key in .env
python -m pytest
```

### Environment variables

| Variable | Purpose |
|---|---|
| `GEMINI_API_KEY` | Gemini key for embeddings and explanations. Read from the environment or `.env` only; never printed, logged or committed. Without it FairClick still works: retrieval is keyword-only and findings are marked "unexplained". |
| `FAIRCLICK_LLM_MODEL` | Gemini model (default `gemini-3.8-flash`). Free-tier names change; if you get a 404, set a current Flash model. |
| `FAIRCLICK_LLM_FALLBACKS` | Models tried in order if the main one is overloaded (503), rate-limited (429) or missing (404). Default `gemini-3.5-flash,gemini-2.5-flash`; empty = no fallback. |
| `FAIRCLICK_EMBED_MODEL` | Embedding model (default `gemini-embedding-001`). |
| `FAIRCLICK_EMBED_BATCH` | Texts per embedding request (default 50). On a 429, FairClick waits as long as Google asks (up to 65 s). |
| `FAIRCLICK_EMBEDDINGS=off` | Keep page text on your machine (keyword retrieval only). |
| `FAIRCLICK_CACHE_DIR` | Cache, stored scans, feedback and rejected-findings log (default `.cache/`). |
| `FAIRCLICK_BROWSER_CHANNEL=chrome` | Use your installed Chrome for the dynamic scan instead of Playwright's Chromium. |
| `FAIRCLICK_PDF_FONT` | Path to a TTF font for PDFs (Windows Nirmala UI / Arial are found automatically). |

## Run it

```bash
streamlit run app.py                     # web app: http://localhost:8501
uvicorn api:app --port 8000              # REST API: http://localhost:8000/docs
python -m scanner --files mockshop/site_a/product.html mockshop/site_a/cart.html mockshop/site_a/checkout.html --analyze
python audit.py --files mockshop/site_b/*.html --fail-on High     # exit 3 if risk is High or above
python evaluation/run_eval.py
python check_gemini.py                   # test your Gemini key and list the models it can use
```

### Deploy (Render, free)

The API and web frontend deploy as one service. `render.yaml` is included.
1. Push the repo to GitHub (never commit `.env`).
2. On render.com: **New → Blueprint**, pick the repo, **Apply**.
3. In the service's **Environment** tab, set `GEMINI_API_KEY` (optional; without it scans are rule-only and marked provisional).
4. Open `https://<your-service>.onrender.com`. In the Chrome extension's Settings, set the API address to that URL.

Limits: the free plan sleeps after idle time (first request takes about a minute), and saved scans are lost on restart. Many big shops block fetching from cloud servers, so for live shop pages use the Chrome extension, which sends the page from your own browser. Anyone with the URL can run scans that use your Gemini quota.

### Web frontend (served by the API)

`uvicorn api:app --port 8000`, then open **http://localhost:8000**. Pages: **Home** (scan a URL, paste HTML, upload saved pages, or try a sample journey), **Report** (score, findings table, evidence dialog with the official CCPA text beside the page element, fairer wording, complaint draft, PDF, page previews), **Dark patterns** (the 15 detectors and their CCPA names and weights), **Compare** (unfair versus fairer designs) and **Privacy**. Light and dark themes. Files: `web/index.html`, `web/app.js`. The Chrome extension's "Open full report" can point here: set its web app address to `http://localhost:8000/web/` and the report opens at `#report/<id>`.

### Web app (Streamlit)
- **Scan screen:**
  - tabs for a URL, pasted HTML, multi-file upload (you set product/cart/checkout for each file) and sample pages;
  - URL options: re-scan seconds and JavaScript rendering;
  - Hindi and Telugu explanations;
  - a "How to scan a checkout page" help panel and a privacy note.
- **Result screen:**
  - a score gauge and band, counts by pattern and a "Rejected by verifier: N" badge;
  - a price-journey chart across the pages;
  - each finding with its "possible, needs review" tag, confidence, quote, why it matters and advice;
  - an evidence viewer: guideline chunk and source on the left, the page element with the quote highlighted on the right;
  - an annotated page preview with outlines and tooltips;
  - a fair-wording suggestion, a complaint draft and a PDF download;
  - a review queue: Confirm saves the finding as a new labelled example, Reject is logged.
- A warning banner appears while the official guideline text is not loaded.
- Without a key, the gauge shows a clearly labelled **provisional** score from rule findings.
- Open a stored scan with `http://localhost:8501/?scan_id=<id>`.

### API (FastAPI)
`POST /scan` (url | html | files, roles, jurisdiction, language, rescan_seconds, dynamic) · `GET /scan/{id}` · `GET /patterns` · `POST /feedback` · `GET /report/{id}.pdf` · `GET /scan/{id}/page/{page_id}` (annotated preview) · `GET /scan/{id}/complaint` · `GET /health`.

### Scanning real, live websites

The **Chrome extension** is the recommended way. It reads the page from *your own* browser after JavaScript has run (including pages you are signed in to), so sites that block bots still work.

1. Run the API: `uvicorn api:app --port 8000`. Optionally run the web app too (`streamlit run app.py`) for the full report.
2. Load the extension (below), then browse a real shop.
3. **Single page:** click the FairClick icon, then **Scan this page**.
4. **Whole journey (finds drip pricing and basket sneaking):** on the product page click **Add page to journey**; add the cart page; add the checkout page (stop before entering card details); then click **Scan journey**. Pages are kept per site, and adding a page again replaces it.
5. The score appears on the icon badge; **Open full report** opens the web app.

Pages are uploaded as files, so large real pages (over 1 MB) are fine. Each page needs one Gemini call (about 30 s on the free tier); without a key you get instant rule findings and a provisional score. Real-world results have no ground truth: treat every finding as *possible, needs review*.

### Browser extension (Manifest V3)
1. Start the API.
2. Open `chrome://extensions`, turn on Developer mode, click **Load unpacked** and choose the `extension/` folder.
3. On a page, click the FairClick icon, then **Scan this page**.

The extension sends that page's HTML to your local API, shows the score as the icon badge, and links to the full report and PDF. The API and web-app addresses can be changed under Settings in the popup.

### Auditor mode
`python audit.py --files ... | --url ... [--fail-on Low|Moderate|High|Very high] [--require-llm] [--json out.json]`

Exit codes: `0` below the threshold, `3` at or above it, `2` could not scan. Without a key it uses the provisional score and says so; use `--require-llm` to fail instead.

## How the score works

`raw = Σ weight[pattern] × confidence` over **verified** findings only, and `score = round(100 × (1 − e^(−0.30 × raw)))`. Bands: 0–24 Low, 25–49 Moderate, 50–74 High, 75–100 Very high.

All weights are in one file, `config/weights.json`. The spec's weights are drip pricing 3, subscription trap 3, basket sneaking 3, false urgency 2, confirmshaming 2, pre-selected add-on 2, consent asymmetry 2 and scarcity claim 1. Weights for the other seven patterns are project choices. The same input always gives the same score, and the weights are shown in the UI and PDF.

## Verifier (V1–V6)

A finding is rejected and logged (`.cache/rejected_findings.jsonl`, with the count in every report) unless:

| Rule | Check |
|---|---|
| **V1** | Every cited guideline id was retrieved *for that candidate*, and at least one is about the finding's pattern. |
| **V2** | The `page_quote` appears verbatim in the page's visible text (hidden text doesn't count). |
| **V3** | The pattern is a defined label. An answer of "none" means dismissed. |
| **V4** | The explanation has no amount, date or name that isn't in the cited text. |
| **V5** | It says "possible" and "needs review" and never "illegal", "violates" or "unlawful". Offending sentences are removed and a template is used; if that fails, it is rejected. |
| **V6** | Confidence below 0.5 goes to a low-confidence list that isn't scored. |

If the LLM is unavailable or fails, the rule findings are returned marked **unexplained**. Nothing is silently dropped.

## How to add a detector

Create one file in `detectors/`. It is found automatically, with no other change needed:

```python
# detectors/hurry_buttons.py
from detectors import Candidate, register_detector

@register_detector("hurry_button", severity=2)
def detect(page):
    """Buttons whose text pushes the user to hurry."""
    return [Candidate(e.element_id, e.selector, e.text, "hurry_wording", e.context)
            for e in page.by_category("button") if "hurry" in e.text.lower()]
```

Then add its label to `detectors/_labels.py`, its weight to `config/weights.json`, a playbook note in `kb/playbook/` and positive, negative and hard-negative tests. For checks across pages, use `scope="journey"` and set `Candidate.page_id`.

## How to add a knowledge file

**Official guideline text:** see `kb/guidelines/README.md`. Use one `.txt` per pattern with `SOURCE:`, `REFERENCE:`, `JURISDICTION:`, `VERSION:` and `PATTERN:` (the exact official name) at the top, followed by the official text copied exactly. A single file with `## Heading` sections, or a PDF with a `.meta.txt` file beside it, also works. **Never write guideline wording from memory.** Then run:

```bash
python -m rag.kb_build
```

It prints how each official section maps to a FairClick label and writes `kb/pattern_map.suggested.json`. Check it, then save it as `kb/pattern_map.json`, which always wins.

**Playbook notes** go in `kb/playbook/<label>.md`, and **labelled examples** go in JSON lists in `kb/examples/`. Examples confirmed in the review queue are added to `kb/examples/user_confirmed.json` automatically.

## Evaluation

`python evaluation/run_eval.py` compares three systems on `mockshop/`:
- **S1:** rules only;
- **S2:** LLM only, with no retrieval and no verifier;
- **S3:** full FairClick.

**The test set:** three small shops (electronics, travel, subscription), each with product, cart and checkout pages, carrying 23 injected patterns of 14 types. It also has 6 clean pages and 5 hard negatives. Matches are checked against `mockshop/ground_truth.json`.

**Results so far** (`evaluation/results.json`, produced by the script, without a Gemini key):

| System | Precision | Recall | F1 | False positives | Clean pages flagged | Hard negatives flagged |
|---|---|---|---|---|---|---|
| S1 rules only | 0.96 | 1.00 | 0.98 | 1 | 0 / 6 | 0 / 5 |
| S2 LLM only | not run (no API key) | | | | | |
| S3 full | not run (no API key) | | | | | |

**Read these numbers with care.** The test set is small and self-made, and the same author wrote both the detectors and the pages, so S1's numbers are optimistic. They say nothing about real websites. The one false positive is a trial-conversion sentence on shop C's checkout that the ground truth doesn't label. Run the script with your key to get real S2 and S3 numbers, including S2's hallucinated citations against S3's rejected findings.

## Limits

- **Not legal advice; no real-world accuracy claims.** Every finding needs human review.
- **Guideline text:** `kb/guidelines/ccpa_annexure1.txt` holds Annexure 1 of the CCPA *Guidelines for Prevention and Regulation of Dark Patterns, 2023*, copied word for word from the Gazette notification (F. No. CCPA-1/1/2023-CCPA-(Reg), 30 Nov 2023). `kb/pattern_map.json` maps FairClick's 15 detectors to its 13 official patterns; one official pattern can cover several detectors (for example *False Urgency* covers countdowns and "only N left" claims). The Annexure itself says its illustrations are guidance only, not an interpretation of law.
- **The live Gemini calls (LLM and embeddings) are tested only with fake clients.** The default model name may need changing.
- **The detectors are rules for English wording.** Expect misses and false alarms on real sites.
- **The static scan doesn't run JavaScript.** Use the dynamic scan (Playwright) for pages built in the browser.
- **The CSS resolver is partial.** It ignores `:hover`, CSS variables, layout and off-screen positioning.
- **V4 has a gap.** It checks numbers, month names and capitalised words, so a made-up fact written in lowercase with no numbers can still pass.
- **Hindi and Telugu text is a machine translation of the verified English.** It is kept only if it adds no numbers or legal words.
- **Privacy.** With a key, page text is sent to the Gemini API. Don't scan pages with personal or payment data, or set `FAIRCLICK_EMBEDDINGS=off`. The extension sends the current page's HTML to your local API only.
- **The annotated preview shows untrusted HTML.** It is sanitised and wrapped in a content-security policy that blocks scripts and outside requests, but treat it as untrusted.
