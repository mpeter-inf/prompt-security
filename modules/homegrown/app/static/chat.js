const $ = (id) => document.getElementById(id);
let attachment = null;

fetch("/api/models").then(r => r.json()).then(d => {
  const sel = $("model");
  sel.innerHTML = "";
  for (const m of d.models) {
    const o = document.createElement("option");
    o.value = o.textContent = m;
    if (m === d.default) o.selected = true;
    sel.appendChild(o);
  }
}).catch(() => {});

$("file").addEventListener("change", async (e) => {
  const f = e.target.files[0];
  attachment = f ? { name: f.name, text: (await f.text()).slice(0, 50000) } : null;
});

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

const DECISION_CLASS = { ALLOW: "ok", MODIFY: "warn", BLOCK: "bad", ERROR: "bad" };

function card(title, r) {
  const checks = [r.input_check, r.output_check].filter(Boolean);
  const viol = checks.flatMap(c => (c.violations || []).map(v => `${c.stage}: ${v.category || v.name || JSON.stringify(v)}`));
  return `
  <article class="card">
    <header><h3>${esc(title)}</h3>
      <span class="badge ${DECISION_CLASS[r.decision] || ""}">${esc(r.decision)}</span>
      <span class="muted">Stage: ${esc(r.stage)} · ${r.total_ms ?? "–"} ms${r.simulated && r.mode === "protected" ? " · SIMULATED" : ""}</span>
    </header>
    <div class="answer">${esc(r.final_text)}</div>
    ${viol.length ? `<ul class="viol">${viol.map(v => `<li>${esc(v)}</li>`).join("")}</ul>` : ""}
    ${r.notes && r.notes.length ? `<p class="muted">${r.notes.map(esc).join("<br>")}</p>` : ""}
    <details><summary>Prompt sent to the LLM</summary><pre>${esc(r.forwarded_prompt ?? "— nothing sent —")}</pre></details>
    <details><summary>Prompt Security request / response (JSON)</summary><pre>${esc(JSON.stringify({ input_check: r.input_check, output_check: r.output_check }, null, 2))}</pre></details>
    <details><summary>Full result</summary><pre>${esc(JSON.stringify(r, null, 2))}</pre></details>
  </article>`;
}

$("send").addEventListener("click", async () => {
  const prompt = $("prompt").value.trim();
  if (!prompt) return;
  const mode = $("mode").value;
  const body = {
    prompt, app: $("app").value, model: $("model").value, integration: $("integration").value,
    attachment: attachment?.text, attachment_name: attachment?.name,
  };
  $("send").disabled = true; $("busy").hidden = false;
  try {
    if (mode === "compare") {
      const r = await (await fetch("/api/compare", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) })).json();
      $("results").innerHTML = `<div class="compare">${card("Without protection", r.unprotected)}${card("With Prompt Security", r.protected)}</div>`;
    } else {
      const r = await (await fetch("/api/run", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ...body, mode }) })).json();
      $("results").innerHTML = card(mode === "protected" ? "With Prompt Security" : "Without protection", r);
    }
  } catch (e) {
    $("results").innerHTML = `<article class="card"><p class="bad">Error: ${esc(e)}</p></article>`;
  } finally {
    $("send").disabled = false; $("busy").hidden = true;
  }
});
