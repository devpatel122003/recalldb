"use strict";
// RecallDB workspace. All document text is inserted with textContent, never innerHTML,
// so uploaded markup stays inert. Deep links carry only IDs; content is fetched through
// the same access-checked API, so a link opened by another principal shows "not found".

const $ = (sel) => document.querySelector(sel);
const el = (tag, attrs = {}, ...kids) => {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "text") n.textContent = v;
    else if (k === "class") n.className = v;
    else if (k.startsWith("on")) n.addEventListener(k.slice(2), v);
    else if (v !== null && v !== undefined && v !== false) n.setAttribute(k, v === true ? "" : v);
  }
  for (const k of kids) if (k !== null && k !== undefined) n.append(k);
  return n;
};

const state = { principal: localStorage.getItem("principal") || "demo", key: sessionStorage.getItem("apikey") || "", collection: "", me: null, status: null, lastQuery: "", opener: null, polling: null };

function say(msg) { $("#status-line").textContent = msg; }

async function api(path, opts = {}) {
  // With a key the server decides the principal; the key lives only for this browser tab.
  const auth = state.key ? { Authorization: `Bearer ${state.key}` } : { "X-RecallDB-Principal": state.principal };
  const headers = Object.assign(auth, opts.headers || {});
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const r = await fetch(path, Object.assign({}, opts, { headers }));
  let data = null;
  const text = await r.text();
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!r.ok) {
    let detail = data && data.detail !== undefined ? data.detail : data && data.reason ? data.reason : r.statusText;
    if (Array.isArray(detail)) detail = detail.map((d) => `${(d.loc || []).slice(1).join(".")}: ${d.msg}`).join("; ");
    if (r.status === 401) showKeyField();
    const err = new Error(r.status === 404 ? `Not found, or not shared with principal "${state.principal}".`
      : r.status === 401 ? "This server needs an API key. Enter it above." : String(detail));
    err.status = r.status;
    throw err;
  }
  return data;
}

function errorBox(target, err, retry) {
  target.replaceChildren(el("div", { class: "error", role: "alert" },
    el("p", { text: err.message }),
    retry ? el("button", { type: "button", class: "quiet", onclick: retry, text: "Try again" }) : null));
}

// ---------- setup ----------
function showKeyField() {
  $("#key-row").hidden = false;
  $("#principal").readOnly = true;
}

async function loadContext() {
  $("#principal").value = state.principal;
  try {
    const [me, status] = await Promise.all([api("/api/me"), api("/api/status")]);
    state.me = me; state.status = status;
  } catch (err) { say(err.message); return; }
  say("");
  if (state.me.auth) { showKeyField(); state.principal = state.me.principal; $("#principal").value = state.principal; }
  const sel = $("#collection");
  const prev = state.collection;
  sel.replaceChildren(...state.me.collections.map((c) => el("option", { value: c.name, text: `${c.name} (${c.chunks} passages)` })));
  if (!state.me.collections.length) {
    sel.append(el("option", { value: "", text: "No collections shared with you" }));
    state.collection = "";
  } else {
    state.collection = state.me.collections.some((c) => c.name === prev) ? prev : state.me.collections[0].name;
    sel.value = state.collection;
  }
  fillVersions();
  const s = state.status;
  const notes = [];
  if (!s.reranker_available) {
    $("#rerank").disabled = true;
    notes.push("Reranking is off: model weights are not downloaded. Run `python -m recalldb models download` to enable it.");
  } else { $("#rerank").disabled = false; }
  if (s.test_encoder) notes.push("Test encoder active: semantic scores come from feature hashing and say nothing about quality.");
  if (!s.calibration.calibrated) notes.push(`Evidence threshold ${s.calibration.semantic_threshold} is the uncalibrated default.`);
  else notes.push(`Evidence threshold ${s.calibration.semantic_threshold.toFixed(3)} was fitted on the tuning split only.`);
  $("#rerank-note").textContent = notes.join(" ");
  const L = s.limits;
  $("#limits-note").textContent = `Limits: ${(L.max_file_bytes / 1048576).toFixed(1)} MiB per file, ${L.max_pdf_pages} PDF pages, ${L.parse_timeout_s} s parse time. Scanned PDFs without a text layer are rejected because OCR is not available.`;
}

function fillVersions() {
  const c = (state.me?.collections || []).find((x) => x.name === state.collection);
  const versions = c ? c.versions : [];
  const opts = (sel, extra) => {
    const keep = sel.value;
    sel.replaceChildren(...extra, ...versions.map((v) => el("option", { value: v, text: v })));
    if ([...sel.options].some((o) => o.value === keep)) sel.value = keep;
  };
  opts($("#version"), [el("option", { value: "", text: "Any" })]);
  opts($("#va"), []); opts($("#vb"), []);
  if (versions.length > 1 && $("#va").value === $("#vb").value) { $("#va").value = versions[0]; $("#vb").value = versions[1]; }
}

// ---------- search ----------
function queryBody() {
  return {
    query: $("#q").value, collection: state.collection, version: $("#version").value || null,
    mode: $("#mode").value, k: 10, rerank: $("#rerank").checked, expand: $("#expand").checked,
  };
}

function scoreText(h, leg) {
  const v = h[leg];
  return v === undefined ? null : `${leg === "bm25" ? "BM25" : leg === "text" ? "ts_rank" : leg === "semantic" ? "cosine" : leg} ${Number(v).toFixed(3)}`;
}

function hitItem(h, rank, leg, query) {
  const why = [];
  for (const [l, r] of Object.entries(h.ranks || {})) {
    if (l === "fused") continue;
    why.push(`${l === "text" ? "text search" : l} rank ${r} contributes 1/(60+${r}) = ${(1 / (60 + r)).toFixed(4)}`);
  }
  if (h.rerank !== undefined) why.push(`cross-encoder score ${h.rerank.toFixed(3)} decided the final order`);
  if (h.duplicates && h.duplicates.length) why.push(`identical text also in ${h.duplicates.join(", ")} (listed once)`);
  const score = leg === "fused" ? `RRF ${Number(h.rrf).toFixed(4)}` : scoreText(h, leg) || `score ${Number(h.score).toFixed(3)}`;
  const fb = (verdict, label) => el("button", {
    type: "button", class: "quiet", "aria-pressed": "false", text: label,
    onclick: async (ev) => {
      const b = ev.currentTarget;
      try {
        await api("/api/feedback", { method: "POST", json: { collection: state.collection, chunk_id: h.id, query, verdict } });
        b.setAttribute("aria-pressed", "true"); say(`Recorded "${label}" for ${h.id}.`);
      } catch (err) { say(`Feedback not saved: ${err.message}`); }
    },
  });
  return el("li", { class: "hit" },
    el("header", {},
      el("span", { class: "rank", text: `#${rank}` }),
      el("span", { class: "badge", text: h.version }),
      el("span", { class: "id", text: h.id }),
      el("span", { class: "muted", text: score })),
    el("p", { class: "body", text: h.body.length > 220 ? h.body.slice(0, 220) + "…" : h.body }),
    leg === "fused" && why.length ? el("details", {}, el("summary", { text: "Why this rank" }), el("ul", {}, ...why.map((w) => el("li", { text: w })))) : null,
    el("div", { class: "actions" },
      el("button", { type: "button", text: "Open source", onclick: (ev) => { state.opener = ev.currentTarget; location.hash = `#/source/${encodeURIComponent(state.collection)}/${encodeURIComponent(h.id)}?d=${h.citation.split("d=")[1] || ""}`; } }),
      leg === "fused" ? fb("helpful", "Helpful citation") : null,
      leg === "fused" ? fb("incorrect", "Incorrect citation") : null));
}

function renderList(target, rows, leg, query, emptyText) {
  target.replaceChildren(...(rows.length ? rows.map((h, i) => hitItem(h, i + 1, leg, query)) : [el("li", { class: "empty", text: emptyText })]));
}

function renderLatency(t) {
  const dl = $("#latency");
  const stages = Object.entries(t).filter(([k, v]) => k.endsWith("_ms") && typeof v === "number" && !k.startsWith("total") && !k.startsWith("answer"));
  if (t.cached) { dl.replaceChildren(el("dt", { text: "Result cache hit" }), el("dd", {}), el("dd", { text: `${t.total_ms} ms total` })); return; }
  const max = Math.max(1, ...stages.map(([, v]) => v));
  const names = { access_ms: "Access check", embed_ms: "Embed query", text_ms: "Text search", bm25_ms: "BM25", semantic_ms: "Vector search", fuse_ms: "Fusion", rerank_ms: "Rerank" };
  dl.replaceChildren(...stages.flatMap(([k, v]) => [
    el("dt", { text: names[k] || k }),
    el("dd", {}, el("div", { class: "bar", style: `width:${Math.max(1, (v / max) * 100)}%`, "aria-hidden": "true" })),
    el("dd", { text: `${v.toFixed(1)} ms` }),
  ]), el("dt", { text: "Total" }), el("dd", {}), el("dd", { text: `${(t.total_ms ?? 0).toFixed(1)} ms` }));
}

function quoteBlock(q) {
  return el("div", { class: "quote" },
    el("blockquote", { text: `“${q.text}”` }),
    el("p", { class: "muted" },
      el("span", { class: "badge", text: q.version }),
      `${q.doc}${q.section ? ", section " + q.section : ""}, lines ${q.line_start}-${q.line_end} `,
      el("a", { href: `#/source/${encodeURIComponent(state.collection)}/${encodeURIComponent(q.id)}?d=${q.citation.split("d=")[1] || ""}`, text: "open source" })));
}

function renderAnswer(a) {
  const body = $("#answer-body");
  const parts = [];
  if (a.passages.length) {
    parts.push(el("p", { text: a.comparison ? "Both releases have a supporting passage:" : "Supporting passage:" }));
  } else {
    parts.push(el("p", { class: "missing", text: a.reason || "Insufficient evidence" }));
  }
  for (const q of a.quotes) parts.push(quoteBlock(q));
  if (a.missing && a.missing.length) parts.push(el("p", { class: "missing", text: `Missing evidence: ${a.missing.join(", ")}` }));
  for (const c of a.conflicts || []) parts.push(el("p", { class: "warn", text: `Conflicting sources in ${c.version}, section "${c.section}": ${c.ids.join(" vs ")}` }));
  parts.push(el("p", { class: "muted", text: `Evidence threshold ${Number(a.threshold).toFixed(3)} (${a.calibration.calibrated ? "calibrated on tuning data" : "uncalibrated default"}).` }));
  body.replaceChildren(...parts);
}

async function runSearch() {
  if (!state.collection) { say("No collection is shared with this principal."); return; }
  const body = queryBody();
  state.lastQuery = body.query;
  const cols = $("#columns");
  cols.setAttribute("aria-busy", "true");
  say("Searching…");
  try {
    const [res, ans] = await Promise.all([
      api("/api/search", { method: "POST", json: body }),
      api("/answer", { method: "POST", json: body }),
    ]);
    const lexLeg = body.mode === "hybrid_bm25" ? "bm25" : "text";
    $("#col-text-note").textContent = lexLeg === "bm25" ? "BM25, any term may match" : "PostgreSQL full-text search; every term must appear";
    $("#col-fused-note").textContent = `Reciprocal rank fusion, constant 60${body.rerank ? ", then cross-encoder" : ""}`;
    renderList($("#col-text"), res.lists[lexLeg] || [], lexLeg, body.query,
      lexLeg === "text" ? "No lexical hits. Text search needs every query word in the passage; the semantic column can still match paraphrases." : "No passage shares a term with the query.");
    renderList($("#col-semantic"), res.lists.semantic || [], "semantic", body.query, "No semantic candidates.");
    renderList($("#col-fused"), res.hits, "fused", body.query, "Nothing to fuse.");
    renderLatency(res.timings);
    renderAnswer(ans);
    say(`${res.hits.length} fused results from generation ${res.generation}.${res.notes.length ? " " + res.notes.join(" ") : ""}`);
  } catch (err) {
    errorBox($("#answer-body"), err, runSearch);
    say(`Search failed: ${err.message}`);
  } finally { cols.removeAttribute("aria-busy"); }
}

// ---------- source panel ----------
async function openSource(collection, id, d) {
  const panel = $("#source");
  panel.hidden = false;
  $("#source-meta").textContent = "Loading…";
  $("#source-text").replaceChildren();
  $("#source-stale").hidden = true;
  try {
    const s = await api(`/api/source/${encodeURIComponent(collection)}/${encodeURIComponent(id)}${d ? "?d=" + encodeURIComponent(d) : ""}`);
    const c = s.chunk, text = s.document.text;
    $("#source-meta").textContent = `${s.document.doc} ${s.document.version}, revision ${s.document.revision}, file ${s.document.source}, lines ${c.line_start}-${c.line_end}${c.page ? ", page " + c.page : ""}, characters ${c.char_start}-${c.char_end}`;
    if (s.status === "stale") {
      const w = $("#source-stale");
      w.hidden = false;
      w.textContent = "This citation is stale: the passage changed after the link was made. The highlighted text is the current version.";
    }
    const mark = el("mark", { text: text.slice(c.char_start, c.char_end) });
    $("#source-text").replaceChildren(text.slice(0, c.char_start), mark, text.slice(c.char_end));
    $("#source-link").href = location.hash;
    panel.focus();
    mark.scrollIntoView({ block: "center" });
  } catch (err) {
    $("#source-meta").textContent = "";
    errorBox($("#source-text"), err, () => openSource(collection, id, d));
    panel.focus();
  }
}

function closeSource() {
  $("#source").hidden = true;
  if (location.hash.startsWith("#/source/")) history.replaceState(null, "", "#/search");
  if (state.opener) state.opener.focus();
}

// ---------- compare ----------
async function runCompare() {
  const out = $("#compare-out");
  const a = $("#va").value, b = $("#vb").value;
  if (!a || !b || a === b) { out.replaceChildren(el("p", { class: "empty", text: "Pick two different versions." })); return; }
  out.setAttribute("aria-busy", "true");
  out.replaceChildren(el("p", { class: "muted", text: "Comparing…" }));
  try {
    const ans = await api("/answer", { method: "POST", json: { query: $("#cq").value, collection: state.collection, versions: [a, b], mode: "hybrid", k: 10 } });
    const side = (v) => {
      const q = ans.quotes.find((x) => x.version === v);
      return el("section", { "aria-label": `Release ${v}` }, el("h3", {}, el("span", { class: "badge", text: v }), "Evidence"),
        q ? quoteBlock(q) : el("p", { class: "missing", text: `No supporting passage in ${v}. Nothing is concluded for this release.` }));
    };
    out.replaceChildren(side(a), side(b));
    if (ans.reason) out.prepend(el("p", { class: "missing", style: "grid-column: 1 / -1", text: ans.reason }));
    say(ans.passages.length ? "Both releases are supported." : "Comparison incomplete; see missing evidence.");
  } catch (err) { errorBox(out, err, runCompare); }
  finally { out.removeAttribute("aria-busy"); }
}

// ---------- library ----------
async function loadLibrary() {
  if (!state.collection) return;
  const jobsBody = $("#jobs tbody"), docsBody = $("#docs tbody");
  try {
    const [jobs, docs] = await Promise.all([
      api(`/api/jobs?collection=${encodeURIComponent(state.collection)}`),
      api(`/api/documents?collection=${encodeURIComponent(state.collection)}&include_retired=${$("#retired").checked}`),
    ]);
    jobsBody.replaceChildren(...(jobs.length ? jobs.map((j) => el("tr", {},
      el("td", { text: j.filename }),
      el("td", { text: j.status }),
      // A failed job shows where it stopped as words, not a half-filled bar that reads as "still running".
      el("td", {}, ...(j.status === "failed" ? [`stopped at ${Math.round(j.progress * 100)}%`] :
        [el("progress", { max: "1", value: String(j.progress), "aria-label": `${j.filename} progress` }), ` ${Math.round(j.progress * 100)}%`])),
      el("td", { class: j.status === "failed" ? "reason" : "", text: j.reason || (j.result && j.result.note) || (j.result && j.result.reindex ? `${j.result.reindex.changed} passages changed` : "") }))) :
      [el("tr", {}, el("td", { colspan: "4", class: "muted", text: "No uploads yet." }))]));
    docsBody.replaceChildren(...(docs.length ? docs.map((d) => el("tr", {},
      el("td", { text: d.doc }), el("td", { text: d.version }), el("td", { text: String(d.revision) }),
      el("td", { text: d.status }), el("td", { text: d.parser }),
      el("td", {}, d.status === "current" ? el("button", { type: "button", class: "quiet", text: `Delete ${d.doc} ${d.version}`, onclick: () => removeDoc(d) }) : null))) :
      [el("tr", {}, el("td", { colspan: "6", class: "muted", text: "This collection has no documents." }))]));
    const active = jobs.some((j) => ["queued", "parsing", "indexing"].includes(j.status));
    clearTimeout(state.polling);
    if (active) state.polling = setTimeout(loadLibrary, 1000);
    else if (state.wasActive) { state.wasActive = false; loadContext(); }
    if (active) state.wasActive = true;
  } catch (err) { errorBox(docsBody.parentElement.parentElement, err, loadLibrary); }
}

async function removeDoc(d) {
  if (!confirm(`Delete ${d.doc} ${d.version}? Earlier revisions stay listed as deleted.`)) return;
  try { await api(`/api/documents/${encodeURIComponent(state.collection)}/${encodeURIComponent(d.doc)}/${encodeURIComponent(d.version)}`, { method: "DELETE" }); say(`Deleted ${d.doc} ${d.version}; reindexing.`); }
  catch (err) { say(`Delete failed: ${err.message}`); }
  loadLibrary();
}

async function upload(ev) {
  ev.preventDefault();
  const f = $("#file").files[0];
  if (!f) return;
  const fd = new FormData();
  fd.append("file", f); fd.append("collection", state.collection);
  if ($("#u-doc").value) fd.append("doc", $("#u-doc").value);
  if ($("#u-version").value) fd.append("version", $("#u-version").value);
  say(`Uploading ${f.name}…`);
  try {
    const r = await api("/api/upload", { method: "POST", body: fd });
    say(`${f.name} queued as ${r.doc} ${r.version}.`);
  } catch (err) { say(`Upload rejected: ${err.message}`); }
  ev.target.reset();
  loadLibrary();
}

// ---------- routing ----------
function show(view) {
  for (const v of ["search", "compare", "library"]) $(`#view-${v}`).hidden = v !== view;
  for (const a of document.querySelectorAll(".tabs a")) {
    if (a.dataset.view === view) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
}

function route() {
  const [path, qs] = location.hash.slice(1).split("?");
  const params = new URLSearchParams(qs || "");
  const parts = (path || "/search").split("/").filter(Boolean);
  if (parts[0] === "source" && parts.length === 3) {
    show("search");
    openSource(decodeURIComponent(parts[1]), decodeURIComponent(parts[2]), params.get("d"));
    return;
  }
  $("#source").hidden = true;
  const view = ["search", "compare", "library"].includes(parts[0]) ? parts[0] : "search";
  show(view);
  if (view === "library") loadLibrary();
  if (view === "search" && params.get("q")) { $("#q").value = params.get("q"); runSearch(); }
}

$("#search-form").addEventListener("submit", (e) => { e.preventDefault(); runSearch(); });
$("#compare-form").addEventListener("submit", (e) => { e.preventDefault(); runCompare(); });
$("#upload-form").addEventListener("submit", upload);
$("#retired").addEventListener("change", loadLibrary);
$("#source-close").addEventListener("click", closeSource);
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#source").hidden) closeSource(); });
$("#collection").addEventListener("change", (e) => { state.collection = e.target.value; fillVersions(); route(); });
$("#principal").addEventListener("change", async (e) => {
  if (!e.target.checkValidity()) { say("Principal names use lowercase letters, digits, _ and -."); return; }
  state.principal = e.target.value; localStorage.setItem("principal", state.principal);
  await loadContext(); route();
});
$("#apikey").value = state.key;
$("#apikey").addEventListener("change", async (e) => {
  state.key = e.target.value.trim(); sessionStorage.setItem("apikey", state.key);
  await loadContext(); route();
});
window.addEventListener("hashchange", route);
loadContext().then(() => { route(); if (!location.hash || location.hash === "#/search") runSearch(); });
