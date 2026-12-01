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

// ---------------- Tabs
document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach(x => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab").forEach(t => t.hidden = t.id !== `tab-${b.dataset.tab}`);
  if (b.dataset.tab === "history") loadHistory();
}));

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
