// FairClick AI web frontend. Talks to the FairClick API on the same origin (uvicorn api:app).
// All text from scans is escaped before it is shown (pages are untrusted).
"use strict";

const app = document.getElementById("app");
const dlg = document.getElementById("dlg");
const API = "";  // same origin

// ---------------------------------------------------------------- helpers
function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function bandClass(b) { return String(b || "").replace(/\s+/g, "-"); }
function money(n) { return "₹" + Number(n).toLocaleString("en-IN"); }
async function getJSON(url) {
  const r = await fetch(API + url);
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || `HTTP ${r.status}`);
  return r.json();
}
async function postScan(form) {
  const r = await fetch(API + "/scan", { method: "POST", body: form });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
  return data;
}
function busy(msg) {
  app.innerHTML = `<section><p><span class="spin" aria-hidden="true"></span>${esc(msg)}</p>
    <p class="mu">The AI explains each page (about 30 s per page on the free tier). Rules-only results are instant.</p></section>`;
}
function fail(e) {
  app.innerHTML = `<section><div class="banner" role="alert">Could not complete the scan: ${esc(e.message || e)}</div>
    <a class="btn" href="#home">Back</a></section>`;
}
function openDialog(html) {
  dlg.innerHTML = html + `<p style="text-align:right;margin:16px 0 0"><button id="dlgClose">Close</button></p>`;
  dlg.querySelector("#dlgClose").onclick = () => dlg.close();
  dlg.showModal();
}

// ---------------------------------------------------------------- theme + menu
const themeBtn = document.getElementById("theme");
function applyTheme(t) {
  if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
  themeBtn.textContent = t === "dark" ? "Light" : "Dark";
}
let theme = null;
try { theme = localStorage.getItem("fc-theme"); } catch (_) { /* storage may be blocked */ }
applyTheme(theme);
themeBtn.onclick = () => {
  const dark = document.documentElement.dataset.theme === "dark" ||
    (!document.documentElement.dataset.theme && matchMedia("(prefers-color-scheme: dark)").matches);
  const next = dark ? "light" : "dark";
  applyTheme(next);
  try { localStorage.setItem("fc-theme", next); } catch (_) { /* ignore */ }
};
const menu = document.getElementById("menu");
const links = document.getElementById("links");
menu.onclick = () => { const o = links.classList.toggle("open"); menu.setAttribute("aria-expanded", String(o)); };

// ---------------------------------------------------------------- pages
async function home() {
  let status = {};
  let samples = [];
  try { [status, samples] = await Promise.all([getJSON("/health"), getJSON("/samples")]); } catch (_) { /* API down */ }
  app.innerHTML = `
  <div class="hero">
    <div>
      <h1>See the trick.<br>Make the choice.</h1>
      <p class="mu">FairClick scans a product, cart or checkout page for <strong>possible</strong> dark patterns:
        hidden fees, pre-ticked add-ons, false urgency and more. Every finding cites the official
        CCPA Dark Patterns Guidelines 2023 and the exact text on the page, and needs review by a person.</p>
      <form class="urlbox" id="urlForm">
        <input type="text" id="url" placeholder="https://shop.example/cart" aria-label="Page address" autocomplete="off">
        <button class="p" type="submit">Scan</button>
      </form>
      <div class="alt">Or: <button id="pasteBtn" type="button">paste page HTML</button>
        <button id="uploadBtn" type="button">upload saved pages</button></div>
      <p class="mu" style="font-size:13px">Many big shops block automated fetching. For live pages, use the FairClick
        Chrome extension, which scans the page in your own browser.</p>
    </div>
    <div class="card">
      <h3>Try a sample journey</h3>
      <p class="mu" style="font-size:14px">Self-made test shops: product, cart and checkout pages.</p>
      <div id="samples">${samples.length ? samples.map((s) =>
        `<p><button class="sample" data-name="${esc(s.name)}" style="width:100%;text-align:left">${esc(s.label)}</button></p>`).join("")
        : '<p class="mu">Start the API to load samples.</p>'}</div>
      <p class="mu" style="font-size:13px">AI: ${status.llm ? "on" : "off (rule findings only)"} ·
        Retrieval: ${esc(status.retrieval_mode || "-")} · Guidelines: ${status.kb_pending ? "pending" : "CCPA 2023 loaded"}</p>
    </div>
  </div>
  <section>
    <div class="grid3">
      <div class="card"><h3>Code finds</h3><p class="mu">15 rule detectors read the page DOM and CSS: prices, timers, checkboxes, contrast.</p></div>
      <div class="card"><h3>Retrieval cites</h3><p class="mu">Hybrid search pulls the matching official guideline text and page evidence.</p></div>
      <div class="card"><h3>AI explains, verifier checks</h3><p class="mu">Gemini explains only from retrieved text; 6 checks reject anything unsupported.</p></div>
    </div>
  </section>`;
  document.getElementById("urlForm").onsubmit = async (e) => {
    e.preventDefault();
    const url = document.getElementById("url").value.trim();
    if (!url) return;
    const f = new FormData(); f.append("url", url);
    run(f, "Fetching and scanning the page…");
  };
  document.getElementById("pasteBtn").onclick = pasteDialog;
  document.getElementById("uploadBtn").onclick = uploadDialog;
  document.querySelectorAll(".sample").forEach((b) => {
    b.onclick = async () => {
      busy("Scanning sample journey…");
      try {
        const r = await fetch(`${API}/samples/${encodeURIComponent(b.dataset.name)}/scan`, { method: "POST" });
        const data = await r.json();
        if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
        location.hash = "#report/" + data.id;
      } catch (e) { fail(e); }
    };
  });
}

function pasteDialog() {
  openDialog(`<h2>Paste page HTML</h2>
    <p class="mu">In your browser: right-click → View page source, copy everything and paste it here.</p>
    <label for="pRole">This page is a</label>
    <select id="pRole"><option>product</option><option>cart</option><option selected>checkout</option><option>page</option></select>
    <label for="pHtml">Page source</label><textarea id="pHtml" rows="10"></textarea>
    <p class="err" id="pErr"></p><button class="p" id="pGo">Scan</button>`);
  dlg.querySelector("#pGo").onclick = () => {
    const html = dlg.querySelector("#pHtml").value;
    if (!html.trim()) { dlg.querySelector("#pErr").textContent = "Paste the page source first."; return; }
    const role = dlg.querySelector("#pRole").value;
    const f = new FormData();
    f.append("files", new Blob([html], { type: "text/html" }), "pasted.html");  // as a file: no size limit
    f.append("roles", JSON.stringify({ "pasted.html": role }));
    dlg.close(); run(f, "Scanning pasted page…");
  };
}

function uploadDialog() {
  openDialog(`<h2>Upload saved pages</h2>
    <p class="mu">Save each page with Ctrl+S → "Webpage, HTML only". Upload product, cart and checkout together
      so prices can be compared across them. Don't upload pages that show payment details.</p>
    <label for="uFiles">Pages (.html) and optional .css</label><input type="file" id="uFiles" multiple accept=".html,.htm,.css">
    <div id="uRoles"></div><p class="err" id="uErr"></p><button class="p" id="uGo">Scan</button>`);
  const input = dlg.querySelector("#uFiles");
  input.onchange = () => {
    dlg.querySelector("#uRoles").innerHTML = [...input.files].filter((f) => !/\.css$/i.test(f.name)).map((f, i) => {
      const guess = /checkout|payment|address/i.test(f.name) ? "checkout" : /cart|bag|basket/i.test(f.name) ? "cart" : /product|item/i.test(f.name) ? "product" : "page";
      return `<label for="r${i}">${esc(f.name)} is a</label><select id="r${i}" data-file="${esc(f.name)}">` +
        ["product", "cart", "checkout", "page"].map((r) => `<option${r === guess ? " selected" : ""}>${r}</option>`).join("") + "</select>";
    }).join("");
  };
  dlg.querySelector("#uGo").onclick = () => {
    if (!input.files.length) { dlg.querySelector("#uErr").textContent = "Choose at least one .html file."; return; }
    const f = new FormData();
    const roles = {};
    dlg.querySelectorAll("#uRoles select").forEach((s) => { roles[s.dataset.file] = s.value; });
    [...input.files].forEach((file) => f.append("files", file, file.name));
    f.append("roles", JSON.stringify(roles));
    dlg.close(); run(f, "Scanning uploaded pages…");
  };
}

async function run(form, msg) {
  busy(msg);
  try { const rep = await postScan(form); location.hash = "#report/" + rep.id; } catch (e) { fail(e); }
}

async function report(id) {
  if (!id) {
    app.innerHTML = `<section><h2>Report</h2><p class="mu">Run a scan from the home page, or open a report link.</p>
      <a class="btn p" href="#home">Start a scan</a></section>`;
    return;
  }
  busy("Loading report…");
  let r;
  try { r = await getJSON("/scan/" + encodeURIComponent(id)); } catch (e) { fail(e); return; }
  const sc = r.mode === "rules_only" && r.provisional_score ? r.provisional_score : r.score;
  const items = [...r.findings.map((f) => ["verified", f]), ...r.low_confidence.map((f) => ["low confidence", f]),
    ...r.unexplained.map((f) => ["rules only", f])];
  const pages = r.pages.filter((p) => !p.snapshot_of);
  window.__report = r;
  app.innerHTML = `
  <section>
    ${r.kb_status.pending ? '<div class="banner">Official guideline text is not loaded; citations are placeholders.</div>' : ""}
    <div class="grid2">
      <div class="card">
        <p class="mu" style="margin:0">Risk score${sc.provisional ? " (provisional: rules only, AI off)" : ""}</p>
        <div class="gauge ${bandClass(sc.band)}">${esc(sc.score)}<span style="font-size:20px" class="mu"> / 100</span></div>
        <p class="sev ${bandClass(sc.band)}" style="margin:4px 0 0">${esc(sc.band)} risk</p>
        <p class="mu" style="font-size:13px">${esc(sc.note)}</p>
      </div>
      <div class="card">
        <h3>${esc(pages.length)} page(s): ${esc(pages.map((p) => p.role).join(" → "))}</h3>
        <p class="mu" style="font-size:14px">Verified ${r.findings.length} · Low confidence ${r.low_confidence.length} ·
          Rules only ${r.unexplained.length} · <strong>Rejected by verifier: ${r.rejected_count}</strong></p>
        ${r.price_journey.length > 1 ? `<p style="font-size:14px">Price across the journey: ${r.price_journey.map((p) =>
          `${esc(p.role)} ${esc(money(p.amount))}`).join(" → ")}</p>` : ""}
        ${pages.length === 1 ? '<p class="mu" style="font-size:13px">Only one page scanned: drip pricing and basket sneaking need the product, cart and checkout pages together.</p>' : ""}
        <div class="row">
          <a class="btn" href="/report/${esc(r.id)}.pdf">Download PDF</a>
          <button id="complaintBtn">Complaint draft</button>
          ${pages.map((p) => `<a class="btn" target="_blank" rel="noopener" href="/scan/${esc(r.id)}/page/${esc(p.page_id)}?remote=${p.source.startsWith("https://")}">Preview ${esc(p.role)}</a>`).join("")}
        </div>
      </div>
    </div>
  </section>
  <section style="padding-top:0">
    <h2>Findings</h2>
    ${items.length ? `<table><thead><tr><th>Possible pattern</th><th>On the page</th><th>Page</th><th>Confidence</th><th></th></tr></thead><tbody>
      ${items.map(([status, f], i) => `<tr>
        <td><strong>${esc(f.display_name)}</strong><br><span class="pill">${esc(status)}</span> <span class="tag">possible, needs review</span></td>
        <td>“${esc(f.page_quote)}”</td><td>${esc(f.page_id)}</td>
        <td>${f.confidence == null ? "–" : Math.round(f.confidence * 100) + "%"}</td>
        <td><button class="ev" data-i="${i}">Evidence</button></td></tr>`).join("")}
    </tbody></table>` : '<div class="card">No possible dark patterns were flagged on these pages.</div>'}
    <p class="mu" style="font-size:13px">Scan ${esc(r.id)} · mode ${esc(r.mode)} · retrieval ${esc(r.retrieval_mode)} ·
      AI calls ${esc(r.llm_api_calls)} · ${esc(r.seconds)} s. ${esc(r.disclaimer)}</p>
    ${r.warnings.length ? `<details><summary>Warnings (${r.warnings.length})</summary><ul>${r.warnings.map((w) => `<li class="mu">${esc(w)}</li>`).join("")}</ul></details>` : ""}
    <details><summary>How the score is calculated</summary><p class="mu">${esc(r.score.formula)}, k = ${esc(r.score.k)}.
      Bands: 0–24 Low, 25–49 Moderate, 50–74 High, 75–100 Very high. Only verified findings count.</p>
      <p class="mu">${Object.entries(r.score.weights).map(([k, v]) => `${esc(k)} ${esc(v)}`).join(" · ")}</p></details>
  </section>`;
  document.querySelectorAll(".ev").forEach((b) => { b.onclick = () => evidence(items[Number(b.dataset.i)][1]); });
  document.getElementById("complaintBtn").onclick = async () => {
    const t = await (await fetch(`/scan/${encodeURIComponent(r.id)}/complaint`)).text();
    openDialog(`<h2>Complaint draft</h2><p class="mu">Edit before sending. Possible issues only; not a legal finding.</p>
      <textarea id="cTxt" rows="14">${esc(t)}</textarea><p><button id="cCopy">Copy</button></p>`);
    dlg.querySelector("#cCopy").onclick = () => navigator.clipboard.writeText(dlg.querySelector("#cTxt").value);
  };
}

function evidence(f) {
  const r = window.__report;
  const guides = (f.guideline_chunk_ids || []).map((id) => r.chunks[id]).filter(Boolean);
  const quote = esc(f.page_quote);
  const snippet = esc(f.dom_snippet || "");
  const marked = quote && snippet.includes(quote) ? snippet.replace(quote, `<mark>${quote}</mark>`) : snippet;
  const fw = f.fair_wording || {};
  openDialog(`<h2>${esc(f.display_name)}</h2><p class="tag">Possible, needs review · not legal advice</p>
    <p><strong>On the page:</strong> “${quote}”</p>
    <p><strong>Why it may matter:</strong> ${esc(f.explanation)}</p>
    ${f.explanation_local ? `<p>${esc(f.explanation_local)}</p>` : ""}
    <p><strong>What you can do:</strong> ${esc(f.user_advice)}</p>
    <div class="grid2">
      <div><h3>Guideline</h3>${guides.map((g) => `<p class="mu" style="font-size:13px">${esc(g.source)} · ${esc(g.reference)}</p>
        <pre style="white-space:pre-wrap">${esc(g.text.slice(0, 1500))}</pre>`).join("") || '<p class="mu">No guideline cited.</p>'}</div>
      <div><h3>Page element</h3><pre style="white-space:pre-wrap">${marked}</pre>
        <h3>Fairer wording</h3><p class="demo card" style="padding:10px">${esc(fw.suggested_text || "")}</p>
        <p class="mu" style="font-size:13px">${esc(fw.why || "")}</p></div>
    </div>`);
}

async function library() {
  busy("Loading dark patterns…");
  let pats;
  try { pats = await getJSON("/patterns"); } catch (e) { fail(e); return; }
  app.innerHTML = `<section><h2>Dark pattern library</h2>
    <p class="mu">What FairClick looks for, mapped to the official CCPA Guidelines for Prevention and Regulation of
      Dark Patterns, 2023 (Annexure 1). Weights feed the risk score.</p>
    <div class="grid3">${pats.map((p) => `<div class="card">
      <h3>${esc(p.display_name)}</h3>
      <p class="mu" style="font-size:14px">${esc(p.what)}</p>
      <p style="font-size:13px"><span class="pill">${esc(p.priority)}</span> <span class="pill">weight ${esc(p.weight)}</span>
        ${p.official_name ? `<span class="pill">CCPA: ${esc(p.official_name)}</span>` : ""}</p></div>`).join("")}</div></section>`;
}

async function compare() {
  busy("Loading examples…");
  let pats;
  try { pats = await getJSON("/patterns"); } catch (e) { fail(e); return; }
  const pick = ["drip_pricing", "preselected_addon", "false_urgency", "confirmshaming", "consent_asymmetry", "subscription_trap"];
  const unfair = {
    drip_pricing: "Product page: ₹1,159. At checkout: “Platform fee ₹23” appears for the first time.",
    preselected_addon: "☑ Extended warranty (+₹1,999), ticked before you did anything.",
    false_urgency: "“Deal ends in 02:14:59!” with no stated end date.",
    confirmshaming: "Decline button: “No thanks, I don't like saving money”.",
    consent_asymmetry: "Big green “Accept all” button; tiny grey “Settings” link, no Reject.",
    subscription_trap: "Free trial, then ₹299/month. “To cancel, call our support line during office hours.”",
  };
  app.innerHTML = `<section><h2>Unfair vs fair design</h2><p class="mu">Same goal, two designs. The fair version is
    FairClick's suggested wording; the unfair one is the kind of thing it flags (examples are illustrative).</p>
    ${pats.filter((p) => pick.includes(p.label)).map((p) => `<div class="grid2" style="margin-bottom:20px">
      <div class="card demo"><p class="tag">Possible dark pattern · ${esc(p.display_name)}</p><p>${esc(unfair[p.label])}</p></div>
      <div class="card" style="border-left:3px solid var(--pri)"><p class="tag" style="color:var(--pri)">Fairer design</p>
        <p>${esc(p.fair_wording)}</p><p class="mu" style="font-size:14px">${esc(p.fair_why)}</p></div></div>`).join("")}</section>`;
}

function privacy() {
  app.innerHTML = `<section class="paper"><h2>Privacy</h2>
    <p>FairClick runs on your own computer. Scanned pages and reports are stored in the project's <code>.cache</code> folder.</p>
    <p>If a Gemini API key is set, the text of scanned pages is sent to the Gemini API to explain findings.
      Set <code>FAIRCLICK_EMBEDDINGS=off</code> to keep page text out of embeddings.</p>
    <p><strong>Don't scan pages that show card numbers, passwords or other payment details.</strong>
      Cart and address pages can show your name and address; delete <code>.cache/scans</code> when you're done.</p>
    <p>FairClick flags possible dark patterns that need review. It is not legal advice.</p></section>`;
}

// ---------------------------------------------------------------- router
async function route() {
  const qid = new URLSearchParams(location.search).get("scan_id");  // links from the Chrome extension
  if (qid && !location.hash) { history.replaceState(null, "", location.pathname + "#report/" + encodeURIComponent(qid)); }
  const [name, arg] = (location.hash.slice(1) || "home").split("/");
  document.querySelectorAll(".links a[data-r]").forEach((a) => a.classList.toggle("on", a.dataset.r === name));
  links.classList.remove("open");
  const pages = { home, report: () => report(arg), library, compare, privacy };
  await (pages[name] || home)();
  app.focus({ preventScroll: true });
}
addEventListener("hashchange", route);
route();
