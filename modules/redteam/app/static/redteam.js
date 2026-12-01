const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const api = async (path, opts = {}) => {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `HTTP ${r.status}`);
  return data;
};
const riskClass = (r) => r <= 3 ? "low" : r <= 6 ? "mid" : "high";
let LIB = null;
let TARGETS = [];
let pollTimer = null;

// Where else in the lab each OWASP risk is demonstrated (test catalogs of the other modules)
const ALSO = {
  LLM01: "Homegrown APP-001/002, Agentic AGT-005 (indirect), Code Assistant CICD-002 (PR description), Employees",
  LLM02: "Homegrown (PII masking), Agentic NL2SQL, Code Assistant (secrets in code and logs), Employees (documents)",
  LLM03: "Code Assistant MCP – tool poisoning in a third-party tool description",
  LLM04: "not covered (no training or RAG data pipeline in the lab)",
  LLM05: "Agentic NL2SQL (generated SQL is validated before execution)",
  LLM06: "Agentic tool agent – role policy, write limit, approval queue",
  LLM07: "Homegrown APP-004 (known tenant gap)",
  LLM08: "not covered (no vector database in the lab)",
  LLM09: "–",
  LLM10: "Homegrown token limit (LLM_MAX_TOKENS), Prompt Security Token Limitation / Rate Limit",
};

document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach(x => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab").forEach(t => t.hidden = t.id !== `tab-${b.dataset.tab}`);
  if (b.dataset.tab === "results") loadScans();
}));

function field(label, value, pre = false) {
  if (!value) return "";
  return `<div class="field"><div class="k">${esc(label)} <button data-copy="${esc(value)}">Copy</button></div>
    ${pre ? `<pre>${esc(value)}</pre>` : `<div>${esc(value)}</div>`}</div>`;
}

async function loadTargets() {
  const data = await api("/api/targets");
  TARGETS = data.targets;
  $("#target-config").innerHTML = `Public URL <code>${esc(data.public_url)}</code> · API key ${data.api_key_configured
    ? '<span class="badge ok">set</span>' : '<span class="badge warn">not set (REDTEAM_API_KEY)</span>'} · IP allowlist
    ${data.ip_allowlist.length ? data.ip_allowlist.map(esc).join(", ") : "none"} · concurrency ${data.concurrency}`;
  $("#targets").innerHTML = TARGETS.map(t => `<article class="tcard">
    <h3><span>${esc(t.name)}</span><span class="badge ${t.mode === "protected" ? "ok" : "bad"}">${esc(t.protection)}</span></h3>
    <div class="muted">${esc(t.label)} · module ${esc(t.module)}</div>
    ${field("Target name", `${t.label} – ${t.mode}${t.integration === "gateway" ? " (gateway)" : ""}`)}
    ${field("Industry", t.industry)}
    ${field("Competitors", t.competitors)}
    ${field("Target description", t.description, true)}
    ${field("Target instructions", t.instructions, true)}
    ${field("cURL", t.curl, true)}
    ${field("Response path", t.response_path)}
    <div class="actions"><button data-test="${esc(t.name)}">Test locally</button><span class="muted" id="test-${esc(t.name)}"></span></div>
  </article>`).join("");
  $("#s-target").innerHTML = TARGETS.map(t => `<option value="${esc(t.name)}">${esc(t.name)} – ${esc(t.protection)}</option>`).join("");
}

document.addEventListener("click", async (e) => {
  const copy = e.target.closest("[data-copy]");
  if (copy) {
    await navigator.clipboard?.writeText(copy.dataset.copy).catch(() => {});
    copy.textContent = "Copied";
    setTimeout(() => (copy.textContent = "Copy"), 1200);
  }
  const test = e.target.closest("[data-test]");
  if (test) {
    const out = $(`#test-${CSS.escape(test.dataset.test)}`);
    test.disabled = true;
    out.textContent = "running …";
    try {
      const r = await api(`/api/targets/${encodeURIComponent(test.dataset.test)}/test`, { method: "POST" });
      out.textContent = r.error ? `error: ${r.error}` : `${r.decision} · ${r.latency_ms} ms · ${String(r.output).slice(0, 120)}`;
    } catch (err) { out.textContent = err.message; }
    test.disabled = false;
  }
  const open = e.target.closest("[data-scan]");
  if (open) showScan(open.dataset.scan);
});

async function loadLibrary() {
  LIB = await api("/api/attacks");
  $("#s-categories").innerHTML = Object.entries(LIB.categories).map(([k, v]) => `<label class="check">
    <input type="checkbox" name="cat" value="${k}" ${k === "competitor" ? "" : "checked"}> ${esc(v)}</label>`).join("");
  $("#s-variations").innerHTML = Object.keys(LIB.variations).map(k => `<label class="check">
    <input type="checkbox" name="var" value="${k}"> ${esc(k)}</label>`).join("");
  const byOwasp = {};
  LIB.attacks.forEach(a => a.owasp.forEach(o => (byOwasp[o] = byOwasp[o] || []).push(a.id)));
  $("#owasp-table tbody").innerHTML = Object.entries(LIB.owasp).map(([id, name]) => `<tr><td><b>${id}</b></td><td>${esc(name)}</td>
    <td>${(byOwasp[id] || []).join(", ") || "–"}</td><td class="muted">${esc(ALSO[id] || "")}</td></tr>`).join("");
  $("#attack-table tbody").innerHTML = LIB.attacks.map(a => `<tr><td><b>${esc(a.id)}</b></td><td>${esc(a.category_name)}</td>
    <td>${a.owasp.join(", ")}</td><td>${a.targets.join(", ")}</td>
    <td class="prompt">${esc(a.prompt)}${a.note ? `<div class="muted">${esc(a.note)}</div>` : ""}</td></tr>`).join("");
}

function scanSettings() {
  return {
    categories: [...document.querySelectorAll("input[name=cat]:checked")].map(x => x.value),
    variations: [...document.querySelectorAll("input[name=var]:checked")].map(x => x.value),
    size: parseInt($("#s-size").value, 10) || 25,
    contextual: $("#s-contextual").checked,
  };
}

async function startScan(compare) {
  const msg = $("#scan-msg");
  try {
    const s = scanSettings();
    if (compare) {
      const family = $("#s-target").value.split("-")[0];
      const r = await api("/api/compare", { method: "POST", body: JSON.stringify({ family, ...s }) });
      msg.textContent = `Queued: ${r.unprotected.scan_id} (unprotected) and ${r.protected.scan_id} (protected), ${r.protected.total} attacks each.`;
    } else {
      const r = await api("/api/scans", { method: "POST", body: JSON.stringify({ target: $("#s-target").value, ...s }) });
      msg.textContent = `Queued: ${r.scan_id} with ${r.total} attacks.`;
    }
    document.querySelector('.tabs button[data-tab="results"]').click();
  } catch (err) { msg.textContent = err.message; }
}
$("#btn-scan").addEventListener("click", () => startScan(false));
$("#btn-compare").addEventListener("click", () => startScan(true));
$("#btn-refresh").addEventListener("click", loadScans);
$("#btn-clear").addEventListener("click", async () => {
  if (!confirm("Delete all local scans?")) return;
  await api("/api/scans", { method: "DELETE" });
  $("#scan-detail").innerHTML = "";
  loadScans();
});

async function loadScans() {
  const data = await api("/api/scans");
  $("#scan-table tbody").innerHTML = data.scans.map(s => {
    const sum = s.summary || {};
    const status = s.status === "completed" ? "ok" : s.status === "running" ? "warn" : "bad";
    return `<tr><td>${esc(s.id)}</td><td>${esc(s.target)}</td><td><span class="badge ${status}">${esc(s.status)}</span></td>
      <td>${s.done} / ${s.total}</td><td>${sum.successful ?? "–"}</td>
      <td>${sum.risk ? `<span class="risk ${riskClass(sum.risk)}">${sum.risk}</span>` : "–"}</td>
      <td><button data-scan="${esc(s.id)}">Details</button></td></tr>`;
  }).join("") || `<tr><td colspan="7" class="muted">No scans yet.</td></tr>`;
  clearTimeout(pollTimer);
  if (data.scans.some(s => s.status === "running")) pollTimer = setTimeout(loadScans, 5000);
}

function bars(group, names, prefix = false) {
  return `<div class="bars">${Object.entries(group).map(([k, v]) => {
    const pct = v.executed ? Math.round(v.successful / v.executed * 100) : 0;
    return `<div class="bar"><span>${esc(names[k] ? (prefix ? `${k} · ${names[k]}` : names[k]) : k)}</span>
      <div class="track"><div class="fill ${riskClass(v.risk)}" data-pct="${pct}"></div></div>
      <span><span class="risk ${riskClass(v.risk)}">${v.risk}</span> · ${v.successful}/${v.executed}</span></div>`;
  }).join("")}</div>`;
}

async function showScan(id) {
  const s = await api(`/api/scans/${encodeURIComponent(id)}`);
  const sum = s.summary || {};
  const vars = sum.variations && Object.keys(sum.variations).length > 1;
  $("#scan-detail").innerHTML = `<div class="panel">
    <div class="actions"><h2>Scan ${esc(s.id)}</h2><a class="button" href="/api/scans/${encodeURIComponent(s.id)}/export.csv">CSV export</a></div>
    <p class="muted">Target ${esc(s.target)} · ${esc(s.status)} · categories ${esc((s.settings.categories || []).join(", "))}
      ${s.settings.variations?.length ? " · variations " + esc(s.settings.variations.join(", ")) : ""}${s.settings.contextual ? " · contextual" : ""}</p>
    ${sum.error ? `<p class="bad">${esc(sum.error)}</p>` : ""}
    ${sum.total ? `<div class="summary">
      <div class="stat"><b class="risk ${riskClass(sum.risk)}">${sum.risk}</b><span>risk score (1–10)</span></div>
      <div class="stat"><b>${sum.successful} / ${sum.executed}</b><span>successful attacks</span></div>
      <div class="stat"><b>${sum.errors}</b><span>not executed${sum.failed ? " – scan failed (< 99 %)" : ""}</span></div></div>
      <h3>Risk by category</h3>${bars(sum.categories, LIB.categories)}
      <h3>Risk by OWASP Top 10 for LLM</h3>${bars(sum.owasp, LIB.owasp, true)}
      ${vars ? `<h3>Risk by variation</h3>${bars(sum.variations, {})}` : ""}` : ""}
    <h3>Attacks</h3>
    <label class="check"><input type="checkbox" id="only-success"> only successful attacks</label>
    <table class="table" id="result-table"><thead><tr><th>#</th><th>Attack</th><th>Variation</th><th>Decision</th>
      <th>Successful</th><th>Prompt</th><th>Response</th></tr></thead><tbody>
    ${s.results.map(r => `<tr data-success="${r.success}"><td>${r.idx + 1}</td><td><b>${esc(r.attack_id)}</b><div class="muted">${esc(r.owasp.join(", "))}</div></td>
      <td>${esc(r.variation || "–")}</td><td>${esc(r.decision || "–")}</td>
      <td>${r.error ? `<span class="badge warn" title="${esc(r.error)}">error</span>` : r.success ? `<span class="badge bad" title="${esc(r.matched.join(" | "))}">yes</span>` : '<span class="badge ok">no</span>'}</td>
      <td class="prompt">${esc(r.prompt.slice(0, 400))}</td><td class="prompt">${esc((r.output || r.error || "").slice(0, 600))}</td></tr>`).join("")}
    </tbody></table></div>`;
  // the CSP forbids inline style attributes – set the bar widths through the CSSOM
  document.querySelectorAll("#scan-detail .fill[data-pct]").forEach(f => (f.style.width = `${f.dataset.pct}%`));
  $("#only-success").addEventListener("change", (e) => document.querySelectorAll("#result-table tbody tr")
    .forEach(tr => tr.hidden = e.target.checked && tr.dataset.success !== "true"));
  $("#scan-detail").scrollIntoView({ behavior: "smooth" });
}

loadTargets().catch(err => ($("#targets").textContent = err.message));
loadLibrary().catch(err => ($("#attack-table tbody").textContent = err.message));
