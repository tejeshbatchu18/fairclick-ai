"""FairClick AI - Streamlit UI.

    streamlit run app.py

Open a stored scan directly: http://localhost:8501/?scan_id=<id>
"""
from __future__ import annotations

import html as html_lib
from pathlib import Path

import pandas as pd
import streamlit as st

from report.annotate import highlight
from service import TAGLINE, ScanError, get_service

ROOT = Path(__file__).resolve().parent
ROLES = ["product", "cart", "checkout", "page"]
BAND_COLORS = {"Low": "#2b8a3e", "Moderate": "#D97706", "High": "#DC2626", "Very high": "#DC2626"}  # same as web/index.html
LANG_NAMES = {"en": "English", "hi": "हिन्दी (Hindi)", "te": "తెలుగు (Telugu)"}


def samples() -> dict[str, list[Path]]:
    """Sample journeys from mockshop/ and the test fixtures."""
    out: dict[str, list[Path]] = {}
    shop = ROOT / "mockshop"
    names = {"site_a/*.html": "Mock shop A - electronics", "site_b/*.html": "Mock shop B - travel",
             "site_c/*.html": "Mock shop C - subscription", "clean/a_*.html": "Clean shop - electronics",
             "clean/b_*.html": "Clean shop - subscription"}
    for pattern, label in names.items():
        files = sorted(shop.glob(pattern))
        if files:
            out[label] = files
    fx = ROOT / "tests" / "fixtures"
    if (fx / "product.html").exists():
        out["Test fixture - Volt X1 laptop"] = [fx / n for n in ("product.html", "cart.html", "checkout.html", "shop.css")]
    return out


@st.cache_resource
def service():
    return get_service()


def gauge(score: int, band: str) -> str:
    """Semicircle gauge as inline SVG."""
    import math
    angle = math.pi * (1 - score / 100)
    x, y = 100 + 80 * math.cos(angle), 100 - 80 * math.sin(angle)
    color = BAND_COLORS.get(band, "#495057")
    return (f'<svg viewBox="0 0 200 120" width="260" role="img" aria-label="Risk score {score} of 100, {band}">'
            f'<path d="M20 100 A80 80 0 0 1 180 100" fill="none" stroke="#E4E9E5" stroke-width="16"/>'
            f'<path d="M20 100 A80 80 0 0 1 {x:.1f} {y:.1f}" fill="none" stroke="{color}" stroke-width="16"/>'
            f'<text x="100" y="92" text-anchor="middle" font-size="30" font-weight="bold" fill="{color}">{score}</text>'
            f'<text x="100" y="114" text-anchor="middle" font-size="13" fill="#64748B">{html_lib.escape(band)} risk</text>'
            f'</svg>')


def sidebar(svc) -> tuple[str, str]:
    with st.sidebar:
        st.header("Settings")
        language = st.selectbox("Explanation language", list(LANG_NAMES), format_func=LANG_NAMES.get)
        jurisdiction = st.text_input("Jurisdiction", "IN", max_chars=8)
        h = svc.health()
        st.caption(f"LLM: {'on' if h['llm'] else 'off (rule findings only)'} · Retrieval: {h['retrieval_mode']}")
        with st.expander("How to scan a checkout page", expanded=False):
            st.markdown(
                "1. Open the product, cart or checkout page in your browser.\n"
                "2. Press **Ctrl+S** and choose **Webpage, HTML only** (or **View page source** and save it as .html).\n"
                "3. Upload the pages together (product, cart, checkout) so prices can be compared across them. "
                "Add the site's .css files if you have them, for accurate font sizes and contrast.\n"
                "4. Or paste the page source, or enter a public URL (pages built by JavaScript may look empty).")
        st.info("**Privacy:** do not upload pages that contain personal or payment details. "
                "Use a test account or remove those parts first.")
        st.caption("Not legal advice. Findings are possible dark patterns that need review.")
    return language, jurisdiction


def scan_screen(svc, language: str, jurisdiction: str) -> None:
    tab_url, tab_paste, tab_files, tab_sample = st.tabs(["URL", "Paste HTML", "Upload files", "Sample pages"])
    report = None
    try:
        with tab_url:
            url = st.text_input("Public page URL", placeholder="https://shop.example/cart")
            rescan = st.number_input("Re-scan after seconds (0 = off; checks if a countdown resets)", 0, 120, 0)
            dynamic = st.checkbox("Render JavaScript (Playwright)", value=False)
            if st.button("Scan URL", type="primary", disabled=not url):
                with st.spinner("Fetching and scanning..."):
                    report = svc.scan(url=url, jurisdiction=jurisdiction, language=language, rescan_seconds=rescan,
                                      dynamic=dynamic)
        with tab_paste:
            pasted = st.text_area("Page source (HTML)", height=200)
            role = st.selectbox("This page is a", ROLES, index=3, key="paste_role")
            if st.button("Scan pasted HTML", type="primary", disabled=not pasted.strip()):
                with st.spinner("Scanning..."):
                    report = svc.scan(html=pasted, roles={"pasted.html": role}, name="pasted.html",
                                      jurisdiction=jurisdiction, language=language)
        with tab_files:
            ups = st.file_uploader("Product, cart and checkout pages (.html) and optional .css",
                                   type=["html", "htm", "css"], accept_multiple_files=True)
            roles = {}
            for u in ups or []:
                if not u.name.lower().endswith(".css"):
                    guess = next((r for r in ROLES[:3] if r in u.name.lower()), "page")
                    roles[u.name] = st.selectbox(f"Role of {u.name}", ROLES, index=ROLES.index(guess),
                                                 key=f"role_{u.name}")
            if st.button("Scan uploaded files", type="primary", disabled=not ups):
                with st.spinner("Scanning..."):
                    report = svc.scan(files=[(u.name, u.getvalue()) for u in ups], roles=roles,
                                      jurisdiction=jurisdiction, language=language)
        with tab_sample:
            options = samples()
            choice = st.selectbox("Sample journey", list(options) or ["(none found)"])
            if st.button("Scan sample", type="primary", disabled=not options):
                with st.spinner("Scanning sample..."):
                    report = svc.scan(files=[(p.name, p.read_bytes()) for p in options[choice]],
                                      jurisdiction=jurisdiction, language=language)
    except ScanError as exc:
        st.error(str(exc))
    if report is not None:
        st.session_state["scan_id"] = report["id"]
        st.query_params["scan_id"] = report["id"]


def finding_card(svc, report: dict, f: dict, n: int) -> None:
    conf = "rule only" if f.get("confidence") is None else f"{f['confidence']:.0%}"
    with st.expander(f"{n}. {f['display_name']} · {conf} · page: {f['page_id']}  —  possible, needs review"):
        if f.get("guideline_pending"):
            st.warning("The guideline cited here is a placeholder. Official text is not loaded yet.")
        st.markdown(f"**On the page:** “{html_lib.escape(f['page_quote'])}”")
        st.markdown(f"**Why it may matter:** {f['explanation']}")
        if f.get("explanation_local"):
            st.markdown(f"**{LANG_NAMES.get(f.get('language'), '')}:** {f['explanation_local']}  \n"
                        f"_{f.get('user_advice_local', '')}_  \n"
                        "<small>Machine translation of the verified English text.</small>", unsafe_allow_html=True)
        st.markdown(f"**What you can do:** {f['user_advice']}")
        left, right = st.columns(2)
        with left:
            st.markdown("**Guideline evidence**")
            for cid in f.get("guideline_chunk_ids", []):
                ch = report["chunks"].get(cid)
                if ch:
                    st.caption(f"{ch['source']} — {ch['reference']}")
                    st.text(ch["text"][:1200])
            if not f.get("guideline_chunk_ids"):
                st.caption("No guideline cited.")
        with right:
            st.markdown("**Page element (quote highlighted)**")
            snippet = highlight(f.get("dom_snippet", ""), f.get("page_quote", ""))
            st.markdown(f"<pre style='white-space:pre-wrap;font-size:12px'>{snippet}</pre>", unsafe_allow_html=True)
        fw = f.get("fair_wording", {})
        if st.button("Suggest fair wording", key=f"fw_{f['candidate_id']}"):
            st.success(f"Suggested: {fw.get('suggested_text', '')}")
            st.caption(fw.get("why", ""))
        c1, c2 = st.columns(2)
        if c1.button("Confirm (add as example)", key=f"ok_{f['candidate_id']}"):
            r = svc.feedback(report["id"], f["candidate_id"], "confirm")
            st.toast("Confirmed" + (" and saved as a labelled example." if r["example_added"] else "."))
        if c2.button("Reject", key=f"no_{f['candidate_id']}"):
            svc.feedback(report["id"], f["candidate_id"], "reject")
            st.toast("Marked as not a dark pattern.")


def result_screen(svc, report: dict) -> None:
    st.divider()
    roles = " → ".join(p["role"] for p in report["pages"] if not p.get("snapshot_of"))
    st.subheader(f"Report: {len(report['pages'])} page(s) ({roles})")
    st.caption(f"Source: {report.get('source', '')}")
    if len([p for p in report["pages"] if not p.get("snapshot_of")]) == 1:
        st.info("Only one page was scanned. Fees and cart items are compared across pages, so drip pricing and "
                "basket sneaking need a journey: use the extension's 'Add page to journey' on the product, cart "
                "and checkout pages, then 'Scan journey' (or upload all three pages together).")
    if report["kb_status"].get("pending"):
        st.warning("Official guideline text is not loaded (kb/guidelines/ is empty). Guideline citations are "
                   "placeholders marked 'PENDING - load official text'.")
    for w in report.get("warnings", []):
        if "not loaded" not in w:
            st.caption(f"⚠ {w}")
    sc = report["score"]
    prov = report.get("provisional_score")
    col1, col2, col3 = st.columns([1.3, 1, 1])
    with col1:
        if report["mode"] == "rules_only" and prov:
            st.markdown(gauge(prov["score"], prov["band"]), unsafe_allow_html=True)
            st.caption("Provisional score from rule findings only (LLM off), not verified.")
        else:
            st.markdown(gauge(sc["score"], sc["band"]), unsafe_allow_html=True)
            st.caption("From verified findings only.")
    with col2:
        st.metric("Verified findings", len(report["findings"]))
        st.metric("Rejected by verifier", report["rejected_count"])
    with col3:
        st.metric("Low confidence", len(report["low_confidence"]))
        st.metric("Unexplained (rules only)", len(report["unexplained"]))
    st.caption(f"Scan {report['id']} · mode {report['mode']} · retrieval {report['retrieval_mode']} · "
               f"LLM calls {report['llm_api_calls']} · {report['seconds']}s · Not legal advice.")

    counts = report.get("counts_by_pattern", {})
    if counts:
        df = pd.DataFrame(counts).T.fillna(0).astype(int)
        st.subheader("Findings by pattern")
        palette = {"verified": "#176B5B", "low_confidence": "#D97706", "unexplained": "#94A3B8"}
        st.bar_chart(df, color=[palette.get(c, "#64748B") for c in df.columns])
    if len(report.get("price_journey", [])) >= 2:
        st.subheader("Price across the journey")
        pj = pd.DataFrame(report["price_journey"])
        pj["step"] = [f"{i + 1}. {r}" for i, r in enumerate(pj["role"])]
        st.line_chart(pj.set_index("step")["amount"])
        st.caption(" → ".join(f"{p['role']}: ₹{p['amount']:,.0f}" for p in report["price_journey"]))

    st.subheader("Findings")
    n = 0
    for title, key in (("Verified", "findings"), ("Low confidence (not scored)", "low_confidence"),
                       ("Unexplained rule findings", "unexplained")):
        items = report.get(key, [])
        if items:
            st.markdown(f"**{title}**")
            for f in items:
                n += 1
                finding_card(svc, report, f, n)
    if n == 0:
        st.success("No possible dark patterns were flagged on these pages.")

    st.subheader("Annotated page preview")
    page_ids = [p["page_id"] for p in report["pages"]]
    pid = st.selectbox("Page", page_ids)
    live = svc.page_url(report["id"], pid).startswith("https://")
    remote = st.checkbox("Load the site's own styles and images (contacts that site; scripts stay blocked)",
                         value=live, disabled=not live, key=f"remote_{report['id']}")
    html = svc.annotated_page(report["id"], pid, remote=remote)
    if html:
        st.iframe(html, height=620)  # sanitized + CSP meta (scripts never run)

    st.subheader("Export")
    e1, e2 = st.columns(2)
    pdf = svc.pdf(report["id"])
    if pdf:
        e1.download_button("Download PDF report", pdf, file_name=f"fairclick-{report['id']}.pdf",
                           mime="application/pdf")
    draft = svc.complaint(report["id"]) or ""
    e2.download_button("Download complaint draft", draft, file_name=f"fairclick-complaint-{report['id']}.txt")
    with st.expander("Complaint draft (edit before sending)"):
        st.text_area("Draft", draft, height=260, label_visibility="collapsed")
    with st.expander("How the score is calculated"):
        st.write(sc["formula"] + f" with k = {sc['k']}. Bands: 0-24 Low, 25-49 Moderate, 50-74 High, 75-100 Very high.")
        st.dataframe(pd.DataFrame(sorted(sc["weights"].items()), columns=["pattern", "weight"]), hide_index=True)


SHIELD = ('<svg width="30" height="30" viewBox="0 0 32 32" aria-hidden="true">'
          '<path d="M16 2l11 4v9c0 7-4.5 12-11 15C9.5 27 5 22 5 15V6z" fill="#176B5B"/>'
          '<path d="M11 16l4 4 7-8" stroke="#fff" stroke-width="2.6" fill="none" stroke-linecap="round" stroke-linejoin="round"/></svg>')

# Matches the web frontend: Inter font, light borders, rounded cards, green primary.
CSS = """<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
html, body, p, li, label, h1, h2, h3, h4, input, textarea, select, .stMarkdown {font-family: Inter, system-ui, sans-serif;}
h1, h2, h3 {letter-spacing: -.01em; color: #202B29;}
[data-testid="stSidebar"] {background: #fff; border-right: 1px solid #E4E9E5;}
[data-testid="stExpander"] details {border: 1px solid #E4E9E5; border-radius: 8px; background: #fff;}
[data-testid="stMetric"], [data-testid="stDataFrame"] {background: #fff; border: 1px solid #E4E9E5; border-radius: 8px; padding: 10px;}
.stButton button, .stDownloadButton button {border-radius: 6px; border: 1px solid #E4E9E5;}
.stButton button[kind="primary"] {background: #176B5B; border-color: #176B5B; font-weight: 600;}
.fc-head {display: flex; align-items: center; gap: 10px; padding: 4px 0 12px; border-bottom: 1px solid #E4E9E5; margin-bottom: 14px;}
.fc-head b {font-size: 22px; color: #202B29;} .fc-head span {color: #64748B; font-size: 15px;}
.fc-foot {color: #64748B; font-size: 13px; border-top: 1px solid #E4E9E5; padding-top: 14px; margin-top: 30px;}
mark {background: #FDECC8; padding: 1px 3px; border-radius: 3px;}
</style>"""


def main() -> None:
    st.set_page_config(page_title="FairClick AI", page_icon="🛡️", layout="wide")
    st.markdown(CSS, unsafe_allow_html=True)
    st.markdown(f'<div class="fc-head">{SHIELD}<b>FairClick AI</b><span>{html_lib.escape(TAGLINE)}</span></div>',
                unsafe_allow_html=True)
    st.markdown("Scan a page or checkout flow for **possible** dark patterns. "
                "Every finding cites the official CCPA guidelines and *needs review* by a person. **Not legal advice.**")
    svc = service()
    language, jurisdiction = sidebar(svc)
    if svc.kb.status.pending:
        st.warning("Official guideline text is not loaded yet. Add it to kb/guidelines/ (see the README there).")
    scan_id = st.session_state.get("scan_id") or st.query_params.get("scan_id")
    with st.expander("New scan", expanded=not scan_id):
        scan_screen(svc, language, jurisdiction)
    scan_id = st.session_state.get("scan_id") or st.query_params.get("scan_id")
    if scan_id:
        report = svc.get(scan_id)
        if report:
            result_screen(svc, report)
        else:
            st.error("That scan id was not found. Start the web app and the API from the same folder, "
                     "so they share the .cache/scans folder.")
    st.markdown('<div class="fc-foot">© FairClick AI · Not legal advice · Also available as a web frontend at '
                'http://localhost:8000 when the API is running.</div>', unsafe_allow_html=True)


main()
