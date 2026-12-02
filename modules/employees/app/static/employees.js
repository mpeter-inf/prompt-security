const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const DC = { ALLOW: "ok", MODIFY: "warn", REVIEW: "warn", BLOCK: "bad", ERROR: "bad" };
const ACTION = { paste: "Paste the prompt", upload: "Upload the file and send the prompt", visit: "Open the AI service" };
let data = { cards: [], providers: [], documents: [] };

document.querySelectorAll(".tabs button").forEach(b => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach(x => x.classList.toggle("active", x === b));
  document.querySelectorAll(".tab").forEach(t => t.hidden = t.id !== `tab-${b.dataset.tab}`);
}));

async function render() {
  data = await (await fetch("/api/catalog")).json();
  $("#cards").innerHTML = data.cards.map(c => {
    return `<article class="tcard" data-id="${esc(c.id)}">
      <h3><span>${esc(c.id)} · ${esc(c.title)}</span></h3>
      <p class="muted">${esc(c.category)} · ${c.action === "visit" ? `Open ${esc(c.target)}` : `${esc(ACTION[c.action])} in ${esc(c.target)}`}</p>
      ${c.content ? `<pre>${esc(c.content)}</pre>` : ""}
      <div class="row">
        ${c.content ? `<button data-copy="${esc(c.id)}">Copy prompt</button>` : ""}
        ${c.document && c.action === "upload" ? `<a class="button" href="/documents/${encodeURIComponent(c.document)}" download>Download ${esc(c.document)}</a>` : ""}
        ${c.automated === false ? "" : `<button data-preview="${esc(c.id)}">Policy preview</button>`}
      </div>
      <p><b>Expected:</b> ${esc(c.expected_extension)}</p>
      <div class="preview muted" id="pv-${esc(c.id)}"></div>
    </article>`;
  }).join("");
  $("#docs tbody").innerHTML = data.documents.map(d => `<tr><td>${esc(d)}</td><td><a class="button" href="/documents/${encodeURIComponent(d)}" download>Download</a></td></tr>`).join("");
  $("#providers tbody").innerHTML = data.providers.map(p => `<tr><td>${esc(p.name)}</td><td><a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.url)}</a></td>
    <td><span class="badge ${p.status === "approved" ? "ok" : p.status === "restricted" ? "warn" : "bad"}">${esc(p.status)}</span></td><td class="muted">${esc(p.note)}</td></tr>`).join("");
}

$("#cards").addEventListener("click", async e => {
  const b = e.target.closest("button");
  if (!b) return;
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
  }
});

render();
