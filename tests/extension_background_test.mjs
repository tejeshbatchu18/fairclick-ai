// Runs extension/background.js with a fake chrome API and fake fetch (node 18+).
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import vm from "node:vm";

const calls = { badge: [], color: [], fetch: [] };
let listener = null;
let currentUrl = "https://shop.example/cart";
const session = {};
const bigHtml = "<p>Only 2 left</p>" + "x".repeat(2_500_000);  // > 1 MB, like a real product page
const chrome = {
  storage: {
    local: { get: async () => ({}) },
    session: {
      get: async (k) => ({ [k]: session[k] }),
      set: async (o) => Object.assign(session, o),
      remove: async (k) => { delete session[k]; },
    },
  },
  scripting: { executeScript: async () => [{ result: { html: bigHtml, url: currentUrl, title: "T " + currentUrl } }] },
  tabs: { get: async () => ({ url: currentUrl }) },
  action: { setBadgeText: async (o) => calls.badge.push(o), setBadgeBackgroundColor: async (o) => calls.color.push(o) },
  runtime: { onMessage: { addListener: (fn) => { listener = fn; } } },
};
let status = 200;
const fetchFake = async (url, opts) => {
  calls.fetch.push({ url, body: opts.body });
  return { ok: status === 200, status, text: async () => "bad", json: async () => ({
    id: "abc123", mode: "rules_only", rejected_count: 0, findings: [], unexplained: [{}], pages: [{}],
    score: { score: 0, band: "Low" }, provisional_score: { score: 26, band: "Moderate", provisional: true } }) };
};
vm.runInNewContext(readFileSync(new URL("../extension/background.js", import.meta.url), "utf8"),
  { chrome, fetch: fetchFake, FormData, Blob, URL, console });
const ask = (type) => new Promise((res) => listener({ type, tabId: 7 }, {}, res));

// single page: uploaded as a FILE (no 1 MB form-field limit)
const reply = await ask("scan");
assert.equal(reply.ok, true);
assert.equal(calls.fetch[0].url, "http://localhost:8000/scan");
const file = calls.fetch[0].body.get("files");
assert.equal(file.name, "1-cart.html");
assert.ok(file.size > 2_000_000);
assert.equal(JSON.stringify(JSON.parse(calls.fetch[0].body.get("roles"))), JSON.stringify({ "1-cart.html": "cart" }));
assert.equal(calls.badge[0].text, "…");  // shown while scanning
assert.equal(JSON.stringify(calls.badge[1]), JSON.stringify({ tabId: 7, text: "26" }));
assert.equal(calls.color[0].color, "#e67700");

// the result is remembered for the popup
const last = await ask("last");
assert.equal(last.state, "done");
assert.equal(last.report.id, "abc123");

// journey: product -> cart -> checkout on one site, then scan all together
for (const u of ["https://shop.example/product/42", "https://shop.example/cart", "https://shop.example/checkout"]) {
  currentUrl = u;
  const r = await ask("add");
  assert.equal(r.ok, true);
}
let list = await ask("list");
assert.equal(JSON.stringify(list.pages.map((p) => p.role)), JSON.stringify(["product", "cart", "checkout"]));
currentUrl = "https://shop.example/cart"; // re-adding replaces, does not duplicate
await ask("add");
list = await ask("list");
assert.equal(list.pages.length, 3);
const j = await ask("scanJourney");
assert.equal(j.ok, true);
const body = calls.fetch.at(-1).body;
assert.equal(body.getAll("files").length, 3);
assert.deepEqual(Object.values(JSON.parse(body.get("roles"))).sort(), ["cart", "checkout", "product"]);

// real-site URLs: /checkout/cart is the cart; a product URL with no telling words becomes "product" when first
await ask("clear");
for (const u of ["https://myshop.example/tshirts/brand/blue-tee/12345/buy", "https://myshop.example/checkout/cart",
                 "https://myshop.example/checkout/address"]) {
  currentUrl = u;
  await ask("add");
}
currentUrl = "https://myshop.example/checkout/cart";
await ask("scanJourney");
const roles2 = JSON.parse(calls.fetch.at(-1).body.get("roles"));
assert.equal(JSON.stringify(Object.values(roles2)), JSON.stringify(["product", "cart", "checkout"]));

// other site has its own empty journey
currentUrl = "https://other.example/cart";
const none = await ask("scanJourney");
assert.equal(none.ok, false);
assert.match(none.error, /No pages/);
currentUrl = "https://shop.example/cart";
await ask("clear");
assert.equal((await ask("list")).pages.length, 0);

// API error is reported
status = 500;
const bad = await ask("scan");
assert.equal(bad.ok, false);
assert.match(bad.error, /API error 500/);
assert.equal((await ask("last")).ok, false);
assert.equal(calls.badge.at(-1).text, "!");
console.log("extension background ok");
