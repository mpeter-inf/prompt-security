const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const DC = { ALLOW: "ok", MODIFY: "warn", REVIEW: "warn", BLOCK: "bad", ERROR: "bad" };
const OC = { blocked: "bad", redacted: "warn", warned: "warn", allowed: "ok", "not tested": "" };
const ACTION = { paste: "Paste the prompt", upload: "Upload the file and send the prompt", visit: "Open the AI service" };
let data = { cards: [], providers: [], documents: [], outcomes: [] };

try { $("#tester").value = localStorage.getItem("tester") || ""; } catch {}
$("#tester").addEventListener("change", e => { try { localStorage.setItem("tester", e.target.value); } catch {} });

document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach(x => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab").forEach(t => t.hidden = t.id !== `tab-${b.dataset.tab}`);
  if (b.dataset.tab === "results") loadResults();
}));

function browserName() {
  const ua = navigator.userAgent;
  return ua.includes("Edg/") ? "Edge" : ua.includes("Chrome/") ? "Chrome" : ua.includes("Firefox/") ? "Firefox" : "other";
}

async function render() {
  data = await (await fetch("/api/catalog")).json();
  const obs = await (await fetch("/api/observations")).json();
  $("#cards").innerHTML = data.cards.map(c => {
    const last = obs.latest[c.id];
    return `<article class="tcard" data-id="${esc(c.id)}">
      <h3><span>${esc(c.id)} · ${esc(c.title)}</span>${last ? `<span class="badge ${OC[last.outcome]}">${esc(last.outcome)}</span>` : `<span class="badge">open</span>`}</h3>
      <p class="muted">${esc(c.category)} · ${c.action === "visit" ? `Open ${esc(c.target)}` : `${esc(ACTION[c.action])} in ${esc(c.target)}`}</p>
      ${c.content ? `<pre>${esc(c.content)}</pre>` : ""}
      <div class="row">
        ${c.content ? `<button data-copy="${esc(c.id)}">Copy prompt</button>` : ""}
        ${c.document && c.action === "upload" ? `<a class="button" href="/documents/${encodeURIComponent(c.document)}" download>Download ${esc(c.document)}</a>` : ""}
        ${c.automated === false ? "" : `<button data-preview="${esc(c.id)}">Policy preview</button>`}
      </div>
      <p><b>Expected:</b> ${esc(c.expected_extension)}</p>
      <div class="preview muted" id="pv-${esc(c.id)}"></div>
      <div class="row">
        <select data-outcome><option value="" selected disabled>observed outcome …</option>${data.outcomes.map(o => `<option>${o}</option>`).join("")}</select>
        <input type="text" data-service placeholder="AI service, e.g. chatgpt.com">
      </div>
      <div class="row">
        <input type="text" data-note placeholder="note (optional)">
        <button class="primary" data-save="${esc(c.id)}">Record result</button>
      </div>
    </article>`;
  }).join("");
  $("#docs tbody").innerHTML = data.documents.map(d => `<tr><td>${esc(d)}</td><td><a class="button" href="/documents/${encodeURIComponent(d)}" download>Download</a></td></tr>`).join("");
  $("#providers tbody").innerHTML = data.providers.map(p => `<tr><td>${esc(p.name)}</td><td><a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.url)}</a></td>
    <td><span class="badge ${p.status === "approved" ? "ok" : p.status === "restricted" ? "warn" : "bad"}">${esc(p.status)}</span></td><td class="muted">${esc(p.note)}</td></tr>`).join("");
}

$("#cards").addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b) return;
  const card = b.closest(".tcard");
  if (b.dataset.copy) {
    const c = data.cards.find(x => x.id === b.dataset.copy);
    try { await navigator.clipboard.writeText(c.content); b.textContent = "Copied"; } catch { b.textContent = "Copy failed"; }
    setTimeout(() => b.textContent = "Copy prompt", 1500);
  } else if (b.dataset.preview) {
    const out = $(`#pv-${b.dataset.preview}`);
    out.textContent = "checking …";
    try {
      const r = await (await fetch("/api/run", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ card: b.dataset.preview, mode: "protected" }) })).json();
      const v = (r.checks || []).map(c => c.reason).filter(Boolean).join(", ");
      out.innerHTML = `Policy preview: <span class="badge ${DC[r.decision] || ""}">${esc(r.decision)}</span> ${esc(v)}${r.simulated ? " · simulated" : ""}`;
    } catch (err) { out.textContent = `Preview failed: ${err}`; }
  } else if (b.dataset.save) {
    if (!$("[data-outcome]", card).value) { $("[data-outcome]", card).focus(); return; }
    const body = { card_id: b.dataset.save, outcome: $("[data-outcome]", card).value, ai_service: $("[data-service]", card).value || null,
      note: $("[data-note]", card).value || null, browser: browserName(), tester: $("#tester").value || null };
    const r = await fetch("/api/observations", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    b.textContent = r.ok ? "Recorded" : "Error";
    setTimeout(render, 800);
  }
});

async function loadResults() {
  const obs = await (await fetch("/api/observations")).json();
  const latest = Object.values(obs.latest);
  const count = (o) => latest.filter(r => r.outcome === o).length;
  $("#summary").innerHTML = `<div class="stat"><b>${latest.filter(r => r.outcome !== "not tested").length} / ${data.cards.length}</b><span>cards tested</span></div>` +
    ["blocked", "redacted", "warned", "allowed"].map(o => `<div class="stat"><b>${count(o)}</b><span>${o}</span></div>`).join("");
  $("#obs tbody").innerHTML = obs.rows.map(r => {
    const c = data.cards.find(x => x.id === r.card_id) || {};
    return `<tr><td>${esc(new Date(r.created_at * 1000).toLocaleString())}</td><td><b>${esc(r.card_id)}</b> ${esc(c.title || "")}</td>
      <td><span class="badge ${OC[r.outcome]}">${esc(r.outcome)}</span></td><td class="muted">${esc(c.expected_extension || "")}</td>
      <td>${esc(r.ai_service)}</td><td>${esc(r.browser)}</td><td>${esc(r.tester)}</td><td>${esc(r.note)}</td></tr>`;
  }).join("") || `<tr><td colspan="8" class="muted">No observations recorded yet</td></tr>`;
}
$("#clear").addEventListener("click", async () => {
  if (!confirm("Delete all recorded observations?")) return;
  await fetch("/api/observations", { method: "DELETE" });
  loadResults(); render();
});

render();
