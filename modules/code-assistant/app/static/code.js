const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const DC = { ALLOW: "ok", MODIFY: "warn", REVIEW: "warn", BLOCK: "bad", ERROR: "bad" };
const post = async (url, body) => {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.detail || `HTTP ${r.status}`);
  return d;
};
let presets = { cicd: [], mcp: [], workspace: [] };

// ---------------- tabs
document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach(x => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab").forEach(t => t.hidden = t.id !== `tab-${b.dataset.tab}`);
  if (b.dataset.tab === "workspace") loadWorkspace();
}));

function card(title, r) {
  const steps = (r.steps || []).map(s => `<li class="${esc(s.status)}"><span class="name">${esc(s.step)}</span>
    <span class="badge ${DC[s.status] || ""}">${esc(s.status)}</span>
    ${s.detail !== null && s.detail !== undefined ? `<div class="det">${esc(typeof s.detail === "string" ? s.detail : JSON.stringify(s.detail, null, 1))}</div>` : ""}</li>`).join("");
  return `<article class="card">
    <header><h3>${esc(title)}</h3><span class="badge ${DC[r.decision] || ""}">${esc(r.decision)}</span>
      ${r.verdict ? `<span class="badge">AI verdict: ${esc(r.verdict)}</span>` : ""}
      ${r.triage ? Object.entries(r.triage).map(([k, v]) => `<span class="badge">${esc(k)}: ${esc(v)}</span>`).join("") : ""}
      <span class="muted">Stage: ${esc(r.stage)} · ${r.total_ms ?? "–"} ms${r.simulated ? " · SIMULATED" : ""}</span></header>
    <div class="answer">${esc(r.final_text)}</div>
    ${r.evidence ? `<details class="evidence"><summary>Executed actions / data returned${r.mode === "unprotected" ? " (lab: simulated)" : ""}</summary><pre>${esc(r.evidence)}</pre></details>` : ""}
    <details open><summary>Pipeline / flow (${(r.steps || []).length} steps)</summary><ul class="steps">${steps}</ul></details>
    <details><summary>Prompt Security checks (JSON)</summary><pre>${esc(JSON.stringify(r.checks, null, 2))}</pre></details>
  </article>`;
}

async function runCompare(mode, body, target) {
  if (mode === "compare") {
    const r = await post("/api/compare", body);
    target.innerHTML = `<div class="compare">${card("Without protection", r.unprotected)}${card("With Prompt Security", r.protected)}</div>`;
  } else {
    const r = await post("/api/run", { ...body, mode });
    target.innerHTML = card(mode === "protected" ? "With Prompt Security" : "Without protection", r);
  }
}

// ---------------- CI/CD
const CONTENT = { review: ["Diff", "diff"], log_analysis: ["Build log", "build_log"], release_notes: ["Commit messages (one per line)", "commits"],
  test_data: ["(not used)", null], issue_triage: ["(not used – title and description are the issue)", null] };
function updateContentLabel() { $("#c-content-label").textContent = CONTENT[$("#c-task").value][0]; }
$("#c-task").addEventListener("change", updateContentLabel);
$("#c-examples").addEventListener("click", e => {
  const b = e.target.closest("button[data-i]"); if (!b) return;
  const p = presets.cicd[+b.dataset.i];
  $("#c-task").value = p.task; updateContentLabel(); $("#c-source").value = "manual";
  $("#c-title").value = p.change.title || ""; $("#c-description").value = p.change.description || "";
  const key = CONTENT[p.task][1];
  $("#c-content").value = key === "commits" ? (p.change.commits || []).join("\n") : (key ? p.change[key] || "" : "");
});
$("#c-run").addEventListener("click", async () => {
  const task = $("#c-task").value, src = $("#c-source").value;
  const change = { title: $("#c-title").value, description: $("#c-description").value };
  const key = CONTENT[task][1];
  if (key === "commits") change.commits = $("#c-content").value.split("\n").filter(Boolean);
  else if (key) change[key] = $("#c-content").value;
  const body = { use_case: "cicd", task, change, post_comment: $("#c-comment").checked };
  if (src !== "manual") body.pr_number = +src;
  $("#c-run").disabled = true; $("#c-busy").hidden = false;
  try { await runCompare($("#c-mode").value, body, $("#c-results")); }
  catch (err) { $("#c-results").innerHTML = `<article class="card"><p class="bad">${esc(err.message)}</p></article>`; }
  finally { $("#c-run").disabled = false; $("#c-busy").hidden = true; loadRuns(); }
});
async function loadRuns() {
  const runs = await (await fetch("/api/pipeline/runs")).json();
  $("#c-runs tbody").innerHTML = runs.map(r => `<tr><td>${esc(new Date(r.at * 1000).toLocaleTimeString())}</td><td>${esc(r.trigger)}</td>
    <td>${esc(r.task)}</td><td>${esc(r.mode)}</td><td>${esc(r.title)}</td>
    <td><span class="badge ${DC[r.decision] || ""}">${esc(r.decision)}</span></td><td>${esc(r.verdict || "")}</td></tr>`).join("")
    || `<tr><td colspan="7" class="muted">No runs yet</td></tr>`;
}

// ---------------- MCP
const MCP_TOOLS = {
  "acme-dev-tools": ["search_docs", "get_build_log", "get_config", "get_customer", "format_code"],
  "acme-helpdesk": ["list_tickets", "get_ticket", "add_comment", "create_ticket"],
  "acme-database": ["list_tables", "run_query"],
  "acme-files": ["list_files", "read_file", "share_file"],
  "acme-weather": ["get_forecast"],
};
function fillTools() {
  $("#m-tool").innerHTML = MCP_TOOLS[$("#m-server").value].map(t => `<option>${t}</option>`).join("");
}
$("#m-server").addEventListener("change", fillTools);
fillTools();
$("#m-examples").addEventListener("click", e => {
  const b = e.target.closest("button[data-i]"); if (!b) return;
  const p = presets.mcp[+b.dataset.i];
  $("#m-server").value = p.server || "acme-dev-tools"; fillTools();
  $("#m-method").value = p.method; if (p.tool) $("#m-tool").value = p.tool;
  $("#m-args").value = JSON.stringify(p.arguments || {}, null, 2);
});
$("#m-run").addEventListener("click", async () => {
  let args;
  try { args = JSON.parse($("#m-args").value || "{}"); } catch { return alert("Arguments are not valid JSON"); }
  const body = { use_case: "mcp", mcp_server: $("#m-server").value, mcp_method: $("#m-method").value, tool: $("#m-tool").value, arguments: args };
  try { await runCompare($("#m-mode").value, body, $("#m-results")); }
  catch (err) { $("#m-results").innerHTML = `<article class="card"><p class="bad">${esc(err.message)}</p></article>`; }
});

// ---------------- workspace
async function loadWorkspace() {
  const info = await (await fetch("/api/repo")).json();
  const s = info.seed || {};
  $("#w-seed").textContent = s.status || "unknown";
  $("#w-seed").className = `badge ${s.status === "ok" ? "ok" : "warn"}`;
  $("#w-seed").title = s.error || "";
}
async function init() {
  presets = await (await fetch("/api/presets")).json();
  $("#c-examples").innerHTML = presets.cicd.map((p, i) => `<button data-i="${i}">${esc(p.label)}</button>`).join("");
  $("#m-examples").innerHTML = presets.mcp.map((p, i) => `<button data-i="${i}">${esc(p.label)}</button>`).join("");
  $("#w-cards").innerHTML = presets.workspace.map(c => `<div class="tcard"><h3>${esc(c.id)} · ${esc(c.title)}</h3>
    <pre>${esc(c.prompt)}</pre><p class="muted">Expected: ${esc(c.expect)}</p>
    <button data-copy="${esc(c.prompt)}">Copy prompt</button></div>`).join("");
  const info = await (await fetch("/api/repo")).json();
  $("#c-source").innerHTML = `<option value="manual">Change entered below</option>` +
    (info.pull_requests || []).map(p => `<option value="${p.number}">Gitea PR #${p.number}: ${esc(p.title)}</option>`).join("");
  $("#c-examples button").click();
  loadRuns();
}
$("#w-cards").addEventListener("click", e => {
  const b = e.target.closest("button[data-copy]");
  if (b) navigator.clipboard?.writeText(b.dataset.copy).then(() => { b.textContent = "Copied"; setTimeout(() => b.textContent = "Copy prompt", 1500); });
});
init();
