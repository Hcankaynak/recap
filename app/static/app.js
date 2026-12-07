"use strict";
// Recap web UI. Plain JS, no external resources (works on an air-gapped network).

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TS_RE = /^\[?(\d{1,2}:\d{2}(?::\d{2})?)\]?$/;
const STATUS = {
  queued: "Queued", running: "Processing", draft: "Draft – review", published: "Published", failed: "Failed",
};

let settings = null;
let currentId = null;
let current = null;     // last loaded job
let dirty = false;      // unsaved edits in the blog editor
let detailTimer = null;

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: opts.body && !(opts.body instanceof FormData) ? { "Content-Type": "application/json" } : {},
    ...opts,
  });
  if (!res.ok) {
    let msg = res.statusText;
    try { msg = (await res.json()).detail || msg; } catch { /* not JSON */ }
    throw new Error(msg);
  }
  const ct = res.headers.get("content-type") || "";
  return ct.includes("json") ? res.json() : res.text();
}

const fmtTs = (sec) => {
  sec = Math.floor(sec || 0);
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = sec % 60;
  const p = (n) => String(n).padStart(2, "0");
  return h ? `${h}:${p(m)}:${p(s)}` : `${p(m)}:${p(s)}`;
};
const parseTs = (ts) => String(ts).split(":").reduce((a, n) => a * 60 + (parseInt(n, 10) || 0), 0);
const fmtDate = (t) => new Date(t * 1000).toLocaleString();
const fmtDur = (s) => (s ? fmtTs(s) : "");

// ---------- settings & health ----------
function fillSelect(sel, items, value) {
  sel.innerHTML = items.map((i) => `<option value="${esc(i.id)}">${esc(i.label)}</option>`).join("");
  if (value) sel.value = value;
}

async function loadSettings() {
  settings = await api("/api/settings");
  $("#version").textContent = "v" + settings.version;
  fillSelect($("#template"), settings.templates, settings.default_template);
  fillSelect($("#language"), settings.languages, settings.default_language);
  $("#space").value = settings.default_space || "";
  $("#labels").value = (settings.default_labels || []).join(", ");
  $("#auto_publish").checked = !!settings.auto_publish;
  if (!settings.confluence_enabled) $("#auto_publish").disabled = true;
}

async function checkHealth() {
  document.querySelectorAll("#health .dot").forEach((d) => { d.className = "dot"; d.title = "checking…"; });
  try {
    const h = await api("/api/health");
    for (const [k, v] of Object.entries(h)) {
      const d = $(`#health .dot[data-k="${k}"]`);
      if (d) { d.className = "dot " + (v.ok ? "ok" : "bad"); d.title = v.detail; }
    }
  } catch { /* ignore */ }
}

// ---------- upload ----------
function setupUpload() {
  const form = $("#new-job"), file = $("#file"), drop = $("#drop");
  const showName = () => { $("#drop-text").textContent = file.files[0]?.name || "Drop a recording here or click to choose"; };
  file.addEventListener("change", showName);
  ["dragenter", "dragover"].forEach((e) => drop.addEventListener(e, (ev) => { ev.preventDefault(); drop.classList.add("over"); }));
  ["dragleave", "drop"].forEach((e) => drop.addEventListener(e, () => drop.classList.remove("over")));
  drop.addEventListener("drop", (ev) => { ev.preventDefault(); file.files = ev.dataTransfer.files; showName(); });

  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    if (!file.files[0]) return;
    const fd = new FormData(form);
    if (!$("#auto_publish").checked) fd.delete("auto_publish");
    const bar = $("#upload-bar"), btn = $("#submit");
    bar.classList.remove("hidden"); btn.disabled = true;
    // XHR (not fetch) so we can show upload progress for big video files.
    const xhr = new XMLHttpRequest();
    xhr.open("POST", "/api/jobs");
    xhr.upload.onprogress = (e) => { if (e.lengthComputable) bar.firstElementChild.style.width = (100 * e.loaded / e.total) + "%"; };
    xhr.onload = () => {
      btn.disabled = false; bar.classList.add("hidden"); bar.firstElementChild.style.width = "0";
      if (xhr.status >= 200 && xhr.status < 300) {
        const job = JSON.parse(xhr.responseText);
        form.reset(); showName(); loadSettings();
        refreshJobs(); openJob(job.id);
      } else {
        let msg = xhr.statusText; try { msg = JSON.parse(xhr.responseText).detail; } catch { /* */ }
        alert("Upload failed: " + msg);
      }
    };
    xhr.onerror = () => { btn.disabled = false; bar.classList.add("hidden"); alert("Upload failed: network error"); };
    xhr.send(fd);
  });
}

// ---------- job list ----------
async function refreshJobs() {
  let jobs = [];
  try { jobs = await api("/api/jobs"); } catch { return; }
  const ul = $("#jobs");
  if (!jobs.length) { ul.innerHTML = `<li class="muted">No recaps yet.</li>`; return; }
  ul.innerHTML = jobs.map((j) => `
    <li data-id="${esc(j.id)}" class="${j.id === currentId ? "active" : ""}">
      <div class="jt">${esc(j.blog_title || j.params?.title || j.filename)}</div>
      <div class="small muted">
        <span class="pill s-${esc(j.status)}">${esc(STATUS[j.status] || j.status)}</span>
        ${j.status === "running" ? esc(Math.round(j.progress * 100) + "%") : esc(fmtDate(j.created_at))}
      </div>
    </li>`).join("");
  ul.querySelectorAll("li[data-id]").forEach((li) => li.addEventListener("click", () => openJob(li.dataset.id)));
}

// ---------- job detail ----------
function seek(sec) {
  const v = $("[data-f=player]");
  if (!v || v.classList.contains("hidden")) return false;
  v.currentTime = sec; v.play().catch(() => {});
  v.scrollIntoView({ behavior: "smooth", block: "nearest" });
  return true;
}

function tsChip(t) {
  if (!t) return "";
  return ` <a href="#" class="ts" data-ts="${esc(parseTs(t))}">${esc(t)}</a>`;
}

function renderPoints(a) {
  if (!a) return `<p class="muted">Critical points appear here after analysis.</p>`;
  const list = (title, items, fmt) => items?.length
    ? `<h3>${title}</h3><ul>${items.map((i) => `<li>${fmt(i)}</li>`).join("")}</ul>` : "";
  return `
    ${a.tldr ? `<p class="tldr"><strong>TL;DR</strong> ${esc(a.tldr)}</p>` : ""}
    ${a.summary ? `<h3>Summary</h3>${a.summary.split(/\n+/).map((p) => `<p>${esc(p)}</p>`).join("")}` : ""}
    ${list("Announcements", a.announcements, (i) => esc(i.text) + tsChip(i.time))}
    ${list("Decisions", a.decisions, (i) => esc(i.text) + tsChip(i.time))}
    ${list("Dates", a.dates, (i) => `<strong>${esc(i.when)}</strong> – ${esc(i.what)}` + tsChip(i.time))}
    ${list("Prices", a.prices, (i) => `${esc(i.item)}: <strong>${esc(i.price)}</strong>` + tsChip(i.time))}
    ${list("Action items", a.action_items, (i) =>
      esc(i.task) + (i.owner ? ` <span class="muted">(${esc(i.owner)})</span>` : "") +
      (i.due ? ` – <em>${esc(i.due)}</em>` : "") + tsChip(i.time))}
    ${list("Risks & open questions", a.risks, (i) => esc(i.text) + tsChip(i.time))}
    ${list("Quotes", a.quotes, (i) => `“${esc(i.text)}”` + (i.speaker ? ` — ${esc(i.speaker)}` : "") + tsChip(i.time))}
  `;
}

function renderTranscript(root, segs, q = "") {
  if (!segs?.length) { root.innerHTML = `<p class="muted">Transcript appears here after transcription.</p>`; return; }
  const needle = q.trim().toLowerCase();
  root.innerHTML = segs
    .filter((s) => !needle || s.text.toLowerCase().includes(needle))
    .map((s) => `<p><a href="#" class="ts" data-ts="${s.start}">${fmtTs(s.start)}</a> ${esc(s.text)}</p>`)
    .join("") || `<p class="muted">No matches.</p>`;
}

let previewTimer = null;
function schedulePreview() {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(async () => {
    const md = $("[data-f=blog-md]")?.value ?? "";
    try {
      $("[data-f=blog-preview]").innerHTML = await api(`/api/jobs/${currentId}/preview`, {
        method: "POST", body: JSON.stringify({ markdown: md }),
      });
    } catch { /* ignore */ }
  }, 300);
}

function buildDetail() {
  const sec = $("#detail");
  sec.classList.remove("empty");
  sec.innerHTML = "";
  sec.appendChild($("#detail-tpl").content.cloneNode(true));

  sec.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
    sec.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("active", x === b));
    sec.querySelectorAll("[data-pane]").forEach((p) => p.classList.toggle("hidden", p.dataset.pane !== b.dataset.tab));
  }));

  fillSelect($("[data-f=re-template]", sec), settings.templates);
  fillSelect($("[data-f=re-language]", sec), settings.languages);

  // timestamp clicks anywhere in the detail pane seek the local player
  sec.addEventListener("click", (ev) => {
    const a = ev.target.closest("a");
    if (!a) return;
    if (a.dataset.ts !== undefined) { ev.preventDefault(); seek(+a.dataset.ts); return; }
    const m = a.textContent.trim().match(TS_RE);
    if (m && a.closest(".preview") && seek(parseTs(m[1]))) ev.preventDefault();
  });

  $("[data-f=blog-md]", sec).addEventListener("input", () => { dirty = true; $("[data-f=saved]").textContent = "Unsaved changes"; schedulePreview(); });
  $("[data-f=blog-title]", sec).addEventListener("input", () => { dirty = true; $("[data-f=saved]").textContent = "Unsaved changes"; });
  $("[data-f=t-search]", sec).addEventListener("input", (e) => renderTranscript($("[data-f=transcript]"), current?.segments, e.target.value));

  $("[data-a=save]", sec).addEventListener("click", save);
  $("[data-a=publish]", sec).addEventListener("click", publish);
  $("[data-a=regenerate]", sec).addEventListener("click", regenerate);
  $("[data-a=delete]", sec).addEventListener("click", del);
}

async function save() {
  await api(`/api/jobs/${currentId}/blog`, {
    method: "PUT",
    body: JSON.stringify({ title: $("[data-f=blog-title]").value, markdown: $("[data-f=blog-md]").value }),
  });
  dirty = false;
  $("[data-f=saved]").textContent = "Saved";
  refreshJobs();
}

async function publish() {
  const btn = $("[data-a=publish]");
  const space = $("[data-f=pub-space]").value.trim();
  if (!space) { alert("Enter a Confluence space key."); return; }
  const verb = current?.confluence_id ? "Update the existing" : "Publish a new";
  if (!confirm(`${verb} blog post in space ${space}?`)) return;
  btn.disabled = true; btn.textContent = "Publishing…";
  try {
    if (dirty) await save();
    const labels = $("[data-f=pub-labels]").value.split(",").map((s) => s.trim()).filter(Boolean);
    await api(`/api/jobs/${currentId}/publish`, { method: "POST", body: JSON.stringify({ space, labels }) });
    await loadJob(true);
  } catch (e) {
    alert("Publish failed: " + e.message);
  } finally {
    btn.disabled = false;
    btn.textContent = current?.confluence_id ? "Update on Confluence" : "Publish to Confluence";
  }
}

async function regenerate() {
  if (dirty && !confirm("You have unsaved edits that will be overwritten. Continue?")) return;
  try {
    await api(`/api/jobs/${currentId}/regenerate`, {
      method: "POST",
      body: JSON.stringify({
        stage: $("[data-f=re-stage]").value,
        template: $("[data-f=re-template]").value,
        language: $("[data-f=re-language]").value,
      }),
    });
    dirty = false;
    loadJob(true);
    refreshJobs();
  } catch (e) { alert(e.message); }
}

async function del() {
  if (!confirm("Delete this recap, its transcript and its recording? The Confluence post (if any) stays.")) return;
  try {
    await api(`/api/jobs/${currentId}`, { method: "DELETE" });
    currentId = null; current = null;
    $("#detail").className = "card empty";
    $("#detail").innerHTML = `<p class="muted">Deleted.</p>`;
    history.replaceState(null, "", "/");
    refreshJobs();
  } catch (e) { alert(e.message); }
}

function render(job, fresh) {
  const prev = current;
  current = job;
  const p = job.params || {};
  $("[data-f=title]").textContent = job.blog_title || p.title || job.filename;
  $("[data-f=meta]").textContent = [job.filename, fmtDur(job.duration), fmtDate(job.created_at),
    job.export_dir ? "Files: " + job.export_dir : ""].filter(Boolean).join(" · ");
  const st = $("[data-f=status]");
  st.textContent = STATUS[job.status] || job.status;
  st.className = "pill s-" + job.status;

  const active = job.status === "queued" || job.status === "running";
  $("[data-f=progress-wrap]").classList.toggle("hidden", !active);
  $("[data-f=progress]").style.width = Math.round((job.progress || 0) * 100) + "%";
  $("[data-f=message]").textContent = job.message || "";
  const err = $("[data-f=error]");
  err.classList.toggle("hidden", !job.error);
  err.textContent = job.error || "";

  const player = $("[data-f=player]");
  if (job.has_media && player.classList.contains("hidden")) {
    player.src = `/api/jobs/${job.id}/media`;
    player.classList.remove("hidden");
  }

  document.querySelectorAll("#detail [data-dl]").forEach((a) => { a.href = `/api/jobs/${job.id}/${a.dataset.dl}`; });

  const hasBlog = !!job.blog_markdown;
  $("[data-f=blog-empty]").classList.toggle("hidden", hasBlog);
  $("[data-f=blog-ui]").classList.toggle("hidden", !hasBlog);
  const blogChanged = !prev || prev.blog_markdown !== job.blog_markdown || prev.blog_title !== job.blog_title;
  if (hasBlog && (fresh || (!dirty && blogChanged))) {
    $("[data-f=blog-title]").value = job.blog_title;
    $("[data-f=blog-md]").value = job.blog_markdown;
    dirty = false;
    $("[data-f=saved]").textContent = "";
    schedulePreview();
  }
  if (fresh) {
    $("[data-f=pub-space]").value = p.space || settings.default_space || "";
    $("[data-f=pub-labels]").value = (p.labels || settings.default_labels || []).join(", ");
    $("[data-f=re-template]").value = p.template || settings.default_template;
    $("[data-f=re-language]").value = p.language || settings.default_language;
  }
  const pubBtn = $("[data-a=publish]");
  pubBtn.disabled = active || !settings.confluence_enabled;
  pubBtn.title = settings.confluence_enabled ? "" : "Confluence is not configured";
  if (!pubBtn.textContent.endsWith("…")) pubBtn.textContent = job.confluence_id ? "Update on Confluence" : "Publish to Confluence";
  $("[data-a=regenerate]").disabled = active;
  const pub = $("[data-f=published]");
  pub.classList.toggle("hidden", !job.confluence_url);
  if (job.confluence_url) pub.innerHTML = `Published: <a href="${esc(job.confluence_url)}" target="_blank" rel="noopener">${esc(job.confluence_url)}</a>`;

  if (fresh || JSON.stringify(prev?.analysis) !== JSON.stringify(job.analysis)) $("[data-f=points]").innerHTML = renderPoints(job.analysis);
  if (fresh || prev?.segments?.length !== job.segments?.length) renderTranscript($("[data-f=transcript]"), job.segments, $("[data-f=t-search]").value);
}

async function loadJob(keepDetail = false) {
  if (!currentId) return;
  let job;
  try { job = await api(`/api/jobs/${currentId}`); } catch { return; }
  if (job.id !== currentId) return;
  render(job, !keepDetail);
  clearTimeout(detailTimer);
  if (job.status === "queued" || job.status === "running") detailTimer = setTimeout(() => loadJob(true), 2000);
}

async function openJob(id) {
  if (dirty && id !== currentId && !confirm("Discard unsaved edits?")) return;
  currentId = id; current = null; dirty = false;
  history.replaceState(null, "", "#" + id);
  buildDetail();
  await loadJob(false);
  refreshJobs();
}

// ---------- boot ----------
(async function main() {
  await loadSettings();
  setupUpload();
  $("#health").addEventListener("click", checkHealth);
  checkHealth();
  await refreshJobs();
  setInterval(refreshJobs, 5000);
  const id = location.hash.slice(1);
  if (id) openJob(id);
  window.addEventListener("beforeunload", (e) => { if (dirty) { e.preventDefault(); e.returnValue = ""; } });
})();
