// Runs extension/background.js with a fake chrome API and fake fetch (node 18+).
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import vm from "node:vm";

const calls = { badge: [], color: [], fetch: [] };
let listener = null;
const chrome = {
  storage: { local: { get: async () => ({}) } },
  scripting: { executeScript: async () => [{ result: { html: "<p>Only 2 left</p>", url: "https://shop.example/cart", title: "Cart" } }] },
  action: { setBadgeText: async (o) => calls.badge.push(o), setBadgeBackgroundColor: async (o) => calls.color.push(o) },
  runtime: { onMessage: { addListener: (fn) => { listener = fn; } } },
};
let status = 200;
const fetchFake = async (url, opts) => {
  calls.fetch.push({ url, body: opts.body });
  return { ok: status === 200, status, text: async () => "bad", json: async () => ({
    id: "abc123", mode: "rules_only", rejected_count: 0, findings: [], unexplained: [{}],
    score: { score: 0, band: "Low" }, provisional_score: { score: 26, band: "Moderate", provisional: true } }) };
};
vm.runInNewContext(readFileSync(new URL("../extension/background.js", import.meta.url), "utf8"),
  { chrome, fetch: fetchFake, FormData, URL, console });

const reply = await new Promise((res) => listener({ type: "scan", tabId: 7 }, {}, res));
assert.equal(reply.ok, true);
assert.equal(calls.fetch[0].url, "http://localhost:8000/scan");
assert.equal(calls.fetch[0].body.get("html"), "<p>Only 2 left</p>");
assert.deepEqual(JSON.parse(calls.fetch[0].body.get("roles")), { "page.html": "cart" });
assert.equal(JSON.stringify(calls.badge[0]), JSON.stringify({ tabId: 7, text: "26" }));
assert.equal(calls.color[0].color, "#e67700");

status = 500;
const bad = await new Promise((res) => listener({ type: "scan", tabId: 7 }, {}, res));
assert.equal(bad.ok, false);
assert.match(bad.error, /API error 500/);
console.log("extension background ok");
