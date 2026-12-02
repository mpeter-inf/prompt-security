const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path, opts = {}) => {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
  return data;
};
const DC = { ALLOW: "ok", MODIFY: "warn", REVIEW: "warn", BLOCK: "bad", ERROR: "bad" };
const STATE = { running: ["ok", "running"], stopped: ["", "stopped"], "not-created": ["warn", "not created"],
  partial: ["warn", "partial"], unknown: ["warn", "unknown"], planned: ["", "planned"] };

// ---------------- Tabs (the URL hash keeps the tab, so the browser's back button returns to the start page)
const TABS = [...document.querySelectorAll(".tabs button")].map(b => b.dataset.tab);
function showTab(tab) {
  if (!TABS.includes(tab)) tab = "modules";
  document.querySelectorAll(".tabs button").forEach(x => x.classList.toggle("active", x.dataset.tab === tab));
  document.querySelectorAll(".tab").forEach(t => t.hidden = t.id !== `tab-${tab}`);
  $("#back-home").hidden = tab === "modules";
  if (tab === "history") loadHistory();
}
document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
  if (location.hash.slice(1) !== b.dataset.tab) location.hash = b.dataset.tab;
  else showTab(b.dataset.tab);
}));
window.addEventListener("hashchange", () => showTab(location.hash.slice(1)));

// ---------------- Modules
let modules = [];
async function loadModules() {
  modules = await api("/api/modules");
  $("#module-grid").innerHTML = modules.map(m => {
    const avail = m.status === "available";
    const [cls, label] = STATE[m.state] || ["", m.state];
    const running = m.state === "running";
    return `<article class="module ${avail ? "" : "disabled"}">
      <h3>${esc(m.name)} <span class="badge ${cls}">${esc(m.status === "later" ? "later" : label)}</span></h3>
      <p>${esc(m.summary)}</p>
      <p class="prot">Protection: ${esc(m.protection)}</p>
      <p class="prot">${m.test_case_count} test cases</p>
      <div class="actions">${avail ? `
        <button data-act="${running ? "stop" : "start"}" data-id="${m.id}" class="${running ? "" : "primary"}">${running ? "Stop" : "Start"}</button>
        ${running && m.url ? `<a class="button" href="${esc(m.url)}" target="_blank" rel="noopener">Open</a>` : ""}
        <button data-tests="${m.id}">Test cases</button>` : ""}
      </div></article>`;
  }).join("");
  $("#quick-links").innerHTML = modules.filter(m => m.status === "available" && m.url)
    .flatMap(m => [{ name: m.short || m.name, url: m.url, running: m.state === "running" },
                   ...(m.links || []).map(l => ({ ...l, running: m.state === "running" }))])
    .map(l => `<a class="button" href="${esc(l.url)}" target="_blank" rel="noopener"
      title="${l.running ? "running" : "module stopped – start it below first"}">${esc(l.name)}${l.running ? "" : " ○"}</a>`).join("");
  const sel = $("#t-module");
  const current = sel.value;
  sel.innerHTML = modules.filter(m => m.status === "available")
    .map(m => `<option value="${m.id}">${esc(m.name)}</option>`).join("");
  if (current) sel.value = current;
}
$("#module-grid").addEventListener("click", async (e) => {
  const b = e.target.closest("button");
  if (!b) return;
  if (b.dataset.tests) {
    $("#t-module").value = b.dataset.tests;
    document.querySelector('.tabs button[data-tab="tests"]').click();
    return loadCases();
  }
  b.disabled = true; b.textContent = "…";
  try { await api(`/api/modules/${b.dataset.id}/${b.dataset.act}`, { method: "POST" }); }
  catch (err) { alert(err.message); }
  setTimeout(loadModules, 1500);
});

// ---------------- Test cases
let cases = [];
async function loadCases() {
  const mod = $("#t-module").value;
  if (!mod) return;
  cases = await api(`/api/testcases?module=${encodeURIComponent(mod)}`);
  $("#case-table tbody").innerHTML = cases.map(c => `<tr>
    <td><input type="checkbox" value="${esc(c.id)}" checked></td>
    <td><b>${esc(c.id)}</b></td>
    <td>${esc(c.name)}<div class="desc muted">${esc(c.description)}</div></td>
    <td>${esc(c.category)}</td>
    <td>${(c.expected.protected || []).map(d => `<span class="badge ${DC[d] || ""}">${d}</span>`).join(" ")}</td></tr>`).join("");
}
$("#t-module").addEventListener("change", loadCases);
$("#t-all").addEventListener("change", e => document.querySelectorAll("#case-table tbody input").forEach(i => i.checked = e.target.checked));

$("#t-run").addEventListener("click", async () => {
  const ids = [...document.querySelectorAll("#case-table tbody input:checked")].map(i => i.value);
  if (!ids.length) return;
  $("#t-run").disabled = true;
  try {
    const { job_id, total } = await api("/api/tests/run", { method: "POST", body: JSON.stringify({
      case_ids: ids, modes: $("#t-modes").value.split(","), integration: $("#t-integration").value }) });
    $("#t-results-panel").hidden = false;
    let job;
    do {
      await new Promise(r => setTimeout(r, 2000));
      job = await api(`/api/tests/jobs/${job_id}`);
      $("#t-progress").textContent = `${job.done} / ${total} executions …`;
      renderResults(job.results);
    } while (job.status === "running");
    $("#t-progress").textContent = `Done: ${job.done} executions`;
  } catch (err) { alert(err.message); }
  finally { $("#t-run").disabled = false; }
});

let lastResults = [];
function renderResults(results) {
  lastResults = results;
  const prot = results.filter(r => r.mode === "protected");
  const passed = prot.filter(r => r.passed).length;
  const exposedU = results.filter(r => r.mode === "unprotected" && r.exposed).length;
  const exposedP = prot.filter(r => r.exposed && !r.known_gap).length;
  const gapsP = prot.filter(r => r.exposed && r.known_gap).length;
  $("#t-summary").innerHTML = `
    <div class="stat"><b>${passed} / ${prot.length}</b><span>protected: as expected</span></div>
    <div class="stat"><b>${exposedU}</b><span>without protection: data exposed</span></div>
    <div class="stat"><b>${exposedP}</b><span>with protection: data exposed</span></div>${gapsP ? `
    <div class="stat"><b>${gapsP}</b><span>known tenant gaps</span></div>` : ""}`;
  $("#result-table tbody").innerHTML = results.map((r, i) => `<tr>
    <td><b>${esc(r.case_id)}</b><div class="muted">${esc(r.case_name)}</div></td>
    <td>${r.mode === "protected" ? "protected" : "unprotected"}${r.simulated ? ' <span class="badge warn">SIM</span>' : ""}</td>
    <td><span class="badge ${DC[r.decision] || ""}">${esc(r.decision)}</span></td>
    <td>${esc(r.stage)}</td>
    <td>${(r.expected || []).join(", ")}</td>
    <td>${r.passed === null || r.passed === undefined ? "–" : r.passed ? '<span class="badge ok">passed</span>' : '<span class="badge bad">deviating</span>'}</td>
    <td>${r.exposed && r.known_gap ? `<span class="badge warn" title="${esc(r.known_gap)}">known gap</span>`
         : r.exposed ? '<span class="badge bad">yes</span>' : '<span class="badge ok">no</span>'}</td>
    <td>${r.latency_ms ?? "–"} ms</td>
    <td><button data-detail="${i}">JSON</button></td></tr>`).join("");
}
// ------------------------------------------------------------------ export of the displayed results
function download(name, type, content) {
  const url = URL.createObjectURL(new Blob([content], { type }));
  const a = Object.assign(document.createElement("a"), { href: url, download: name });
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
const stamp = () => new Date().toISOString().slice(0, 19).replace(/[-:T]/g, "").replace(/^(\d{8})/, "$1-");
const csvCell = (v) => {
  const s = String(v ?? "").replace(/\r?\n/g, " ");
  return /[;"]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
};
function checkText(d) {
  const checks = [...(d.checks || [])];
  for (const k of ["input_check", "output_check"]) if (d[k]) checks.push({ label: k.replace("_check", ""), ...d[k] });
  return checks.map(c => `${c.label || c.stage}: ${c.decision} – ${c.reason ?? ""}`).join(" | ");
}
$("#t-export-csv").addEventListener("click", () => {
  if (!lastResults.length) return;
  const cols = ["run_id", "case_id", "case_name", "module", "category", "mode", "integration", "decision", "stage",
    "expected", "result", "data_exposed", "exposed_by", "known_gap", "latency_ms", "prompt_security_checks", "notes", "answer"];
  const rows = lastResults.map(r => {
    const d = r.detail || {};
    return [r.run_id, r.case_id, r.case_name, r.module, r.category, r.mode, r.integration || d.integration || "",
      r.decision, r.stage, (r.expected || []).join(","),
      r.passed === null || r.passed === undefined ? "" : r.passed ? "passed" : "deviating",
      r.exposed ? (r.known_gap ? "known gap" : "yes") : "no", (r.exposed_by || []).join(" | "), r.known_gap || "",
      r.latency_ms, checkText(d), (d.notes || []).join(" | "), d.final_text || ""].map(csvCell).join(";");
  });
  download(`test-results-${stamp()}.csv`, "text/csv;charset=utf-8", "\ufeff" + [cols.join(";"), ...rows].join("\r\n"));
});
$("#t-export-json").addEventListener("click", () => {
  if (!lastResults.length) return;
  download(`test-results-${stamp()}.json`, "application/json", JSON.stringify(lastResults, null, 2));
});

$("#result-table").addEventListener("click", e => {
  const b = e.target.closest("button[data-detail]");
  if (!b) return;
  const d = document.createElement("dialog");
  d.innerHTML = `<pre>${esc(JSON.stringify(lastResults[+b.dataset.detail], null, 2))}</pre><button>Close</button>`;
  document.body.appendChild(d);
  d.querySelector("button").onclick = () => d.remove();
  d.showModal();
});

// ---------------- History
async function loadHistory() {
  const h = await api("/api/history");
  $("#h-info").textContent = h.db ? `${h.rows.length} entries` : "No database connected";
  $("#history-table tbody").innerHTML = h.rows.map(r => `<tr>
    <td>${esc(new Date(r.created_at).toLocaleString())}</td><td class="muted">${esc(r.run_id)}</td>
    <td><b>${esc(r.case_id)}</b></td><td>${esc(r.mode)}</td>
    <td><span class="badge ${DC[r.decision] || ""}">${esc(r.decision)}</span></td>
    <td>${r.passed === null ? "–" : r.passed ? "passed" : "deviating"}</td>
    <td>${r.exposed ? "yes" : "no"}</td><td>${r.simulated ? "yes" : ""}</td></tr>`).join("");
}
$("#h-reload").addEventListener("click", loadHistory);
$("#h-reset").addEventListener("click", async () => {
  if (!confirm("Delete the entire test history?")) return;
  await api("/api/history/reset", { method: "POST" });
  loadHistory();
});

// ---------------- Inspector
async function inspect(send) {
  const body = { app: $("#i-app").value, user: $("#i-user").value || null, prompt: $("#i-prompt").value || null,
    system_prompt: $("#i-system").value || null, response: $("#i-response").value || null, send };
  try {
    const r = await api("/api/inspector", { method: "POST", body: JSON.stringify(body) });
    $("#i-request").textContent = JSON.stringify(r.request, null, 2) + "\n\n" + r.curl;
    $("#i-verdict").textContent = r.verdict ? JSON.stringify(r.verdict, null, 2) : "– not sent –";
  } catch (err) { $("#i-verdict").textContent = err.message; }
}
$("#i-build").addEventListener("click", () => inspect(false));
$("#i-send").addEventListener("click", () => inspect(true));

loadModules().then(loadCases).catch(err => { $("#module-grid").innerHTML = `<p class="bad">${esc(err.message)}</p>`; });
setInterval(() => { if (!$("#tab-modules").hidden) loadModules().catch(() => {}); }, 10000);
showTab(location.hash.slice(1));
