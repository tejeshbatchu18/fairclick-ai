// Service worker: posts the page HTML to the local FairClick API and sets the badge.
const DEFAULT_API = "http://localhost:8000";
const BAND_COLORS = { "Low": "#2b8a3e", "Moderate": "#e67700", "High": "#d9480f", "Very high": "#c92a2a" };

function guessRole(url) {
  const p = new URL(url).pathname.toLowerCase();
  if (/checkout|payment|pay|order|confirm/.test(p)) return "checkout";
  if (/cart|basket|bag/.test(p)) return "cart";
  if (/product|item|pdp|detail|plan|pricing/.test(p)) return "product";
  return "page";
}

async function scanTab(tabId) {
  const { apiBase = DEFAULT_API } = await chrome.storage.local.get("apiBase");
  const [{ result }] = await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
  const name = "page.html";
  const form = new FormData();
  form.append("html", result.html);
  form.append("name", name);
  form.append("roles", JSON.stringify({ [name]: guessRole(result.url) }));
  const res = await fetch(`${apiBase}/scan`, { method: "POST", body: form });
  if (!res.ok) throw new Error(`FairClick API error ${res.status}: ${(await res.text()).slice(0, 200)}`);
  const report = await res.json();
  const sc = report.mode === "rules_only" && report.provisional_score ? report.provisional_score : report.score;
  await chrome.action.setBadgeText({ tabId, text: String(sc.score) });
  await chrome.action.setBadgeBackgroundColor({ tabId, color: BAND_COLORS[sc.band] || "#495057" });
  return { report, score: sc, apiBase };
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg && msg.type === "scan") {
    scanTab(msg.tabId).then((r) => sendResponse({ ok: true, ...r }))
      .catch((e) => sendResponse({ ok: false, error: String(e.message || e) }));
    return true; // async response
  }
  return false;
});
