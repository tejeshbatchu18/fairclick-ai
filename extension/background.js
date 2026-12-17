// Service worker: captures pages from the user's own browser and sends them to the local FairClick API.
// Pages are uploaded as files (no 1 MB form-field limit), so large real shopping pages work.
const DEFAULT_API = "http://localhost:8000";
const BAND_COLORS = { "Low": "#2b8a3e", "Moderate": "#e67700", "High": "#d9480f", "Very high": "#c92a2a" };
const MAX_JOURNEY_PAGES = 6;

function guessRole(url) {
  const p = new URL(url).pathname.toLowerCase();
  if (/cart|basket|\bbag\b|viewcart/.test(p)) return "cart";            // e.g. /checkout/cart is the cart
  if (/checkout|payment|\/pay\b|order|confirm|address|review/.test(p)) return "checkout";
  if (/product|item|pdp|detail|plan|pricing|\/dp\/|\/p\//.test(p)) return "product";
  return "page";
}

async function capture(tabId) {
  const [{ result }] = await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
  return { html: result.html, url: result.url, title: result.title, role: guessRole(result.url) };
}

function siteKey(url) { return "journey:" + new URL(url).host; }

async function getJourney(url) {
  const key = siteKey(url);
  const store = await chrome.storage.session.get(key);
  return { key, pages: store[key] || [] };
}

async function addToJourney(tabId) {
  const page = await capture(tabId);
  const { key, pages } = await getJourney(page.url);
  const kept = pages.filter((p) => p.url !== page.url);   // re-adding a page replaces it
  kept.push(page);
  await chrome.storage.session.set({ [key]: kept.slice(-MAX_JOURNEY_PAGES) });
  return { host: new URL(page.url).host, pages: kept.slice(-MAX_JOURNEY_PAGES).map((p) => ({ role: p.role, title: p.title, url: p.url })) };
}

async function postPages(pages, tabId) {
  const { apiBase = DEFAULT_API } = await chrome.storage.local.get("apiBase");
  const form = new FormData();
  const roles = {};
  const sources = {};
  pages.forEach((p, i) => {
    const name = `${i + 1}-${p.role}.html`;
    roles[name] = p.role;
    sources[name] = p.url;  // lets the report show the live page with its own styles and images
    form.append("files", new Blob([p.html], { type: "text/html" }), name);
  });
  form.append("roles", JSON.stringify(roles));
  form.append("sources", JSON.stringify(sources));
  const res = await fetch(`${apiBase}/scan`, { method: "POST", body: form });
  if (!res.ok) throw new Error(`FairClick API error ${res.status}: ${(await res.text()).slice(0, 200)}`);
  const report = await res.json();
  const sc = report.mode === "rules_only" && report.provisional_score ? report.provisional_score : report.score;
  await chrome.action.setBadgeText({ tabId, text: String(sc.score) });
  await chrome.action.setBadgeBackgroundColor({ tabId, color: BAND_COLORS[sc.band] || "#495057" });
  return { report, score: sc, apiBase };
}

async function scanTab(tabId) {
  return postPages([await capture(tabId)], tabId);
}

async function scanJourney(tabId) {
  const tab = await chrome.tabs.get(tabId);
  const { pages } = await getJourney(tab.url);
  if (!pages.length) throw new Error("No pages in this site's journey yet. Use 'Add page to journey' first.");
  // Many product URLs have no telling words: the first page added to a journey is treated as the product page.
  const fixed = pages.map((p, i) => (i === 0 && p.role === "page" ? { ...p, role: "product" } : p));
  return postPages(fixed, tabId);
}

async function clearJourney(tabId) {
  const tab = await chrome.tabs.get(tabId);
  await chrome.storage.session.remove(siteKey(tab.url));
  return { pages: [] };
}

async function listJourney(tabId) {
  const tab = await chrome.tabs.get(tabId);
  const { pages } = await getJourney(tab.url);
  return { host: new URL(tab.url).host, pages: pages.map((p) => ({ role: p.role, title: p.title, url: p.url })) };
}

async function remember(tabId, value) {
  await chrome.storage.session.set({ ["last:" + tabId]: value });
}

async function lastResult(tabId) {
  const k = "last:" + tabId;
  return (await chrome.storage.session.get(k))[k] || { state: "none" };
}

async function tracked(fn, tabId) {
  // Scans keep running if the popup closes; the popup shows the result when reopened.
  await remember(tabId, { state: "running", since: Date.now() });
  await chrome.action.setBadgeText({ tabId, text: "…" });
  try {
    const r = await fn(tabId);
    await remember(tabId, { state: "done", ok: true, report: r.report, score: r.score, apiBase: r.apiBase });
    return r;
  } catch (e) {
    await remember(tabId, { state: "done", ok: false, error: String(e.message || e) });
    await chrome.action.setBadgeText({ tabId, text: "!" });
    throw e;
  }
}

const HANDLERS = {
  scan: (t) => tracked(scanTab, t), scanJourney: (t) => tracked(scanJourney, t),
  add: addToJourney, clear: clearJourney, list: listJourney, last: lastResult,
};

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  const fn = msg && HANDLERS[msg.type];
  if (!fn) return false;
  fn(msg.tabId).then((r) => sendResponse({ ok: true, ...r }))
    .catch((e) => sendResponse({ ok: false, error: String(e.message || e) }));
  return true; // async response
});
