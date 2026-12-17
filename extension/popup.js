const out = document.getElementById("out");
const apiInput = document.getElementById("api");
const uiInput = document.getElementById("ui");

function esc(s) { const d = document.createElement("div"); d.textContent = String(s); return d.innerHTML; }

chrome.storage.local.get(["apiBase", "uiBase"]).then(({ apiBase, uiBase }) => {
  apiInput.value = apiBase || ""; uiInput.value = uiBase || "";
});
apiInput.addEventListener("change", () => chrome.storage.local.set({ apiBase: apiInput.value.trim() || undefined }));
uiInput.addEventListener("change", () => chrome.storage.local.set({ uiBase: uiInput.value.trim() || undefined }));

document.getElementById("scan").addEventListener("click", async () => {
  out.textContent = "Scanning...";
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const r = await chrome.runtime.sendMessage({ type: "scan", tabId: tab.id });
  if (!r || !r.ok) { out.innerHTML = `<p>Could not scan: ${esc(r ? r.error : "no response")}</p>`; return; }
  const { report, score, apiBase } = r;
  const { uiBase = "http://localhost:8501" } = await chrome.storage.local.get("uiBase");
  const n = report.findings.length + report.unexplained.length;
  out.innerHTML = `
    <p><span class="score">${esc(score.score)}</span> / 100 · ${esc(score.band)} risk
       ${score.provisional ? "<br><span class='note'>Provisional (rules only, LLM off)</span>" : ""}</p>
    <p>${esc(n)} possible issue(s) · rejected by verifier: ${esc(report.rejected_count)}</p>
    <p><a href="${esc(uiBase)}/?scan_id=${esc(report.id)}" target="_blank">Open full report</a> ·
       <a href="${esc(apiBase)}/report/${esc(report.id)}.pdf" target="_blank">PDF</a></p>`;
});
