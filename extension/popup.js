const out = document.getElementById("out");
const journeyEl = document.getElementById("journey");
const apiInput = document.getElementById("api");
const uiInput = document.getElementById("ui");

function esc(s) { const d = document.createElement("div"); d.textContent = String(s); return d.innerHTML; }

async function activeTabId() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab.id;
}

async function send(type) {
  return chrome.runtime.sendMessage({ type, tabId: await activeTabId() });
}

function showJourney(r) {
  if (!r || !r.ok) { journeyEl.textContent = ""; return; }
  if (!r.pages.length) { journeyEl.textContent = "Journey for this site: empty."; return; }
  journeyEl.innerHTML = `Journey for ${esc(r.host)} (${r.pages.length} page${r.pages.length > 1 ? "s" : ""}):<ol>` +
    r.pages.map((p) => `<li><b>${esc(p.role)}</b> · ${esc((p.title || p.url).slice(0, 60))}</li>`).join("") + "</ol>";
}

function reportUrl(uiBase, apiBase, id) {
  // Default: the web frontend served by the API. Streamlit and the web frontend both accept ?scan_id=.
  const base = (uiBase || ((apiBase || "http://localhost:8000").replace(/\/+$/, "") + "/web")).replace(/\/+$/, "");
  return `${base}/?scan_id=${encodeURIComponent(id)}`;
}

function bandClass(b) { return String(b || "").replace(/\s+/g, "-"); }

async function showReport(r) {
  if (!r || !r.ok) { out.innerHTML = `<div class="card"><b>Could not scan</b><div class="mu">${esc(r ? r.error : "no response")}</div></div>`; return; }
  const { report, score, apiBase } = r;
  const { uiBase } = await chrome.storage.local.get("uiBase");
  const n = report.findings.length + report.unexplained.length;
  const b = bandClass(score.band);
  out.innerHTML = `
    <div class="card">
      <div class="mu">Risk score${score.provisional ? " (provisional: rules only, AI off)" : ""}</div>
      <div class="gauge ${esc(b)}">${esc(score.score)}<span class="mu" style="font-size:14px"> / 100</span></div>
      <div class="${esc(b)}" style="font-weight:600">${esc(score.band)} risk</div>
      <div class="mu" style="margin-top:6px">${esc(n)} possible issue(s) on ${esc(report.pages.length)} page(s) · rejected by verifier: ${esc(report.rejected_count)}</div>
      <div class="links">
        <a class="btn p" href="${esc(reportUrl(uiBase, apiBase, report.id))}" target="_blank">Open full report</a>
        <a class="btn" href="${esc(apiBase)}/report/${esc(report.id)}.pdf" target="_blank">PDF</a>
      </div>
    </div>`;
}

async function run(type, busy) {
  out.innerHTML = `<div class="card"><span class="spin"></span>${esc(busy)}</div>`;
  try {
    const r = await send(type);
    if (type === "add" || type === "clear") { out.textContent = r.ok ? "" : `Error: ${r.error}`; showJourney(r); }
    else await showReport(r);
  } catch (e) {
    out.textContent = `Error: ${e.message || e}`;
  }
}

document.getElementById("scan").addEventListener("click", () => run("scan", "Scanning... about 30-60 s per page. You can close this popup; reopen it to see the result."));
document.getElementById("add").addEventListener("click", () => run("add", "Adding page..."));
document.getElementById("clear").addEventListener("click", () => run("clear", "Clearing..."));
document.getElementById("scanJourney").addEventListener("click", () => run("scanJourney", "Scanning journey... about 30-60 s per page. You can close this popup and reopen it later."));

chrome.storage.local.get(["apiBase", "uiBase"]).then(({ apiBase, uiBase }) => {
  apiInput.value = apiBase || ""; uiInput.value = uiBase || "";
});
apiInput.addEventListener("change", () => chrome.storage.local.set({ apiBase: apiInput.value.trim() || undefined }));
uiInput.addEventListener("change", () => chrome.storage.local.set({ uiBase: uiInput.value.trim() || undefined }));

send("list").then(showJourney).catch(() => {});

// Show a scan that finished (or is still running) while the popup was closed.
send("last").then(async (r) => {
  if (!r || !r.ok || r.state === "none") return;
  if (r.state === "running") {
    const secs = Math.round((Date.now() - r.since) / 1000);
    out.innerHTML = `<div class="card"><span class="spin"></span>Still scanning (${esc(secs)} s so far). You can close this; the icon badge shows the score when done.</div>`;
  } else if (r.report || r.error) {
    await showReport(r.error ? { ok: false, error: r.error } : { ok: true, report: r.report, score: r.score, apiBase: r.apiBase });
  }
}).catch(() => {});
